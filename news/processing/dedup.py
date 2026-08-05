"""
news/processing/dedup.py — clusters near-duplicate articles (same story
covered by multiple outlets, or matched by multiple taxonomy buckets) so
scoring.py can treat a cluster as one story, not one per duplicate.

Two implementations: leader_cluster_articles() (default, centroid-based,
more accurate) and dedup_articles() (faster single-linkage alternative +
equivalence baseline). Both embed titles (semantic match survives heavy
rewording that lexical matching misses) and gate merges by entity
disjointness (blocks "Fed" vs "ECB" template swaps embedding too close)
and a seendate window (blocks same-topic-different-event false merges).

HF_HUB_OFFLINE is set before importing sentence_transformers/spacy so this
never makes a network call once models are cached locally.
"""

import html
import os
import re

os.environ.setdefault("HF_HUB_OFFLINE", "1")

from datetime import datetime

import numpy as np
import spacy
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from sentence_transformers import SentenceTransformer
from sklearn.neighbors import NearestNeighbors

EMBEDDING_MODEL_NAME = "all-MiniLM-L12-v2"
NER_MODEL_NAME = "en_core_web_trf"
NER_ENTITY_LABELS = {"ORG", "GPE", "PERSON"}

# Tuned against news/processing/fixtures.py's hand-built ground truth.
DEFAULT_EPS = 0.5
DEFAULT_SEENDATE_GATE_HOURS = 72

# leader_cluster_articles()'s join threshold on cosine similarity to a
# cluster's running centroid -- NOT the same value as `1 - DEFAULT_EPS`.
# Centroid similarity and single-linkage's closest-single-pair similarity
# are different quantities, calibrated separately against the fixture set.
LEADER_SIM_THRESHOLD = 0.45

# Alias normalization for entities NER only sees as raw, differing text
# spans -- e.g. "Fed" (Reuters) vs "Federal Reserve" (Bloomberg) are the
# same real institution but different strings, and would otherwise be
# wrongly treated as disjoint (falsely blocking a merge that should
# happen). Entities not covered here still get general, if unaliased,
# coverage straight from NER's raw text.
ENTITY_ALIASES = [
    {"fed", "federal reserve", "fomc"},
    {"ecb", "european central bank"},
    {"boe", "bank of england"},
    {"boj", "bank of japan"},
    {"pboc", "people's bank of china"},
]

# Boilerplate commonly appended/prepended by outlets or scraping, stripped
# before embedding/entity-matching so it doesn't add noise to either signal
# (e.g. a "BREAKING:" prefix sitting next to an entity can confuse matching,
# and two identical stories differing only in a trailing " - Reuters" vs
# " | CNBC" would otherwise get non-zero distance for no semantic reason).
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
    """title is Optional -- GDELT's PAGE_TITLE field isn't guaranteed on
    every row (see gdelt.py's _parse_page_title docstring). A missing title
    cleans to "" rather than raising; build_cluster_graph excludes
    title-less articles from the embedding-similarity search entirely
    (only the exact-URL gate can still cluster them), since embedding an
    empty string is not a meaningful semantic comparison."""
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


def _get_embedding_model() -> SentenceTransformer:
    global _embedding_model
    if _embedding_model is None:
        _embedding_model = SentenceTransformer(EMBEDDING_MODEL_NAME)
    return _embedding_model


def _get_ner_model():
    """Loads en_core_web_trf with tagger/parser/attribute_ruler/lemmatizer
    disabled -- extract_entities() only reads .ents, and those components are
    downstream of NER (disabling them doesn't change .ents). See DEVLOG.md
    2026-07-21.
    """
    global _ner_model
    if _ner_model is None:
        _ner_model = spacy.load(
            NER_MODEL_NAME, disable=["tagger", "parser", "attribute_ruler", "lemmatizer"]
        )
    return _ner_model


def _parse_date(date: str) -> datetime:
    """GDELT's GKG DATE column: INT64 YYYYMMDDHHMMSS, stringified by
    gdelt.py."""
    return datetime.strptime(date, "%Y%m%d%H%M%S")


def embed_titles(titles: list[str]) -> np.ndarray:
    """
    Embeds each title, but only runs the model once per distinct string --
    wire-syndicated stories (AP/Reuters) commonly produce several articles
    with byte-identical titles across outlets, and re-embedding the same
    string N times is redundant model inference for no benefit.
    """
    unique_titles = list(dict.fromkeys(titles))
    unique_embeddings = _get_embedding_model().encode(unique_titles)
    embedding_by_title = dict(zip(unique_titles, unique_embeddings))
    return np.array([embedding_by_title[t] for t in titles])


def extract_entities(titles: list[str]) -> list[set[str]]:
    """
    Named entities per title (ORG/GPE/PERSON only -- institutions, countries,
    people), normalized via ENTITY_ALIASES. Runs NER once per distinct title
    (like embed_titles) since wire syndication produces many identical titles.
    """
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
    """Builds a sparse n×n boolean adjacency graph of "should merge" edges
    -- never a dense matrix, so memory stays O(edges) instead of O(n²).

    Two edge sources:
      1. Exact-URL matches -- unconditional merge, independent of
         embeddings/gates entirely (unambiguous ground truth).
      2. Embedding-similarity candidates from a sparse cosine-distance
         radius search (exact, not approximate -- returns only pairs
         actually within `eps`; sklearn computes this via internally
         chunked distances, never allocating a full n×n array), gated by
         the same entity-mismatch/date-gap checks the old dense version
         used, applied only to these candidates.

    Title-less articles (cleaned_titles[i] == "") are excluded from the
    radius search -- they can only ever merge via the exact-URL path (see
    clean_title's docstring), so searching for their embedding neighbors
    would be wasted work.

    Equivalent to the old dense-matrix approach: gates only ever veto a
    merge, never create one, so a pair the radius search never returns
    (true cosine distance > eps) was never going to merge either way.
    """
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
                continue  # undirected graph is symmetric; skip self-loops/dupes
            i, j = titled_idx[local_i], titled_idx[local_j]
            if entities[i] and entities[j] and entities[i].isdisjoint(entities[j]):
                # Mutually exclusive named entities (e.g. Fed vs ECB, Apple
                # vs Samsung) -- never the same story, however similar the
                # embedding.
                continue
            gap_seconds = abs((dates[i] - dates[j]).total_seconds())
            if gap_seconds > gate_seconds:
                # Too far apart in time to plausibly be the same event --
                # block the merge even if titles are semantically similar.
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
    """Single-linkage clustering via a sparse merge graph. Faster than
    leader_cluster_articles() but lower accuracy on real ground truth --
    single-linkage's chaining failure mode (see leader_cluster_articles()'s
    docstring). Prefer leader_cluster_articles() as the default; use this
    one when the speed difference actually matters for a specific case."""
    if not articles:
        return []

    # Phase 1: per-article feature extraction.
    cleaned_titles = [clean_title(a.get("title")) for a in articles]
    embeddings = embed_titles(cleaned_titles)
    entities = extract_entities(cleaned_titles)
    dates = [_parse_date(a["date"]) for a in articles]

    # Phase 2: sparse merge graph (exact-URL edges + gated similarity candidates).
    graph = build_cluster_graph(
        articles, embeddings, entities, dates, cleaned_titles, eps, seendate_gate_hours
    )

    # Phase 3: cluster via connected components -- equivalent to
    # DBSCAN(min_samples=1) over the same gated adjacency (single-linkage).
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
    """Default clustering -- prefer over dedup_articles(). Centroid-based
    leader/single-pass clustering, which resists single-linkage's chaining
    (a vague article bridging two distinct stories) by comparing a candidate
    to a cluster's aggregate centroid, not its single closest member. Slower
    than dedup_articles() but more accurate; rationale + evaluation in
    DEVLOG.md 2026-07-17.

    Processes articles in (date, url) order. `url` is a deterministic
    tiebreak: GDELT's DATE is a 15-minute batch timestamp so most articles
    tie on date, and without it the result would depend on BigQuery's
    (unstable) row order.

    For each article, in order:
      - exact-URL match against any existing cluster -> unconditional join.
      - no title -> join only via the URL rule above, else singleton.
      - else -- among clusters whose entity union isn't disjoint from this
        article's entities AND whose most recent member is within
        seendate_gate_hours -- join the highest centroid-cosine-similarity
        one if >= sim_threshold, else spawn a new cluster. Centroid updates
        as a running mean.
    """
    if not articles:
        return []

    cleaned_titles = [clean_title(a.get("title")) for a in articles]
    embeddings = embed_titles(cleaned_titles)
    entities = extract_entities(cleaned_titles)
    dates = [_parse_date(a["date"]) for a in articles]

    order = sorted(range(len(articles)), key=lambda i: (dates[i], articles[i]["url"]))
    gate_seconds = seendate_gate_hours * 3600

    clusters: list[dict] = []
    labels = [-1] * len(articles)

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
    """Guards LEADER_SIM_THRESHOLD against silent drift. Re-runs a sweep over
    a fixed grid of candidate thresholds and asserts (1) the production
    constant still reproduces the fixture's 10 hand-labeled clusters exactly
    and (2) it is still the *unique* passing value in the grid -- so a change
    to the constant, the fixtures, or the embedding model that breaks the
    calibration fails loudly here instead of silently degrading real
    clustering. A legitimate re-tune should update this test alongside the
    constant, on purpose. Calibration methodology + results: DEVLOG.md
    2026-07-17.
    """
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
    passed &= ok1
    print(f"[{'PASS' if ok1 else 'FAIL'}] production LEADER_SIM_THRESHOLD "
          f"({LEADER_SIM_THRESHOLD}) reproduces the fixture clusters exactly")

    ok2 = passing == [LEADER_SIM_THRESHOLD]
    passed &= ok2
    print(f"[{'PASS' if ok2 else 'FAIL'}] it is the unique passing value in the "
          f"swept grid" + (f" -- passing={passing}" if not ok2 else ""))

    print(f"\n[threshold sweep] {'ALL PASSED' if passed else 'SOME FAILED'}\n")
    return passed


if __name__ == "__main__":
    linkage_passed = _run_fixture_check("dedup_articles (linkage)", dedup_articles)
    leader_passed = _run_fixture_check("leader_cluster_articles (centroid)", leader_cluster_articles)
    sweep_passed = _run_threshold_sweep_check()

    print(f"{'ALL PASSED' if linkage_passed and leader_passed and sweep_passed else 'SOME FAILED'}")
