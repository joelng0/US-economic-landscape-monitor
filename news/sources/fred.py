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

Pure transforms are fixture-tested (`python -m news.sources.fred`); live pulls
are a manual smoke test. `FRED_API_KEY` is read from the environment and passed
only to the client, never logged.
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

from news.sources.market import _as_of, compute_horizon_ladder

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SERIES_PATH = PROJECT_ROOT / "news" / "config" / "fred_series.yaml"
CALENDAR_CACHE_PATH = PROJECT_ROOT / "data" / "release_calendar_cache.json"
FRED_API_BASE = "https://api.stlouisfed.org/fred"

load_dotenv(PROJECT_ROOT / ".env")

# Generous raw window: enough for a YoY comparison on monthly data and ~2y of
# daily-series context, without pulling FRED's full multi-decade history.
DEFAULT_LOOKBACK_DAYS = 800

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
        _, prior = _as_of(series, latest_date - timedelta(days=days))
        if prior is not None:
            # `abs` only -- a `pct` here reintroduces the percent-of-a-percent
            # this transform exists to prevent.
            out["changes"][label] = {"abs": latest_value - float(prior),
                                     "from_value": float(prior)}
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
    numpy ones. Retained on daily series so a later consumer can compute any
    window -- retrieval preserves, interpretation decides."""
    series = series.dropna()
    if series.index.tz is not None:
        series = series.tz_localize(None)
    series = series.sort_index()
    return [[ts.date().isoformat(), float(v)] for ts, v in series.items()]


def _get_client() -> Fred:
    key = os.environ.get("FRED_API_KEY")
    if not key:
        raise RuntimeError(
            "FRED_API_KEY is not set -- add it to .env before querying FRED."
        )
    return Fred(api_key=key)


def fetch_fred_snapshot(
    config: dict | None = None,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    include_history: bool = True,
    budget_seconds: float = SNAPSHOT_BUDGET_SECONDS,
) -> dict:
    """Live fetch -> {group: [per-series entry]}. Each entry carries its config
    metadata, the transform's output, and `last_updated` -- the "what just
    landed" signal. Daily (`ladder`) series also carry raw `history`. A
    per-series failure is captured with an "error" marker, not fatal.

    Bounded by `budget_seconds` of wall clock. Once spent, remaining series get a
    SKIPPED_MARKER error entry instead of a request, so the leg returns partial
    data that says what is missing and why: a hiccup two-thirds through should
    not discard the two-thirds that arrived.
    """
    if config is None:
        config = load_series_config()
    client = _get_client()
    start = (date.today() - timedelta(days=lookback_days)).isoformat()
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
                    if include_history and transform == "ladder":
                        entry["history"] = _series_history(series)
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
            rel = requests.get(
                f"{FRED_API_BASE}/series/release",
                params={"series_id": sid, "api_key": key, "file_type": "json"},
                timeout=(5, 15),
            ).json().get("releases", [])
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
                fetched = requests.get(
                    f"{FRED_API_BASE}/release/dates",
                    params={"release_id": rid, "api_key": key, "file_type": "json",
                            "include_release_dates_with_no_data": "true",
                            "sort_order": "asc"},
                    timeout=(5, 15),
                ).json().get("release_dates", [])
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
    """Live check against real FRED. Not run by `__main__`, which runs the
    offline fixture test; call it by hand. Requires FRED_API_KEY."""
    snapshot = fetch_fred_snapshot()
    for group, entries in snapshot.items():
        if not isinstance(entries, list):
            print(f"[{group}] {entries}")
            continue
        print(f"\n[{group}]")
        for e in entries:
            if "error" in e:
                print(f"  {e['id']:<10} ERROR {e['error']}")
                continue
            latest = e.get("latest_value")
            if e.get("transform") == "ladder":
                d1 = (e.get("changes") or {}).get("1d")
                extra = f"1d={d1['abs']:+.2f}" if d1 else ""
            else:
                yoy = e.get("yoy")
                extra = f"YoY={yoy['pct']:+.2f}%" if yoy else ""
            print(f"  {e['id']:<10} {e['label']:<40} {latest!s:>10}  {extra}  "
                  f"(updated {e.get('last_updated')})")

    print("\n[release calendar — next scheduled]")
    releases = [s["id"] for s in load_series_config().get("releases", [])]
    for item in fetch_release_calendar(releases):
        print(f"  {item['next_date']}  {item['release_name']}  ({', '.join(item['series_ids'])})")


if __name__ == "__main__":
    from news.sources.fixtures import RELEASE_STATS_SERIES, EXPECTED_RELEASE_STATS

    all_passed = True
    series = pd.Series(
        {pd.Timestamp(d): v for d, v in RELEASE_STATS_SERIES}
    ).sort_index()
    stats = compute_release_stats(series)

    def _check(ok: bool, label: str, detail: str = "") -> None:
        global all_passed
        all_passed &= ok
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

    print(f"\n{'ALL PASSED' if all_passed else 'SOME FAILED'}")
