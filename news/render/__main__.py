"""`python -m news.render [<run_*_interpretations.json>] [--out PATH] [--self-test]`

Writes `run_<stamp>_summary.html` beside the interpretations file (newest by
default) and prints its path. Free: reads files and the Record, calls no model.

The Record is opened READ-ONLY. A view that could write would be one more
caller to audit against the append-only rules, and `open_record` migrates.
"""

import argparse
import copy
import sqlite3
import sys
import tempfile
from pathlib import Path

from news.interpreters.paths import (RUNS_DIR, latest_interpretations,
                                     load_interpretations, load_snapshot)
from news.record.store import RECORD_PATH

from news.render.summary import assert_no_remote, build_page


def summary_path(interp_path: Path) -> Path:
    return interp_path.with_name(
        interp_path.name.replace("_interpretations.json", "_summary.html"))


def _open_record_readonly(path: Path) -> sqlite3.Connection | None:
    if not path.exists():
        return None
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def render_file(interp_path: Path, out: Path | None = None,
                record_path: Path = RECORD_PATH) -> Path:
    interp = load_interpretations(interp_path)
    snap_path = RUNS_DIR / (interp.get("source_run") or "")
    snapshot = load_snapshot(snap_path)

    report, check_error = None, None
    try:
        from news.interpreters.evaluate_interpret import evaluate_interpretations
        report = evaluate_interpretations(interp, snapshot)
    except Exception as exc:  # noqa: BLE001 - shown on the page, never swallowed
        check_error = f"{type(exc).__name__}: {exc}"

    conn = _open_record_readonly(record_path)
    try:
        page = build_page(interp, snapshot, conn, report, check_error=check_error)
    finally:
        if conn is not None:
            conn.close()
    out = out or summary_path(interp_path)
    out.write_text(page, encoding="utf-8")
    return out


def _run_selftest() -> bool:
    """Offline. Both halves of the safety rule are rejection paths, so each is
    seen to reject: hostile model text must come out escaped, and a page that
    does carry a fetching tag must be refused."""
    from news.record import fixtures, store
    from news.record.ingest import ingest_file

    passed = True

    def check(name, ok):
        nonlocal passed
        print(f"  [{'ok' if ok else 'FAIL'}] {name}")
        passed &= bool(ok)

    # 1. The audit refuses every way a page could fetch, and accepts a clean one.
    clean = ("<!doctype html><html><head><meta charset='utf-8'><style>b{color:red}</style>"
             "</head><body><a href='#x'>x</a><p>&lt;img src=&quot;https://e.invalid&quot;&gt;"
             " url(https://e.invalid)</p></body></html>")
    try:
        assert_no_remote(clean)
        check("clean page with escaped hostile text passes", True)
    except AssertionError as exc:
        check(f"clean page with escaped hostile text passes ({exc})", False)
    bad_pages = {
        "remote img": "<img src='https://e.invalid/p.png'>",
        "remote link": "<a href='https://e.invalid'>x</a>",
        "protocol-relative link": "<a href='//e.invalid'>x</a>",
        "script": "<script>fetch('x')</script>",
        "stylesheet": "<link rel='stylesheet' href='https://e.invalid/s.css'>",
        "css url": "<style>body{background:url(https://e.invalid/p.png)}</style>",
        "css import": "<style>@import 'https://e.invalid/s.css';</style>",
        "inline style attr": "<p style='background:url(x)'>x</p>",
        "meta refresh": "<meta http-equiv='refresh' content='0;url=https://e.invalid'>",
        "svg": "<svg><image href='https://e.invalid/p.png'/></svg>",
    }
    for name, html_text in bad_pages.items():
        try:
            assert_no_remote(f"<html><body>{html_text}</body></html>")
            check(f"refuses {name}", False)
        except AssertionError:
            check(f"refuses {name}", True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        db = tmp / "record.db"
        conn = store.open_record(db)
        one, two = fixtures.edition_one(), fixtures.edition_two()
        ingest_file(conn, fixtures.write(one, tmp))
        ingest_file(conn, fixtures.write(two, tmp))
        conn.close()
        ro = _open_record_readonly(db)

        snapshot = {"levels": [{"measure": "UNRATE", "label": "Unemployment rate",
                                "level": 4.1, "units": "pct", "as_of": "2026-10-01",
                                "position": "below", "state": "tight",
                                "position_detail": {"benchmark_value": 4.39,
                                                    "benchmark_source": "CBO u*"}}],
                    "published": []}
        hostile = copy.deepcopy(two)
        g = hostile["interpretations"]["growth"]
        g["output"]["read"] = "Growth <img src='https://e.invalid/x.png'> holds."
        g["output"]["evidence"].append({"ref": "3.2", "role": "reported_in_news"})
        g["computed"]["cited_articles"] = {
            "3.2": {"url": "https://e.invalid/a", "title": "<script>x</script>"}}
        report = {"summary": {"total_hard_fails": 1, "findings_by_code": {"x": 1}},
                  "buckets": {"growth": {"findings": [
                      {"code": "hallucinated_citation", "severity": "hard",
                       "message": "cited <b>NOPE</b>"}]}}}

        page = build_page(hostile, snapshot, ro, report)
        check("hostile read is escaped", "&lt;img src=" in page and "<img" not in page)
        check("cited article url shown as text, never a link",
              "https://e.invalid/a" in page and "href='https" not in page)
        check("Check A finding shown under its desk", "hallucinated_citation" in page)
        check("edition number from the Record", "Edition 2 of 2" in page)
        growth_row = page[page.index("href='#growth'"):].split("</tr>", 1)[0]
        check("growth derives unchanged (breadth/persistence only moved)",
              "<td>unchanged" in growth_row)
        check("trade state change listed in what-changed",
              "modest restriction" in page and "substantial restriction" in page)
        check("benchmark rendered beside the level", "CBO u*" in page)
        check("no short-gap banner at 7 days", "days since the previous" not in page)

        orphan = copy.deepcopy(two)
        orphan["source_run"] = "run_20990101T000000Z.json"
        page = build_page(orphan, snapshot, ro, None, check_error="boom")
        check("un-ingested file says so", "Not in the Record yet" in page)
        check("a failed check is shown, not hidden", "did not run" in page and "boom" in page)

        page = build_page(two, snapshot, None, report)
        check("renders with no Record at all", "Not in the Record yet" in page)
        ro.close()

    print("[render self-test] " + ("PASSED" if passed else "FAILED"))
    return passed


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="python -m news.render")
    parser.add_argument("interpretations", nargs="?", type=Path,
                        help="run_*_interpretations.json (default: newest)")
    parser.add_argument("--out", type=Path, help="output path (default: beside the file)")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        return 0 if _run_selftest() else 1
    path = args.interpretations or latest_interpretations()
    out = render_file(path, args.out)
    print(f"[render] wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
