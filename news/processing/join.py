"""Combines the five retrieval legs into one point-in-time snapshot.

FRED data, market prices, GDELT news clustered per bucket, central-bank RSS and
published third-party estimates. A pure combination layer — no network calls of
its own, and the place `SNAPSHOT_VERSION` is stamped.

FRED, market and published data stay in global sections; each bucket carries
lightweight `data_refs`/`price_refs`/`published_refs` CROSS-REFERENCES into
them, built from the `bucket`/`buckets` fields in config — never copies of the
entries, so one measure has one home and one value.
"""

from datetime import datetime, timezone

from news.interpreters.paths import SNAPSHOT_VERSION
from news.processing.dedup import EMBEDDING_MODEL_REVISION, leader_cluster_articles


def _fred_data_refs(fred_snapshot: dict) -> dict[str, list[dict]]:
    """bucket_name -> [{"group", "id"}] for FRED entries, from each entry's
    optional `buckets` list (a series may inform several buckets -- parity with
    market's `buckets`). Non-list top-level keys are skipped.
    """
    refs: dict[str, list[dict]] = {}
    for group, entries in fred_snapshot.items():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            for bucket in entry.get("buckets", []):
                refs.setdefault(bucket, []).append({"group": group, "id": entry["id"]})
    return refs


def _market_price_refs(market_snapshot: list[dict]) -> dict[str, list[str]]:
    """bucket_name -> [ticker] from each instrument's optional `buckets` list."""
    refs: dict[str, list[str]] = {}
    for entry in market_snapshot:
        for bucket in entry.get("buckets", []):
            refs.setdefault(bucket, []).append(entry["ticker"])
    return refs


def _published_refs(published: list[dict]) -> dict[str, list[str]]:
    """bucket_name -> [source_id] for published estimates, from each source's
    `buckets` list. The third routing function of this shape, deliberately not
    generalised: the three legs key on different fields, so collapsing them
    would need a parameterised accessor to save four lines."""
    refs: dict[str, list[str]] = {}
    for entry in published:
        for bucket in entry.get("buckets", []):
            refs.setdefault(bucket, []).append(entry["id"])
    return refs


def _cluster_bucket_articles(bucket_name: str, articles: list[dict]) -> list[dict]:
    """Clusters one bucket's articles, wrapping each as {"size", "articles"}.
    On clustering failure, falls back to one singleton per article rather than
    dropping the bucket's news.
    """
    try:
        clusters = leader_cluster_articles(articles)
    except Exception as exc:  # noqa: BLE001 - one bucket's clustering must not sink the run
        print(f"[join] '{bucket_name}': clustering failed ({type(exc).__name__}: {exc}), "
              f"falling back to singleton clusters")
        clusters = [[a] for a in articles]
    return [{"size": len(c), "articles": c} for c in clusters]


def build_snapshot(
    bucket_results: dict,
    fred_snapshot: dict | None = None,
    market_snapshot: list[dict] | None = None,
    release_calendar: list[dict] | None = None,
    central_bank: list[dict] | None = None,
    published: list[dict] | None = None,
    errors: dict | None = None,
    news_window_days: int | None = None,
    freshness_window_days: int | None = None,
    event_window_days: int | None = None,
) -> dict:
    """Combines the already-fetched legs into one point-in-time snapshot.
    Pure function -- all fetching happens in the caller (run_full_snapshot).

    bucket_results: run_all_buckets() output {bucket: {..., articles}}.
    fred_snapshot / market_snapshot: fetch_*_snapshot() output, or None if
        that leg failed (recorded in `errors`) -- treated as empty, not fatal.
    central_bank: fetch_cbank_updates() output -- tier-1 primary-source RSS
        (Fed/ECB), ALWAYS included and exempt from bucket clustering/ranking.
    errors: {"fred", "market", "gdelt", "central_bank"} -> message|None.

    THREE WINDOWS, all recorded, all distinct. The single `days_back` they
    replace answered all three at once, which is why a Tuesday print once read
    stale on a Friday run (DEVLOG 2026-08-07):
      news_window_days: how far back GDELT crawled. Governed by BigQuery cost.
      freshness_window_days: is a print new since the last run. The run interval.
      event_window_days: did this event happen near the move. Market mechanics.
    Nothing derives one from another, and `days_back` is gone, not aliased.

    Returns {snapshot_version, as_of, news_window_days, freshness_window_days,
    event_window_days, data, price, buckets: {name: {..., clusters, data_refs,
    price_refs}}, release_calendar, central_bank, errors}.
    """
    fred_snapshot = fred_snapshot or {}
    market_snapshot = market_snapshot or []
    published = published or []
    errors = errors if errors is not None else {
        "fred": None, "market": None, "gdelt": None, "central_bank": None,
        "published": None}

    data_refs_by_bucket = _fred_data_refs(fred_snapshot)
    price_refs_by_bucket = _market_price_refs(market_snapshot)
    published_refs_by_bucket = _published_refs(published)

    buckets = {}
    for bucket_name, bucket_result in bucket_results.items():
        articles = bucket_result.get("articles", [])
        buckets[bucket_name] = {
            "article_count": bucket_result.get("article_count", len(articles)),
            "clusters": _cluster_bucket_articles(bucket_name, articles),
            "data_refs": data_refs_by_bucket.get(bucket_name, []),
            "price_refs": price_refs_by_bucket.get(bucket_name, []),
            "published_refs": published_refs_by_bucket.get(bucket_name, []),
        }

    return {
        # The contract stamp consumers check before reading anything else. Bump
        # it in paths.py when this dict's shape changes.
        "snapshot_version": SNAPSHOT_VERSION,
        "as_of": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "news_window_days": news_window_days,
        "freshness_window_days": freshness_window_days,
        "event_window_days": event_window_days,
        "data": fred_snapshot,
        "price": market_snapshot,
        # The fourth measured leg: somebody else's published estimate, consumed
        # and attributed rather than re-fitted. A flat list mirroring `price`,
        # each entry carrying its own `id`, so compute_derived can address it as
        # just another group.
        "published": published,
        "buckets": buckets,
        "release_calendar": release_calendar or [],
        "central_bank": central_bank or [],
        "errors": errors,
        "stack": _resolved_stack(),
    }


# The libraries whose behaviour shapes the EVIDENCE (clustering, NER, extraction,
# the three data legs). Requirements pin them; the stamp records what actually
# RAN, so a drifted environment is visible in the snapshot rather than inferred.
STACK_PACKAGES = (
    "sentence-transformers", "torch", "spacy", "en_core_web_trf", "trafilatura",
    "fredapi", "yfinance", "google-cloud-bigquery", "feedparser",
)


def _resolved_stack() -> dict:
    """Installed versions plus the pinned embedding weights. A missing package
    is recorded as None, never omitted -- an absent key reads as "not checked"."""
    import platform
    from importlib.metadata import PackageNotFoundError, version

    packages = {}
    for name in STACK_PACKAGES:
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    return {"python": platform.python_version(), "packages": packages,
            "embedding_model_revision": EMBEDDING_MODEL_REVISION}


def _run_selftest() -> bool:
    """Offline self-test (python -m news.processing.join): builds a snapshot
    from fixtures and checks cross-refs, cluster wrapping, error pass-through,
    and as_of. Runs leader_cluster_articles() for real; no network.
    """
    from news.processing.fixtures import (
        JOIN_FAKE_BUCKET_RESULTS, JOIN_FAKE_FRED_SNAPSHOT, JOIN_FAKE_MARKET_SNAPSHOT,
    )

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    snapshot = build_snapshot(
        JOIN_FAKE_BUCKET_RESULTS,
        fred_snapshot=JOIN_FAKE_FRED_SNAPSHOT,
        market_snapshot=JOIN_FAKE_MARKET_SNAPSHOT,
        news_window_days=7,
        freshness_window_days=7,
        event_window_days=3,
    )

    _check(set(snapshot["buckets"]) == set(JOIN_FAKE_BUCKET_RESULTS),
           "all buckets survive the join", f"got {set(snapshot['buckets'])}")

    empty = snapshot["buckets"]["empty_bucket"]
    _check(empty["clusters"] == [], "empty bucket survives with clusters: []")

    mp_clusters = snapshot["buckets"]["monetary_policy"]["clusters"]
    sizes = sorted(c["size"] for c in mp_clusters)
    _check(sizes == [1, 2],
           "exact-URL duplicate pair collapses to one size-2 cluster, one singleton",
           f"got sizes {sizes}")

    infl_clusters = snapshot["buckets"]["inflation"]["clusters"]
    _check(len(infl_clusters) == 1 and infl_clusters[0]["size"] == 1,
           "single-article bucket produces one singleton cluster",
           f"got {infl_clusters}")

    _check(snapshot["buckets"]["inflation"]["data_refs"] == [{"group": "releases", "id": "CPIAUCSL"}],
           "inflation bucket's data_refs point at the bucket-tagged FRED entry",
           f"got {snapshot['buckets']['inflation']['data_refs']}")
    # CPIAUCSL is tagged [inflation, monetary_policy] and DGS2 [monetary_policy]:
    # the multi-bucket entry appears under BOTH its buckets (list-`buckets` parity).
    _check(snapshot["buckets"]["monetary_policy"]["data_refs"]
           == [{"group": "releases", "id": "CPIAUCSL"}, {"group": "rates", "id": "DGS2"}],
           "monetary_policy bucket collects the multi-tagged CPI entry and the rates entry",
           f"got {snapshot['buckets']['monetary_policy']['data_refs']}")

    _check(snapshot["buckets"]["monetary_policy"]["price_refs"] == ["DX-Y.NYB"],
           "monetary_policy bucket's price_refs point at the buckets-tagged market entry",
           f"got {snapshot['buckets']['monetary_policy']['price_refs']}")
    _check(snapshot["buckets"]["inflation"]["price_refs"] == [],
           "inflation bucket has no market entries tagged for it -- empty price_refs")

    _check(snapshot["data"] == JOIN_FAKE_FRED_SNAPSHOT, "data section passed through verbatim")
    _check(snapshot["price"] == JOIN_FAKE_MARKET_SNAPSHOT, "price section passed through verbatim")

    fred_error_entry = snapshot["data"]["releases"][1]
    _check(fred_error_entry.get("error") == "ValueError: no data",
           "a per-entry FRED error passes through untouched")
    market_error_entry = snapshot["price"][2]
    _check(market_error_entry.get("error") == "no data returned",
           "a per-entry market error passes through untouched")

    _check(snapshot["errors"] == {"fred": None, "market": None, "gdelt": None,
                                  "central_bank": None, "published": None},
           "errors defaults to all-None (one key per leg) when not supplied",
           f"got {snapshot['errors']}")

    cb = [{"bank": "fed", "feed": "press_monetary", "category": "monetary_policy",
           "title": "FOMC statement", "url": "https://f.gov/a", "published": "2026-07-29T18:00:00Z",
           "summary": None}]
    cb_snapshot = build_snapshot(JOIN_FAKE_BUCKET_RESULTS, central_bank=cb)
    _check(cb_snapshot["central_bank"] == cb,
           "central_bank primary-source items pass through verbatim, unranked")
    _check(snapshot["central_bank"] == [],
           "central_bank defaults to [] when not supplied")

    try:
        datetime.strptime(snapshot["as_of"], "%Y-%m-%dT%H:%M:%SZ")
        as_of_ok = True
    except ValueError:
        as_of_ok = False
    _check(as_of_ok, "as_of is present and ISO-parseable", f"got {snapshot.get('as_of')!r}")

    # A snapshot written without the stamp is unreadable downstream, so this is
    # the cheapest place to catch its loss.
    _check(snapshot.get("snapshot_version") == SNAPSHOT_VERSION,
           "snapshot carries the current snapshot_version stamp",
           f"got {snapshot.get('snapshot_version')!r}, expected {SNAPSHOT_VERSION}")

    # The resolved stack rides every snapshot: every evidence-shaping package is
    # a key (None when absent, never dropped), and the embedding weights are the
    # pinned revision rather than whatever the Hub resolves today.
    _stack = snapshot.get("stack") or {}
    _check(set((_stack.get("packages") or {})) == set(STACK_PACKAGES)
           and _stack.get("embedding_model_revision") == EMBEDDING_MODEL_REVISION
           and _stack.get("python"),
           "snapshot records the resolved stack: every evidence-shaping package "
           "and the pinned embedding revision", f"got {_stack!r}")

    # All three windows recorded separately, and the collapsed key GONE. Keeping
    # `days_back` around as an alias is how the coupling would quietly return.
    _check(all(k in snapshot for k in
               ("news_window_days", "freshness_window_days", "event_window_days")),
           "snapshot records all THREE windows separately",
           f"got {[k for k in snapshot if k.endswith('_days')]}")
    _check("days_back" not in snapshot,
           "the collapsed `days_back` key is gone, not aliased")

    print(f"\n[join self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    sys.exit(0 if _run_selftest() else 1)
