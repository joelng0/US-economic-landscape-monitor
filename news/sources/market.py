"""Market pricing / cross-asset reaction — yfinance.

Tier-1 retrieval (stage 2): risk assets only (FX, equities, vol,
commodities) -- rates live in FRED, which has a clean 2y and yfinance
doesn't. Pulls a generous raw daily window per instrument and pre-computes
a standard horizon ladder (1d/1w/1m/YTD/1y); picking which horizon is "the
story" is the interpreter's (stage 3) job, not retrieval's -- raw history
is returned alongside the ladder for that.

Price is treated as a first-class macro signal (our best free surprise
detector -- the market has already priced actual-minus-consensus) not just
color; see DEVLOG 2026-07-19.

yfinance is Yahoo's unofficial, rate-limit-prone endpoint -- fine for the
low-volume snapshot pulls this does. The network fetch has no offline
equivalent (manual smoke test); pure transforms are fixture-tested
(`python -m news.sources.market`).
"""

from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yaml
import yfinance as yf

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
INSTRUMENTS_PATH = PROJECT_ROOT / "news" / "config" / "market_instruments.yaml"

# Generous raw window: covers the 1y horizon with room to spare and gives the
# interpreter ~2y of context. Fetching this costs the same as fetching 1 day
# (one API call returns the whole series), so there is no reason to be stingy.
DEFAULT_PERIOD = "2y"

# Standard horizon ladder. Calendar deltas (not row counts) so weekends and
# holidays are handled naturally by the as-of lookup below. YTD is special
# (last close of the prior year) and handled separately.
HORIZON_DELTAS = {
    "1d": timedelta(days=1),
    "1w": timedelta(days=7),
    "1m": timedelta(days=30),
    "1y": timedelta(days=365),
}


def load_instruments(path: Path = INSTRUMENTS_PATH) -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)["instruments"]


def _as_of(series: pd.Series, target: date) -> tuple[date | None, float | None]:
    """Last (date, value) in `series` at or before `target`. Returns
    (None, None) if the series has nothing that early. `series` must be a
    date-indexed, ascending price series. This is what makes every horizon
    robust to weekends/holidays: "1 day / 1 week / 1 year ago" resolves to
    the last actual trading day on or before that calendar date.
    """
    mask = series.index <= pd.Timestamp(target)
    if not mask.any():
        return None, None
    sub = series[mask]
    return sub.index[-1].date(), float(sub.iloc[-1])


def compute_horizon_ladder(series: pd.Series) -> dict:
    """Pure transform: date-indexed close prices -> latest level plus the
    change over each standard horizon. Both absolute and percentage change
    are returned (percentage suits FX/equities/commodities; absolute suits
    level series like VIX/yields) -- the consumer picks. A horizon whose base
    date predates the series resolves to None rather than raising.
    """
    series = series.dropna()
    if series.empty:
        return {"latest_value": None, "latest_date": None, "changes": {}}
    if series.index.tz is not None:
        series = series.tz_localize(None)
    series = series.sort_index()

    latest_date = series.index[-1].date()
    latest_value = float(series.iloc[-1])

    targets = {h: latest_date - delta for h, delta in HORIZON_DELTAS.items()}
    # YTD base = last close of the prior year. The -1 day is defensive for
    # 24/5 markets (FX) that can print on/near Jan 1: as-of the day before
    # Jan 1 forces the base into the prior year rather than this one.
    targets["ytd"] = date(latest_date.year, 1, 1) - timedelta(days=1)

    changes: dict[str, dict | None] = {}
    for horizon, target in targets.items():
        from_date, from_value = _as_of(series, target)
        if from_value is None or from_value == 0:
            changes[horizon] = None
            continue
        changes[horizon] = {
            "from_date": from_date.isoformat(),
            "from_value": from_value,
            "abs": latest_value - from_value,
            "pct": (latest_value - from_value) / from_value * 100.0,
        }

    return {
        "latest_value": latest_value,
        "latest_date": latest_date.isoformat(),
        "changes": changes,
    }


# Conditional-vol z-score of the latest move. Shared price-math, so it lives
# here next to the ladder helpers and is reused by scoring.py (and available to
# stage-3 sub-agents with a caller-chosen window), per CLAUDE.md's convention.
EWMA_LAMBDA = 0.94          # RiskMetrics daily decay -- recent days weighted most
MIN_MOVES_FOR_EWMA = 5      # below this, fall back to a simple std of the moves


def _ewma_vol(moves: list[float], lam: float = EWMA_LAMBDA) -> float:
    """RiskMetrics zero-mean EWMA volatility of a move series: recursively
    var_t = lam*var_{t-1} + (1-lam)*r_t^2, seeded with the first squared move;
    returns sqrt of the final variance (the conditional vol as of the last move).
    """
    var = moves[0] ** 2
    for r in moves[1:]:
        var = lam * var + (1.0 - lam) * r ** 2
    return var ** 0.5


def compute_move_zscore(
    history: list[list],
    kind: str = "ret",
    lam: float = EWMA_LAMBDA,
) -> dict:
    """How abnormal is the latest move, normalized by conditional volatility?
    z = latest_move / sigma, where sigma is the EWMA vol of the *prior* moves
    (excluding today, so today's move can't inflate its own denominator).

    history: the retained [[iso_date, float], ...] series (market or FRED daily).
    kind: "ret" = log returns (prices: FX/equity/commodity); "diff" = absolute
        day-over-day changes (level series: yields/spreads). Move and sigma are
        in the same units, so z is self-consistent -- see CLAUDE.md's abs-vs-pct
        note on which series is which.

    Returns {move, sigma, z, n} (n = prior moves used for sigma). Guards:
    <2 points or <2 prior moves -> z=None (can't estimate vol yet); a flat
    series (sigma=0) -> z=0.0 if today is also flat, else None. All floats.
    """
    values = [float(v) for _, v in sorted(history) if v is not None]
    if len(values) < 2:
        return {"move": None, "sigma": None, "z": None, "n": 0}

    if kind == "diff":
        moves = [values[i] - values[i - 1] for i in range(1, len(values))]
    else:  # "ret" -- log returns; history values are positive prices
        import math
        moves = [math.log(values[i] / values[i - 1])
                 for i in range(1, len(values)) if values[i - 1] > 0 and values[i] > 0]

    if len(moves) < 2:
        return {"move": float(moves[-1]) if moves else None, "sigma": None, "z": None, "n": 0}

    today = moves[-1]
    prior = moves[:-1]
    sigma = _ewma_vol(prior, lam) if len(prior) >= MIN_MOVES_FOR_EWMA else float(pd.Series(prior).std(ddof=0))

    if sigma is None or sigma == 0:
        z = 0.0 if today == 0 else None
    else:
        z = today / sigma
    return {
        "move": float(today),
        "sigma": float(sigma) if sigma is not None else None,
        "z": float(z) if z is not None else None,
        "n": len(prior),
    }


def _extract_close(data: pd.DataFrame, ticker: str, single: bool) -> pd.Series | None:
    """Pull the Close series for one ticker out of yf.download's frame, which
    is single-level columns for one ticker and a (ticker, field) MultiIndex
    for several. Returns None if absent/empty (a ticker can silently fail)."""
    try:
        close = data["Close"] if single else data[ticker]["Close"]
    except (KeyError, TypeError):
        return None
    if close is None or close.dropna().empty:
        return None
    return close


def fetch_market_snapshot(
    instruments: list[dict] | None = None,
    period: str = DEFAULT_PERIOD,
    include_history: bool = True,
) -> list[dict]:
    """Live fetch (yfinance) -> per-instrument snapshot: config metadata +
    horizon ladder (+ raw daily history when include_history). One batched
    download for all tickers to minimise rate-limit exposure. Instruments
    that return no data are kept with an "error" marker rather than dropped,
    so the caller sees the gap. Network path -- smoke-tested, not unit-tested.
    """
    if instruments is None:
        instruments = load_instruments()
    tickers = [inst["ticker"] for inst in instruments]

    data = yf.download(
        tickers, period=period, interval="1d", group_by="ticker",
        auto_adjust=True, progress=False, threads=True,
    )
    single = len(tickers) == 1

    snapshot = []
    for inst in instruments:
        close = _extract_close(data, inst["ticker"], single)
        if close is None:
            snapshot.append({**inst, "error": "no data returned"})
            continue
        entry = {**inst, **compute_horizon_ladder(close)}
        if include_history:
            close = close.dropna()
            if close.index.tz is not None:
                close = close.tz_localize(None)
            entry["history"] = [
                [ts.date().isoformat(), float(v)] for ts, v in close.items()
            ]
        snapshot.append(entry)
    return snapshot


def _live_smoke_test() -> None:
    """Ad hoc live check against real yfinance -- not run by default (see
    __main__, which runs the offline fixture test). Call manually, e.g.
    `python -c "from news.sources.market import _live_smoke_test as f; f()"`.
    """
    for entry in fetch_market_snapshot(include_history=False):
        if "error" in entry:
            print(f"  [{entry['ticker']:>9}] {entry['label']}: {entry['error']}")
            continue
        d1 = entry["changes"].get("1d")
        ytd = entry["changes"].get("ytd")
        d1_str = f"{d1['pct']:+.2f}%" if d1 else "n/a"
        ytd_str = f"{ytd['pct']:+.2f}%" if ytd else "n/a"
        print(f"  [{entry['ticker']:>9}] {entry['label']:<24} "
              f"last={entry['latest_value']:>10.2f} ({entry['latest_date']})  "
              f"1d={d1_str:>8}  ytd={ytd_str:>8}")


if __name__ == "__main__":
    from news.sources.fixtures import (
        MARKET_LADDER_SERIES, EXPECTED_HORIZON_LADDER, AS_OF_CASES,
        MOVE_ZSCORE_DIFF_SERIES, EXPECTED_MOVE_ZSCORE_DIFF,
        MOVE_ZSCORE_FLAT_SERIES, MOVE_ZSCORE_SHORT_SERIES,
    )

    all_passed = True

    series = pd.Series(
        {pd.Timestamp(d): v for d, v in MARKET_LADDER_SERIES}
    ).sort_index()

    for target_str, expected in AS_OF_CASES:
        target = date.fromisoformat(target_str)
        actual_date, actual_val = _as_of(series, target)
        actual = (actual_date.isoformat() if actual_date else None, actual_val)
        ok = actual == tuple(expected)
        all_passed &= ok
        print(f"[{'PASS' if ok else 'FAIL'}] _as_of({target_str}) -> {actual} "
              f"(expected {tuple(expected)})")

    ladder = compute_horizon_ladder(series)

    ok = ladder["latest_value"] == EXPECTED_HORIZON_LADDER["latest_value"] \
        and ladder["latest_date"] == EXPECTED_HORIZON_LADDER["latest_date"]
    all_passed &= ok
    print(f"[{'PASS' if ok else 'FAIL'}] latest -> "
          f"{ladder['latest_value']} @ {ladder['latest_date']}")

    for horizon, exp in EXPECTED_HORIZON_LADDER["changes"].items():
        act = ladder["changes"].get(horizon)
        if exp is None:
            ok = act is None
        else:
            ok = act is not None and act["from_date"] == exp["from_date"] \
                and round(act["abs"], 6) == round(exp["abs"], 6) \
                and round(act["pct"], 4) == round(exp["pct"], 4)
        all_passed &= ok
        detail = "None" if act is None else f"{act['from_date']} abs={act['abs']:.4f} pct={act['pct']:.4f}"
        print(f"[{'PASS' if ok else 'FAIL'}] change[{horizon}] -> {detail}")

    # compute_move_zscore: known z, flat->0, short->None.
    zdiff = compute_move_zscore(MOVE_ZSCORE_DIFF_SERIES, kind="diff")
    ok = (round(zdiff["move"], 6) == EXPECTED_MOVE_ZSCORE_DIFF["move"]
          and round(zdiff["sigma"], 6) == EXPECTED_MOVE_ZSCORE_DIFF["sigma"]
          and round(zdiff["z"], 6) == EXPECTED_MOVE_ZSCORE_DIFF["z"]
          and zdiff["n"] == EXPECTED_MOVE_ZSCORE_DIFF["n"])
    all_passed &= ok
    print(f"[{'PASS' if ok else 'FAIL'}] move_zscore(diff) -> {zdiff} (expected {EXPECTED_MOVE_ZSCORE_DIFF})")

    zflat = compute_move_zscore(MOVE_ZSCORE_FLAT_SERIES, kind="diff")
    ok = zflat["z"] == 0.0 and zflat["move"] == 0.0
    all_passed &= ok
    print(f"[{'PASS' if ok else 'FAIL'}] move_zscore(flat) -> z=0.0 ({zflat})")

    zshort = compute_move_zscore(MOVE_ZSCORE_SHORT_SERIES, kind="ret")
    ok = zshort["z"] is None
    all_passed &= ok
    print(f"[{'PASS' if ok else 'FAIL'}] move_zscore(short series) -> z=None ({zshort})")

    print(f"\n{'ALL PASSED' if all_passed else 'SOME FAILED'}")
