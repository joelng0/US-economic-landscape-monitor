"""Objective signals + transparent triage (stage 2).

NOT an importance scorer: it computes facts a machine measures reliably and
shortlists the news, then hands off. There is deliberately no blended
"importance number" — that judgment is stage 3's.

Two independent tracks per bucket, meeting only in the output.

  Data/price/events (`_bucket_evidence`), no news:
    * `levels` — every routed measure against its benchmark, the view over
      `all_levels`. This is the economic content; the rest is context for it.
    * `fresh_prints` — per release, `{fresh, last_updated, latest_value}`, so
      stage 3 reads staleness rather than guessing it.
    * `co_occurring_events` — releases and central-bank statements in-window.
      Co-occurrence, never causation: nothing here claims one drove the other.
    * `published` — third-party estimates routed to this bucket.

  News (`_triage_clusters`), GDELT only:
    * tag each cluster with `best_credibility`, `has_primary` and
      `n_credible_sources`. Tone is dropped on purpose.
    * shortlist top-N per bucket by lexicographic sort — no weights.

NO MARKET-REACTION MAGNITUDE IS EMITTED. Standardising a move against its own
recent volatility measures how far a price moved from what was already priced —
a fact about the consensus rather than about the economy — while this project
judges on level, persistence and breadth. Prices reach the desk as benchmarked
levels instead. The primitive is kept, uncalled, in `sources/market.py`.

TWO WINDOWS, NEVER ONE: `freshness_window_days` is the run interval,
`event_window_days` is market mechanics (~3 days), and neither may read the
news-crawl window.

`all_levels` places every benchmarked measure once at `snapshot["levels"]`; each
bucket's list is a view over it. Pure — input dicts are never mutated.
Reasoning for every rule above: `.claude/rules/scoring.md`.
"""

from datetime import date, timedelta

# The stdlib-only leaf, NOT via gdelt.py -- see its import block. Reaching these
# through gdelt.py runs load_dotenv and loads bigquery+pandas here.
from news.sources.source_tiers import (_normalize_domain, load_primary_domains,
                                       load_source_weights)

# --- Tunable priors (documented, not fitted -- no labeled importance truth) ---
TOP_N = 10                  # news clusters surfaced per bucket after triage
DEFAULT_EVENT_WINDOW = 3        # days: how recent a release/statement counts as "co-occurring"
DEFAULT_FRESHNESS_WINDOW = 7    # days: the run interval -- is this print new since we last looked
CREDIBILITY_FLOOR = None    # optional: drop clusters below this best_credibility before slicing (None = off)

# Central-bank RSS category -> bucket, for the co-occurrence gate. ECB's mixed
# "press" feed is deliberately unmapped, being too noisy to attribute to one
# bucket -- the full central_bank list still reaches the interpreter.
CBANK_CATEGORY_TO_BUCKET = {"monetary_policy": "monetary_policy"}

# Which FRED groups hold GENUINE discrete scheduled releases. Only these fire a
# "release" co-occurring event. `transform=="release_stats"` is NOT enough: it
# describes the math, not the calendar -- GDPNOW runs that math and is a
# continuously-revised nowcast. See DEVLOG 2026-07-22.
SCHEDULED_RELEASE_GROUPS = {"releases"}


def _iso_date(value: str | None) -> str | None:
    """First 10 chars of a date string -> 'YYYY-MM-DD', or None. Dates, not
    times, so this sidesteps tz-aware parsing of FRED's `last_updated`."""
    if not value or len(value) < 10:
        return None
    try:
        date.fromisoformat(value[:10])
        return value[:10]
    except ValueError:
        return None


def _in_window(value: str | None, as_of: date, window_days: int) -> str | None:
    """Return the iso date if it lands within `window_days` before `as_of`
    (inclusive of the future side, for a same-day print), else None."""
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
    """EVERY benchmarked measure placed against its benchmark, exactly once.

    WHY THIS EXISTS ALONGSIDE `_bucket_levels`. A bucket tag is NEWS routing, and
    the universal gauges deliberately do not carry one -- so placing levels per
    bucket left every untagged measure with NO level, reaching the prompt as a
    bare value with no benchmark, percentile or state word.

    So the authoritative levels layer is snapshot-wide and buckets are a VIEW
    over it. Order follows the snapshot's group order; the theme layer re-orders
    into each theme's declared order.
    """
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
        # theme=None so the measure's own `vocab_theme` decides -- a guessing
        # caller is how a nominal yield gets described as "restrictive".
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
    """Each of this bucket's data_refs placed against its benchmark.

    Degrades honestly. No benchmark cache means no levels rather than a crash --
    the cache is regenerable, so its absence is an operational state, not a
    reason to lose a run. A measure with no configured benchmark still reports
    its level and says why it has no position (levels.resolve_level).
    """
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
        # theme=None so the measure's own `vocab_theme` decides -- a guessing
        # caller is how a nominal yield gets described as "restrictive".
        out.append(resolve_level(ref["id"], entry, bench, vocab=vocab))

    # Derived measures are placed exactly like fetched ones, tagged into buckets
    # on fred_series.yaml's convention, so no separate routing concept can drift.
    for mid, entry in (snapshot.get("derived") or {}).items():
        if bucket_name not in (entry.get("buckets") or []):
            continue
        bench = (benchmarks.get("measures") or {}).get(mid)
        if bench is None or bench.get("error"):
            continue
        out.append(resolve_level(mid, entry, bench, vocab=vocab))
    return out


def _bucket_published(bucket: dict, snapshot: dict) -> list[dict]:
    """This bucket's published estimates, resolved from `published_refs`.

    The heavy fields are dropped: `history` runs to thousands of rows and the
    prompt needs the latest reading, not the series. Deep history for a benchmark
    is benchmarks.py's job, and it fetches its own.
    """
    keep = ("id", "attribution", "label", "publisher", "latest_value", "latest_date",
            "period", "reference_quarter", "series", "components", "shares",
            "total", "basis", "units", "units_note", "error",
            "forecast_is_third_party")
    by_id = {e.get("id"): e for e in (snapshot.get("published") or [])}
    out = []
    for rid in bucket.get("published_refs", []):
        e = by_id.get(rid)
        if not e:
            continue
        trimmed = {k: e[k] for k in keep if k in e}
        # A boolean saying a forecast EXISTS, not the series: the render must
        # caveat it, not quote it.
        if e.get("forecast"):
            trimmed["forecast"] = True
        out.append(trimmed)
    return out


def _bucket_evidence(
    bucket_name: str, bucket: dict, snapshot: dict, as_of: date,
    freshness_window_days: int, event_window_days: int,
    benchmarks: dict | None = None,
) -> dict:
    """Data/price/events facts for one bucket (no news). See module docstring.

    The two windows are separate arguments because they answer different
    questions: freshness is the run interval, co-occurrence is market mechanics.
    This signature exists to make passing one value for both impossible.
    """
    data = snapshot.get("data", {})
    events: list[dict] = []

    # There is no price loop. A price ref reaches the desk only through `levels`,
    # where it carries a benchmark; an instrument with no benchmark contributes
    # nothing, its only former output having been a reaction magnitude.

    fresh_prints: list[dict] = []
    for ref in bucket.get("data_refs", []):
        e = _find(data.get(ref["group"], []), ref["id"])
        if not e or "error" in e:
            continue
        if e.get("transform") in ("release_stats", "rate_stats"):
            # Deterministic freshness so the interpreter READS whether the latest
            # value is a new print (news) or a stale number it must not treat as
            # today's event. Monthly/quarterly releases are stale on most run
            # days -- this is the fact behind the schema's "unclear when no fresh
            # print" caveat, computed here instead of trusted to the model.
            stamp = e.get("last_updated") or e.get("latest_date")
            fresh_on = _in_window(stamp, as_of, freshness_window_days)
            fresh_prints.append({
                "ref": ref["id"],
                "label": e.get("label", ref["id"]),
                "fresh": fresh_on is not None,
                "last_updated": _iso_date(stamp),
                # The VALUE, not just the staleness flag. "CPI printed" without
                # the number is a fact about our calendar, not about inflation.
                "latest_value": e.get("latest_value"),
                "latest_date": e.get("latest_date"),
            })
            # A release EVENT fires only for the releases group -- a
            # continuously-revised nowcast is freshness-tracked above but must
            # not masquerade as one. Re-tested on the EVENT window: a print can
            # be fresh without being near enough to a move to co-occur with it.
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
        # Resolved into the evidence block the same way levels are, so the prompt
        # layer reads only its bucket and never needs the whole snapshot.
        "published": _bucket_published(bucket, snapshot),
        # WHY the levels list is empty matters: no cache is an operational
        # failure, no tagged measures is a config fact about this bucket, and the
        # render says different things about each.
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
    """Tag each cluster with credibility facts, then shortlist top-N by a
    lexicographic sort (has_primary, best_credibility, n_credible_sources, size)
    -- no weighted blend. Returns (surfaced, total_before_slice)."""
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
    """Annotate a join snapshot with objective signals + news triage. Pure: a new
    dict, with unchanged sections referenced through rather than deep-copied.
    Adds `evidence`, re-sorted `clusters` and counts per bucket, plus the
    authoritative top-level `levels`.

    Each window resolves explicit arg -> snapshot key -> module default. NEITHER
    falls back to the news-crawl window: that coupling made abstention behaviour
    depend on a BigQuery cost decision.
    """
    weights, default = source_weights if source_weights is not None else load_source_weights()
    primary = primary_domains if primary_domains is not None else load_primary_domains()
    as_of = date.fromisoformat(snapshot["as_of"][:10]) if snapshot.get("as_of") else date.today()
    event_days = event_window_days if event_window_days is not None else (
        snapshot.get("event_window_days") or DEFAULT_EVENT_WINDOW)
    freshness_days = freshness_window_days if freshness_window_days is not None else (
        snapshot.get("freshness_window_days") or DEFAULT_FRESHNESS_WINDOW)

    # The benchmark cache is regenerable and lives on its own cadence, so its
    # absence must not sink a run: record why and carry on without levels.
    benchmark_error = None
    if benchmarks is None and load_benchmarks:
        try:
            from news.processing.benchmarks import load_benchmark_cache
            benchmarks = load_benchmark_cache()
        except Exception as exc:  # noqa: BLE001 - see above
            benchmark_error = f"{type(exc).__name__}: {exc}"

    # Computed ONCE for the whole snapshot, then routed per bucket -- a derived
    # measure recomputed per bucket could silently differ between buckets.
    if benchmarks and "derived" not in snapshot:
        try:
            from news.processing.levels import compute_derived, load_derived_config
            cfg = load_derived_config()
            # `published` is spliced in as if it were another FRED group, so a
            # derived measure can mix legs without compute_derived learning about
            # a second section of the snapshot. One addressing scheme, not two.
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
           # Snapshot-wide and authoritative; each bucket's `evidence.levels` is
           # a view over the same measures. Untagged universal gauges appear
           # HERE and in no bucket, which is the point.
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
        passed &= ok
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    out = annotate_snapshot(
        SCORING_FAKE_SNAPSHOT,
        source_weights=SCORING_FAKE_WEIGHTS,
        primary_domains=SCORING_FAKE_PRIMARY,
        top_n=2, load_benchmarks=False,
    )

    # No bucket carries a market-reaction magnitude, and nothing orders buckets
    # by one. A field reappearing here means the primitive got re-wired.
    retired = {"per_ref_z", "max_abs_z", "reaction_breadth", "n_scored_refs"}
    _check("bucket_ranking" not in out,
           "no top-level bucket_ranking -- buckets are not ordered by market reaction")
    _check(all(not (retired & set(b["evidence"])) for b in out["buckets"].values()),
           "no bucket evidence carries a reaction-magnitude field",
           f"got {sorted(retired & set.union(*(set(b['evidence']) for b in out['buckets'].values())))}")

    infl = out["buckets"]["inflation"]["evidence"]
    _check(any(e["kind"] == "release" for e in infl["co_occurring_events"]),
           "the in-window CPI release is surfaced as co-occurring context, not a boost")
    # GDPNOW (a freshly-updated `expectations` nowcast) must NOT masquerade as a
    # release event, even though it is in-window and release_stats-typed.
    _check(not any(e["name"] == "Atlanta Fed GDPNow (nowcast)" for e in infl["co_occurring_events"]),
           "a fresh nowcast (expectations/release_stats) fires NO release event",
           f"got {infl['co_occurring_events']}")
    # ...but the nowcast IS freshness-tracked (fresh_prints covers all
    # release_stats series, not just scheduled releases), so the interpreter can
    # read its staleness deterministically.
    fresh_ids = {fp["ref"] for fp in infl["fresh_prints"]}
    _check("CPIAUCSL" in fresh_ids and "GDPNOW" in fresh_ids,
           "fresh_prints tracks every release_stats data_ref (CPI + the nowcast)",
           f"got {fresh_ids}")
    _check(all("fresh" in fp and "last_updated" in fp for fp in infl["fresh_prints"]),
           "each fresh_prints entry carries a deterministic fresh flag + date")

    # --- THE WINDOW SPLIT ---
    # PAYEMS landed as_of - 5d: inside the 7-day freshness window, outside the
    # 3-day event window. Under the old collapsed window this state could not be
    # represented, and a weekly cadence therefore forced abstention on every
    # scheduled release that did not land in the last two days.
    payems = next((fp for fp in infl["fresh_prints"] if fp["ref"] == "PAYEMS"), None)
    _check(payems is not None and payems["fresh"] is True,
           "a print inside the freshness window but outside the event window is FRESH",
           f"got {payems}")
    _check(not any(e["name"] == "Nonfarm payrolls" for e in infl["co_occurring_events"]),
           "...and fires NO co-occurring event -- co-occurrence is the shorter window",
           f"got {infl['co_occurring_events']}")
    # The windows must be independently settable, or they are not really separate.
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
    # The old coupling read snapshot["days_back"]. Nothing may resurrect it.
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

    # Cluster triage: a tier_primary-sourced cluster surfaces above an
    # otherwise-identical tier_3 one; tone plays no role.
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

    # CREDENTIAL SURFACE. This module runs in the process that handles untrusted
    # RSS and web content, so importing it must not pull a module that calls
    # load_dotenv -- which would copy every project secret, the two MODEL keys
    # included, into exactly that process. It did, for months, through a
    # re-export in gdelt.py: documented in three places and asserted in none.
    #
    # A SUBPROCESS is required. In this interpreter something else has usually
    # imported gdelt already, so an in-process check passes while proving
    # nothing about a fresh one.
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
