"""
news/run.py — entry point for the retrieval + processing pipeline (stages 1-2).

One combined BigQuery-backed GDELT fetch across every taxonomy bucket, plus FRED
(data/rates/calendar), market prices, central-bank RSS and published third-party
estimates. `join.build_snapshot` merges the five legs into one point-in-time
snapshot, `scoring.annotate_snapshot` adds objective signals and news triage, and
the result is saved to data/runs/ as timestamped JSON.

Every leg except GDELT is best-effort: a failure is recorded in the snapshot's
`errors` section rather than aborting the run.

Run from project root so package imports resolve:

    python -m news.run
"""

import json
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import yaml

from news.redaction import redact
from news.processing.dedup import phase_profile, reset_phase_profile
from news.processing.join import build_snapshot
from news.processing.scoring import DEFAULT_EVENT_WINDOW, annotate_snapshot
from news.sources.bq_ledger import format_rolling_total
from news.sources.cbank_rss import fetch_cbank_updates
from news.sources.fred import (FREQ_MISMATCH_KEY, count_freq_mismatches,
                               count_skipped_series, fetch_fred_snapshot,
                               fetch_release_calendar, load_series_config)
from news.sources.gdelt import fetch_gdelt_articles
from news.sources.market import fetch_market_snapshot

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TAXONOMY_PATH = PROJECT_ROOT / "news" / "config" / "taxonomy.yaml"
RUNS_DIR = PROJECT_ROOT / "data" / "runs"

# THREE WINDOWS, never one constant. Each answers a different question and is
# governed by a different thing; see processing/join.build_snapshot's docstring.
NEWS_WINDOW_DAYS = 7      # GDELT crawl depth. Governed by BigQuery cost.
RUN_INTERVAL_DAYS = 7     # cadence (weekly, Friday) -> the print-freshness window.
# The event co-occurrence window is market mechanics, not a run parameter, so it
# stays with the code that uses it (scoring.DEFAULT_EVENT_WINDOW = 3).

# A RUNAWAY GUARD, not a budget: it exists for a query that loses its partition
# filter, which is orders of magnitude above any legitimate run. Sized with
# HEADROOM, since GDELT's daily volume is not constant and a cap pinned to one
# reading aborts the Friday run the week volume drifts up. Paired with
# bq_ledger.py -- a cap lifted alone is how an invisible quota gets spent.
MAX_BYTES_BILLED = 6_000_000_000
ENGLISH_ONLY = True


def load_taxonomy(path: Path = TAXONOMY_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def run_all_buckets(taxonomy: dict) -> dict:
    """Fetch all buckets in one combined BigQuery query, then reshape the
    per-bucket article lists into the dict shape run.py saves. A failure aborts
    the whole combined query, so there is nothing partial to salvage -- the
    caller should treat it as fatal."""
    print(f"[run] querying all buckets (news_window_days={NEWS_WINDOW_DAYS}, "
          f"maximum_bytes_billed={MAX_BYTES_BILLED}, english_only={ENGLISH_ONLY})...")
    articles_by_bucket = fetch_gdelt_articles(
        taxonomy,
        days_back=NEWS_WINDOW_DAYS,
        maximum_bytes_billed=MAX_BYTES_BILLED,
        english_only=ENGLISH_ONLY,
    )

    results = {}
    for bucket_name, articles in articles_by_bucket.items():
        results[bucket_name] = {
            "article_count": len(articles),
            "articles": articles,
        }
        print(f"[run] '{bucket_name}': {len(articles)} articles")

    return results


# Wall-clock per retrieval leg, in completion order, so a run sitting on a slow
# upstream is distinguishable from one that has hung. STDOUT ONLY: operational,
# not evidence, so it stays out of the snapshot and costs no version bump.
_LEG_TIMINGS: list[tuple[str, float]] = []


def reset_leg_timings() -> None:
    _LEG_TIMINGS.clear()


def leg_timings() -> list[tuple[str, float]]:
    return list(_LEG_TIMINGS)


@contextmanager
def _leg_timer(label: str):
    """Times a leg and prints it AS IT COMPLETES -- a summary printed at the end
    never arrives if you kill the process at minute thirty."""
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed = time.perf_counter() - start
        _LEG_TIMINGS.append((label, elapsed))
        print(f"[run] leg {label:<14} {elapsed:7.1f}s", flush=True)


def _safe_call(label, fn, *args, **kwargs):
    """(result, None) on success, or (None, "ExcType: msg") on any exception,
    timed under `label`, so one leg's failure does not abort the others. GDELT
    does NOT go through this -- its combined-query failure is fatal by
    convention -- so it is timed with _leg_timer directly.

    The message is REDACTED because it is persisted: it lands in
    `snapshot["errors"]`, and a library that embeds a credential in an exception
    would otherwise write it to disk. `fred.py` scrubs its own keyed calls at
    source; this is the backstop for every leg that has not thought about it."""
    with _leg_timer(label):
        try:
            return fn(*args, **kwargs), None
        except Exception as exc:  # noqa: BLE001 - one leg's failure must not sink the others
            return None, redact(f"{type(exc).__name__}: {exc}")


def _print_leg_profile() -> None:
    """Where RETRIEVAL spent its time. Printed before the join, so it lands even
    if clustering is the slow part of a given run."""
    if not _LEG_TIMINGS:
        return
    total = sum(seconds for _, seconds in _LEG_TIMINGS)
    print(f"[run] retrieval profile ({total:.1f}s total):")
    for label, seconds in sorted(_LEG_TIMINGS, key=lambda kv: -kv[1]):
        share = 100 * seconds / total if total else 0
        print(f"[run]   {label:<14} {seconds:7.1f}s  {share:4.1f}%")


def _print_phase_profile() -> None:
    """Where clustering spent its time, summed over the per-bucket calls. Here
    rather than in dedup.py so the library stays print-free."""
    profile = phase_profile()
    if not profile:
        return
    total = sum(seconds for seconds, _ in profile.values())
    print(f"[run] clustering profile ({total:.1f}s total):")
    for name, (seconds, items) in sorted(profile.items(), key=lambda kv: -kv[1][0]):
        share = 100 * seconds / total if total else 0
        print(f"[run]   {name:<8} {seconds:7.1f}s  {share:4.1f}%  ({items:,} items)")


# Sources whose value at a POINT IN TIME cannot be reconstructed later: a
# nowcast is revised continuously and the publisher overwrites. The store must
# accumulate long before anything reads it -- the Record's reason, one file over.
#
# DELIBERATELY WRITE-ONLY. Nothing in Product 1 reads `nowcast_vintages.jsonl`,
# and nothing should: a live Friday run already sees the real-time vintage, and
# benchmark percentiles span decades, so a revision does not move them. The file
# exists for Product 2, whose scored predictions need a real-time baseline. Do
# not wire a reader in on the assumption it was forgotten -- see TODO Parked,
# "Vintage-aware fetch".
VINTAGE_SOURCES = ("nyfed_nowcast", "cleveland_inflation_nowcast")


# The benchmark cache is refreshed on its OWN manual cadence -- a benchmark that
# drifted week to week would make this week's "elevated" incomparable with last
# week's, which is the only reason to have one. `built_at` was already stamped
# and nothing surfaced it, so "refresh occasionally" was a rule with no reminder
# attached. This prints every run, which is where a weekly habit is formed.
#
# IT READS THE JSON DIRECTLY, not through load_benchmark_cache, which RAISES on a
# version mismatch. A reminder that can kill the Friday run is worse than no
# reminder, so every failure degrades to a line saying what it could not read.
def format_benchmark_cache_age(path: Path | None = None) -> str:
    from news.processing.benchmarks import CACHE_PATH

    path = CACHE_PATH if path is None else path
    refresh = "[run] rebuild: python -m news.processing.benchmarks --refresh"
    try:
        with open(path, "r", encoding="utf-8") as f:
            built_at = json.load(f).get("built_at")
        stamp = datetime.strptime(built_at, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
    except FileNotFoundError:
        return f"[run] benchmarks: NO CACHE at {path.name}\n{refresh}"
    except Exception as exc:  # noqa: BLE001 - a reminder must never sink a run
        return (f"[run] benchmarks: cache age unreadable "
                f"({type(exc).__name__})\n{refresh}")
    days = (datetime.now(timezone.utc) - stamp).days
    return (f"[run] benchmarks: cache built {stamp.date()} ({days} days ago) "
            f"-- refresh occasionally\n{refresh}")


def _fetch_published_leg() -> list[dict]:
    """Fetch the published estimates and reshape to a flat list carrying each
    source's `id` and `buckets`, mirroring the `price` leg so join can route it
    and compute_derived can address it as an ordinary group.

    Per-source failures already arrive as `error` entries from fetch_published
    and are passed through rather than dropped: a broken publisher must be
    visible, not silently absent.
    """
    from news.sources.published import PUBLISHED_SOURCES, fetch_published, record_vintage

    results = fetch_published(list(PUBLISHED_SOURCES))
    out = []
    for sid, res in results.items():
        entry = {"id": sid, "buckets": PUBLISHED_SOURCES[sid].get("buckets", []), **res}
        out.append(entry)
        if sid in VINTAGE_SOURCES and not res.get("error"):
            # Cleveland reports a target `period` and a dict of series, the NY
            # Fed one value for its `reference_quarter`. Record what each has
            # rather than forcing one shape.
            if sid == "cleveland_inflation_nowcast":
                for name, value in (res.get("series") or {}).items():
                    record_vintage(f"{sid}:{name}", value, res.get("period"))
            else:
                record_vintage(sid, res.get("latest_value"), res.get("reference_quarter"))
    return out


def run_full_snapshot(taxonomy: dict) -> dict:
    """Fetches all five legs and returns the joined point-in-time snapshot. Every
    leg but GDELT is best-effort, with failures recorded in `errors` rather than
    aborting the others; run_all_buckets propagates a combined-query failure as
    fatal."""
    reset_phase_profile()
    reset_leg_timings()
    with _leg_timer("gdelt"):
        bucket_results = run_all_buckets(taxonomy)

    fred_snapshot, fred_error = _safe_call("fred", fetch_fred_snapshot)
    market_snapshot, market_error = _safe_call("market", fetch_market_snapshot)
    central_bank, cbank_error = _safe_call("central_bank", fetch_cbank_updates)
    published, published_error = _safe_call("published", _fetch_published_leg)

    release_calendar = []
    with _leg_timer("calendar"):
        try:
            release_ids = [s["id"] for s in load_series_config().get("releases", [])]
            release_calendar = fetch_release_calendar(release_ids)
        except Exception as exc:  # noqa: BLE001 - the forward calendar is a nice-to-have, not fatal
            print("[run] release calendar failed: "
                  + redact(f"{type(exc).__name__}: {exc}"))

    _print_leg_profile()

    # A budget-truncated FRED leg returns partial data. The per-series markers
    # carry that downstream but are buried in `data`, and `errors` is where a
    # reader checks whether the run is whole.
    n_skipped = count_skipped_series(fred_snapshot)
    if n_skipped:
        note = (f"partial: {n_skipped} series skipped on the FRED wall-clock "
                f"budget -- their levels are ABSENT from this snapshot")
        fred_error = f"{fred_error}; {note}" if fred_error else note
        print(f"[run] WARNING: {note}")

    # A series contradicting its declared `freq` gets the WRONG history window --
    # a quarterly series labelled monthly retains a dozen points instead of forty.
    # WARN, never fail: a publisher changing cadence must not kill a Friday run,
    # and the levels are unaffected either way.
    n_freq = count_freq_mismatches(fred_snapshot)
    if n_freq:
        offenders = [f"{e['id']} ({e[FREQ_MISMATCH_KEY]})"
                     for entries in (fred_snapshot or {}).values()
                     if isinstance(entries, list)
                     for e in entries if e.get(FREQ_MISMATCH_KEY)]
        print(f"[run] WARNING: {n_freq} series contradict their declared `freq` "
              f"in fred_series.yaml -- their retained history is sized wrong:")
        for line in offenders:
            print(f"[run]          {line}")

    snapshot = build_snapshot(
        bucket_results,
        fred_snapshot=fred_snapshot,
        market_snapshot=market_snapshot,
        release_calendar=release_calendar,
        central_bank=central_bank,
        published=published,
        errors={"fred": fred_error, "market": market_error, "gdelt": None,
                "central_bank": cbank_error, "published": published_error,
                "scoring": None},
        news_window_days=NEWS_WINDOW_DAYS,
        freshness_window_days=RUN_INTERVAL_DAYS,
        event_window_days=DEFAULT_EVENT_WINDOW,
    )
    # AFTER build_snapshot: clustering runs inside it, not in run_all_buckets.
    _print_phase_profile()

    # Annotate with objective signals + news triage (pure, post-fetch). A
    # failure must not sink an otherwise-good run: record it and save unscored.
    try:
        snapshot = annotate_snapshot(snapshot)
    except Exception as exc:  # noqa: BLE001 - scoring is a best-effort annotation layer
        snapshot["errors"]["scoring"] = redact(f"{type(exc).__name__}: {exc}")
        print("[run] scoring/annotation failed: "
              + redact(f"{type(exc).__name__}: {exc}"))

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
    """Offline self-test for run_all_buckets' reshape and save_run's round-trip:
    the deterministic wiring between the fetch and the file on disk, which the
    live entry point never checks. No BigQuery query fires -- fetch_gdelt_articles
    is stubbed and save_run redirected to a temp dir, both patched in this
    module's namespace and restored in `finally`.

    `python -m news.run --self-test`; the bare form still runs live.
    """
    import shutil
    import tempfile

    # Known inputs, so the reshape is asserted exactly -- a live query's counts
    # could only be checked loosely.
    fake_taxonomy = {
        "bucket_a": {"gkg_themes": ["THEME_ONE"]},
        "bucket_b": {"gkg_themes": ["THEME_TWO"]},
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
        passed &= bool(ok)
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
        _check(set(results["bucket_a"]) == {"article_count", "articles"},
               "the reshape carries article data and nothing else",
               f"got {sorted(results['bucket_a'])}")
        _check(results["bucket_a"]["articles"] == fake_articles["bucket_a"],
               "articles passed through unchanged")

        # What save_run writes must reload as an EQUAL structure -- catches
        # silent default=str coercion and structure drift.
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

    # The benchmark cache-age reminder. What matters is not the wording but that
    # EVERY path returns a string: a reminder that raises would take the Friday
    # run with it, which is strictly worse than no reminder.
    age_dir = Path(tempfile.mkdtemp())
    try:
        good = age_dir / "good.json"
        good.write_text(json.dumps({"built_at": "2026-01-01T00:00:00Z"}),
                        encoding="utf-8")
        line = format_benchmark_cache_age(good)
        _check("2026-01-01" in line and "days ago" in line
               and "--refresh" in line,
               "the cache-age reminder prints the build date, the age and the "
               "refresh command", f"got {line!r}")

        missing = format_benchmark_cache_age(age_dir / "absent.json")
        _check("NO CACHE" in missing and "--refresh" in missing,
               "a MISSING cache degrades to a plain message, not an exception",
               f"got {missing!r}")

        for label, body in (("corrupt", "{not json"),
                            ("no built_at", "{}"),
                            ("unparseable built_at", '{"built_at": "last Tuesday"}')):
            broken = age_dir / "broken.json"
            broken.write_text(body, encoding="utf-8")
            out = format_benchmark_cache_age(broken)
            _check("unreadable" in out and "--refresh" in out,
                   f"a cache with {label} degrades rather than raising",
                   f"got {out!r}")
    finally:
        shutil.rmtree(age_dir, ignore_errors=True)

    print(f"[run self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


def _run_full_snapshot_selftest() -> bool:
    """Offline test for run_full_snapshot's leg + join wiring and save_run's
    as_of-derived filename. Every fetch and leader_cluster_articles is stubbed in
    its resolving namespace and restored in `finally`: no network, no model."""
    import shutil
    import tempfile

    import news.processing.join as join_module

    fake_taxonomy = {
        "bucket_a": {"gkg_themes": ["THEME_ONE"]},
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
    # Stubbed like the rest: `_fetch_published_leg` reaches every publisher AND
    # appends to the durable vintage store, so unstubbed it would do both.
    fake_published = [
        {"id": "nyfed_nowcast", "buckets": ["bucket_a"],
         "attribution": "New York Fed Staff Nowcast", "latest_value": 2.24,
         "latest_date": "2026-08-07", "reference_quarter": "2026:Q3",
         "history": [["2026-08-07", 2.24]]},
        {"id": "hlw_rstar", "buckets": ["bucket_b_unrouted"],
         "attribution": "Holston, Laubach & Williams (New York Fed)",
         "latest_value": 1.06, "latest_date": "2026-01-01"},
    ]

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    real = {
        "fetch_gdelt_articles": globals()["fetch_gdelt_articles"],
        "fetch_fred_snapshot": globals()["fetch_fred_snapshot"],
        "fetch_market_snapshot": globals()["fetch_market_snapshot"],
        "fetch_release_calendar": globals()["fetch_release_calendar"],
        "fetch_cbank_updates": globals()["fetch_cbank_updates"],
        "_fetch_published_leg": globals()["_fetch_published_leg"],
        "RUNS_DIR": globals()["RUNS_DIR"],
    }
    real_leader_cluster = join_module.leader_cluster_articles

    globals()["fetch_gdelt_articles"] = lambda taxonomy, **kwargs: fake_articles
    globals()["fetch_fred_snapshot"] = lambda *a, **k: fake_fred_snapshot
    globals()["fetch_market_snapshot"] = lambda *a, **k: fake_market_snapshot
    globals()["fetch_release_calendar"] = lambda *a, **k: fake_calendar
    globals()["fetch_cbank_updates"] = lambda *a, **k: fake_cbank
    globals()["_fetch_published_leg"] = lambda *a, **k: fake_published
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
        _check(snapshot["published"] == fake_published,
               "published-estimates leg wired through to snapshot['published']")
        _check(snapshot["buckets"]["bucket_a"]["published_refs"] == ["nyfed_nowcast"],
               "published sources are ROUTED by their own `buckets` list, so an "
               "off-bucket source does not leak into this bucket",
               f"got {snapshot['buckets']['bucket_a']['published_refs']}")
        _check([e["id"] for e in snapshot["buckets"]["bucket_a"]["evidence"]["published"]]
               == ["nyfed_nowcast"],
               "...and are resolved INTO the evidence block, so prompt.py reads "
               "only its bucket")
        _check("history" not in snapshot["buckets"]["bucket_a"]["evidence"]["published"][0],
               "the resolved copy drops `history` -- these series reach 1960 and "
               "the prompt needs the latest reading, not the series")
        _check(snapshot["errors"] == {"fred": None, "market": None, "gdelt": None,
                                       "central_bank": None, "published": None,
                                       "scoring": None},
               "no leg errors on the happy path (incl. scoring)", f"got {snapshot['errors']}")
        _check(snapshot["buckets"]["bucket_a"]["data_refs"] == [{"group": "releases", "id": "CPIAUCSL"}],
               "bucket-tagged FRED entry cross-referenced")
        _check(snapshot["buckets"]["bucket_a"]["price_refs"] == ["DX-Y.NYB"],
               "buckets-tagged market entry cross-referenced")
        # After annotate_snapshot: the cluster survives, gains a `signals` tag,
        # the bucket gains an `evidence`, and the snapshot gains `levels`.
        cluster = snapshot["buckets"]["bucket_a"]["clusters"][0]
        _check(cluster["articles"] == fake_articles["bucket_a"] and cluster["size"] == 1
               and "signals" in cluster,
               "stubbed cluster wired through, annotated with credibility signals")
        _check("evidence" in snapshot["buckets"]["bucket_a"] and "levels" in snapshot,
               "annotate_snapshot added the bucket evidence + top-level levels")

        # Every leg timed, including the two outside _safe_call. Asserted because
        # a silently unwired timer reads exactly like a fast leg.
        timed = [label for label, _ in leg_timings()]
        _check(timed == ["gdelt", "fred", "market", "central_bank", "published",
                         "calendar"],
               "every retrieval leg is timed, in completion order", f"got {timed}")
        _check(all(seconds >= 0 for _, seconds in leg_timings()),
               "leg timings are non-negative wall clock")
        _check("timings" not in snapshot and "leg_timings" not in snapshot,
               "...and STAY OUT of the snapshot -- operational, not evidence, so "
               "no SNAPSHOT_VERSION bump")

        # A budget-truncated FRED leg must reach `errors`, not just the buried
        # per-series markers.
        from news.sources.fred import SKIPPED_MARKER
        real_fred = globals()["fetch_fred_snapshot"]
        globals()["fetch_fred_snapshot"] = lambda *a, **k: {
            "releases": [{"id": "CPIAUCSL", "error": f"{SKIPPED_MARKER}: budget"}]}
        try:
            partial = run_full_snapshot(fake_taxonomy)
        finally:
            globals()["fetch_fred_snapshot"] = real_fred
        _check("partial:" in (partial["errors"]["fred"] or ""),
               "a budget-skipped series surfaces in errors['fred'], so a partial "
               "run cannot be read as a whole one",
               f"got {partial['errors']['fred']!r}")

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
        print("[run] fetch failed: " + redact(f"{type(e).__name__}: {e}"))
        sys.exit(1)

    out_path = save_run(snapshot)
    print(f"[run] saved results to {out_path}")
    # The Sandbox quota is otherwise invisible between runs -- no API reports a
    # monthly total. Printing it every run is what makes the raised cap safe.
    print(format_rolling_total())
    print(format_benchmark_cache_age())
