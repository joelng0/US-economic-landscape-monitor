"""A local record of BigQuery bytes billed.

The BigQuery Sandbox gives 1TB/month free with no billing account, so there is
no invoice to read, and no Google API reports a monthly running total. That
makes the quota invisible between runs. Every real query appends one line here
and `run.py` prints the rolling 30-day total.

NOT A CONTROL. It neither refuses nor throttles — `MAX_BYTES_BILLED` and the
job's own `maximum_bytes_billed` do that. This only makes the number visible.

NOT REGENERABLE, unlike saved runs: nothing reconstructs what a query billed last
month, so don't delete it with the run artifacts. It holds no judgments, so it is
not the Record and needs no migration -- a shape change just leaves older lines
carrying fewer keys, which `rolling_total` tolerates.

Stdlib-only, so anything can read the ledger without dragging in the BigQuery
client.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
LEDGER_PATH = PROJECT_ROOT / "data" / "bq_ledger.jsonl"

# The Sandbox's free tier. Used only to render the rolling total as a share of
# quota -- nothing here enforces it.
FREE_TIER_BYTES_PER_MONTH = 1_000_000_000_000

ROLLING_WINDOW_DAYS = 30


def record_query(
    bytes_billed: int | None,
    bytes_estimated: int | None = None,
    label: str = "gdelt",
    path: Path = LEDGER_PATH,
) -> None:
    """Append one query's cost. Best-effort: a ledger write must never sink a run
    that already succeeded and already spent the bytes. Losing a line understates
    the total visibly; raising would lose the data the run just paid for."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "label": label,
            "bytes_billed": bytes_billed,
            "bytes_estimated": bytes_estimated,
        }
        # After a torn write (process died mid-line), appending blind would
        # CONCATENATE onto it and destroy this entry too -- one crash costing two
        # records. A stray blank line is skipped by rolling_total.
        needs_newline = path.exists() and path.stat().st_size > 0
        if needs_newline:
            with open(path, "rb") as f:
                f.seek(-1, 2)
                needs_newline = f.read(1) != b"\n"
        with open(path, "a", encoding="utf-8") as f:
            f.write(("\n" if needs_newline else "") + json.dumps(entry) + "\n")
    except Exception as exc:  # noqa: BLE001 - see docstring
        print(f"[bq_ledger] could not record query cost: {type(exc).__name__}: {exc}")


def rolling_total(days: int = ROLLING_WINDOW_DAYS, path: Path = LEDGER_PATH) -> dict:
    """Sum bytes billed over the trailing `days`. Skips malformed lines rather
    than raising -- a torn write must not make the ledger unreadable forever, and
    an undercount is self-evident where an exception at print time is not.

    Returns {bytes, n_queries, window_days, share_of_free_tier, unreadable}.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    total = 0
    n = 0
    unreadable = 0

    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    ts = datetime.strptime(entry["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(
                        tzinfo=timezone.utc)
                except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                    unreadable += 1
                    continue
                if ts < cutoff:
                    continue
                billed = entry.get("bytes_billed")
                if isinstance(billed, (int, float)):
                    total += int(billed)
                n += 1

    return {
        "bytes": total,
        "n_queries": n,
        "window_days": days,
        "share_of_free_tier": total / FREE_TIER_BYTES_PER_MONTH,
        "unreadable": unreadable,
    }


def format_rolling_total(days: int = ROLLING_WINDOW_DAYS, path: Path = LEDGER_PATH) -> str:
    """One line for the end of a run."""
    t = rolling_total(days, path)
    msg = (f"[bq_ledger] trailing {t['window_days']}d: {t['bytes'] / 1e9:.2f} GB "
           f"over {t['n_queries']} queries "
           f"({t['share_of_free_tier'] * 100:.2f}% of the 1TB free tier)")
    if t["unreadable"]:
        msg += f" -- {t['unreadable']} unreadable line(s) skipped"
    return msg


def _run_selftest() -> bool:
    """Offline self-test (python -m news.sources.bq_ledger). Writes to a temp
    ledger, never the real one."""
    import shutil
    import tempfile

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    tmp = Path(tempfile.mkdtemp())
    try:
        led = tmp / "ledger.jsonl"

        _check(rolling_total(path=led)["bytes"] == 0,
               "a missing ledger reads as zero, not an error")

        record_query(500_000_000, bytes_estimated=480_000_000, path=led)
        record_query(1_000_000_000, path=led)
        t = rolling_total(path=led)
        _check(t["bytes"] == 1_500_000_000 and t["n_queries"] == 2,
               "recorded queries sum over the window", f"got {t}")

        # An entry outside the window must not count -- the whole point is that
        # the total is ROLLING, not cumulative-forever.
        old = (datetime.now(timezone.utc) - timedelta(days=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(led, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": old, "label": "old", "bytes_billed": 9_000_000_000}) + "\n")
        _check(rolling_total(path=led)["bytes"] == 1_500_000_000,
               "an entry older than the window is excluded")

        # A torn write (crash mid-line) must not blind the ledger permanently.
        with open(led, "a", encoding="utf-8") as f:
            f.write('{"ts": "2026-08-0')
        t = rolling_total(path=led)
        _check(t["bytes"] == 1_500_000_000 and t["unreadable"] == 1,
               "a torn line is skipped and COUNTED, not raised", f"got {t}")

        # A None cost (job object unavailable) records the attempt without
        # inventing a number -- n_queries moves, bytes does not. This also
        # exercises appending AFTER the torn line above: the new entry must
        # survive intact rather than being swallowed by it.
        record_query(None, path=led)
        t = rolling_total(path=led)
        _check(t["bytes"] == 1_500_000_000 and t["n_queries"] == 3,
               "an unknown cost counts as a query but adds no bytes, and the "
               "append after a torn line survives", f"got {t}")

        _check("free tier" in format_rolling_total(path=led),
               "format_rolling_total renders a line")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n[bq_ledger self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    sys.exit(0 if _run_selftest() else 1)
