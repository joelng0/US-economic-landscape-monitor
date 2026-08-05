"""
news/run.py — entry point for the retrieval + processing pipeline (stages 1-2).

Runs a single combined BigQuery-backed GDELT fetch across all taxonomy
buckets defined in news/config/taxonomy.yaml, pulls FRED (data/rates/
calendar), market (cross-asset reaction), and central-bank RSS (Fed/ECB
primary source) alongside it, joins all four legs into one point-in-time
snapshot (news.processing.join.build_snapshot), annotates it with objective
signals + news triage (news.processing.scoring.annotate_snapshot), then
saves the result to data/runs/ as a timestamped JSON file. Each leg except
GDELT is best-effort -- a failure is recorded in the snapshot's `errors`
section rather than aborting the run. See CLAUDE.md's "Target architecture"
and TODO.md for the live status of stages 3+ (interpreter/editor/theme-state,
not built).

Run from project root so package imports resolve:

    python -m news.run
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from news.processing.join import build_snapshot
from news.processing.scoring import annotate_snapshot
from news.sources.cbank_rss import fetch_cbank_updates
from news.sources.fred import fetch_fred_snapshot, fetch_release_calendar, load_series_config
from news.sources.gdelt import fetch_gdelt_articles
from news.sources.market import fetch_market_snapshot

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TAXONOMY_PATH = PROJECT_ROOT / "news" / "config" / "taxonomy.yaml"
RUNS_DIR = PROJECT_ROOT / "data" / "runs"

DAYS_BACK = 2
MAX_BYTES_BILLED = 1_500_000_000  # Extras column (needed for title) adds scan cost
ENGLISH_ONLY = True


def load_taxonomy(path: Path = TAXONOMY_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def run_all_buckets(taxonomy: dict) -> dict:
    """
    Fetch all buckets in one combined BigQuery query, then reshape the
    per-bucket article lists into the enriched dict shape run.py saves.
    A failure here aborts the entire combined query, so there's nothing
    partial to salvage — the caller should treat this as fatal.
    """
    print(f"[run] querying all buckets (days_back={DAYS_BACK}, "
          f"maximum_bytes_billed={MAX_BYTES_BILLED}, english_only={ENGLISH_ONLY})...")
    articles_by_bucket = fetch_gdelt_articles(
        taxonomy,
        days_back=DAYS_BACK,
        maximum_bytes_billed=MAX_BYTES_BILLED,
        english_only=ENGLISH_ONLY,
    )

    results = {}
    for bucket_name, articles in articles_by_bucket.items():
        bucket_def = taxonomy[bucket_name]
        results[bucket_name] = {
            "wikipedia_category": bucket_def.get("wikipedia_category"),
            "priority": bucket_def.get("priority"),
            "article_count": len(articles),
            "articles": articles,
        }
        print(f"[run] '{bucket_name}': {len(articles)} articles")

    return results


def _safe_call(fn, *args, **kwargs):
    """Calls fn(*args, **kwargs) -> (result, None) on success, or
    (None, "ExcType: msg") on any exception. Lets one leg's failure not abort
    the others. GDELT is NOT run through this -- its combined-query failure is
    fatal by convention (see run_all_buckets).
    """
    try:
        return fn(*args, **kwargs), None
    except Exception as exc:  # noqa: BLE001 - one leg's failure must not sink the others
        return None, f"{type(exc).__name__}: {exc}"


def run_full_snapshot(taxonomy: dict) -> dict:
    """Fetches all three legs (GDELT/FRED/market) and returns the joined
    point-in-time snapshot (news.processing.join.build_snapshot's shape).
    FRED and market are each best-effort -- a failure is recorded in the
    snapshot's "errors" section rather than aborting the other legs. GDELT
    is not -- run_all_buckets propagates a combined-query failure, treating
    it as fatal per its own existing convention.
    """
    bucket_results = run_all_buckets(taxonomy)

    fred_snapshot, fred_error = _safe_call(fetch_fred_snapshot)
    market_snapshot, market_error = _safe_call(fetch_market_snapshot)
    central_bank, cbank_error = _safe_call(fetch_cbank_updates)

    release_calendar = []
    try:
        release_ids = [s["id"] for s in load_series_config().get("releases", [])]
        release_calendar = fetch_release_calendar(release_ids)
    except Exception as exc:  # noqa: BLE001 - the forward calendar is a nice-to-have, not fatal
        print(f"[run] release calendar failed: {type(exc).__name__}: {exc}")

    snapshot = build_snapshot(
        bucket_results,
        fred_snapshot=fred_snapshot,
        market_snapshot=market_snapshot,
        release_calendar=release_calendar,
        central_bank=central_bank,
        errors={"fred": fred_error, "market": market_error, "gdelt": None,
                "central_bank": cbank_error, "scoring": None},
        days_back=DAYS_BACK,
    )

    # Annotate with objective signals + news triage (pure, post-fetch). A
    # failure must not sink an otherwise-good run: record it and save unscored.
    try:
        snapshot = annotate_snapshot(snapshot)
    except Exception as exc:  # noqa: BLE001 - scoring is a best-effort annotation layer
        snapshot["errors"]["scoring"] = f"{type(exc).__name__}: {exc}"
        print(f"[run] scoring/annotation failed: {type(exc).__name__}: {exc}")

    return snapshot


def save_run(results: dict) -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    as_of = results.get("as_of")
    if as_of:
        timestamp = datetime.strptime(as_of, "%Y-%m-%dT%H:%M:%SZ").strftime("%Y%m%dT%H%M%SZ")
    else:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = RUNS_DIR / f"run_{timestamp}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, default=str)
    return out_path


def _run_selftest() -> bool:
    """Offline self-test for run_all_buckets()'s reshape + save_run's
    round-trip -- the deterministic wiring between the fetch and the file on
    disk, which the live entry point never checks. No BigQuery query fires:
    fetch_gdelt_articles is stubbed to return a fixed per-bucket dict, and
    save_run is redirected to a throwaway temp dir. Both patched in this
    module's own namespace (where run_all_buckets/save_run resolve their
    globals) and restored in finally.

    Run with `python -m news.run --self-test`; the bare `python -m news.run`
    still does the real live query + save.
    """
    import shutil
    import tempfile

    # Known inputs so the reshape can be asserted exactly (a live query's
    # nondeterministic counts could only be checked loosely).
    fake_taxonomy = {
        "bucket_a": {"wikipedia_category": "Business and economy", "priority": 1,
                     "gkg_themes": ["THEME_ONE"]},
        "bucket_b": {"wikipedia_category": "Armed conflicts and attacks", "priority": 2,
                     "gkg_themes": ["THEME_TWO"]},
    }
    fake_articles = {
        "bucket_a": [
            {"url": "https://ex.com/a1", "title": "A1", "source": "reuters.com",
             "tone": -1.0, "date": "20260710090000", "matched_themes": ["THEME_ONE"]},
            {"url": "https://ex.com/a2", "title": None, "source": "apnews.com",
             "tone": None, "date": "20260710093000", "matched_themes": ["THEME_ONE"]},
        ],
        "bucket_b": [],  # empty bucket must survive the reshape with count 0
    }

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= ok
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    real_fetch = globals()["fetch_gdelt_articles"]
    real_runs_dir = globals()["RUNS_DIR"]
    globals()["fetch_gdelt_articles"] = lambda taxonomy, **kwargs: fake_articles
    tmp_dir = Path(tempfile.mkdtemp())
    globals()["RUNS_DIR"] = tmp_dir

    try:
        results = run_all_buckets(fake_taxonomy)

        # Reshape assertions.
        _check(set(results) == {"bucket_a", "bucket_b"},
               "all buckets survive the reshape", f"got {set(results)}")
        _check(results["bucket_a"]["article_count"] == len(fake_articles["bucket_a"]),
               "article_count matches len(articles)")
        _check(results["bucket_b"]["article_count"] == 0,
               "empty bucket survives with count 0")
        _check(results["bucket_a"]["wikipedia_category"] == "Business and economy"
               and results["bucket_a"]["priority"] == 1,
               "category/priority read from the correct bucket")
        _check(results["bucket_a"]["articles"] == fake_articles["bucket_a"],
               "articles passed through unchanged")

        # Round-trip assertion: what save_run writes must reload as an equal
        # structure (catches silent default=str coercion / structure drift).
        out_path = save_run(results)
        with open(out_path, "r", encoding="utf-8") as f:
            reloaded = json.load(f)
        _check(reloaded == results,
               "save_run JSON round-trips to an equal structure",
               "reloaded dict differs from in-memory results")
    finally:
        globals()["fetch_gdelt_articles"] = real_fetch
        globals()["RUNS_DIR"] = real_runs_dir
        shutil.rmtree(tmp_dir, ignore_errors=True)

    print(f"[run self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


def _run_full_snapshot_selftest() -> bool:
    """Offline test for run_full_snapshot()'s three-leg + join wiring and
    save_run's as_of-derived filename. All fetches and leader_cluster_articles
    are stubbed (patched in their resolving namespace, restored in finally);
    no network, no model load. Run via `python -m news.run --self-test`.
    """
    import shutil
    import tempfile

    import news.processing.join as join_module

    fake_taxonomy = {
        "bucket_a": {"wikipedia_category": "Business and economy", "priority": 1,
                     "gkg_themes": ["THEME_ONE"]},
    }
    fake_articles = {
        "bucket_a": [
            {"url": "https://ex.com/a1", "title": "A1", "source": "reuters.com",
             "tone": -1.0, "date": "20260710090000", "matched_themes": ["THEME_ONE"]},
        ],
    }
    fake_fred_snapshot = {
        "releases": [{"id": "CPIAUCSL", "label": "CPI", "buckets": ["bucket_a"],
                      "transform": "release_stats", "latest_value": 320.0}],
    }
    fake_market_snapshot = [
        {"ticker": "DX-Y.NYB", "label": "DXY", "asset_class": "fx",
         "buckets": ["bucket_a"], "latest_value": 104.0},
    ]
    fake_calendar = [{"release_id": 10, "release_name": "CPI", "series_ids": ["CPIAUCSL"],
                       "next_date": "2026-08-12"}]
    fake_cbank = [{"bank": "fed", "feed": "press_monetary", "category": "monetary_policy",
                   "title": "FOMC statement", "url": "https://f.gov/a",
                   "published": "2026-07-29T18:00:00Z", "summary": None}]

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= ok
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    real = {
        "fetch_gdelt_articles": globals()["fetch_gdelt_articles"],
        "fetch_fred_snapshot": globals()["fetch_fred_snapshot"],
        "fetch_market_snapshot": globals()["fetch_market_snapshot"],
        "fetch_release_calendar": globals()["fetch_release_calendar"],
        "fetch_cbank_updates": globals()["fetch_cbank_updates"],
        "RUNS_DIR": globals()["RUNS_DIR"],
    }
    real_leader_cluster = join_module.leader_cluster_articles

    globals()["fetch_gdelt_articles"] = lambda taxonomy, **kwargs: fake_articles
    globals()["fetch_fred_snapshot"] = lambda *a, **k: fake_fred_snapshot
    globals()["fetch_market_snapshot"] = lambda *a, **k: fake_market_snapshot
    globals()["fetch_release_calendar"] = lambda *a, **k: fake_calendar
    globals()["fetch_cbank_updates"] = lambda *a, **k: fake_cbank
    join_module.leader_cluster_articles = lambda articles, **k: [[a] for a in articles]
    tmp_dir = Path(tempfile.mkdtemp())
    globals()["RUNS_DIR"] = tmp_dir

    try:
        snapshot = run_full_snapshot(fake_taxonomy)

        _check(snapshot["data"] == fake_fred_snapshot, "FRED leg wired through to snapshot['data']")
        _check(snapshot["price"] == fake_market_snapshot, "market leg wired through to snapshot['price']")
        _check(snapshot["release_calendar"] == fake_calendar, "release calendar wired through")
        _check(snapshot["central_bank"] == fake_cbank,
               "central-bank RSS leg wired through to snapshot['central_bank']")
        _check(snapshot["errors"] == {"fred": None, "market": None, "gdelt": None,
                                       "central_bank": None, "scoring": None},
               "no leg errors on the happy path (incl. scoring)", f"got {snapshot['errors']}")
        _check(snapshot["buckets"]["bucket_a"]["data_refs"] == [{"group": "releases", "id": "CPIAUCSL"}],
               "bucket-tagged FRED entry cross-referenced")
        _check(snapshot["buckets"]["bucket_a"]["price_refs"] == ["DX-Y.NYB"],
               "buckets-tagged market entry cross-referenced")
        # After annotate_snapshot: the cluster survives, gains a `signals` tag,
        # the bucket gains an `anchor`, and the snapshot gains `bucket_ranking`.
        cluster = snapshot["buckets"]["bucket_a"]["clusters"][0]
        _check(cluster["articles"] == fake_articles["bucket_a"] and cluster["size"] == 1
               and "signals" in cluster,
               "stubbed cluster wired through, annotated with credibility signals")
        _check("anchor" in snapshot["buckets"]["bucket_a"]
               and "bucket_ranking" in snapshot,
               "annotate_snapshot added the bucket anchor + top-level bucket_ranking")

        out_path = save_run(snapshot)
        expected_name = "run_" + datetime.strptime(
            snapshot["as_of"], "%Y-%m-%dT%H:%M:%SZ"
        ).strftime("%Y%m%dT%H%M%SZ") + ".json"
        _check(out_path.name == expected_name,
               "save_run's filename is derived from snapshot['as_of']",
               f"got {out_path.name}, expected {expected_name}")
        with open(out_path, "r", encoding="utf-8") as f:
            reloaded = json.load(f)
        _check(reloaded == snapshot, "save_run JSON round-trips to an equal structure")
    finally:
        for name, value in real.items():
            globals()[name] = value
        join_module.leader_cluster_articles = real_leader_cluster
        shutil.rmtree(tmp_dir, ignore_errors=True)

    print(f"[run full-snapshot self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        ok = _run_selftest() and _run_full_snapshot_selftest()
        sys.exit(0 if ok else 1)

    taxonomy = load_taxonomy()

    try:
        snapshot = run_full_snapshot(taxonomy)
    except RuntimeError as e:
        print(f"[run] fetch failed: {type(e).__name__}: {e}")
        sys.exit(1)

    out_path = save_run(snapshot)
    print(f"[run] saved results to {out_path}")
