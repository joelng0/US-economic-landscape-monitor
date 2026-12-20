"""Objective signals and news triage per bucket. Judging importance is left to
the interpreters; nothing here blends a score.

  Evidence (`_bucket_evidence`):
    * `levels`: each measure against its benchmark (a view over `all_levels`).
    * `fresh_prints`: whether each release is new since the last run.
    * `co_occurring_events`: releases and central-bank statements in the event
      window. Co-occurrence, never causation.
    * `published`: third-party estimates.
  News (`_triage_clusters`): tag each cluster's source credibility, then
    shortlist the top N by a plain sort (no weights, no tone).

Freshness and event windows are separate, and neither uses the news window.
Input dicts are never mutated. Rationale: `.claude/rules/scoring.md`.
"""

from datetime import date, timedelta

# Not via gdelt.py, which would load every secret into this process.
from news.sources.source_tiers import (_normalize_domain, load_primary_domains,
                                       load_source_weights)

# --- Tunable settings (chosen, not fitted)
TOP_N = 10                      # news clusters kept per bucket
DEFAULT_EVENT_WINDOW = 3        # days
DEFAULT_FRESHNESS_WINDOW = 7    # days: the run interval
CREDIBILITY_FLOOR = None        # optional minimum best_credibility

# Central-bank feed category -> bucket. ECB's mixed "press" feed is unmapped.
CBANK_CATEGORY_TO_BUCKET = {"monetary_policy": "monetary_policy"}

# FRED groups that are scheduled releases (a nowcast like GDPNOW is not).
SCHEDULED_RELEASE_GROUPS = {"releases"}


def _iso_date(value: str | None) -> str | None:
    """'YYYY-MM-DD' from the start of a date string, or None."""
    if not value or len(value) < 10:
        return None
    try:
        date.fromisoformat(value[:10])
        return value[:10]
    except ValueError:
        return None


def _in_window(value: str | None, as_of: date, window_days: int) -> str | None:
    """The iso date if within `window_days` before `as_of` (or later), else None."""
    d = _iso_date(value)
    if d is None:
        return None
    return d if date.fromisoformat(d) >= as_of - timedelta(days=window_days) else None


def _find(entries: list[dict], sid: str) -> dict | None:
    for e in entries:
        if e.get("id") == sid:
            return e
    return None


def all_levels(snapshot: dict, benchmarks: dict | None) -> list[dict]:
    """Every benchmarked measure placed once, including the untagged global
    gauges that no bucket carries."""
    if not benchmarks:
        return []
    from news.processing.levels import load_vocabulary, resolve_level

    vocab = load_vocabulary()
    measures = benchmarks.get("measures") or {}
    out, seen = [], set()

    def _place(mid, entry):
        bench = measures.get(mid)
        if mid in seen or not entry or bench is None or bench.get("error"):
            return
        seen.add(mid)
        # theme=None: the measure's own `vocab_theme` picks the words.
        out.append(resolve_level(mid, entry, bench, vocab=vocab))

    for entries in (snapshot.get("data") or {}).values():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, dict):
                _place(entry.get("id"), entry)
    for mid, entry in (snapshot.get("derived") or {}).items():
        _place(mid, entry)
    return out


def _bucket_levels(bucket_name: str, bucket: dict, snapshot: dict,
                   benchmarks: dict | None) -> list[dict]:
    """This bucket's measures against their benchmarks; none if the benchmark
    cache is missing."""
    if not benchmarks:
        return []
    from news.processing.levels import load_vocabulary, resolve_level

    vocab = load_vocabulary()
    data = snapshot.get("data", {})
    out = []
    for ref in bucket.get("data_refs", []):
        bench = (benchmarks.get("measures") or {}).get(ref["id"])
        if bench is None or bench.get("error"):
            continue
        entry = _find(data.get(ref["group"], []), ref["id"])
        if not entry:
            continue
        # theme=None: the measure's own `vocab_theme` picks the words.
        out.append(resolve_level(ref["id"], entry, bench, vocab=vocab))

    for mid, entry in (snapshot.get("derived") or {}).items():
        if bucket_name not in (entry.get("buckets") or []):
            continue
        bench = (benchmarks.get("measures") or {}).get(mid)
        if bench is None or bench.get("error"):
            continue
        out.append(resolve_level(mid, entry, bench, vocab=vocab))
    return out


def _bucket_published(bucket: dict, snapshot: dict) -> list[dict]:
    """This bucket's published estimates, without their long `history`."""
    keep = ("id", "attribution", "label", "publisher", "latest_value", "latest_date",
            "period", "reference_quarter", "series", "components",
            "basis", "units", "units_note", "error",
            "forecast_is_third_party")
    by_id = {e.get("id"): e for e in (snapshot.get("published") or [])}
    out = []
    for rid in bucket.get("published_refs", []):
        e = by_id.get(rid)
        if not e:
            continue
        trimmed = {k: e[k] for k in keep if k in e}
        # Only whether a forecast exists, not its values.
        if e.get("forecast"):
            trimmed["forecast"] = True
        out.append(trimmed)
    return out


def _bucket_evidence(
    bucket_name: str, bucket: dict, snapshot: dict, as_of: date,
    freshness_window_days: int, event_window_days: int,
    benchmarks: dict | None = None,
) -> dict:
    """One bucket's evidence (no news). The two windows are separate arguments."""
    data = snapshot.get("data", {})
    events: list[dict] = []

    # Prices reach the desk only through `levels`.

    fresh_prints: list[dict] = []
    for ref in bucket.get("data_refs", []):
        e = _find(data.get(ref["group"], []), ref["id"])
        if not e or "error" in e:
            continue
        if e.get("transform") in ("release_stats", "rate_stats"):
            # Computed here so the model does not have to guess staleness.
            stamp = e.get("last_updated") or e.get("latest_date")
            fresh_on = _in_window(stamp, as_of, freshness_window_days)
            fresh_prints.append({
                "ref": ref["id"],
                "label": e.get("label", ref["id"]),
                "fresh": fresh_on is not None,
                "last_updated": _iso_date(stamp),
                "latest_value": e.get("latest_value"),
                "latest_date": e.get("latest_date"),
            })
            # Only scheduled releases fire an event, tested on the event window.
            near = _in_window(stamp, as_of, event_window_days)
            if near and ref["group"] in SCHEDULED_RELEASE_GROUPS:
                events.append({"kind": "release", "name": e.get("label", ref["id"]), "date": near})

    for item in snapshot.get("central_bank", []):
        if CBANK_CATEGORY_TO_BUCKET.get(item.get("category")) != bucket_name:
            continue
        landed = _in_window(item.get("published"), as_of, event_window_days)
        if landed:
            events.append({"kind": "cbank", "name": item.get("title"), "date": landed})

    return {
        "co_occurring_events": events,
        "fresh_prints": fresh_prints,
        "levels": _bucket_levels(bucket_name, bucket, snapshot, benchmarks),
        "published": _bucket_published(bucket, snapshot),
        # Why levels is empty: missing cache vs no measures routed here.
        "benchmark_cache_missing": not benchmarks,
    }


def _cluster_signals(cluster: dict, weights: dict, default: float, primary: set) -> dict:
    domains = {_normalize_domain(a.get("source")) for a in cluster.get("articles", [])}
    domains.discard("")
    return {
        "best_credibility": max((weights.get(d, default) for d in domains), default=default),
        "has_primary": any(d in primary for d in domains),
        "n_credible_sources": len(domains),
    }


def _triage_clusters(
    clusters: list[dict], weights: dict, default: float, primary: set, top_n: int,
) -> tuple[list[dict], int]:
    """Tag credibility, then keep the top N sorted by (has_primary,
    best_credibility, n_credible_sources, size). Returns (kept, total)."""
    tagged = [{**c, "signals": _cluster_signals(c, weights, default, primary)} for c in clusters]
    if CREDIBILITY_FLOOR is not None:
        tagged = [c for c in tagged if c["signals"]["best_credibility"] >= CREDIBILITY_FLOOR]
    ranked = sorted(
        tagged,
        key=lambda c: (
            c["signals"]["has_primary"],
            c["signals"]["best_credibility"],
            c["signals"]["n_credible_sources"],
            c["size"],
        ),
        reverse=True,
    )
    return ranked[:top_n], len(clusters)


def annotate_snapshot(
    snapshot: dict,
    source_weights: tuple[dict, float] | None = None,
    primary_domains: set | None = None,
    top_n: int = TOP_N,
    event_window_days: int | None = None,
    freshness_window_days: int | None = None,
    benchmarks: dict | None = None,
    load_benchmarks: bool = True,
) -> dict:
    """Return a new snapshot with each bucket's `evidence` and triaged
    `clusters`, plus top-level `levels`. Windows: argument, else snapshot key,
    else default."""
    weights, default = source_weights if source_weights is not None else load_source_weights()
    primary = primary_domains if primary_domains is not None else load_primary_domains()
    as_of = date.fromisoformat(snapshot["as_of"][:10]) if snapshot.get("as_of") else date.today()
    event_days = event_window_days if event_window_days is not None else (
        snapshot.get("event_window_days") or DEFAULT_EVENT_WINDOW)
    freshness_days = freshness_window_days if freshness_window_days is not None else (
        snapshot.get("freshness_window_days") or DEFAULT_FRESHNESS_WINDOW)

    # A missing benchmark cache is recorded, not fatal.
    benchmark_error = None
    if benchmarks is None and load_benchmarks:
        try:
            from news.processing.benchmarks import load_benchmark_cache
            benchmarks = load_benchmark_cache()
        except Exception as exc:  # noqa: BLE001 - see above
            benchmark_error = f"{type(exc).__name__}: {exc}"

    # Computed once, so every bucket sees the same value.
    if benchmarks and "derived" not in snapshot:
        try:
            from news.processing.levels import compute_derived, load_derived_config
            cfg = load_derived_config()
            # Published estimates are addressed like another FRED group.
            derived = compute_derived(
                {**snapshot.get("data", {}), "published": snapshot.get("published", [])},
                cfg)
            for mid, e in derived.items():
                e["buckets"] = (cfg["measures"].get(mid) or {}).get("buckets") or []
            snapshot = {**snapshot, "derived": derived}
        except Exception as exc:  # noqa: BLE001 - derived measures are additive
            benchmark_error = (benchmark_error or "") +                 f" derived: {type(exc).__name__}: {exc}"

    new_buckets = {}
    for name, bucket in snapshot.get("buckets", {}).items():
        surfaced, total = _triage_clusters(bucket.get("clusters", []), weights, default, primary, top_n)
        new_buckets[name] = {
            **bucket,
            "evidence": _bucket_evidence(name, bucket, snapshot, as_of, freshness_days,
                                     event_days, benchmarks),
            "clusters": surfaced,
            "total_clusters": total,
            "surfaced_clusters": len(surfaced),
        }

    out = {**snapshot, "buckets": new_buckets,
           "levels": all_levels(snapshot, benchmarks)}
    if benchmarks:
        out["benchmark_version"] = benchmarks.get("benchmark_version")
        out["benchmark_built_at"] = benchmarks.get("built_at")
    if benchmark_error:
        out.setdefault("errors", {})
        out["errors"] = {**out["errors"], "benchmarks": benchmark_error}
    return out


if __name__ == "__main__":
    import sys

    from news.processing.fixtures import SCORING_FAKE_SNAPSHOT, SCORING_FAKE_WEIGHTS, SCORING_FAKE_PRIMARY

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        global passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    out = annotate_snapshot(
        SCORING_FAKE_SNAPSHOT,
        source_weights=SCORING_FAKE_WEIGHTS,
        primary_domains=SCORING_FAKE_PRIMARY,
        top_n=2, load_benchmarks=False,
    )

    # No market-reaction magnitude anywhere.
    retired = {"per_ref_z", "max_abs_z", "reaction_breadth", "n_scored_refs"}
    _check("bucket_ranking" not in out,
           "no top-level bucket_ranking -- buckets are not ordered by market reaction")
    _check(all(not (retired & set(b["evidence"])) for b in out["buckets"].values()),
           "no bucket evidence carries a reaction-magnitude field",
           f"got {sorted(retired & set.union(*(set(b['evidence']) for b in out['buckets'].values())))}")

    infl = out["buckets"]["inflation"]["evidence"]
    _check(any(e["kind"] == "release" for e in infl["co_occurring_events"]),
           "the in-window CPI release is surfaced as co-occurring context, not a boost")
    # GDPNOW, a nowcast, fires no release event...
    _check(not any(e["name"] == "Atlanta Fed GDPNow (nowcast)" for e in infl["co_occurring_events"]),
           "a fresh nowcast (expectations/release_stats) fires NO release event",
           f"got {infl['co_occurring_events']}")
    # ...but its freshness is still tracked.
    fresh_ids = {fp["ref"] for fp in infl["fresh_prints"]}
    _check("CPIAUCSL" in fresh_ids and "GDPNOW" in fresh_ids,
           "fresh_prints tracks every release_stats data_ref (CPI + the nowcast)",
           f"got {fresh_ids}")
    _check(all("fresh" in fp and "last_updated" in fp for fp in infl["fresh_prints"]),
           "each fresh_prints entry carries a deterministic fresh flag + date")

    # --- Window split: PAYEMS (as_of - 5d) is fresh but not an event.
    payems = next((fp for fp in infl["fresh_prints"] if fp["ref"] == "PAYEMS"), None)
    _check(payems is not None and payems["fresh"] is True,
           "a print inside the freshness window but outside the event window is FRESH",
           f"got {payems}")
    _check(not any(e["name"] == "Nonfarm payrolls" for e in infl["co_occurring_events"]),
           "...and fires NO co-occurring event -- co-occurrence is the shorter window",
           f"got {infl['co_occurring_events']}")
    narrow = annotate_snapshot(
        SCORING_FAKE_SNAPSHOT, source_weights=SCORING_FAKE_WEIGHTS,
        primary_domains=SCORING_FAKE_PRIMARY, top_n=2, freshness_window_days=2,
    )["buckets"]["inflation"]["evidence"]
    narrow_payems = next((fp for fp in narrow["fresh_prints"] if fp["ref"] == "PAYEMS"), None)
    _check(narrow_payems is not None and narrow_payems["fresh"] is False,
           "shrinking ONLY the freshness window restales that print",
           f"got {narrow_payems}")
    _check(any(e["kind"] == "release" for e in narrow["co_occurring_events"]),
           "...while leaving the event window untouched (CPI still co-occurs)",
           f"got {narrow['co_occurring_events']}")
    # The old `days_back` key must not be read.
    orphaned = annotate_snapshot(
        {**SCORING_FAKE_SNAPSHOT, "days_back": 1,
         "freshness_window_days": None, "event_window_days": None},
        source_weights=SCORING_FAKE_WEIGHTS, primary_domains=SCORING_FAKE_PRIMARY, top_n=2,
    )["buckets"]["inflation"]["evidence"]
    orphan_payems = next((fp for fp in orphaned["fresh_prints"] if fp["ref"] == "PAYEMS"), None)
    _check(orphan_payems is not None and orphan_payems["fresh"] is True,
           "a stray days_back key CANNOT narrow the windows (falls back to defaults)",
           f"got {orphan_payems}")

    mp = out["buckets"]["monetary_policy"]["evidence"]
    _check(any(e["kind"] == "cbank" for e in mp["co_occurring_events"]),
           "the in-window FOMC statement is surfaced as a co-occurring event")

    # A primary-source cluster outranks an otherwise identical tier_3 one.
    mp_clusters = out["buckets"]["monetary_policy"]["clusters"]
    _check(mp_clusters[0]["signals"]["has_primary"] is True,
           "the primary-source (central-bank domain) cluster is surfaced first")
    _check(out["buckets"]["monetary_policy"]["surfaced_clusters"] == 2
           and out["buckets"]["monetary_policy"]["total_clusters"] == 3,
           "top_n=2 keeps 2 of 3 clusters and records the total",
           f"got surfaced={out['buckets']['monetary_policy']['surfaced_clusters']} "
           f"total={out['buckets']['monetary_policy']['total_clusters']}")

    # Purity: the input snapshot was not mutated.
    _check("evidence" not in SCORING_FAKE_SNAPSHOT["buckets"]["inflation"],
           "input snapshot is not mutated (annotate builds a new dict)")

    # Importing this module must not run load_dotenv. Checked in a fresh
    # subprocess, since gdelt may already be imported here.
    import json
    import subprocess

    probe = (
        "import news.processing.scoring, os, sys, json;"
        "print(json.dumps({"
        "  'keys': sorted(k for k in os.environ if k.endswith('_API_KEY')),"
        "  'heavy': sorted({m.split('.')[0] for m in sys.modules}"
        "                  & {'dotenv', 'google', 'pandas'})}))"
    )
    proc = subprocess.run([sys.executable, "-c", probe],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        _check(False, "credential-surface probe runs", proc.stderr[-300:])
    else:
        surface = json.loads(proc.stdout.strip().splitlines()[-1])
        _check(not surface["keys"],
               "importing scoring.py exports NO api key into the environment",
               f"leaked {surface['keys']}")
        _check(not surface["heavy"],
               "importing scoring.py pulls no dotenv/bigquery/pandas stack",
               f"pulled {surface['heavy']}")

    print(f"\n{'ALL PASSED' if passed else 'SOME FAILED'}")
    sys.exit(0 if passed else 1)
