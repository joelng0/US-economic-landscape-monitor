"""Groups articles about the same story, so each story counts once.

Titles are embedded with a sentence-transformer. A merge is blocked when the
named entities differ ("Fed" vs "ECB") or the dates are too far apart.
`leader_cluster_articles` (centroid-based) is the default; `dedup_articles`
(single-linkage) is kept as the baseline. Runs offline once models are cached.
"""

import html
import os
import re

os.environ.setdefault("HF_HUB_OFFLINE", "1")

from contextlib import contextmanager
from datetime import datetime
from time import perf_counter

import numpy as np
import spacy
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from sentence_transformers import SentenceTransformer
from sklearn.neighbors import NearestNeighbors

EMBEDDING_MODEL_NAME = "all-MiniLM-L12-v2"
# Pin the weights, not just the library: thresholds are calibrated on this commit.
EMBEDDING_MODEL_REVISION = "a50ef00143b4d5391434df20ae11632588ac25be"
# The NER model is pinned in requirements.txt.
NER_MODEL_NAME = "en_core_web_trf"
NER_ENTITY_LABELS = {"ORG", "GPE", "PERSON"}

# Tuned against news/processing/fixtures.py's hand-built ground truth.
DEFAULT_EPS = 0.5
DEFAULT_SEENDATE_GATE_HOURS = 72

# Minimum cosine similarity to a cluster's centroid (calibrated separately
# from DEFAULT_EPS).
LEADER_SIM_THRESHOLD = 0.45

# Names for the same entity ("Fed", "Federal Reserve"), so they are not read as
# different.
ENTITY_ALIASES = [
    {"fed", "federal reserve", "fomc"},
    {"ecb", "european central bank"},
    {"boe", "bank of england"},
    {"boj", "bank of japan"},
    {"pboc", "people's bank of china"},
]

# Outlet suffixes (" - Reuters"), stripped before embedding.
_LEADING_BOILERPLATE = re.compile(
    r"^(BREAKING|EXCLUSIVE|UPDATE|WATCH|JUST IN)\s*:\s*", re.IGNORECASE
)
_TRAILING_SOURCE_TAG = re.compile(
    r"\s*[\|\-–—]\s*"
    r"(Reuters|CNBC|Bloomberg|AP News|Associated Press|BBC|CNN|Fox News|"
    r"The New York Times|Financial Times)\s*$",
    re.IGNORECASE,
)
_TRAILING_MEDIA_TAG = re.compile(r"\s*\((Video|Photos?|Opinion)\)\s*$", re.IGNORECASE)


def clean_title(title: str | None) -> str:
    """Title without outlet suffixes; "" if missing."""
    if not title:
        return ""
    cleaned = html.unescape(title)
    cleaned = _LEADING_BOILERPLATE.sub("", cleaned)
    cleaned = _TRAILING_SOURCE_TAG.sub("", cleaned)
    cleaned = _TRAILING_MEDIA_TAG.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _canonical_entity(entity_text: str) -> str:
    lowered = entity_text.lower().strip()
    for i, aliases in enumerate(ENTITY_ALIASES):
        if lowered in aliases:
            return f"alias:{i}"
    return f"raw:{lowered}"


_embedding_model = None
_ner_model = None

# Phase timings across all buckets, for the run report.
_PHASE_SECONDS: dict[str, float] = {}
_PHASE_COUNTS: dict[str, int] = {}


def _record(name: str, seconds: float, n: int) -> None:
    _PHASE_SECONDS[name] = _PHASE_SECONDS.get(name, 0.0) + seconds
    _PHASE_COUNTS[name] = _PHASE_COUNTS.get(name, 0) + n


@contextmanager
def _phase(name: str, n: int = 0):
    start = perf_counter()
    try:
        yield
    finally:
        _record(name, perf_counter() - start, n)


def phase_profile() -> dict[str, tuple[float, int]]:
    """{phase: (seconds, items)} accumulated since reset_phase_profile()."""
    return {k: (v, _PHASE_COUNTS.get(k, 0)) for k, v in _PHASE_SECONDS.items()}


def reset_phase_profile() -> None:
    _PHASE_SECONDS.clear()
    _PHASE_COUNTS.clear()


def _get_embedding_model() -> SentenceTransformer:
    global _embedding_model
    if _embedding_model is None:
        _embedding_model = SentenceTransformer(EMBEDDING_MODEL_NAME,
                                              revision=EMBEDDING_MODEL_REVISION)
    return _embedding_model


def _get_ner_model():
    """en_core_web_trf with the components NER does not need disabled."""
    global _ner_model
    if _ner_model is None:
        _ner_model = spacy.load(
            NER_MODEL_NAME, disable=["tagger", "parser", "attribute_ruler", "lemmatizer"]
        )
    return _ner_model


def _parse_date(date: str) -> datetime:
    """Parse GDELT's YYYYMMDDHHMMSS date."""
    return datetime.strptime(date, "%Y%m%d%H%M%S")


def embed_titles(titles: list[str]) -> np.ndarray:
    """Embed each title, once per distinct string."""
    unique_titles = list(dict.fromkeys(titles))
    unique_embeddings = _get_embedding_model().encode(unique_titles)
    embedding_by_title = dict(zip(unique_titles, unique_embeddings))
    return np.array([embedding_by_title[t] for t in titles])


def extract_entities(titles: list[str]) -> list[set[str]]:
    """ORG/GPE/PERSON entities per title, with aliases merged."""
    nlp = _get_ner_model()
    unique_titles = list(dict.fromkeys(titles))
    entities_by_title = {
        title: {_canonical_entity(ent.text) for ent in doc.ents if ent.label_ in NER_ENTITY_LABELS}
        for title, doc in zip(unique_titles, nlp.pipe(unique_titles))
    }
    return [entities_by_title[t] for t in titles]


def build_cluster_graph(
    articles: list[dict],
    embeddings: np.ndarray,
    entities: list[set[str]],
    dates: list[datetime],
    cleaned_titles: list[str],
    eps: float,
    seendate_gate_hours: float,
):
    """Sparse graph of "should merge" edges: identical URLs, plus pairs within
    `eps` cosine distance that pass the entity and date gates. Untitled
    articles merge by URL only."""
    n = len(articles)
    gate_seconds = seendate_gate_hours * 3600
    rows: list[int] = []
    cols: list[int] = []

    url_to_indices: dict[str, list[int]] = {}
    for i, a in enumerate(articles):
        url_to_indices.setdefault(a["url"], []).append(i)
    for indices in url_to_indices.values():
        for a, b in zip(indices, indices[1:]):
            rows += [a, b]
            cols += [b, a]

    titled_idx = [i for i in range(n) if cleaned_titles[i]]
    if len(titled_idx) > 1:
        titled_embeddings = embeddings[titled_idx]
        nn = NearestNeighbors(metric="cosine", radius=eps)
        nn.fit(titled_embeddings)
        candidate_graph = nn.radius_neighbors_graph(
            titled_embeddings, radius=eps, mode="connectivity"
        ).tocoo()

        for local_i, local_j in zip(candidate_graph.row, candidate_graph.col):
            if local_i >= local_j:
                continue
            i, j = titled_idx[local_i], titled_idx[local_j]
            if entities[i] and entities[j] and entities[i].isdisjoint(entities[j]):
                continue
            gap_seconds = abs((dates[i] - dates[j]).total_seconds())
            if gap_seconds > gate_seconds:
                continue
            rows += [i, j]
            cols += [j, i]

    data = np.ones(len(rows), dtype=bool)
    return coo_matrix((data, (rows, cols)), shape=(n, n)).tocsr()


def dedup_articles(
    articles: list[dict],
    eps: float = DEFAULT_EPS,
    seendate_gate_hours: float = DEFAULT_SEENDATE_GATE_HOURS,
) -> list[list[dict]]:
    """Single-linkage baseline: faster, but less accurate because clusters chain."""
    if not articles:
        return []

    cleaned_titles = [clean_title(a.get("title")) for a in articles]
    embeddings = embed_titles(cleaned_titles)
    entities = extract_entities(cleaned_titles)
    dates = [_parse_date(a["date"]) for a in articles]

    graph = build_cluster_graph(
        articles, embeddings, entities, dates, cleaned_titles, eps, seendate_gate_hours
    )

    # Connected components (= DBSCAN with min_samples=1).
    _, labels = connected_components(graph, directed=False)

    clusters: dict[int, list[dict]] = {}
    for article, label in zip(articles, labels):
        clusters.setdefault(int(label), []).append(article)

    return list(clusters.values())


def leader_cluster_articles(
    articles: list[dict],
    sim_threshold: float = LEADER_SIM_THRESHOLD,
    seendate_gate_hours: float = DEFAULT_SEENDATE_GATE_HOURS,
) -> list[list[dict]]:
    """Default clustering. Each article, in (date, url) order, joins:
      - a cluster with the same URL, else
      - the most similar cluster centroid (>= sim_threshold) among those that
        pass the entity and date gates, else
      - a new cluster.
    Comparing with the centroid avoids single-linkage chaining (DEVLOG 2026-07-17).
    """
    if not articles:
        return []

    cleaned_titles = [clean_title(a.get("title")) for a in articles]
    n_distinct = len(set(cleaned_titles))
    with _phase("embed", n_distinct):
        embeddings = embed_titles(cleaned_titles)
    with _phase("ner", n_distinct):
        entities = extract_entities(cleaned_titles)
    dates = [_parse_date(a["date"]) for a in articles]

    order = sorted(range(len(articles)), key=lambda i: (dates[i], articles[i]["url"]))
    gate_seconds = seendate_gate_hours * 3600

    clusters: list[dict] = []
    labels = [-1] * len(articles)
    cluster_start = perf_counter()

    for idx in order:
        url = articles[idx]["url"]
        title = cleaned_titles[idx]

        matched_idx = None
        for ci, c in enumerate(clusters):
            if url in c["urls"]:
                matched_idx = ci
                break

        if matched_idx is None and title:
            best_ci, best_sim = None, -1.0
            x = embeddings[idx]
            for ci, c in enumerate(clusters):
                if entities[idx] and c["entity_union"] and entities[idx].isdisjoint(c["entity_union"]):
                    continue
                gap_seconds = abs((dates[idx] - c["max_date"]).total_seconds())
                if gap_seconds > gate_seconds:
                    continue
                sim = float(np.dot(x, c["centroid"]) /
                            (np.linalg.norm(x) * np.linalg.norm(c["centroid"]) + 1e-12))
                if sim > best_sim:
                    best_sim, best_ci = sim, ci
            if best_ci is not None and best_sim >= sim_threshold:
                matched_idx = best_ci

        if matched_idx is not None:
            c = clusters[matched_idx]
            c["centroid"] = c["centroid"] + (embeddings[idx] - c["centroid"]) / (c["n"] + 1)
            c["n"] += 1
            c["entity_union"] |= entities[idx]
            c["max_date"] = max(c["max_date"], dates[idx])
            c["urls"].add(url)
            labels[idx] = matched_idx
        else:
            clusters.append({
                "centroid": embeddings[idx].copy(),
                "n": 1,
                "entity_union": set(entities[idx]),
                "max_date": dates[idx],
                "urls": {url},
            })
            labels[idx] = len(clusters) - 1

    _record("cluster", perf_counter() - cluster_start, len(articles) * len(clusters))

    result: dict[int, list[dict]] = {}
    for article, label in zip(articles, labels):
        result.setdefault(label, []).append(article)

    return list(result.values())


def _run_fixture_check(name: str, cluster_fn) -> bool:
    from news.processing.fixtures import EXPECTED_CLUSTERS, FAKE_ARTICLES

    result = cluster_fn(FAKE_ARTICLES)
    actual_clusters = [{a["id"] for a in cluster} for cluster in result]

    print(f"[{name}] {len(FAKE_ARTICLES)} fake articles -> {len(result)} clusters\n")

    all_passed = True
    for expected in EXPECTED_CLUSTERS:
        found = expected in actual_clusters
        status = "PASS" if found else "FAIL"
        if not found:
            all_passed = False
        print(f"[{status}] expected cluster: {sorted(expected)}")
        if not found:
            # Show what each expected member actually ended up grouped with.
            for member_id in expected:
                actual = next(
                    (c for c in actual_clusters if member_id in c), None
                )
                print(f"         '{member_id}' actually in: {sorted(actual) if actual else 'NOT FOUND'}")

    if len(actual_clusters) != len(EXPECTED_CLUSTERS):
        all_passed = False
        print(
            f"\n[FAIL] cluster count mismatch: expected {len(EXPECTED_CLUSTERS)}, "
            f"got {len(actual_clusters)}"
        )
        print("All actual clusters:")
        for c in actual_clusters:
            print(f"  {sorted(c)}")

    print(f"\n[{name}] {'ALL PASSED' if all_passed else 'SOME FAILED'}\n")
    return all_passed


def _run_threshold_sweep_check() -> bool:
    """LEADER_SIM_THRESHOLD must still be the only value in the grid that
    reproduces the fixture's clusters exactly (DEVLOG 2026-07-17)."""
    from news.processing.fixtures import EXPECTED_CLUSTERS, FAKE_ARTICLES

    grid = sorted({0.3, 0.35, 0.4, 0.45, 0.5, 0.6, LEADER_SIM_THRESHOLD})
    expected = [set(c) for c in EXPECTED_CLUSTERS]

    def _passes(threshold: float) -> bool:
        result = leader_cluster_articles(FAKE_ARTICLES, sim_threshold=threshold)
        actual = [{a["id"] for a in c} for c in result]
        return len(actual) == len(expected) and all(e in actual for e in expected)

    results = {t: _passes(t) for t in grid}
    passing = [t for t, ok in results.items() if ok]

    print("[threshold sweep] fixture exact-match by sim_threshold:")
    for t in grid:
        marker = "  <- LEADER_SIM_THRESHOLD" if t == LEADER_SIM_THRESHOLD else ""
        print(f"    {t:>4}: {'pass' if results[t] else 'fail'}{marker}")

    passed = True
    ok1 = LEADER_SIM_THRESHOLD in passing
    passed &= bool(ok1)
    print(f"[{'PASS' if ok1 else 'FAIL'}] production LEADER_SIM_THRESHOLD "
          f"({LEADER_SIM_THRESHOLD}) reproduces the fixture clusters exactly")

    ok2 = passing == [LEADER_SIM_THRESHOLD]
    passed &= bool(ok2)
    print(f"[{'PASS' if ok2 else 'FAIL'}] it is the unique passing value in the "
          f"swept grid" + (f" -- passing={passing}" if not ok2 else ""))

    print(f"\n[threshold sweep] {'ALL PASSED' if passed else 'SOME FAILED'}\n")
    return passed


if __name__ == "__main__":
    linkage_passed = _run_fixture_check("dedup_articles (linkage)", dedup_articles)
    leader_passed = _run_fixture_check("leader_cluster_articles (centroid)", leader_cluster_articles)
    sweep_passed = _run_threshold_sweep_check()

    print(f"{'ALL PASSED' if linkage_passed and leader_passed and sweep_passed else 'SOME FAILED'}")
