"""Builds the benchmark each level is judged against.

Fetch deep, store shallow: long history is fetched, reduced to a few numbers
(e.g. quantile breakpoints) and discarded. Refreshed by hand and rarely, so
"elevated" means the same thing week to week.

HOW A REFRESH FLOWS
  1. load_benchmark_config()  read benchmarks.yaml.
  2. build_benchmark_cache()  per measure, by kind:
       target / neutral / threshold  the configured value; no fetch.
       published   latest non-future value of a reference series.
       percentile  quantile breakpoints over the stated window.
       rolling     trailing mean over the window.
       none        recorded, so levels.py can say "no benchmark".
  3. save_benchmark_cache()   stamped BENCHMARK_VERSION.

CBO's NROU and GDPPOT are projections to 2036; _latest_non_future() stops a
level being compared with a future year.
"""

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = PROJECT_ROOT / "news" / "config" / "benchmarks.yaml"
CACHE_PATH = PROJECT_ROOT / "data" / "benchmark_cache.json"

# Bump when the cache's shape changes (a mismatch means refresh).
BENCHMARK_VERSION = 4

# Deciles plus the tails.
QUANTILES = [0.0, 0.01, 0.05, 0.10, 0.20, 0.30, 0.40, 0.50,
             0.60, 0.70, 0.80, 0.90, 0.95, 0.99, 1.0]

VALID_KINDS = {"target", "neutral", "published", "threshold", "percentile", "rolling", "none"}

# Which words each kind can support. `external` (a target, r*, a definitional
# line) can support a verdict ("around full employment"); `distributional` (the
# series' own history) only a position ("high by its own history").
KIND_REFERENCE = {
    "target": "external",
    "neutral": "external",
    "published": "external",
    "threshold": "external",
    "percentile": "distributional",
    "rolling": "distributional",
    "none": "silent",          # no position word
}

# Below this share of the requested window, flag `window_short`.
SHORT_WINDOW_RATIO = 0.8


def load_benchmark_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _latest_non_future(history: list, as_of: date) -> list | None:
    """The last [date, value] row not dated after `as_of` (skips projections)."""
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
    """YoY percent growth, matching each row to the one nearest a year earlier."""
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
        # Skip if the nearest point is more than a quarter off a year.
        if prior and prior[1] and abs((prior[0] - target).days) <= 92:
            out.append([d.isoformat(), (v / prior[1] - 1.0) * 100.0])
    return out


def compute_quantiles(values: list[float], quantiles: list[float] = QUANTILES) -> dict:
    """Linear-interpolated quantile breakpoints."""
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


def value_at_percentile(pct: float, quantiles: dict) -> float | None:
    """The value at percentile `pct` (inverse of percentile_of), so distances
    to a band edge can be given in the measure's own units."""
    if pct is None or not quantiles:
        return None
    pts = sorted((float(q) * 100.0, v) for q, v in quantiles.items())
    if pct <= pts[0][0]:
        return pts[0][1]
    if pct >= pts[-1][0]:
        return pts[-1][1]
    for (p_lo, v_lo), (p_hi, v_hi) in zip(pts, pts[1:]):
        if p_lo <= pct <= p_hi:
            if p_hi == p_lo:
                return v_lo
            return v_lo + (v_hi - v_lo) * (pct - p_lo) / (p_hi - p_lo)
    return None


def percentile_of(value: float, quantiles: dict) -> float | None:
    """Where `value` sits (0-100) on the cached breakpoints."""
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
    """Every configured benchmark as cacheable numbers. `fetch_history` is
    injected for offline tests; a failing measure is recorded, not fatal."""
    config = config if config is not None else load_benchmark_config()
    as_of = as_of or date.today()
    if fetch_history is None:
        fetch_history = _fred_fetch_history

    # Derived measures go through the same path.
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
        # Copied onto the cache so levels.py needs only the cache.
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
                # FRED by default; `source_module` routes r* to published.py.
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

            elif kind in ("percentile", "rolling"):
                years = bench.get("window_years")
                if not years:
                    # A percentile must state its window.
                    raise ValueError(f"{kind} benchmark requires `window_years`")
                start = date(as_of.year - int(years), as_of.month, 1).isoformat()
                hist = fetch_history(mid, start)
                rows = [r for r in hist
                        if r and r[1] is not None and str(r[0])[:10] <= as_of.isoformat()]
                # Excluded years (e.g. 2020-21) are recorded and shown.
                excl = bench.get("exclude") or []
                if excl:
                    excl_years = {int(y) for y in excl}
                    kept = [r for r in rows if int(str(r[0])[:4]) not in excl_years]
                    if not kept:
                        raise ValueError(f"exclude {sorted(excl_years)} removed every observation")
                    entry["exclude_years"] = sorted(excl_years)
                    entry["n_excluded"] = len(rows) - len(kept)
                    rows = kept
                if len(rows) < 30:
                    raise ValueError(
                        f"only {len(rows)} observations in a {years}y window -- too few for a {kind}")
                entry["window_years"] = int(years)
                entry["window_start"] = str(rows[0][0])[:10]
                entry["window_end"] = str(rows[-1][0])[:10]
                entry["n_observations"] = len(rows)
                values = [float(r[1]) for r in rows]
                if kind == "percentile":
                    entry["quantiles"] = compute_quantiles(values)
                else:
                    # A trailing mean, not an HP filter, whose latest value is
                    # revised every time the data extends.
                    if not bench.get("units"):
                        raise ValueError("rolling benchmark needs `units` for its distance ladder")
                    entry["value"] = sum(values) / len(values)

                # Flag a source holding much less history than asked for.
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


# Benchmark refs served by published.py; an unknown ref raises.
PUBLISHED_REFS = {"HLW_RSTAR": "hlw_rstar"}


def _published_fetch_history(ref: str) -> list[list]:
    """History for a published-estimate benchmark (imported lazily)."""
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
    """Live FRED fetch (imported lazily)."""
    from news.sources.fred import _get_client, _series_history

    client = _get_client()
    # No start date: full history.
    series = client.get_series(series_id, observation_start=start) if start \
        else client.get_series(series_id)
    return _series_history(series)


def carry_prior_vintages(built: dict, path: Path = CACHE_PATH) -> dict:
    """Copy the old cache's published values in as `prior_value` /
    `prior_value_date`, so a revised estimate (e.g. a new r* vintage) is not
    mistaken for an economic change."""
    if not path.exists():
        return built
    try:
        with open(path, "r", encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, json.JSONDecodeError):
        # An unreadable old cache must not block a rebuild.
        return built
    prev = old.get("measures") or {}
    for mid, entry in (built.get("measures") or {}).items():
        if entry.get("kind") != "published":
            continue
        was = prev.get(mid) or {}
        if was.get("kind") != "published" or was.get("value") is None:
            continue
        entry["prior_value"] = was["value"]
        entry["prior_value_date"] = was.get("value_date")
    return built


def save_benchmark_cache(cache: dict, path: Path = CACHE_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2)
    return path


def load_benchmark_cache(path: Path = CACHE_PATH,
                         config_version: int | None = None) -> dict:
    """Read the cache, refusing a version mismatch."""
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
    # Also refuse a cache built from an older benchmarks.yaml.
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
    """Offline, with hand-built series."""
    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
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

    # A source with far less history than asked for.
    hist_3y = [[f"2023-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}", float(i)] for i in range(40)] + \
              [[f"{2024 + i // 12}-{i % 12 + 1:02d}-15", float(i)] for i in range(30)]
    fake_cfg["measures"]["SHORT"] = {"benchmark": {"kind": "percentile", "window_years": 25}}
    # Rolling mean over 0..N, whose mean is exact.
    fake_cfg["measures"]["ROLL"] = {"benchmark": {
        "kind": "rolling", "window_years": 25, "units": "pp_utilisation",
        "source": "its own trailing mean"}}
    fake_cfg["measures"]["ROLL_NOUNITS"] = {"benchmark": {
        "kind": "rolling", "window_years": 25, "source": "x"}}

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
    # Every measurement key is copied onto the cache.
    _check(m["NIL"].get("also_changes") == [{"from": "changes.12m.abs", "label": "12-month"}],
           "every measurement key reaches the cache, `also_changes` included",
           f"got {m['NIL'].get('also_changes')}")
    _check(m["PUB"]["value"] == 4.1 and m["PUB"]["value_date"] == "2025-01-01",
           "a published benchmark resolves to the latest NON-FUTURE observation",
           f"got {m['PUB']}")
    # Rolling: the window mean, with `value` and `units`.
    _roll_rows = [r for r in hist_25y if str(r[0])[:10] <= "2026-08-07"]
    _expect = sum(float(r[1]) for r in _roll_rows) / len(_roll_rows)
    _check(abs(m["ROLL"]["value"] - _expect) < 1e-9,
           "a rolling benchmark resolves to the mean of its retained window",
           f"got {m['ROLL'].get('value')}, expected {_expect}")
    _check(m["ROLL"].get("units") == "pp_utilisation" and bool(m["ROLL"].get("n_observations")),
           "...and carries units plus the window it was cut from", f"got {m['ROLL']}")
    _check("quantiles" not in m["ROLL"],
           "a rolling benchmark stores no quantiles -- it is a value, not a rank")
    _check("error" in m["ROLL_NOUNITS"],
           "a rolling benchmark without `units` REFUSES -- the distance ladder is "
           "keyed on them, and `index` would silently accept it",
           f"got {m['ROLL_NOUNITS']}")
    _check("quantiles" in m["PCT"] and "window_start" in m["PCT"] and m["PCT"]["window_years"] == 25,
           "a percentile benchmark caches breakpoints AND states its window", f"got {m['PCT']}")
    # No history in the cache.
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
                      if (s.get("benchmark") or {}).get("kind") in ("percentile", "rolling")
                      and not (s.get("benchmark") or {}).get("window_years")]
    _check(not missing_window,
           "every percentile/rolling benchmark in the real config states its window",
           f"got {missing_window}")
    unsourced = [mid for mid, s in real["measures"].items()
                 if (s.get("benchmark") or {}).get("kind") in ("target", "neutral", "published", "rolling")
                 and not (s.get("benchmark") or {}).get("source")]
    _check(not unsourced,
           "every target/neutral/published/rolling benchmark NAMES its source", f"got {unsourced}")
    # Rolling benchmarks must state units.
    unitless = [mid for mid, s in real["measures"].items()
                if (s.get("benchmark") or {}).get("kind") == "rolling"
                and not (s.get("benchmark") or {}).get("units")]
    _check(not unitless, "every rolling benchmark declares its distance units",
           f"got {unitless}")

    print(f"\n[benchmarks self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    if "--refresh" in sys.argv:
        built = build_benchmark_cache()
        # Before overwriting, which would lose the previous values.
        built = carry_prior_vintages(built)
        out = save_benchmark_cache(built)
        ok = [m for m, e in built["measures"].items() if "error" not in e]
        bad = {m: e["error"] for m, e in built["measures"].items() if "error" in e}
        print(f"[benchmarks] wrote {out} -- {len(ok)} resolved, {len(bad)} failed")
        for m, err in bad.items():
            print(f"[benchmarks]   {m}: {err}")
        sys.exit(0)

    sys.exit(0 if _run_selftest() else 1)
