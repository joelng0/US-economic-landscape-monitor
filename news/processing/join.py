"""
news/processing/join.py — combines the three retrieval legs (FRED data,
market prices, GDELT news clustered per bucket) into one point-in-time
snapshot. Pure combination layer: no network calls of its own.

Composes run_all_buckets() (GDELT reshape), fetch_fred_snapshot(),
fetch_market_snapshot(), and leader_cluster_articles() (run per bucket).
FRED/market data stay as global `data`/`price` sections; each bucket gets
lightweight data_refs/price_refs cross-references into them, built from the
`bucket`/`buckets` fields in fred_series.yaml / market_instruments.yaml
(not copies of the entries).

Design reasoning and scope decisions (per-bucket clustering, cross-refs vs
denormalization, no RAG): see DEVLOG.md 2026-07-20.
"""

from datetime import datetime, timezone

from news.interpreters.paths import SNAPSHOT_VERSION
from news.processing.dedup import leader_cluster_articles


def _fred_data_refs(fred_snapshot: dict) -> dict[str, list[dict]]:
    """bucket_name -> [{"group", "id"}] for FRED entries, from each entry's
    optional `buckets` list (a series may inform several buckets -- parity with
    market's `buckets`). Non-list top-level keys (e.g. curve_2s10s_bp) are
    skipped.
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
    errors: dict | None = None,
    days_back: int | None = None,
) -> dict:
    """Combines the already-fetched legs into one point-in-time snapshot.
    Pure function -- all fetching happens in the caller (run_full_snapshot).

    bucket_results: run_all_buckets() output {bucket: {..., articles}}.
    fred_snapshot / market_snapshot: fetch_*_snapshot() output, or None if
        that leg failed (recorded in `errors`) -- treated as empty, not fatal.
    central_bank: fetch_cbank_updates() output -- tier-1 primary-source RSS
        (Fed/ECB), ALWAYS included and exempt from bucket clustering/ranking.
    errors: {"fred", "market", "gdelt", "central_bank"} -> message|None.
    days_back: GDELT window, echoed for provenance.

    Returns {snapshot_version, as_of, days_back, data, price, buckets: {name:
    {..., clusters, data_refs, price_refs}}, release_calendar, central_bank,
    errors}.
    """
    fred_snapshot = fred_snapshot or {}
    market_snapshot = market_snapshot or []
    errors = errors if errors is not None else {
        "fred": None, "market": None, "gdelt": None, "central_bank": None}

    data_refs_by_bucket = _fred_data_refs(fred_snapshot)
    price_refs_by_bucket = _market_price_refs(market_snapshot)

    buckets = {}
    for bucket_name, bucket_result in bucket_results.items():
        articles = bucket_result.get("articles", [])
        buckets[bucket_name] = {
            "wikipedia_category": bucket_result.get("wikipedia_category"),
            "priority": bucket_result.get("priority"),
            "article_count": bucket_result.get("article_count", len(articles)),
            "clusters": _cluster_bucket_articles(bucket_name, articles),
            "data_refs": data_refs_by_bucket.get(bucket_name, []),
            "price_refs": price_refs_by_bucket.get(bucket_name, []),
        }

    return {
        # The contract stamp consumers check before reading anything else. Bump
        # it in paths.py when this dict's shape changes.
        "snapshot_version": SNAPSHOT_VERSION,
        "as_of": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "days_back": days_back,
        "data": fred_snapshot,
        "price": market_snapshot,
        "buckets": buckets,
        "release_calendar": release_calendar or [],
        "central_bank": central_bank or [],
        "errors": errors,
    }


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
        passed &= ok
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    snapshot = build_snapshot(
        JOIN_FAKE_BUCKET_RESULTS,
        fred_snapshot=JOIN_FAKE_FRED_SNAPSHOT,
        market_snapshot=JOIN_FAKE_MARKET_SNAPSHOT,
        days_back=2,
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

    _check(snapshot["errors"] == {"fred": None, "market": None, "gdelt": None, "central_bank": None},
           "errors defaults to all-None (incl. central_bank) when not supplied")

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

    print(f"\n[join self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    sys.exit(0 if _run_selftest() else 1)
