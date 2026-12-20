"""Interpret (stage 3), THE PAID STEP.

    python -m news.interpreters.run [run_*.json] [--yes] [--tool-calls=N]
    python -m news.interpreters.run --self-test        # offline, mock models

Runs the theme agents on a snapshot (default: the latest) and writes
`run_<ts>_interpretations.json` beside it; the snapshot is never modified.

Before spending: a version check, then a y/N prompt showing the token ceilings
(`--yes` skips it). Ceilings are enforced in interpret.py on reported tokens.
Afterwards it prints token use, article fetches and injection flags.
"""

import json
import sys
from pathlib import Path

from news.interpreters.client import JUDGMENT_MODEL_NAME, RESEARCH_MODEL_NAME
from news.interpreters.config import load_taxonomy
from news.interpreters.interpret import (
    DEFAULT_TOOL_CALLS_LIMIT,
    ERROR_BASE_INCOMPLETE,
    ERROR_RUN_BUDGET,
    ERROR_TIER_BUDGET,
    MAX_TOTAL_TOKENS_PER_PASS,
    MAX_TOTAL_TOKENS_PER_RUN,
    TIER_BUDGET_SHARE,
    _extract_global_context,
    run_all_themes,
)
from news.interpreters.paths import (
    INTERPRETATIONS_VERSION,
    PRODUCT,
    SNAPSHOT_VERSION,
    interpretations_path,
    latest_run,
    load_snapshot,
)
from news.interpreters.tools import TOOL_BUDGETS


def _aggregate_usage(results: dict) -> dict:
    """Run-level token totals, also split by pass (two different providers)."""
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


# Series revised heavily enough to make a read provisional (DEVLOG 2026-08-06).
REVISION_SENSITIVE_REFS = frozenset({
    "PAYEMS", "GDPC1", "UNEMPLOY", "JTSJOL", "JTSQUR",
})


def _computed_envelope(output: dict, bucket: dict, tools_used: list,
                       global_context: dict | None = None,
                       prompt_flags: list | None = None) -> dict:
    """Facts the pipeline computes about a read, so the model is not asked:

    `data_as_of`: the oldest date among the measures the read cited.
    pipeline flags: e.g. revision-sensitive or stale inputs.
    `cited_articles`: article ids like `3.2` resolved to url + title, since the
        ids mean nothing after this run.
    """
    from news.interpreters.prompt import build_article_index, build_cbank_index

    evidence = bucket.get("evidence") or {}
    cited = {((ev or {}).get("ref") or "").strip() for ev in output.get("evidence") or []}

    titles = {}
    for c in bucket.get("clusters") or []:
        for a in c.get("articles") or []:
            if a.get("url"):
                titles[a["url"]] = a.get("title")
    index = build_article_index(bucket.get("clusters") or [])
    index.update(build_cbank_index(global_context))
    for item in (global_context or {}).get("central_bank", []):
        if item.get("url"):
            titles.setdefault(item["url"], item.get("title"))
    # Only the articles this read cited.
    cited_articles = {cid: {"url": url, "title": titles.get(url)}
                      for cid, url in index.items() if cid in cited}

    dates = [lv.get("as_of") for lv in evidence.get("levels") or []
             if lv.get("measure") in cited and lv.get("as_of")]
    flags = []
    if any(not fp.get("fresh") for fp in evidence.get("fresh_prints") or []
           if fp.get("ref") in cited):
        flags.append("stale_print")
    if any(lv.get("position") is None for lv in evidence.get("levels") or []
           if lv.get("measure") in cited):
        flags.append("benchmark_absent")
    if any((c.get("result") or {}).get("injection_flags")
           for c in tools_used or [] if isinstance(c, dict)):
        flags.append("injection_flagged")
    if prompt_flags:
        flags.append("prompt_flagged")
    if cited & REVISION_SENSITIVE_REFS:
        flags.append("revision_sensitive")

    return {"data_as_of": min(dates) if dates else None, "pipeline_flags": flags,
            "cited_articles": cited_articles}


def interpret_run_file(path: Path, taxonomy: dict | None = None, **kwargs) -> Path:
    """Interpret every theme and write the interpretations file; returns its
    path. `taxonomy` is unused, kept for old callers."""
    from news.processing.themes import assemble_theme_evidence, load_themes

    # Version check here, so every caller gets it, not just the CLI.
    snapshot = load_snapshot(path)

    results = run_all_themes(snapshot, **kwargs)
    # Computed facts sit beside the model's output, never inside it, and are
    # built from the same evidence the desk was shown.
    cfg = load_themes()
    global_context = _extract_global_context(snapshot)
    for unit, entry in results.items():
        if entry.get("output") is None:
            continue
        try:
            supplied = assemble_theme_evidence(snapshot, unit, cfg)
        except KeyError:
            supplied = {}
        entry["computed"] = _computed_envelope(
            entry["output"], supplied, entry.get("tools_used") or [],
            global_context, entry.get("prompt_flags"))

    out = {
        "interpretations_version": INTERPRETATIONS_VERSION,
        "product": PRODUCT,
        "source_run": path.name,             # the snapshot this interprets
        "as_of": snapshot.get("as_of"),
        "usage_total": _aggregate_usage(results),
        "interpretations": results,
    }

    out_path = interpretations_path(path)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)
    return out_path


def _run_selftest() -> bool:
    """Offline: a full run on fixtures with mock models."""
    import shutil
    import tempfile

    from news.interpreters import fixtures as fx

    passed = True

    def _check(ok: bool, label: str) -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}")

    from news.processing.themes import TIERS, load_themes

    snap = fx.INTERP_SNAPSHOT
    theme_ids = [t for tier in TIERS for t in (load_themes().get(tier) or {})]

    tmp_dir = Path(tempfile.mkdtemp())
    tmp_path = tmp_dir / "run_selftest.json"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(snap, f, default=str)
        source_bytes = tmp_path.read_bytes()  # to prove immutability below

        # The one fixture valid for all eleven themes.
        out_path = interpret_run_file(
            tmp_path,
            research_model=fx.research_no_tool(), judgment_model=fx.judgment_abstains(),
        )
        with open(out_path, "r", encoding="utf-8") as f:
            sibling = json.load(f)

        _check(out_path.name == "run_selftest_interpretations.json",
               "output is a sibling file, not the source")

        # A stale snapshot is refused for a library caller too.
        stale_path = tmp_dir / "run_stale.json"
        with open(stale_path, "w", encoding="utf-8") as f:
            json.dump({**snap, "snapshot_version": SNAPSHOT_VERSION - 1},
                      f, default=str)
        _refused = False
        try:
            interpret_run_file(
                stale_path,
                research_model=fx.research_no_tool(),
                judgment_model=fx.judgment_abstains())
        except RuntimeError as exc:
            _refused = "snapshot_version" in str(exc)
        _check(_refused,
               "interpret_run_file REFUSES an off-contract snapshot -- the gate "
               "is in the function, not only in __main__")
        _check(tmp_path.read_bytes() == source_bytes,
               "source snapshot is left byte-for-byte immutable")
        _check("interpretations" in sibling, "interpretations written to the sibling")
        _check(sibling.get("source_run") == tmp_path.name,
               "sibling records its source_run provenance")
        _check(list(sibling["interpretations"]) == theme_ids,
               "one interpretation entry per THEME, in tier order")
        _check(all(v["error"] is None and v["output"] is not None
                   for v in sibling["interpretations"].values()),
               "every theme interpreted, no errors")
        _check(all(v["output"]["theme"] == tid
                   for tid, v in sibling["interpretations"].items()),
               "each entry's output is labelled with its own theme id")
        _check("computed" in sibling["interpretations"]["inflation"],
               "the computed envelope is attached per theme -- built from the "
               "ASSEMBLED unit, since a theme id does not index snapshot['buckets']")
        _check(sibling["as_of"] == snap["as_of"], "sibling carries as_of for joining")

        # Version and product stamps are written, and another product's file is
        # refused.
        from news.interpreters.paths import PRODUCT, load_interpretations
        _check(sibling.get("interpretations_version") == INTERPRETATIONS_VERSION
               and sibling.get("product") == PRODUCT,
               "sibling carries its version stamp and product")
        _check(load_interpretations(out_path)["product"] == PRODUCT,
               "load_interpretations accepts a current sibling")
        _wrong_product = False
        try:
            load_interpretations(out_path, product="shadow_book")
        except RuntimeError:
            _wrong_product = True
        _check(_wrong_product,
               "load_interpretations REFUSES a file the other product wrote")

        # The computed envelope.
        _env = sibling["interpretations"]["inflation"]["computed"]
        _check("pipeline_flags" in _env and "data_as_of" in _env,
               "every interpreted unit carries a computed envelope")
        _check("pipeline_flags" not in sibling["interpretations"]
               ["inflation"]["output"],
               "the envelope sits BESIDE the model output, not inside it")

        # A prompt-time flag becomes `prompt_flagged`; no flags, no pipeline flag.
        _flagged_env = _computed_envelope(
            {"evidence": []}, {"evidence": {}}, [], None,
            [{"channel": "article_title", "ref": "1.1", "flags": ["imperative_override"]}])
        _clean_env = _computed_envelope({"evidence": []}, {"evidence": {}}, [], None, [])
        _check("prompt_flagged" in _flagged_env["pipeline_flags"]
               and "injection_flagged" not in _flagged_env["pipeline_flags"]
               and "prompt_flagged" not in _clean_env["pipeline_flags"],
               "a prompt-time flag sets prompt_flagged -- and only that, so the "
               "Record surfaces it without quarantining the read")

        # Article ids are resolved to url + title.
        from news.interpreters.prompt import build_article_index
        _clusters = [{"size": 2, "signals": {}, "articles": [
            {"title": "Housing starts fell", "url": "https://x.test/h",
             "source": "reuters.com"},
            {"title": "Unrelated", "url": "https://x.test/u",
             "source": "ft.com"}]}]
        _unit = {"clusters": _clusters, "evidence": {}}
        _out = {"evidence": [{"ref": "1.1", "role": "reported_in_news"},
                             {"ref": "UNRATE", "role": "level"}]}
        _res = _computed_envelope(_out, _unit, [])["cited_articles"]
        _check(_res.get("1.1", {}).get("url") == "https://x.test/h",
               "a cited article id resolves to its URL -- the id alone is "
               "meaningless next week, when 1.1 is a different story")
        _check(_res["1.1"]["title"] == "Housing starts fell",
               "...and carries the title, so the Record is readable without "
               "refetching a url that may be dead")
        _check(set(_res) == {"1.1"},
               "ONLY what the read cited is resolved: storing the whole index "
               "would assert provenance for articles nobody mentioned")
        _check(build_article_index(_clusters)["1.2"] == "https://x.test/u"
               and "1.2" not in _res,
               "the uncited article is in the INDEX but not in the envelope -- "
               "one source of truth, two different questions")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    print(f"[interpreters.run self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    # UTF-8 output even when redirected on Windows.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if "--self-test" in sys.argv:
        # The paid process must not have imported the retrieval stack (BigQuery
        # and its credentials). Checked before fixtures import it.
        _leaked = sorted({m.split(".")[0] for m in sys.modules
                          if m.split(".")[0] in ("google", "yfinance", "spacy", "fredapi")})
        print(f"[{'PASS' if not _leaked else 'FAIL'}] live import path pulls no "
              f"stage-2 stack" + (f" -- leaked {_leaked}" if _leaked else ""))
        sys.exit(0 if (_run_selftest() and not _leaked) else 1)

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    skip_confirm = "--yes" in sys.argv
    path = Path(args[0]) if args else latest_run()
    taxonomy = load_taxonomy()

    # `=` form required: a separate value would be read as the snapshot path.
    tool_calls_limit = DEFAULT_TOOL_CALLS_LIMIT
    for _a in sys.argv[1:]:
        if _a.startswith("--tool-calls="):
            tool_calls_limit = int(_a.split("=", 1)[1])

    _snapshot = load_snapshot(path)

    # The approval prompt before any paid call. Shows ceilings, not an estimate.
    from news.processing.themes import TIERS as _TIERS
    from news.processing.themes import load_themes as _load_themes
    _tiers = {t: len(_load_themes().get(t) or {}) for t in _TIERS}

    print(f"[interpreters] PAID run -- about to interpret {path.name}")
    # Only base themes have a research pass.
    print(f"  themes:              {sum(_tiers.values())} "
          + ", ".join(f"{n} {t}" for t, n in _tiers.items()))
    print(f"  model calls:         {_tiers['base']} research + "
          f"{sum(_tiers.values())} judgment "
          f"(derived/synthesis are single-pass, no tools)")
    print(f"  models:              research {RESEARCH_MODEL_NAME}, "
          f"judgment {JUDGMENT_MODEL_NAME}")
    print(f"  run token budget:    {MAX_TOTAL_TOKENS_PER_RUN:,} "
          f"(enforced on REPORTED usage; themes past it are not attempted)")
    print(f"  reserved per tier:   "
          + ", ".join(f"{t} {int(MAX_TOTAL_TOKENS_PER_RUN * s):,}"
                      for t, s in TIER_BUDGET_SHARE.items()))
    # The cap this run will actually use.
    print(f"  hard ceilings:       {MAX_TOTAL_TOKENS_PER_PASS:,} tokens/pass, "
          f"{tool_calls_limit} tool calls/theme"
          + ("" if tool_calls_limit == DEFAULT_TOOL_CALLS_LIMIT
             else f" (OVERRIDE, default {DEFAULT_TOOL_CALLS_LIMIT})")
          + f", {TOOL_BUDGETS['read_article']} article reads/theme")

    if not skip_confirm:
        # Anything but an explicit "y" (including EOF) means no.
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
    for _pass, _model in (("research", RESEARCH_MODEL_NAME), ("judgment", JUDGMENT_MODEL_NAME)):
        p = u.get(_pass) or {}
        print(f"    {_pass:9s} ({_model}): input {p.get('input_tokens', 0):,}, "
              f"output {p.get('output_tokens', 0):,}, {p.get('requests', 0)} requests")
    # Name the budget that actually stopped the run.
    _interps = json.load(open(out_path, encoding="utf-8"))["interpretations"]
    _by_tier: dict[str, list[str]] = {}
    for _t, _e in _interps.items():
        _err = _e.get("error") or ""
        if _err.startswith(ERROR_TIER_BUDGET):
            _by_tier.setdefault(_e.get("tier") or "?", []).append(_t)
        elif _err == ERROR_RUN_BUDGET:
            _by_tier.setdefault("run", []).append(_t)
    for _tier, _unrun in _by_tier.items():
        _reserved = int(MAX_TOTAL_TOKENS_PER_RUN * TIER_BUDGET_SHARE.get(_tier, 1.0))
        print(f"[interpreters] {_tier.upper()} TIER BUDGET EXHAUSTED -- its reserved "
              f"{_reserved:,} tokens ran out; {len(_unrun)} theme(s) not attempted: "
              f"{', '.join(_unrun)}")
    if _by_tier:
        print(f"    (run ceiling {MAX_TOTAL_TOKENS_PER_RUN:,}, "
              f"{u.get('total_tokens', 0):,} spent -- the ceiling is not what "
              f"bound; raise that tier's share, or the ceiling both scale from)")

    # Article fetches and refusals.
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

    # Injection flags, from tool results and from INJECTION_LOG (prompt-time
    # titles).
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
