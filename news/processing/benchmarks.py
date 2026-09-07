"""What a LEVEL is judged against.

FETCH DEEP, STORE SHALLOW. A percentile since 1971 needs fifty years of history
to compute and the snapshot must carry none of it, so deep history is fetched
here, reduced to a handful of numbers, and DISCARDED. Only the statistic
persists — for a percentile, the quantile breakpoints, which are all `levels.py`
needs to place any future value.

RECOMPUTE INFREQUENTLY, AND THAT IS A FEATURE. These statistics are near-static,
so this runs on its own cadence rather than every run. A benchmark is a ONE-WAY
DOOR: one that drifted weekly would make this week's "elevated" incomparable
with last week's, which is the only reason to have a benchmark at all.

HOW A REFRESH FLOWS
  1. load_benchmark_config()  — read benchmarks.yaml (the versioned surface).
  2. build_benchmark_cache()  — per measure, dispatch on benchmark kind:
       target / neutral / threshold -> no fetch; the value is the config's own.
       published         -> fetch the reference series, take its latest
                            NON-FUTURE observation (see below), optionally
                            transform (yoy_growth).
       percentile        -> fetch full history, compute quantile breakpoints
                            over the stated window, keep ONLY those.
       none              -> recorded explicitly, so levels.py can say "no
                            benchmark" rather than silently omitting the measure.
  3. save_benchmark_cache()   — stamped BENCHMARK_VERSION; invalidates, never
                                migrates (it is regenerable from source).

THE CBO PROJECTION TRAP. NROU and GDPPOT run to 2036 because they are
projections. "The latest observation" would benchmark today's unemployment
against a forecast of 2036. _latest_non_future() is the whole guard, and it is
the single most likely thing to be got wrong here.

Network path (FRED), so this is stage-2 and must never be imported by the
interpreters.
"""

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = PROJECT_ROOT / "news" / "config" / "benchmarks.yaml"
CACHE_PATH = PROJECT_ROOT / "data" / "benchmark_cache.json"

# The cache CONTRACT. Bump when the cached dict's shape changes. INVALIDATES
# rather than migrates -- the cache is regenerable, so a mismatch means refresh,
# not compatibility code. (The Record is the one place that rule inverts.)
BENCHMARK_VERSION = 3

# Quantile breakpoints retained per percentile benchmark: deciles plus the tails.
# Enough to place a level to ~1 percentile by interpolation, small enough that
# the cache stays a few KB.
QUANTILES = [0.0, 0.01, 0.05, 0.10, 0.20, 0.30, 0.40, 0.50,
             0.60, 0.70, 0.80, 0.90, 0.95, 0.99, 1.0]

VALID_KINDS = {"target", "neutral", "published", "threshold", "percentile", "none"}

# Below this share of the requested window a percentile is flagged
# `window_short`. Not an error -- a shorter percentile is still a fact -- but a
# DIFFERENT fact from the one config asked for, so it must not pass silently.
SHORT_WINDOW_RATIO = 0.8


def load_benchmark_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _latest_non_future(history: list, as_of: date) -> list | None:
    """The last [date, value] row not dated after `as_of`.

    CBO's NROU and GDPPOT publish projections years ahead, so taking the last row
    outright compares today against a forecast a decade out. Every `published`
    benchmark goes through here; none may bypass it.
    """
    best = None
    for row in history:
        try:
            d = date.fromisoformat(str(row[0])[:10])
        except (ValueError, IndexError, TypeError):
            continue
        if d <= as_of and (best is None or d > best[0]):
            best = (d, row)
    return list(best[1]) if best else None


def _yoy_growth(history: list) -> list:
    """Convert a level series to YoY percent growth. Matches each row to the
    observation closest to one year earlier, so it works on quarterly and
    monthly series alike without assuming a fixed row spacing."""
    parsed = []
    for row in history:
        try:
            parsed.append((date.fromisoformat(str(row[0])[:10]), float(row[1])))
        except (ValueError, IndexError, TypeError):
            continue
    parsed.sort()
    out = []
    for i, (d, v) in enumerate(parsed):
        target = d - timedelta(days=365)
        prior = None
        for pd_, pv in parsed[:i]:
            if prior is None or abs((pd_ - target).days) < abs((prior[0] - target).days):
                prior = (pd_, pv)
        # Reject a match more than a quarter from the one-year mark: early in a
        # series the nearest prior point can be years off, and a "YoY" computed
        # against it is silently wrong.
        if prior and prior[1] and abs((prior[0] - target).days) <= 92:
            out.append([d.isoformat(), (v / prior[1] - 1.0) * 100.0])
    return out


def compute_quantiles(values: list[float], quantiles: list[float] = QUANTILES) -> dict:
    """Linear-interpolated quantile breakpoints. Pure and numpy-free, so the
    cache can be rebuilt anywhere."""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return {}
    out = {}
    for q in quantiles:
        pos = q * (len(vals) - 1)
        lo = int(pos)
        hi = min(lo + 1, len(vals) - 1)
        frac = pos - lo
        out[f"{q:.2f}"] = vals[lo] + (vals[hi] - vals[lo]) * frac
    return out


def percentile_of(value: float, quantiles: dict) -> float | None:
    """Where `value` sits in a cached quantile ladder, 0-100, interpolated
    between breakpoints -- the reason the deep history can be thrown away."""
    if value is None or not quantiles:
        return None
    pts = sorted((float(q), v) for q, v in quantiles.items())
    if value <= pts[0][1]:
        return 0.0
    if value >= pts[-1][1]:
        return 100.0
    for (q_lo, v_lo), (q_hi, v_hi) in zip(pts, pts[1:]):
        if v_lo <= value <= v_hi:
            if v_hi == v_lo:
                return q_lo * 100.0
            frac = (value - v_lo) / (v_hi - v_lo)
            return (q_lo + (q_hi - q_lo) * frac) * 100.0
    return None


def build_benchmark_cache(
    config: dict | None = None,
    fetch_history=None,
    as_of: date | None = None,
) -> dict:
    """Resolve every configured benchmark into cacheable numbers.

    fetch_history(series_id, start_date) -> [[iso_date, value], ...], injected so
    the module is testable offline. A per-measure failure is recorded on that
    measure and is NOT fatal: one unavailable series must not cost the rest.
    """
    config = config if config is not None else load_benchmark_config()
    as_of = as_of or date.today()
    if fetch_history is None:
        fetch_history = _fred_fetch_history

    # Derived measures are benchmarked exactly like fetched ones, merged in here
    # rather than handled separately: no second code path to drift, and no
    # derived measure can quietly skip the benchmark layer.
    specs = dict(config.get("measures") or {})
    if config.get("_include_derived", True):
        try:
            from news.processing.levels import load_derived_config
            for mid, dspec in (load_derived_config().get("measures") or {}).items():
                specs.setdefault(mid, dspec)
        except Exception as exc:  # noqa: BLE001 - a missing derived config is not fatal
            print(f"[benchmarks] derived config unavailable: {type(exc).__name__}: {exc}")

    measures = {}
    for mid, spec in specs.items():
        bench = spec.get("benchmark") or {"kind": "none"}
        kind = bench.get("kind", "none")
        entry = {"kind": kind}
        # Which number is the level, and how to describe its change. Carried on
        # the cache so levels.py needs only the cache -- not the config too.
        # `change_from` names the horizon and `change_label` renders it; a third
        # field for the same fact was unread and, on the CPI rows, disagreed.
        for k in ("level_from", "level_units", "change_from", "change_units",
                  "change_label", "vocab_theme", "axis", "also_changes"):
            if spec.get(k):
                entry[k] = spec[k]
        for k in ("units", "source", "note"):
            if bench.get(k):
                entry[k] = bench[k]

        try:
            if kind not in VALID_KINDS:
                raise ValueError(f"unknown benchmark kind {kind!r}; expected one of {sorted(VALID_KINDS)}")

            if kind in ("target", "neutral", "threshold"):
                if bench.get("value") is None:
                    raise ValueError(f"{kind} benchmark needs a `value`")
                entry["value"] = float(bench["value"])

            elif kind == "published":
                ref = bench.get("ref")
                if not ref:
                    raise ValueError("published benchmark needs a `ref`")
                entry["ref"] = ref
                # Most references are FRED series; r* is not, and comes from the
                # published-estimates module. Routed by an explicit
                # `source_module` rather than guessed from the ref name, so a
                # typo fails loudly instead of falling through to an empty
                # FRED lookup.
                if bench.get("source_module") == "published":
                    hist = _published_fetch_history(ref)
                else:
                    hist = fetch_history(ref, None)
                if bench.get("transform") == "yoy_growth":
                    hist = _yoy_growth(hist)
                    entry["ref_transform"] = "yoy_growth"
                latest = _latest_non_future(hist, as_of)
                if latest is None:
                    raise ValueError(f"no observation for {ref} at or before {as_of}")
                entry["value"] = float(latest[1])
                entry["value_date"] = latest[0]

            elif kind == "percentile":
                years = bench.get("window_years")
                if not years:
                    # No silent default: a percentile without a stated window is
                    # an unfalsifiable claim.
                    raise ValueError("percentile benchmark requires `window_years`")
                start = date(as_of.year - int(years), as_of.month, 1).isoformat()
                hist = fetch_history(mid, start)
                rows = [r for r in hist
                        if r and r[1] is not None and str(r[0])[:10] <= as_of.isoformat()]
                if len(rows) < 30:
                    raise ValueError(
                        f"only {len(rows)} observations in a {years}y window -- too few for a percentile")
                entry["window_years"] = int(years)
                entry["window_start"] = str(rows[0][0])[:10]
                entry["window_end"] = str(rows[-1][0])[:10]
                entry["n_observations"] = len(rows)
                entry["quantiles"] = compute_quantiles([float(r[1]) for r in rows])

                # ASKING FOR 25 YEARS AND GETTING 3 IS NOT THE SAME BENCHMARK.
                # The percentile still computes and still reads as authoritative
                # while meaning something else entirely, so flag it -- the same
                # discipline as extended_history's truncation.
                actual = (date.fromisoformat(entry["window_end"])
                          - date.fromisoformat(entry["window_start"])).days / 365.25
                entry["window_years_actual"] = round(actual, 1)
                if actual < int(years) * SHORT_WINDOW_RATIO:
                    entry["window_short"] = True
                    entry["window_short_note"] = (
                        f"Requested {years}y; the source holds only "
                        f"{actual:.1f}y (from {entry['window_start']}). This percentile "
                        f"is against that shorter period and must be described as such.")

        except Exception as exc:  # noqa: BLE001 - one bad reference must not sink the rest
            entry["error"] = f"{type(exc).__name__}: {exc}"

        measures[mid] = entry

    return {
        "benchmark_version": BENCHMARK_VERSION,
        "config_version": config.get("version"),
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "as_of": as_of.isoformat(),
        "measures": measures,
    }


# Benchmark refs coming from published.py rather than FRED. An explicit map, so
# an unknown ref raises instead of resolving to nothing -- a benchmark that
# quietly fails leaves the measure reporting a level with no reference.
PUBLISHED_REFS = {"HLW_RSTAR": "hlw_rstar"}


def _published_fetch_history(ref: str) -> list[list]:
    """Resolve a benchmark reference from the published-estimates module.
    Imported lazily so the pure functions here stay importable without the
    network stack."""
    from news.sources.published import fetch_published

    sid = PUBLISHED_REFS.get(ref)
    if sid is None:
        raise ValueError(
            f"unknown published ref {ref!r}; known: {sorted(PUBLISHED_REFS)}")
    res = fetch_published([sid]).get(sid) or {}
    if res.get("error"):
        raise RuntimeError(f"{ref}: {res['error']}")
    hist = res.get("history")
    if not hist:
        raise RuntimeError(f"{ref}: source returned no history")
    return hist


def _fred_fetch_history(series_id: str, start: str | None) -> list[list]:
    """Live FRED fetch. Imported lazily so the pure functions above stay
    importable (and testable) without the stage-2 stack present."""
    from news.sources.fred import _get_client, _series_history

    client = _get_client()
    # No observation_start means FULL history -- the point of this module. It is
    # discarded before anything is written to disk.
    series = client.get_series(series_id, observation_start=start) if start \
        else client.get_series(series_id)
    return _series_history(series)


def save_benchmark_cache(cache: dict, path: Path = CACHE_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2)
    return path


def load_benchmark_cache(path: Path = CACHE_PATH,
                         config_version: int | None = None) -> dict:
    """Read the cache, REFUSING a version mismatch -- the same posture as
    load_snapshot. A benchmark cache written by different code is not something
    to interpret leniently: it silently changes what "elevated" means."""
    if not path.exists():
        raise FileNotFoundError(
            f"No benchmark cache at {path}. Build one with "
            f"`python -m news.processing.benchmarks --refresh`.")
    with open(path, "r", encoding="utf-8") as f:
        cache = json.load(f)
    found = cache.get("benchmark_version")
    if found != BENCHMARK_VERSION:
        raise RuntimeError(
            f"benchmark cache is version {found}, but this code expects "
            f"{BENCHMARK_VERSION}. The cache is regenerable and is NOT migrated -- "
            f"rebuild it with `python -m news.processing.benchmarks --refresh`.")
    # The CONFIG version is the other half: changing a benchmark in the yaml
    # without rebuilding leaves the old one in force, silently.
    want_config = (load_benchmark_config().get("version")
                   if config_version is None else config_version)
    got_config = cache.get("config_version")
    if want_config is not None and got_config != want_config:
        raise RuntimeError(
            f"benchmark cache was built from benchmarks.yaml v{got_config}, but "
            f"the file is now v{want_config}. Rebuild it with "
            f"`python -m news.processing.benchmarks --refresh`.")
    return cache


def _run_selftest() -> bool:
    """Offline self-test (python -m news.processing.benchmarks). No network:
    fetch_history is stubbed with series whose answers are known by hand."""
    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= ok
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    # --- quantiles round-trip ---
    vals = [float(i) for i in range(101)]          # 0..100, so percentile == value
    q = compute_quantiles(vals)
    _check(abs(percentile_of(50.0, q) - 50.0) < 1.0,
           "percentile_of inverts compute_quantiles on a uniform series",
           f"got {percentile_of(50.0, q)}")
    _check(percentile_of(-5.0, q) == 0.0 and percentile_of(999.0, q) == 100.0,
           "values outside the cached range clamp to 0/100 rather than extrapolating")
    _check(compute_quantiles([]) == {} and percentile_of(1.0, {}) is None,
           "empty inputs return empty, not an exception")

    # --- the CBO projection trap ---
    proj = [["2024-01-01", 4.0], ["2025-01-01", 4.1], ["2036-10-01", 4.4]]
    _check(_latest_non_future(proj, date(2026, 8, 7)) == ["2025-01-01", 4.1],
           "a projection dated in the FUTURE is never taken as the benchmark",
           f"got {_latest_non_future(proj, date(2026, 8, 7))}")

    # --- yoy_growth ---
    lvl = [[f"{y}-01-01", 100.0 * (1.02 ** i)] for i, y in enumerate(range(2020, 2027))]
    g = _yoy_growth(lvl)
    _check(g and all(abs(v - 2.0) < 0.01 for _, v in g),
           "yoy_growth on a 2%/yr series returns ~2.0 throughout", f"got {g}")
    _check(len(g) == len(lvl) - 1,
           "the first row has no prior year and is dropped, not faked", f"got {len(g)}")

    # --- build, per kind ---
    hist_25y = [[f"{2001 + i // 12}-{i % 12 + 1:02d}-01", float(i)] for i in range(300)]
    fake_cfg = {
        "version": 1,
        "measures": {
            "TGT": {"benchmark": {"kind": "target", "value": 2.0, "source": "a target"}},
            "NEU": {"benchmark": {"kind": "neutral", "value": 0.0, "source": "constructed zero"}},
            "PUB": {"benchmark": {"kind": "published", "ref": "REF", "source": "someone else"}},
            "PCT": {"benchmark": {"kind": "percentile", "window_years": 25}},
            "NIL": {"benchmark": {"kind": "none"},
                    "level_from": "latest_value", "change_from": "changes.3m.abs",
                    "also_changes": [{"from": "changes.12m.abs", "label": "12-month"}]},
            "BAD": {"benchmark": {"kind": "percentile"}},          # no window_years
            "MISS": {"benchmark": {"kind": "published", "ref": "GONE"}},
        },
    }

    # A source that holds far less history than the config asks for -- FRED
    # serves only a rolling ~3y of the ICE BofA OAS series.
    hist_3y = [[f"2023-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}", float(i)] for i in range(40)] + \
              [[f"{2024 + i // 12}-{i % 12 + 1:02d}-15", float(i)] for i in range(30)]
    fake_cfg["measures"]["SHORT"] = {"benchmark": {"kind": "percentile", "window_years": 25}}

    def fake_fetch(sid, start):
        if sid == "REF":
            return proj
        if sid == "GONE":
            raise RuntimeError("series not found")
        if sid == "SHORT":
            return hist_3y
        return hist_25y

    fake_cfg["_include_derived"] = False
    cache = build_benchmark_cache(fake_cfg, fetch_history=fake_fetch, as_of=date(2026, 8, 7))
    m = cache["measures"]

    _check(cache["benchmark_version"] == BENCHMARK_VERSION, "cache carries its version stamp")
    _check(m["TGT"]["value"] == 2.0 and m["TGT"]["kind"] == "target",
           "a target benchmark needs no fetch and keeps its value")
    _check(not any("change_window" in e for e in m.values()),
           "no measure carries change_window -- change_from names the horizon")
    # THE CACHE IS levels.py's ONLY VIEW OF THE CONFIG, so a measurement key
    # missing from the copy list above is configured, ignored, and silent: the
    # render simply lacks a line nobody notices is absent.
    _check(m["NIL"].get("also_changes") == [{"from": "changes.12m.abs", "label": "12-month"}],
           "every measurement key reaches the cache, `also_changes` included",
           f"got {m['NIL'].get('also_changes')}")
    _check(m["PUB"]["value"] == 4.1 and m["PUB"]["value_date"] == "2025-01-01",
           "a published benchmark resolves to the latest NON-FUTURE observation",
           f"got {m['PUB']}")
    _check("quantiles" in m["PCT"] and "window_start" in m["PCT"] and m["PCT"]["window_years"] == 25,
           "a percentile benchmark caches breakpoints AND states its window", f"got {m['PCT']}")
    # Store shallow: the deep history must not survive into the cache.
    _check("history" not in json.dumps(m["PCT"]) and len(json.dumps(m["PCT"])) < 1200,
           "the deep history is DISCARDED -- only the statistic is cached",
           f"cached {len(json.dumps(m['PCT']))} chars")
    _check(m["NIL"]["kind"] == "none" and "error" not in m["NIL"],
           "`none` is recorded explicitly, so levels.py can say 'no benchmark'")
    _check("error" in m["BAD"] and "window_years" in m["BAD"]["error"],
           "a percentile with no stated window is an ERROR, never a silent default",
           f"got {m['BAD']}")
    _check("error" in m["MISS"] and m["TGT"].get("error") is None,
           "one unavailable reference fails only its own measure", f"got {m['MISS']}")
    # A source holding less history than requested is a DIFFERENT benchmark, and
    # the percentile still computes -- so the only defence is flagging it.
    _check(m["SHORT"].get("window_short") is True and "quantiles" in m["SHORT"],
           "a window far shorter than requested is FLAGGED, not silently accepted",
           f"got {m['SHORT']}")
    _check("3" in str(m["SHORT"].get("window_years_actual")) and "25" in m["SHORT"]["window_short_note"],
           "...and records both the requested and the realised span",
           f"got {m['SHORT'].get('window_years_actual')}")
    _check(m["PCT"].get("window_short") is not True,
           "a window that IS honoured carries no short flag", f"got {m['PCT']}")

    # --- the real config parses and is internally coherent ---
    real = load_benchmark_config()
    bad_kind = [mid for mid, s in real["measures"].items()
                if (s.get("benchmark") or {}).get("kind") not in VALID_KINDS]
    _check(not bad_kind, "every measure in benchmarks.yaml uses a known kind", f"got {bad_kind}")
    missing_window = [mid for mid, s in real["measures"].items()
                      if (s.get("benchmark") or {}).get("kind") == "percentile"
                      and not (s.get("benchmark") or {}).get("window_years")]
    _check(not missing_window,
           "every percentile benchmark in the real config states its window", f"got {missing_window}")
    unsourced = [mid for mid, s in real["measures"].items()
                 if (s.get("benchmark") or {}).get("kind") in ("target", "neutral", "published")
                 and not (s.get("benchmark") or {}).get("source")]
    _check(not unsourced,
           "every target/neutral/published benchmark NAMES its source", f"got {unsourced}")

    print(f"\n[benchmarks self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    if "--refresh" in sys.argv:
        built = build_benchmark_cache()
        out = save_benchmark_cache(built)
        ok = [m for m, e in built["measures"].items() if "error" not in e]
        bad = {m: e["error"] for m, e in built["measures"].items() if "error" in e}
        print(f"[benchmarks] wrote {out} -- {len(ok)} resolved, {len(bad)} failed")
        for m, err in bad.items():
            print(f"[benchmarks]   {m}: {err}")
        sys.exit(0)

    sys.exit(0 if _run_selftest() else 1)
