"""Economic fundamentals + rates curve + calendar — FRED (fredapi).

Tier-1 retrieval (stage 2), off one free key: scheduled data releases
(CPI/PCE/payrolls/GDP), the rates curve (DGS2/5/10/30, the slope and the term
premium -- here rather than market.py, since yfinance has no clean 2y), and free
consensus substitutes (GDPNow, breakevens) standing in for the paid survey
median. Never call a prior-comparison a "consensus beat."

Calendar: "what just landed" is each series' `last_updated`; "what's due" needs a
raw FRED release-dates call, which fredapi does not wrap -- fetch_release_calendar.

BOTH LEGS ARE TIME-BOUNDED. They are O(N) sequential, and `fredapi` calls
`urlopen(url)` with no timeout, retry or backoff, so a slow upstream bounds
nothing. Two complementary controls, neither sufficient alone: a socket ceiling
that kills one HUNG request, and a leg-level deadline that stops N SLOW ones -- a
read timeout resets per operation and cannot bound a trickle.

EVERY series retains raw `history`, not just the daily ones. Retrieval preserves
and interpretation decides, so the window is fixed here (per frequency) and the
analysis window is stage 3's call via `extended_history` -- a monthly series with
no history leaves a desk with only what it has memorised.

Pure transforms are fixture-tested (`python -m news.sources.fred`); the live pull
is `python -m news.sources.fred --live`. `FRED_API_KEY` is read from the
environment and passed only to the client, never logged.
"""

import json
import os
import socket
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests
import yaml
from dotenv import load_dotenv
from fredapi import Fred

from news.redaction import redact
from news.sources.market import _as_of, compute_horizon_ladder

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SERIES_PATH = PROJECT_ROOT / "news" / "config" / "fred_series.yaml"
CALENDAR_CACHE_PATH = PROJECT_ROOT / "data" / "release_calendar_cache.json"
FRED_API_BASE = "https://api.stlouisfed.org/fred"

load_dotenv(PROJECT_ROOT / ".env")

# Fallback window for a series declaring no `freq`, and the floor the daily and
# weekly frequencies use: a YoY comparison on monthly data plus ~2y of
# daily-series context, without pulling FRED's full multi-decade history.
DEFAULT_LOOKBACK_DAYS = 800

# How much raw history to RETAIN per series, sized in OBSERVATIONS rather than
# calendar time: `extended_history` answers a PATH question -- steady drift or
# spike-and-revert, and when did it turn -- and below ~12 points it only restates
# the anchor ladder. One flat day count gives a daily series ~450 points and a
# quarterly one 9, which is why this is keyed on frequency. The two long windows
# are deliberate opposite calls on 2020: harmful for weekly claims, necessary for
# quarterly levels. See DEVLOG 2026-09-07.
HISTORY_WINDOW_DAYS = {
    "daily": 800,       # ~450 business-day observations
    "weekly": 800,      # ~114
    "monthly": 1460,    # ~48, reaching late 2022 -- inside the current regime
    "quarterly": 3650,  # ~40; nine quarters is not a history
}

# Median observation gap each `freq` claims, for the check below. Deliberately
# loose: the job is catching a series declared monthly that prints weekly, not
# policing month lengths or holiday closures.
EXPECTED_SPACING_DAYS = {"daily": 1, "weekly": 7, "monthly": 30, "quarterly": 91}

TRANSFORMS = {"release_stats", "ladder", "rate_stats"}

# Wall clock for a whole leg, sized with headroom over a healthy run rather than
# to the last measurement: the guard is for an upstream having a bad day, and one
# pinned to a good day aborts the Friday run. Measurements: DEVLOG 2026-08-10.
SNAPSHOT_BUDGET_SECONDS = 240.0
CALENDAR_BUDGET_SECONDS = 60.0

# Ceiling on ONE socket operation, for fredapi's un-timeouted urlopen. Global
# while set, so it is installed and restored around the FRED calls only and never
# left on for yfinance or BigQuery. Bounds a hang, NOT the leg -- it restarts on
# every operation, which is why the deadline above also exists.
FRED_SOCKET_TIMEOUT = 20.0

# Marks a series the budget stopped us reaching. It rides the SAME `error` key a
# genuine failure uses: a measure that silently vanishes looks identical to one
# that never had a level.
SKIPPED_MARKER = "BudgetExhausted"


@contextmanager
def _socket_timeout(seconds: float):
    """Install a process-global default socket timeout and restore it. Scoped
    tightly because it is the only lever on `fredapi`, and leaving it set would
    silently retimeout every other network client in the process."""
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(seconds)
    try:
        yield
    finally:
        socket.setdefaulttimeout(previous)


def count_skipped_series(snapshot: dict | None) -> int:
    """How many series the budget skipped. Counted from the entries rather than
    returned out-of-band, so it stays true for a snapshot reloaded from disk."""
    if not snapshot:
        return 0
    return sum(
        1
        for entries in snapshot.values()
        if isinstance(entries, list)
        for e in entries
        if str(e.get("error", "")).startswith(SKIPPED_MARKER)
    )


def load_series_config(path: Path = SERIES_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def compute_release_stats(series: pd.Series) -> dict:
    """Pure transform for scheduled data: latest print + prior + period-over-
    period change + YoY. YoY uses an as-of lookup ~365d back so it lands on the
    same month a year earlier regardless of exact release dating. Missing
    comparisons resolve to None rather than raising."""
    series = series.dropna()
    if series.empty:
        return {"latest_value": None, "latest_date": None,
                "prior_value": None, "change": None, "yoy": None}
    if series.index.tz is not None:
        series = series.tz_localize(None)
    series = series.sort_index()

    latest_date = series.index[-1].date()
    latest_value = float(series.iloc[-1])
    out = {
        "latest_value": latest_value,
        "latest_date": latest_date.isoformat(),
        "prior_value": None,
        "change": None,
        "yoy": None,
    }

    if len(series) >= 2:
        prior_value = float(series.iloc[-2])
        out["prior_value"] = prior_value
        out["prior_date"] = series.index[-2].date().isoformat()
        if prior_value != 0:
            out["change"] = {
                "abs": latest_value - prior_value,
                "pct": (latest_value - prior_value) / prior_value * 100.0,
            }

    yoy_date, yoy_value = _as_of(series, latest_date - timedelta(days=365))
    if yoy_value is not None and yoy_value != 0 and yoy_date != latest_date:
        out["yoy"] = {
            "from_date": yoy_date.isoformat(),
            "from_value": yoy_value,
            "abs": latest_value - yoy_value,
            "pct": (latest_value - yoy_value) / yoy_value * 100.0,
        }
    return out


def compute_rate_stats(series: pd.Series) -> dict:
    """Pure transform for a series that IS ALREADY A RATE.

    WHY THIS EXISTS. `release_stats` computes percent changes off a LEVEL, so
    feeding it a rate yields the percent change of a percentage -- "core
    inflation rose 12%" when the rate went 2.5 to 2.8. The publisher already
    differenced; the only honest change is the change IN THE RATE, in points.

    So no `change.pct`, deliberately: every change is absolute, and the horizons
    are named rather than implied.

    `mean_3m` serves the 1-month annualised family, far too noisy to read as a
    single print. Which number is THE level stays in benchmarks.yaml's
    `level_from`, exactly as for an index series -- one mechanism, not two.
    """
    series = series.dropna()
    if series.empty:
        return {"latest_value": None, "latest_date": None, "mean_3m": None,
                "changes": {}}
    if series.index.tz is not None:
        series = series.tz_localize(None)
    series = series.sort_index()

    latest_date = series.index[-1].date()
    latest_value = float(series.iloc[-1])

    out = {
        "latest_value": latest_value,
        "latest_date": latest_date.isoformat(),
        # Last three OBSERVATIONS, not a 90-day window: these are monthly, and a
        # window silently returns two points when a release is late.
        "mean_3m": float(series.iloc[-3:].mean()) if len(series) >= 3 else None,
        "changes": {},
    }
    for label, days in (("1m", 30), ("3m", 91), ("6m", 182), ("12m", 365)):
        prior_date, prior = _as_of(series, latest_date - timedelta(days=days))
        if prior is not None:
            # `abs` only -- a `pct` here reintroduces the percent-of-a-percent
            # this transform exists to prevent.
            entry = {"abs": latest_value - float(prior), "from_value": float(prior)}
            # MEAN-TO-MEAN, for a row whose LEVEL is smoothed. A measure reading
            # `mean_3m` as its level and `changes.3m.abs` as its change differences
            # two RAW prints, so the change line reintroduces exactly the noise the
            # level suppresses -- and only one of the two is labelled smoothed.
            # Measured on median CPI, this is materially quieter: sd 0.375 against
            # 0.604, median |change| 0.378 against 0.617.
            if out["mean_3m"] is not None:
                window = series.loc[:pd.Timestamp(prior_date)]
                if len(window) >= 3:
                    entry["mean_abs"] = out["mean_3m"] - float(window.iloc[-3:].mean())
                    entry["from_mean_3m"] = float(window.iloc[-3:].mean())
            out["changes"][label] = entry
    return out


def _apply_transform(series: pd.Series, transform: str) -> dict:
    if transform == "ladder":
        return compute_horizon_ladder(series)
    if transform == "rate_stats":
        return compute_rate_stats(series)
    return compute_release_stats(series)


def _series_history(series: pd.Series) -> list[list]:
    """Raw [[iso_date, float_value], ...], mirroring market.py's `history` shape.
    Values are cast to float or run.py's `default=str` serializer stringifies the
    numpy ones. Retained on EVERY series so a later consumer can compute any
    window -- retrieval preserves, interpretation decides."""
    series = series.dropna()
    if series.index.tz is not None:
        series = series.tz_localize(None)
    series = series.sort_index()
    return [[ts.date().isoformat(), float(v)] for ts, v in series.items()]


FREQ_MISMATCH_KEY = "freq_mismatch"


def _history_window_days(spec: dict) -> int:
    """Retained-history window for one series. An unannotated or unrecognised
    `freq` degrades to DEFAULT_LOOKBACK_DAYS rather than failing -- adding a
    series must not require touching this module."""
    return HISTORY_WINDOW_DAYS.get(spec.get("freq"), DEFAULT_LOOKBACK_DAYS)


def _median_spacing_days(history: list[list]) -> float | None:
    """Median gap between consecutive observations, or None below three points.
    The MEDIAN, not the mean: one long holiday gap or a suspended series must not
    reclassify a daily series as weekly."""
    if not history or len(history) < 3:
        return None
    days = [
        (date.fromisoformat(history[i + 1][0]) - date.fromisoformat(history[i][0])).days
        for i in range(len(history) - 1)
    ]
    days.sort()
    mid = len(days) // 2
    return float(days[mid]) if len(days) % 2 else (days[mid - 1] + days[mid]) / 2.0


def check_freq_spacing(freq: str | None, history: list[list]) -> str | None:
    """A message when observed spacing contradicts the DECLARED `freq`, else None.

    A frequency in config is a claim, and this is the class of error that
    produced the gap this window sizing exists to close: six series carrying
    `transform: ladder` print weekly, so a frequency inferred from the transform
    was wrong for all six. Tolerance is wide on purpose -- the target is
    monthly-declared-but-weekly, not month lengths.

    A WARNING, never fatal: a publisher changing cadence must not kill a run.
    """
    expected = EXPECTED_SPACING_DAYS.get(freq or "")
    if expected is None:
        return None
    observed = _median_spacing_days(history)
    if observed is None:
        return None
    if abs(observed - expected) <= max(2.0, expected * 0.45):
        return None
    return (f"declares freq {freq!r} (~{expected}d between observations) but "
            f"prints every ~{observed:.0f}d")


def count_freq_mismatches(snapshot: dict | None) -> int:
    """How many series contradicted their declared `freq`. Counted from the
    entries, like count_skipped_series, so it stays true off disk."""
    if not snapshot:
        return 0
    return sum(
        1
        for entries in snapshot.values()
        if isinstance(entries, list)
        for e in entries
        if e.get(FREQ_MISMATCH_KEY)
    )


def _get_client() -> Fred:
    key = os.environ.get("FRED_API_KEY")
    if not key:
        raise RuntimeError(
            "FRED_API_KEY is not set -- add it to .env before querying FRED."
        )
    return Fred(api_key=key)


def fetch_fred_snapshot(
    config: dict | None = None,
    lookback_days: int | None = None,
    include_history: bool = True,
    budget_seconds: float = SNAPSHOT_BUDGET_SECONDS,
) -> dict:
    """Live fetch -> {group: [per-series entry]}. Each entry carries its config
    metadata, the transform's output, `last_updated` -- the "what just landed"
    signal -- and raw `history`. A per-series failure is captured with an "error"
    marker, not fatal.

    The fetch window is PER SERIES, from its declared `freq`, so the retained
    history is sized in observations rather than calendar days. `lookback_days`
    overrides it for every series; it exists for tests and for a one-off pull,
    and is not what a run uses.

    Every entry carries history because the analysis window is stage 3's call:
    only `ladder` series used to keep it, which left the macro series a growth or
    labour desk most wants to look back on unable to look back at all.

    Bounded by `budget_seconds` of wall clock. Once spent, remaining series get a
    SKIPPED_MARKER error entry instead of a request, so the leg returns partial
    data that says what is missing and why: a hiccup two-thirds through should
    not discard the two-thirds that arrived.
    """
    if config is None:
        config = load_series_config()
    client = _get_client()
    today = date.today()
    deadline = time.monotonic() + budget_seconds

    snapshot: dict = {}

    with _socket_timeout(FRED_SOCKET_TIMEOUT):
        for group, series_list in config.items():
            entries = []
            for spec in series_list:
                sid = spec["id"]
                transform = spec.get("transform", "release_stats")
                if time.monotonic() > deadline:
                    entries.append({**spec, "error": (
                        f"{SKIPPED_MARKER}: not fetched -- the FRED leg's "
                        f"{budget_seconds:.0f}s wall-clock budget was spent")})
                    continue
                window = lookback_days or _history_window_days(spec)
                start = (today - timedelta(days=window)).isoformat()
                try:
                    series = client.get_series(sid, observation_start=start)
                    stats = _apply_transform(series, transform)
                    info = client.get_series_info(sid)
                    entry = {
                        **spec,
                        **stats,
                        "last_updated": str(info.get("last_updated")),
                        "units": info.get("units_short") or info.get("units"),
                    }
                    history = _series_history(series)
                    if include_history:
                        entry["history"] = history
                        # What retrieval ASKED FOR, stated rather than inferred.
                        # A consumer cannot recover it from the rows: a monthly
                        # series' first print lands up to a month inside its own
                        # window, so a span-based guess reads as truncated at
                        # exactly the window we retain. See DEVLOG 2026-09-07.
                        entry["history_window_days"] = window
                    # Checked against the FETCHED series, so it holds even when
                    # history is suppressed. FLAG, NEVER DROP: the mismatch rides
                    # the entry rather than a log line nobody reads back.
                    mismatch = check_freq_spacing(spec.get("freq"), history)
                    if mismatch:
                        entry[FREQ_MISMATCH_KEY] = mismatch
                except Exception as exc:  # noqa: BLE001 - keep one bad series non-fatal
                    entry = {**spec, "error": f"{type(exc).__name__}: {exc}"}
                entries.append(entry)
            snapshot[group] = entries

    return snapshot


CALENDAR_CACHE_VERSION = 1

# The series -> release map NEVER expires: CPI belongs to the CPI release
# permanently, so re-deriving it spends a request per series to learn a constant.
# A series absent from the cache is fetched individually, so adding one costs one
# request rather than a rebuild.
#
# Release DATES expire slowly. FRED publishes them ~12 months ahead and the cache
# holds the whole future list, so `next_date` advances out of cache with no
# request. The TTL trades a RESCHEDULED release showing its old date for up to a
# month. Acceptable only because the forward calendar is a watchlist hint -- do
# not reuse this TTL for anything a judgment rests on.
CALENDAR_DATES_TTL_DAYS = 30


def _load_calendar_cache(path: Path) -> dict:
    """Best-effort read. A missing, corrupt or stale-versioned cache is an EMPTY
    cache, never an error -- this file is regenerable from FRED."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(cache, dict) or cache.get("version") != CALENDAR_CACHE_VERSION:
        return {}
    return cache


def _save_calendar_cache(cache: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2)
    tmp.replace(path)  # atomic-ish: a killed run leaves the old cache, not half of one


class FredRequestError(RuntimeError):
    """A raw FRED API call failed, with credentials removed from the message."""


def _keyed_get(url: str, params: dict) -> dict:
    """GET a FRED endpoint whose auth is a QUERY PARAMETER, re-raising scrubbed.

    FRED offers no header auth, so `api_key` is necessarily in the URL -- and
    `requests` embeds the full URL in connection and timeout exceptions, which
    `run.py` prints and `_safe_call` writes into the saved snapshot. Scrubbing
    HERE, at the only place the key meets a URL, is what makes that structural
    instead of something every future caller has to remember.

    The raise happens OUTSIDE the except block on purpose. `raise ... from None`
    only suppresses the chain's DISPLAY -- `__context__` still holds the original
    exception, whose message carries the unredacted URL, one attribute access
    away. Raising with no exception active leaves `__context__` genuinely empty.
    """
    try:
        return requests.get(url, params=params, timeout=(5, 15)).json()
    except Exception as exc:  # noqa: BLE001 - re-raised, only the text changes
        scrubbed = redact(f"{type(exc).__name__}: {exc}")
    raise FredRequestError(scrubbed)


def fetch_release_calendar(
    series_ids: list[str],
    upcoming_only: bool = True,
    *,
    budget_seconds: float = CALENDAR_BUDGET_SECONDS,
    cache_path: Path = CALENDAR_CACHE_PATH,
    force_refresh: bool = False,
) -> list[dict]:
    """Forward "what's due" schedule. fredapi does not wrap release dates, so
    this hits the raw API: series -> its release, then that release's scheduled
    dates. Returns [{release_id, release_name, series_ids, next_date}] deduped by
    release. Requires FRED_API_KEY.

    Cached and bounded by `budget_seconds`. An exhausted budget returns what it
    could resolve rather than raising -- the caller treats this leg as a
    nice-to-have.
    """
    key = os.environ.get("FRED_API_KEY")
    if not key:
        raise RuntimeError("FRED_API_KEY is not set -- add it to .env.")

    deadline = time.monotonic() + budget_seconds
    today = date.today().isoformat()

    cache = {} if force_refresh else _load_calendar_cache(cache_path)
    series_release: dict = dict(cache.get("series_release") or {})
    dates_by_release: dict = dict(cache.get("release_dates") or {})
    fetched_at = cache.get("dates_fetched_at") or ""
    dates_stale = force_refresh or not fetched_at or (
        fetched_at < (date.today() - timedelta(days=CALENDAR_DATES_TTL_DAYS)).isoformat())

    dirty = False
    complete = True  # cleared if the budget stopped us fetching something

    releases: dict[str, dict] = {}
    for sid in series_ids:
        entry = series_release.get(sid)
        if entry is None:
            if time.monotonic() > deadline:
                complete = False
                continue
            rel = _keyed_get(
                f"{FRED_API_BASE}/series/release",
                {"series_id": sid, "api_key": key, "file_type": "json"},
            ).get("releases", [])
            if not rel:
                continue
            entry = {"id": rel[0]["id"], "name": rel[0]["name"]}
            series_release[sid] = entry
            dirty = True
        rid = str(entry["id"])
        releases.setdefault(rid, {"release_id": entry["id"],
                                  "release_name": entry["name"], "series_ids": []})
        releases[rid]["series_ids"].append(sid)

    calendar = []
    for rid, meta in releases.items():
        dates = dates_by_release.get(rid)
        # Refetch when stale, unseen, or when the cached future has run out --
        # the last case stops a long TTL emptying the calendar instead of
        # showing a stale date.
        need = dates_stale or dates is None or not [d for d in dates if d >= today]
        if need:
            if time.monotonic() > deadline:
                complete = False
            else:
                fetched = _keyed_get(
                    f"{FRED_API_BASE}/release/dates",
                    {"release_id": rid, "api_key": key, "file_type": "json",
                     "include_release_dates_with_no_data": "true",
                     "sort_order": "asc"},
                ).get("release_dates", [])
                dates = [d["date"] for d in fetched if d["date"] >= today]
                dates_by_release[rid] = dates
                dirty = True
        future = [d for d in (dates or []) if d >= today]
        meta["next_date"] = future[0] if future else None
        if meta["next_date"] or not upcoming_only:
            calendar.append(meta)

    if dirty:
        cache = {"version": CALENDAR_CACHE_VERSION,
                 "series_release": series_release,
                 "release_dates": dates_by_release,
                 # Only stamp a refresh we actually completed, or a budget cut
                 # short mid-refresh would mark the rest fresh for a month.
                 "dates_fetched_at": today if (dates_stale and complete) else fetched_at}
        _save_calendar_cache(cache, cache_path)

    calendar.sort(key=lambda m: m["next_date"] or "9999")
    return calendar


def _live_smoke_test() -> None:
    """Live check against real FRED: `python -m news.sources.fred --live`.

    Exercises THIS LEG ALONE -- no GDELT, no BigQuery quota, no dedup. Fixtures
    cannot prove FRED actually serves ten years of a quarterly series, which is
    the one assumption the per-frequency windows rest on, so the retained row
    count and date span print per series and are the point of the run.

    Requires FRED_API_KEY. Do NOT run `benchmarks --refresh` just before this:
    shared key, one 120 req/min limit.
    """
    started = time.monotonic()
    snapshot = fetch_fred_snapshot()
    elapsed = time.monotonic() - started

    for group, entries in snapshot.items():
        if not isinstance(entries, list):
            print(f"[{group}] {entries}")
            continue
        print(f"\n[{group}]")
        for e in entries:
            if "error" in e:
                print(f"  {e['id']:<22} ERROR {e['error']}")
                continue
            latest = e.get("latest_value")
            if e.get("transform") == "ladder":
                d1 = (e.get("changes") or {}).get("1d")
                extra = f"1d={d1['abs']:+.2f}" if d1 else ""
            else:
                yoy = e.get("yoy")
                extra = f"YoY={yoy['pct']:+.2f}%" if yoy else ""
            hist = e.get("history") or []
            span = f"{hist[0][0]}..{hist[-1][0]}" if hist else "NO HISTORY"
            print(f"  {e['id']:<22} {e.get('freq', '?'):<9} {latest!s:>12}  "
                  f"{len(hist):>5} rows  {span:<24} {extra}")
            if e.get(FREQ_MISMATCH_KEY):
                print(f"  {'':<22} !! {e[FREQ_MISMATCH_KEY]}")

    # The summary that says whether the change landed. A series returning far
    # fewer rows than its window implies is FRED not serving that history -- a
    # real finding, not a formality.
    by_freq: dict[str, list[int]] = {}
    missing = []
    for entries in snapshot.values():
        if not isinstance(entries, list):
            continue
        for e in entries:
            if "error" in e:
                continue
            rows = len(e.get("history") or [])
            by_freq.setdefault(e.get("freq", "?"), []).append(rows)
            if rows == 0:
                missing.append(e["id"])

    print(f"\n[retained history by freq]  (leg took {elapsed:.1f}s of "
          f"{SNAPSHOT_BUDGET_SECONDS:.0f}s budget)")
    for freq in ("daily", "weekly", "monthly", "quarterly", "?"):
        counts = by_freq.get(freq)
        if not counts:
            continue
        print(f"  {freq:<10} n={len(counts):<3} rows min={min(counts):<5} "
              f"median={sorted(counts)[len(counts) // 2]:<5} max={max(counts):<5} "
              f"(window {HISTORY_WINDOW_DAYS.get(freq, DEFAULT_LOOKBACK_DAYS)}d)")
    print(f"  series with NO history: {missing or 'none'}")
    print(f"  freq mismatches: {count_freq_mismatches(snapshot)}")
    print(f"  budget-skipped:  {count_skipped_series(snapshot)}")

    print("\n[release calendar — next scheduled]")
    releases = [s["id"] for s in load_series_config().get("releases", [])]
    for item in fetch_release_calendar(releases):
        print(f"  {item['next_date']}  {item['release_name']}  ({', '.join(item['series_ids'])})")


if __name__ == "__main__":
    import sys

    # --live is the ONLY network path here; bare `python -m news.sources.fred`
    # stays offline and free.
    if "--live" in sys.argv:
        _live_smoke_test()
        raise SystemExit(0)

    from news.sources.fixtures import RELEASE_STATS_SERIES, EXPECTED_RELEASE_STATS

    all_passed = True
    series = pd.Series(
        {pd.Timestamp(d): v for d, v in RELEASE_STATS_SERIES}
    ).sort_index()
    stats = compute_release_stats(series)

    def _check(ok: bool, label: str, detail: str = "") -> None:
        global all_passed
        all_passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    exp = EXPECTED_RELEASE_STATS
    _check(stats["latest_value"] == exp["latest_value"]
           and stats["latest_date"] == exp["latest_date"],
           f"latest -> {stats['latest_value']} @ {stats['latest_date']}")
    _check(stats["prior_value"] == exp["prior_value"], f"prior -> {stats['prior_value']}")
    _check(stats["change"] is not None
           and round(stats["change"]["abs"], 6) == round(exp["change"]["abs"], 6)
           and round(stats["change"]["pct"], 4) == round(exp["change"]["pct"], 4),
           f"change -> {stats['change']}")
    _check(stats["yoy"] is not None
           and stats["yoy"]["from_date"] == exp["yoy"]["from_date"]
           and round(stats["yoy"]["abs"], 6) == round(exp["yoy"]["abs"], 6)
           and round(stats["yoy"]["pct"], 4) == round(exp["yoy"]["pct"], 4),
           f"yoy -> {stats['yoy']}")

    # _series_history returns sorted, tz-stripped [[iso_date, float], ...] with
    # plain floats, so save_run's default=str keeps them numeric.
    hist_series = pd.Series(
        {pd.Timestamp("2026-07-03"): 4.10, pd.Timestamp("2026-07-01"): 4.05}
    )
    history = _series_history(hist_series)
    _check(history == [["2026-07-01", 4.05], ["2026-07-03", 4.10]],
           f"_series_history -> sorted [[date, float], ...] ({history})")
    _check(all(isinstance(row[1], float) and not isinstance(row[1], bool) for row in history),
           "history values are plain floats (JSON-safe under default=str)")

    # --- rate_stats: a series that IS a rate. Thirteen monthly observations of an
    # inflation RATE drifting 2.5 -> 2.8. Worked out by hand: the honest change is
    # +0.3 POINTS, and +12% is what this transform refuses to compute.
    rate = pd.Series(
        {pd.Timestamp("2024-12-01"): 2.5}
        | {pd.Timestamp(f"2025-{m:02d}-01"): v for m, v in
           zip(range(1, 13), [2.5, 2.6, 2.6, 2.7, 2.7, 2.8,
                              2.8, 2.9, 2.8, 2.7, 2.8, 2.8])})
    rs = compute_rate_stats(rate)
    _check(rs["latest_value"] == 2.8 and rs["latest_date"] == "2025-12-01",
           f"rate_stats latest -> {rs['latest_value']} @ {rs['latest_date']}")
    _check(abs(rs["mean_3m"] - 2.7666666) < 1e-4,
           f"mean_3m averages the last THREE observations -> {rs['mean_3m']}")
    _check(abs(rs["changes"]["12m"]["abs"] - 0.3) < 1e-9,
           f"12m change is +0.3 POINTS -> {rs['changes']['12m']}")
    # THE WHOLE POINT: release_stats reports +12% here, the percent change of a
    # percentage. A `pct` key must never appear on any horizon.
    _check(not any("pct" in c for c in rs["changes"].values()),
           "NO horizon carries a `pct`: the percent change of a rate is the "
           "error this transform exists to prevent",
           f"got {rs['changes']}")
    naive = compute_release_stats(rate)
    _check(abs(naive["yoy"]["pct"] - 12.0) < 0.01,
           "...and release_stats on the same series really does report ~+12%, "
           "which is why the two transforms are separate",
           f"got {naive['yoy']}")
    _check(compute_rate_stats(pd.Series(dtype=float))["latest_value"] is None,
           "rate_stats on an empty series returns None, not an exception")
    short = compute_rate_stats(pd.Series({pd.Timestamp("2025-01-01"): 2.5,
                                          pd.Timestamp("2025-02-01"): 2.6}))
    _check(short["mean_3m"] is None,
           "fewer than three observations yields no 3m mean rather than a mean "
           "of two silently labelled 3m")
    _check(short["changes"] == {} or not any("mean_abs" in c for c in short["changes"].values()),
           "no mean-to-mean change without a 3m mean to compute it from",
           f"got {short['changes']}")

    # MEAN-TO-MEAN vs RAW. A measure whose LEVEL is `mean_3m` and whose CHANGE is
    # `changes.3m.abs` differences two raw prints, so a single noisy month drives
    # the change line the level was smoothed to suppress. Built so the two
    # disagree on the SIGN, which is the failure mode that reached the desk.
    spike = pd.Series({pd.Timestamp(f"2025-{m:02d}-01"): v for m, v in
                       zip(range(1, 13),
                           [3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 6.0, 3.0, 3.0, 3.0, 3.0])})
    sp = compute_rate_stats(spike)["changes"]["3m"]
    _check(abs(sp["abs"]) < 1e-9,
           "the RAW 3-month change misses a spike sitting between its endpoints",
           f"got {sp['abs']}")
    _check(abs(sp["mean_abs"] + 1.0) < 1e-9,
           "...while the mean-to-mean change carries it, because both endpoints "
           "are 3-month averages", f"got {sp['mean_abs']}")
    _check("from_mean_3m" in sp,
           "the mean-to-mean change names the earlier average it was taken from, "
           "so the number can be checked", f"got {sorted(sp)}")

    # --- the wall-clock budget. A spent budget must skip every series WITHOUT a
    # request, visibly. `_get_client` is stubbed, so an attempted request raises
    # and the entry carries an AttributeError instead of the marker -- which is
    # itself the assertion.
    real_get_client = globals()["_get_client"]
    globals()["_get_client"] = lambda: None
    try:
        spent = fetch_fred_snapshot(
            config={"g1": [{"id": "AAA"}, {"id": "BBB"}], "g2": [{"id": "CCC"}]},
            budget_seconds=-1.0)
    finally:
        globals()["_get_client"] = real_get_client

    _check(count_skipped_series(spent) == 3,
           "an exhausted budget skips every remaining series",
           f"got {count_skipped_series(spent)} of 3")
    _check(sorted(e["id"] for entries in spent.values() for e in entries)
           == ["AAA", "BBB", "CCC"],
           "...and each skipped series survives as an entry carrying its config "
           "-- FLAG, NEVER DROP")
    _check(all(e["error"].startswith(SKIPPED_MARKER)
               for entries in spent.values() for e in entries),
           "...marked distinctly from a genuine fetch failure",
           f"got {[e['error'] for es in spent.values() for e in es]}")
    _check(count_skipped_series({"g": [{"id": "X", "latest_value": 1.0}]}) == 0
           and count_skipped_series(None) == 0,
           "count_skipped_series is 0 on a clean snapshot and on None")

    # --- the socket-timeout scope. The default is PROCESS-GLOBAL, so leaving it
    # set would silently retimeout yfinance and BigQuery. Both paths restore.
    before = socket.getdefaulttimeout()
    with _socket_timeout(1.5):
        inside = socket.getdefaulttimeout()
    _check(inside == 1.5 and socket.getdefaulttimeout() == before,
           "_socket_timeout sets then restores the process-global default",
           f"inside={inside}, after={socket.getdefaulttimeout()}, before={before}")
    try:
        with _socket_timeout(1.5):
            raise ValueError("boom")
    except ValueError:
        pass
    _check(socket.getdefaulttimeout() == before,
           "...and restores it when the body raises")

    # --- the release-calendar cache ------------------------------------------
    # The whole point is the SECOND call making no requests. `requests` is
    # stubbed in this namespace and every call is counted.
    import shutil
    import tempfile

    class _FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    class _FakeRequests:
        def __init__(self):
            self.calls = []

        def get(self, url, params=None, timeout=None):
            self.calls.append(url)
            if url.endswith("/series/release"):
                rid = 10 if params["series_id"].startswith("CPI") else 20
                return _FakeResp({"releases": [{"id": rid, "name": f"Release {rid}"}]})
            return _FakeResp({"release_dates": [{"date": "2099-01-15"},
                                                {"date": "2099-02-15"}]})

    fake = _FakeRequests()
    real_requests = globals()["requests"]
    globals()["requests"] = fake
    had_key = "FRED_API_KEY" in os.environ
    os.environ.setdefault("FRED_API_KEY", "selftest-not-a-real-key")
    tmp_cache = Path(tempfile.mkdtemp()) / "release_calendar_cache.json"
    try:
        ids = ["CPIAUCSL", "CPILFESL", "PAYEMS"]
        cold = fetch_release_calendar(ids, cache_path=tmp_cache)
        n_cold = len(fake.calls)
        warm = fetch_release_calendar(ids, cache_path=tmp_cache)
        n_warm = len(fake.calls) - n_cold
        forced = fetch_release_calendar(ids, cache_path=tmp_cache, force_refresh=True)
        n_forced = len(fake.calls) - n_cold - n_warm
        starved = fetch_release_calendar(ids, cache_path=tmp_cache,
                                         budget_seconds=-1.0)
        n_starved = len(fake.calls) - n_cold - n_warm - n_forced
        cached = _load_calendar_cache(tmp_cache)
    finally:
        globals()["requests"] = real_requests
        if not had_key:
            os.environ.pop("FRED_API_KEY", None)
        shutil.rmtree(tmp_cache.parent, ignore_errors=True)

    _check(n_cold == 5,
           "a cold calendar costs one request per series plus one per distinct "
           "release (3 + 2)", f"got {n_cold}: {fake.calls[:n_cold]}")
    _check(n_warm == 0,
           "THE POINT: a warm calendar makes NO requests -- the series->release "
           "map never expires and the cached dates still reach into the future",
           f"got {n_warm} requests: {fake.calls[n_cold:n_cold + n_warm]}")
    _check(warm == cold, "...and returns an identical calendar",
           f"cold={cold}\nwarm={warm}")
    _check([m["next_date"] for m in cold] == ["2099-01-15", "2099-01-15"]
           and {m["release_id"] for m in cold} == {10, 20},
           "next_date is the earliest FUTURE date, deduped by release",
           f"got {cold}")
    _check(sorted(next(m["series_ids"] for m in cold if m["release_id"] == 10))
           == ["CPIAUCSL", "CPILFESL"],
           "series sharing a release are grouped under it")
    _check(n_forced == 5 and forced == cold,
           "force_refresh re-fetches everything and agrees with the cache",
           f"got {n_forced} requests")
    _check(n_starved == 0 and starved == cold,
           "an exhausted budget serves entirely from cache rather than raising")
    _check(cached.get("version") == CALENDAR_CACHE_VERSION
           and set(cached.get("series_release", {})) == set(ids)
           and set(cached.get("release_dates", {})) == {"10", "20"},
           "the cache is stamped and holds both maps (release keys are JSON "
           "strings)", f"got {cached}")

    # --- retained history: the window is PER FREQUENCY and EVERY transform keeps
    # it. A stubbed client serves the real fetch path, so the window arithmetic,
    # the history attachment and the spacing check are all exercised together.
    # Built BACKWARDS from today: the assertion is about how much the WINDOW
    # retains, so a series ending in the past would have the fixture's end date
    # doing the truncating instead.
    def _synthetic(periods: int, step_days: int) -> pd.Series:
        end = pd.Timestamp(date.today())
        idx = [end - pd.Timedelta(days=step_days * i) for i in range(periods)][::-1]
        return pd.Series({t: 100.0 + i * 0.1 for i, t in enumerate(idx)})

    _catalogue = {
        # ~15 years each, so the window truncates rather than the data running out
        "MONTHLY_X": _synthetic(180, 30),
        "QUARTERLY_X": _synthetic(60, 91),
        "WEEKLY_X": _synthetic(780, 7),
        # declares monthly in config, actually prints weekly -- the config lie
        "LIAR_X": _synthetic(780, 7),
    }

    class _FakeFred:
        def get_series(self, sid, observation_start=None):
            series = _catalogue[sid]
            return series[series.index >= pd.Timestamp(observation_start)]

        def get_series_info(self, sid):
            return {"last_updated": "2026-09-07", "units_short": "Index"}

    _cfg = {"g": [
        {"id": "MONTHLY_X", "label": "monthly", "transform": "release_stats", "freq": "monthly"},
        {"id": "QUARTERLY_X", "label": "quarterly", "transform": "rate_stats", "freq": "quarterly"},
        {"id": "WEEKLY_X", "label": "weekly", "transform": "release_stats", "freq": "weekly"},
        {"id": "LIAR_X", "label": "mislabelled", "transform": "release_stats", "freq": "monthly"},
    ]}
    real_get_client = globals()["_get_client"]
    globals()["_get_client"] = lambda: _FakeFred()
    try:
        snap = fetch_fred_snapshot(config=_cfg)
    finally:
        globals()["_get_client"] = real_get_client
    got = {e["id"]: e for e in snap["g"]}

    _check(all("history" in e for e in got.values()),
           "history is attached for EVERY transform, not only `ladder` -- the "
           "gap this window sizing exists to close",
           f"missing on {[i for i, e in got.items() if 'history' not in e]}")

    # Sized in OBSERVATIONS: the whole reason the window is per-frequency.
    _rows = {i: len(e["history"]) for i, e in got.items()}
    _check(47 <= _rows["MONTHLY_X"] <= 50,
           f"a monthly series retains ~48 observations over its 1460d window "
           f"(got {_rows['MONTHLY_X']})")
    _check(39 <= _rows["QUARTERLY_X"] <= 42,
           f"a quarterly series retains ~40 over 3650d, not the 9 a flat 800d "
           f"window would give (got {_rows['QUARTERLY_X']})")
    _check(113 <= _rows["WEEKLY_X"] <= 117,
           f"a weekly series retains ~114 over 800d (got {_rows['WEEKLY_X']})")

    # A frequency in config is a CLAIM. Six series carrying `transform: ladder`
    # print weekly, so a freq inferred from the transform was wrong for all six.
    _check(got["LIAR_X"].get(FREQ_MISMATCH_KEY) is not None,
           "a series declaring `monthly` while printing every 7 days is FLAGGED",
           f"got {got['LIAR_X'].get(FREQ_MISMATCH_KEY)!r}")
    _check(all(got[i].get(FREQ_MISMATCH_KEY) is None
               for i in ("MONTHLY_X", "QUARTERLY_X", "WEEKLY_X")),
           "...and an honest series is not, at any frequency")
    _check(count_freq_mismatches(snap) == 1 and count_freq_mismatches(None) == 0,
           f"count_freq_mismatches counts them off the entries "
           f"(got {count_freq_mismatches(snap)})")
    _check(all(got[i]["history_window_days"] == HISTORY_WINDOW_DAYS[got[i]["freq"]]
               for i in got),
           "each entry STAMPS the window retrieval asked for, so a consumer need "
           "not infer it from the rows -- extended_history's truncation test "
           "reads this",
           f"got {[(i, e.get('history_window_days')) for i, e in got.items()]}")
    _check(_history_window_days({"freq": "quarterly"}) == 3650
           and _history_window_days({}) == DEFAULT_LOOKBACK_DAYS,
           "an unannotated series degrades to the default window rather than "
           "failing -- adding a series must not require touching fred.py")

    # --- THE INVARIANCE ASSERTION. Every transform anchors on the LATEST
    # observation, so lengthening the fetch window adds only older rows and must
    # not move a single computed statistic. This is what makes the change
    # provably ADDITIVE rather than a silent recomputation of every level.
    _long = _synthetic(180, 30)
    _short = _long[_long.index >= _long.index[-1] - pd.Timedelta(days=800)]
    _check(compute_release_stats(_short) == compute_release_stats(_long),
           "release_stats is IDENTICAL over an 800d and a 4380d window of the "
           "same series -- the longer window only adds history",
           f"{compute_release_stats(_short)} != {compute_release_stats(_long)}")
    _check(compute_rate_stats(_short) == compute_rate_stats(_long),
           "...and so is rate_stats",
           f"{compute_rate_stats(_short)} != {compute_rate_stats(_long)}")
    _check(_series_history(_short) == _series_history(_long)[-len(_series_history(_short)):],
           "...while the retained history genuinely grew: the short window's "
           "rows are the tail of the long one's")

    # --- the spacing check in isolation, including its refusals
    _hist_m = [[d.date().isoformat(), 1.0]
               for d in pd.date_range("2024-01-31", periods=24, freq="ME")]
    _check(check_freq_spacing("monthly", _hist_m) is None,
           "month-end spacing (28-31d) passes `monthly` -- the tolerance is for "
           "month lengths, not for a wrong frequency")
    _check(check_freq_spacing("weekly", _hist_m) is not None
           and check_freq_spacing("daily", _hist_m) is not None,
           "...and the same series fails `weekly` and `daily`")
    _check(check_freq_spacing(None, _hist_m) is None
           and check_freq_spacing("monthly", _hist_m[:2]) is None,
           "no declared freq, or fewer than three observations, is not a "
           "mismatch -- absence of evidence, and this must never be fatal")

    print(f"\n{'ALL PASSED' if all_passed else 'SOME FAILED'}")
