"""CLI entry for stage 3 — interpret a saved snapshot's buckets. THE PAID STEP.

    python -m news.interpreters.run [run_*.json] [--yes] [--tool-calls=N]
    python -m news.interpreters.run --self-test        # offline, mock models

Loads a stage-1/2 snapshot (latest in data/runs/ if no path given), runs the
per-bucket interpreters (`interpret.run_all_buckets`), and writes results to a
SIBLING file `run_<ts>_interpretations.json`. The source snapshot is left
IMMUTABLE, so a failed write cannot corrupt it and a re-run (or an A/B model
comparison) never clobbers a prior interpretation. Stage 4 joins the two by
`source_run`/`as_of`.

Deliberately SEPARATE from news/run.py (free stages 1-2), because this spends
money -- the same cost-consciousness as BigQuery's MAX_BYTES_BILLED. Guardrails,
in the order they fire:
  * the snapshot is version-checked first, so a stale frozen dump cannot be
    silently interpreted (paths.load_snapshot),
  * the gate prints the run's CEILINGS, never a predicted cost (see DEVLOG
    2026-08-02 for why an estimate cannot gate spend),
  * a y/N gate runs before any API call -- bypass with --yes; --self-test and
    the mock paths never reach it,
  * per-pass and per-RUN token ceilings and the per-bucket tool-call cap live in
    interpret.py, all enforced on tokens the provider reported.

AFTER a run it prints three summaries, because a control nobody reads is half a
control: token usage; article fetches + refusals (article.REFUSAL_LOG); and
suspected-injection flags (sanitize.INJECTION_LOG plus the flags persisted in
tools_used). Flagged content is still shown to the model -- flag, never drop --
so those lines are the record a human reviews afterwards.

`--tool-calls=N` overrides the per-bucket cap for one run; the `=` form is
required (see the parsing note in __main__).
"""

import json
import sys
from pathlib import Path

from news.interpreters.client import JUDGMENT_MODEL_NAME, RESEARCH_MODEL_NAME
from news.interpreters.config import load_taxonomy
from news.interpreters.interpret import (
    DEFAULT_TOOL_CALLS_LIMIT,
    ERROR_RUN_BUDGET,
    MAX_TOTAL_TOKENS_PER_PASS,
    MAX_TOTAL_TOKENS_PER_RUN,
    run_all_buckets,
)
from news.interpreters.paths import interpretations_path, latest_run, load_snapshot
from news.interpreters.tools import TOOL_BUDGETS


def _aggregate_usage(results: dict) -> dict:
    """Sum token usage across all buckets into one run-level total (per-bucket
    usage is recorded by run_all_buckets' seam).

    Kept split by pass as well as totalled: the two passes are two different
    providers, so the split is the only way to attribute run cost. The research
    figure carries the tool round-trips, and so the bulk of a read-heavy run."""
    tin = tout = treq = 0
    passes = {name: {"input_tokens": 0, "output_tokens": 0, "requests": 0}
              for name in ("research", "judgment")}
    for entry in results.values():
        u = entry.get("usage")
        if not u:
            continue
        tin += u.get("input_tokens", 0)
        tout += u.get("output_tokens", 0)
        treq += u.get("requests", 0)
        for name, acc in passes.items():
            p = u.get(name) or {}
            for field in acc:
                acc[field] += p.get(field, 0)
    return {**passes, "input_tokens": tin, "output_tokens": tout,
            "requests": treq, "total_tokens": tin + tout}


def interpret_run_file(path: Path, taxonomy: dict, **kwargs) -> Path:
    """Load a snapshot file, interpret all buckets, and write the results to a
    SIBLING file (never mutating the source snapshot). Returns the sibling path.
    kwargs pass through to run_all_buckets (model injection for the self-test)."""
    with open(path, "r", encoding="utf-8") as f:
        snapshot = json.load(f)

    results = run_all_buckets(snapshot, taxonomy, **kwargs)
    out = {
        "source_run": path.name,             # provenance: which snapshot this interprets
        "as_of": snapshot.get("as_of"),      # lets stage 4 join without opening the source
        "usage_total": _aggregate_usage(results),  # run-level token total (0 on mock runs)
        "interpretations": results,
    }

    out_path = interpretations_path(path)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)
    return out_path


def _run_selftest() -> bool:
    """Offline: interpret_run_file over a temp copy of the scoring fixture with
    mock models -- no network/key/spend. Asserts interpretations are written for
    every bucket and the file round-trips."""
    import shutil
    import tempfile

    from news.interpreters import fixtures as fx

    passed = True

    def _check(ok: bool, label: str) -> None:
        nonlocal passed
        passed &= ok
        print(f"[{'PASS' if ok else 'FAIL'}] {label}")

    snap = fx.INTERP_SNAPSHOT
    taxonomy = {b: {"specialist_brief": f"You are the {b} desk."} for b in snap["buckets"]}

    tmp_dir = Path(tempfile.mkdtemp())
    tmp_path = tmp_dir / "run_selftest.json"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(snap, f, default=str)
        source_bytes = tmp_path.read_bytes()  # to prove immutability below

        out_path = interpret_run_file(
            tmp_path, taxonomy,
            research_model=fx.research_no_tool(), judgment_model=fx.judgment_model(),
        )
        with open(out_path, "r", encoding="utf-8") as f:
            sibling = json.load(f)

        _check(out_path.name == "run_selftest_interpretations.json",
               "output is a sibling file, not the source")
        _check(tmp_path.read_bytes() == source_bytes,
               "source snapshot is left byte-for-byte immutable")
        _check("interpretations" in sibling, "interpretations written to the sibling")
        _check(sibling.get("source_run") == tmp_path.name,
               "sibling records its source_run provenance")
        _check(set(sibling["interpretations"]) == set(snap["buckets"]),
               "one interpretation entry per bucket")
        _check(all(v["error"] is None and v["output"] is not None
                   for v in sibling["interpretations"].values()),
               "every bucket interpreted, no errors")
        _check(sibling["as_of"] == snap["as_of"], "sibling carries as_of for joining")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    print(f"[interpreters.run self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    # Consistency with the package's other CLIs (cp1252-on-redirect, DEVLOG
    # 2026-07-30). This one prints only paths/counts today, but the sibling
    # filename is model-independent only by luck.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if "--self-test" in sys.argv:
        # Import-surface guard, checked BEFORE the self-test imports fixtures
        # (fixtures.py legitimately pulls the stage-2 stack -- it derives its
        # snapshot from the real scoring.annotate_snapshot). At this point only
        # the live path has been imported, so the stage-2 stack must be absent:
        # stage 3 has no business holding a BigQuery client, which would look
        # for Application Default Credentials this process must not carry.
        _leaked = sorted({m.split(".")[0] for m in sys.modules
                          if m.split(".")[0] in ("google", "yfinance", "spacy", "fredapi")})
        print(f"[{'PASS' if not _leaked else 'FAIL'}] live import path pulls no "
              f"stage-2 stack" + (f" -- leaked {_leaked}" if _leaked else ""))
        sys.exit(0 if (_run_selftest() and not _leaked) else 1)

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    skip_confirm = "--yes" in sys.argv
    path = Path(args[0]) if args else latest_run()
    taxonomy = load_taxonomy()

    # `--tool-calls=N` overrides the per-bucket cap for ONE run (model sweeps).
    # The `=` form is required: the arg split above drops `--`-prefixed tokens,
    # so a space-separated value would survive as args[0] and be read as the
    # snapshot path.
    tool_calls_limit = DEFAULT_TOOL_CALLS_LIMIT
    for _a in sys.argv[1:]:
        if _a.startswith("--tool-calls="):
            tool_calls_limit = int(_a.split("=", 1)[1])

    _snapshot = load_snapshot(path)

    # The human-in-the-loop gate before ANY paid call. It states the ceilings,
    # never a predicted cost -- the run budget is the control that actually
    # binds, and it holds whether or not anyone reads this.
    print(f"[interpreters] PAID run -- about to interpret {path.name}")
    print(f"  buckets:             {len(_snapshot.get('buckets', {}))}")
    print(f"  models:              research {RESEARCH_MODEL_NAME}, "
          f"judgment {JUDGMENT_MODEL_NAME}")
    print(f"  run token budget:    {MAX_TOTAL_TOKENS_PER_RUN:,} "
          f"(enforced on REPORTED usage; buckets past it are not attempted)")
    # Report the EFFECTIVE cap, never the default constant -- the gate must
    # describe the run it is asking approval for.
    print(f"  hard ceilings:       {MAX_TOTAL_TOKENS_PER_PASS:,} tokens/pass, "
          f"{tool_calls_limit} tool calls/bucket"
          + ("" if tool_calls_limit == DEFAULT_TOOL_CALLS_LIMIT
             else f" (OVERRIDE, default {DEFAULT_TOOL_CALLS_LIMIT})")
          + f", {TOOL_BUDGETS['read_article']} article reads/bucket")

    if not skip_confirm:
        # isatty() is NOT sufficient on its own: it returns True under some
        # non-interactive parents, and input() then raises EOFError. That fails
        # safe but crashes with a traceback instead of the intended message, so
        # the read is guarded too. Anything other than an explicit "y" means no.
        if not sys.stdin.isatty():
            print("[interpreters] non-interactive stdin; pass --yes to run unattended. Aborted.")
            sys.exit(1)
        try:
            reply = input("[interpreters] proceed with the PAID run? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n[interpreters] no confirmation received; pass --yes to run "
                  "unattended. Aborted -- no API calls made.")
            sys.exit(1)
        if reply != "y":
            print("[interpreters] aborted -- no API calls made.")
            sys.exit(0)

    print(f"[interpreters] interpreting {path.name} ...")
    out_path = interpret_run_file(path, taxonomy, tool_calls_limit=tool_calls_limit)
    with open(out_path, "r", encoding="utf-8") as f:
        u = json.load(f).get("usage_total", {})
    print(f"[interpreters] wrote interpretations into {out_path}")
    print(f"[interpreters] TOKENS USED -- input {u.get('input_tokens', 0):,}, "
          f"output {u.get('output_tokens', 0):,}, total {u.get('total_tokens', 0):,} "
          f"({u.get('requests', 0)} requests)")
    # Split by pass, because the two passes are two different providers -- one
    # merged number cannot tell you which one to tune.
    for _pass, _model in (("research", RESEARCH_MODEL_NAME), ("judgment", JUDGMENT_MODEL_NAME)):
        p = u.get(_pass) or {}
        print(f"    {_pass:9s} ({_model}): input {p.get('input_tokens', 0):,}, "
              f"output {p.get('output_tokens', 0):,}, {p.get('requests', 0)} requests")
    _unrun = [b for b, e in json.load(open(out_path, encoding="utf-8"))["interpretations"].items()
              if e.get("error") == ERROR_RUN_BUDGET]
    if _unrun:
        print(f"[interpreters] RUN BUDGET EXHAUSTED at {MAX_TOTAL_TOKENS_PER_RUN:,} tokens -- "
              f"{len(_unrun)} bucket(s) not attempted: {', '.join(_unrun)}")

    # B5c: surface the fetch layer. A security control nobody reads is half a
    # control -- without this line, refusals (robots, off-allowlist, blocked
    # redirects) are silent and the strict-hop policy's cost is invisible.
    from news.sources.article import REFUSAL_LOG, refusal_summary
    from news.sources.sanitize import INJECTION_LOG, injection_summary

    _tools_used = [t for e in json.load(open(out_path, encoding="utf-8"))["interpretations"].values()
                   for t in (e.get("tools_used") or [])]
    reads = sum(1 for t in _tools_used if t.get("tool") == "read_article")
    refused = refusal_summary()
    if reads or refused:
        detail = ", ".join(f"{n} {code}" for code, n in sorted(refused.items())) or "none"
        print(f"[interpreters] ARTICLE FETCHES -- {reads} read_article call(s); "
              f"refusals: {detail}")
        for r in REFUSAL_LOG[:5]:
            print(f"    refused {r['code']}: {r['detail']}  <{r['url'][:70]}>")

    # Phase 2b. Suspected-injection flags, surfaced for the same reason refusals
    # are: a control nobody reads is half a control. Two sources, because they
    # cover different channels -- tools_used carries what a model was actually
    # served (persisted in the sibling file), while INJECTION_LOG also covers
    # prompt-time titles, which have no tool result to ride on.
    flagged_reads = [t for t in _tools_used if (t.get("result") or {}).get("injection_flags")]
    by_channel = injection_summary()
    if flagged_reads or by_channel:
        print(f"[interpreters] UNTRUSTED CONTENT -- {len(flagged_reads)} tool "
              f"result(s) flagged; by channel: "
              f"{', '.join(f'{n} {ch}' for ch, n in sorted(by_channel.items())) or 'none'}")
        for entry in INJECTION_LOG[:5]:
            print(f"    flagged {entry['channel']} <{entry['ref'][:50]}>: "
                  f"{', '.join(entry['flags'])}")
        print("    NOTE: flagged content was still shown to the model (flag, "
              "never drop) -- review the read before trusting it.")
