"""Economic fundamentals + rates curve + calendar — FRED (fredapi).

Tier-1 retrieval (stage 2), off one free key: scheduled data releases
(CPI/PCE/payrolls/GDP: latest, prior, MoM/QoQ, YoY), the rates curve
(DGS2/5/10/30 + 2s10s -- here not market.py, since yfinance has no clean
2y), and free consensus substitutes (GDPNow, breakevens) standing in for
the paid survey median. Never call a prior-comparison a "consensus beat."

Calendar: "what just landed" is each series' `last_updated`; "what's due"
needs a raw FRED release-dates call (fredapi doesn't wrap it) --
fetch_release_calendar. Intraday reaction-at-release is forfeited (this
project's click-and-receive design), not the forward watchlist.

Pure transforms are fixture-tested (`python -m news.sources.fred`); live
FRED pulls are a manual smoke test. `FRED_API_KEY` is read from the
environment and passed only to the client, never logged.
"""

import os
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
FRED_API_BASE = "https://api.stlouisfed.org/fred"

load_dotenv(PROJECT_ROOT / ".env")

# Generous raw window: enough for a YoY comparison on monthly data and ~2y of
# daily-series context, without pulling FRED's full multi-decade history.
DEFAULT_LOOKBACK_DAYS = 800

TRANSFORMS = {"release_stats", "ladder"}


def load_series_config(path: Path = SERIES_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def compute_release_stats(series: pd.Series) -> dict:
    """Pure transform for scheduled data: latest print + prior + period-over-
    period change (MoM/QoQ) + YoY. YoY uses an as-of lookup ~365d back (reused
    from market.py) so it lands on the same month/quarter a year earlier
    regardless of exact release dating. Missing comparisons resolve to None
    rather than raising.
    """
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


def _apply_transform(series: pd.Series, transform: str) -> dict:
    if transform == "ladder":
        return compute_horizon_ladder(series)
    return compute_release_stats(series)


def _series_history(series: pd.Series) -> list[list]:
    """Raw [[iso_date, float_value], ...] for a date-indexed series, mirroring
    market.py's `history` shape. Values are cast to float so the run.py
    `default=str` JSON serializer keeps them numeric (numpy floats stringify).
    Retained on daily series so a later consumer can compute an arbitrary-window
    move / conditional-vol z-score -- retrieval preserves, interpretation decides.
    """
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
) -> dict:
    """Live fetch (FRED) -> {group: [per-series entry]}. Each entry carries
    its config metadata, the applied transform's output, and `last_updated`
    (from series metadata -- the "what just landed" signal). Daily (`ladder`)
    series also carry raw `history` when include_history, mirroring market.py,
    so a later consumer can derive an arbitrary-window move / conditional-vol
    z-score. A per-series failure is captured with an "error" marker, not fatal.
    Also computes the 2s10s curve slope from the rates group. Network path.
    """
    if config is None:
        config = load_series_config()
    client = _get_client()
    start = (date.today() - timedelta(days=lookback_days)).isoformat()

    snapshot: dict = {}
    rate_levels: dict[str, float] = {}

    for group, series_list in config.items():
        entries = []
        for spec in series_list:
            sid = spec["id"]
            transform = spec.get("transform", "release_stats")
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
                if group == "rates" and stats.get("latest_value") is not None:
                    rate_levels[sid] = stats["latest_value"]
            except Exception as exc:  # noqa: BLE001 - keep one bad series non-fatal
                entry = {**spec, "error": f"{type(exc).__name__}: {exc}"}
            entries.append(entry)
        snapshot[group] = entries

    if "DGS2" in rate_levels and "DGS10" in rate_levels:
        snapshot["curve_2s10s_bp"] = round((rate_levels["DGS10"] - rate_levels["DGS2"]) * 100, 1)

    return snapshot


def fetch_release_calendar(series_ids: list[str], upcoming_only: bool = True) -> list[dict]:
    """Forward "what's due" schedule. fredapi doesn't wrap release dates, so
    this hits the raw FRED API: series -> its release (/series/release), then
    that release's scheduled dates (/release/dates, including future dates).
    Returns [{release_id, release_name, series_ids, next_date}] deduped by
    release. Network path -- smoke-tested. Requires FRED_API_KEY.
    """
    key = os.environ.get("FRED_API_KEY")
    if not key:
        raise RuntimeError("FRED_API_KEY is not set -- add it to .env.")

    today = date.today().isoformat()
    releases: dict[int, dict] = {}
    for sid in series_ids:
        rel = requests.get(
            f"{FRED_API_BASE}/series/release",
            params={"series_id": sid, "api_key": key, "file_type": "json"},
            timeout=(5, 15),
        ).json().get("releases", [])
        if not rel:
            continue
        rid, rname = rel[0]["id"], rel[0]["name"]
        releases.setdefault(rid, {"release_id": rid, "release_name": rname, "series_ids": []})
        releases[rid]["series_ids"].append(sid)

    calendar = []
    for rid, meta in releases.items():
        dates = requests.get(
            f"{FRED_API_BASE}/release/dates",
            params={"release_id": rid, "api_key": key, "file_type": "json",
                    "include_release_dates_with_no_data": "true", "sort_order": "asc"},
            timeout=(5, 15),
        ).json().get("release_dates", [])
        future = [d["date"] for d in dates if d["date"] >= today]
        meta["next_date"] = future[0] if future else None
        if meta["next_date"] or not upcoming_only:
            calendar.append(meta)

    calendar.sort(key=lambda m: m["next_date"] or "9999")
    return calendar


def _live_smoke_test() -> None:
    """Ad hoc live check against real FRED -- not run by default (see __main__,
    which runs the offline fixture test). Requires FRED_API_KEY. Call manually:
    `python -c "from news.sources.fred import _live_smoke_test as f; f()"`.
    """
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

    # _series_history preserves the raw series as [[iso_date, float], ...], sorted,
    # tz-stripped, with float (not numpy/str) values so save_run's default=str
    # keeps them numeric.
    hist_series = pd.Series(
        {pd.Timestamp("2026-07-03"): 4.10, pd.Timestamp("2026-07-01"): 4.05}
    )
    history = _series_history(hist_series)
    _check(history == [["2026-07-01", 4.05], ["2026-07-03", 4.10]],
           f"_series_history -> sorted [[date, float], ...] ({history})")
    _check(all(isinstance(row[1], float) and not isinstance(row[1], bool) for row in history),
           "history values are plain floats (JSON-safe under default=str)")

    print(f"\n{'ALL PASSED' if all_passed else 'SOME FAILED'}")
