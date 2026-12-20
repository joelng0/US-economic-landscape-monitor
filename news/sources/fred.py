"""FRED: economic releases, the rates curve, GDPNow and breakevens, and the
release calendar.

Both legs are time-bounded: a socket timeout stops one hung request and a
wall-clock deadline stops many slow ones (fredapi sets no timeout itself).
Every series keeps its raw `history`, sized per frequency.

Offline tests: `python -m news.sources.fred`; live: `--live`.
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

# Fallback window for a series with no `freq`.
DEFAULT_LOOKBACK_DAYS = 800

# History kept per frequency, sized to give enough observations (DEVLOG 2026-09-07).
HISTORY_WINDOW_DAYS = {
    "daily": 800,       # ~450 business-day observations
    "weekly": 800,      # ~114
    "monthly": 1460,    # ~48
    "quarterly": 3650,  # ~40
}

# Expected median gap per `freq` (loose: catches monthly-vs-weekly mistakes).
EXPECTED_SPACING_DAYS = {"daily": 1, "weekly": 7, "monthly": 30, "quarterly": 91}

TRANSFORMS = {"release_stats", "ladder", "rate_stats"}

# Wall clock per leg, with headroom (DEVLOG 2026-08-10).
SNAPSHOT_BUDGET_SECONDS = 240.0
CALENDAR_BUDGET_SECONDS = 60.0

# Per socket operation; process-global, so set only around FRED calls.
FRED_SOCKET_TIMEOUT = 20.0

# Marks a series skipped because the time budget ran out.
SKIPPED_MARKER = "BudgetExhausted"


@contextmanager
def _socket_timeout(seconds: float):
    """Set the global socket timeout, then restore it."""
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(seconds)
    try:
        yield
    finally:
        socket.setdefaulttimeout(previous)


def count_skipped_series(snapshot: dict | None) -> int:
    """How many series the time budget skipped."""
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
    """Latest print, prior print, change and YoY (None where unavailable)."""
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
    """For a series that is already a rate: changes in points, never percent
    (2.5 -> 2.8 is +0.3, not +12%). Also `mean_3m` for noisy monthly rates."""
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
        # Last three observations, not 90 days (a late release would drop one).
        "mean_3m": float(series.iloc[-3:].mean()) if len(series) >= 3 else None,
        "changes": {},
    }
    for label, days in (("1m", 30), ("3m", 91), ("6m", 182), ("12m", 365)):
        prior_date, prior = _as_of(series, latest_date - timedelta(days=days))
        if prior is not None:
            entry = {"abs": latest_value - float(prior), "from_value": float(prior)}
            # Change between 3-month means, to match a smoothed level.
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
    """[[iso_date, float], ...] (plain floats, so they save as numbers)."""
    series = series.dropna()
    if series.index.tz is not None:
        series = series.tz_localize(None)
    series = series.sort_index()
    return [[ts.date().isoformat(), float(v)] for ts, v in series.items()]


FREQ_MISMATCH_KEY = "freq_mismatch"


def _history_window_days(spec: dict) -> int:
    """History window for a series' `freq`, else the default."""
    return HISTORY_WINDOW_DAYS.get(spec.get("freq"), DEFAULT_LOOKBACK_DAYS)


def _median_spacing_days(history: list[list]) -> float | None:
    """Median gap between observations, or None below three points."""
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
    """A warning if the observed spacing contradicts the declared `freq`."""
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
    """How many series contradicted their declared `freq`."""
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
    """{group: [series entry]} with config, computed stats, `last_updated` and
    `history`. A failed series gets an "error"; once `budget_seconds` is spent,
    the rest are marked skipped. `lookback_days` overrides the window (tests)."""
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
                        # The window requested (the rows understate it).
                        entry["history_window_days"] = window
                    mismatch = check_freq_spacing(spec.get("freq"), history)
                    if mismatch:
                        entry[FREQ_MISMATCH_KEY] = mismatch
                except Exception as exc:  # noqa: BLE001 - keep one bad series non-fatal
                    entry = {**spec, "error": f"{type(exc).__name__}: {exc}"}
                entries.append(entry)
            snapshot[group] = entries

    return snapshot


CALENDAR_CACHE_VERSION = 1

# Calendar cache: series -> release never expires; release dates expire after
# the TTL. Fine for a watchlist hint, not for anything a judgment rests on.
CALENDAR_DATES_TTL_DAYS = 30


def _load_calendar_cache(path: Path) -> dict:
    """The cache, or {} if missing, corrupt or stale."""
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
    tmp.replace(path)  # atomic replace


class FredRequestError(RuntimeError):
    """A raw FRED API call failed, with credentials removed from the message."""


def _keyed_get(url: str, params: dict) -> dict:
    """GET a FRED endpoint with the key in the URL; errors are re-raised with
    the key removed. The raise is outside the except block so the original
    exception (with the key) is not kept in `__context__`."""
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
    """Upcoming release dates: [{release_id, release_name, series_ids,
    next_date}]. Cached; returns what it has if the time budget runs out."""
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
    complete = True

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
        # Refetch when stale, unseen, or out of future dates.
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
                 # Only stamp a completed refresh.
                 "dates_fetched_at": today if (dates_stale and complete) else fetched_at}
        _save_calendar_cache(cache, cache_path)

    calendar.sort(key=lambda m: m["next_date"] or "9999")
    return calendar


def _live_smoke_test() -> None:
    """Live check of this leg alone (`--live`); prints rows and span per series.
    Do not run right after `benchmarks --refresh` (shared rate limit)."""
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

    # Series returning far fewer rows than their window implies.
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

    # Only --live uses the network.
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

    hist_series = pd.Series(
        {pd.Timestamp("2026-07-03"): 4.10, pd.Timestamp("2026-07-01"): 4.05}
    )
    history = _series_history(hist_series)
    _check(history == [["2026-07-01", 4.05], ["2026-07-03", 4.10]],
           f"_series_history -> sorted [[date, float], ...] ({history})")
    _check(all(isinstance(row[1], float) and not isinstance(row[1], bool) for row in history),
           "history values are plain floats (JSON-safe under default=str)")

    # --- rate_stats: a rate drifting 2.5 -> 2.8 changes by +0.3 points.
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
    # No `pct` key on any horizon.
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

    # Mean-to-mean and raw changes built to disagree in sign.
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

    # --- A spent budget skips every series without a request.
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

    # --- The socket timeout is restored on both paths.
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

    # --- Calendar cache: the second call makes no requests.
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

    # --- History window per frequency, through the real fetch path with a
    # stubbed client. Series end today, so the window does the truncating.
    def _synthetic(periods: int, step_days: int) -> pd.Series:
        end = pd.Timestamp(date.today())
        idx = [end - pd.Timedelta(days=step_days * i) for i in range(periods)][::-1]
        return pd.Series({t: 100.0 + i * 0.1 for i, t in enumerate(idx)})

    _catalogue = {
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

    # A declared freq that contradicts the data is flagged.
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

    # --- A longer window must not change any computed statistic.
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
