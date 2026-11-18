"""CLI entry for stage 3 — interpret a saved snapshot's THEMES. THE PAID STEP.

    python -m news.interpreters.run [run_*.json] [--yes] [--tool-calls=N]
    python -m news.interpreters.run --self-test        # offline, mock models

Loads a snapshot (the latest in data/runs/ if no path is given), runs the
three-tier theme loop, and writes a SIBLING `run_<ts>_interpretations.json`. The
snapshot stays IMMUTABLE, so a failed write cannot corrupt it and a re-run never
clobbers a prior interpretation. The Record joins the two by `source_run`.

SEPARATE from news/run.py because this spends money. Guardrails, in the order
they fire:
  * the snapshot is version-checked, so a stale dump cannot be interpreted;
  * the gate prints the run's CEILINGS, never a predicted cost — an estimate of
    a multi-turn tool loop cannot gate spend;
  * a y/N gate runs before any API call (`--yes` bypasses; self-test never
    reaches it);
  * per-pass, per-tier and per-run token ceilings live in `interpret.py`, all
    enforced on tokens the provider reported.

AFTER a run it prints token usage, article fetches and refusals, and
suspected-injection flags — flagged content is still shown to the model, so
these lines are the record a human reviews instead.

`--tool-calls=N` overrides the per-theme cap for one run; the `=` form is
required (see the parsing note in `__main__`).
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
    """Sum token usage across all buckets into one run-level total.

    Kept split by pass as well as totalled: the two passes are two different
    providers, so the split is the only way to attribute run cost. The research
    figure carries the tool round-trips, and so a read-heavy run's bulk."""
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


# Series whose revisions are large enough that a read resting on the first print
# may not survive them; payrolls and GDP dwarf CPI here. Measured in DEVLOG
# 2026-08-06. Scoped deliberately -- flagging everything means nothing.
REVISION_SENSITIVE_REFS = frozenset({
    "PAYEMS", "GDPC1", "UNEMPLOY", "JTSJOL", "JTSQUR",
})


def _computed_envelope(output: dict, bucket: dict, tools_used: list,
                       global_context: dict | None = None,
                       prompt_flags: list | None = None) -> dict:
    """What the PIPELINE knows about a read, attached rather than asked for.

    Asking a model to restate what we already computed only buys a chance of
    being told it wrong, so `data_as_of` and every `schema.PipelineFlag` are
    derived here from the same snapshot the model was shown.

    `data_as_of` is the OLDEST date among the measures the read actually cited --
    not the run date, not the newest print. That is the ragged edge stated
    honestly: a read is only as current as its stalest binding input.

    `cited_articles` RESOLVES the positional handles before anything durable sees
    them: next week's `3.2` is a different story, so a bare id in the Record
    points at the wrong article with nothing to error on. Free here and
    impossible later -- the index dies with the run. Built through
    `prompt.build_article_index`, the single source of truth the render and
    `read_article` also use.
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
    # Only what this read cited -- the whole index would assert provenance for
    # articles the desk never mentioned.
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
    """Load a snapshot, interpret all THEMES, and write the results to a SIBLING
    file, never mutating the source. Returns the sibling path; kwargs pass
    through to run_all_themes.

    `taxonomy` is retained and unused: the theme loop routes from `themes.yaml`
    and taxonomy.yaml is retrieval-only. Kept so a caller still passing it does
    not break."""
    from news.processing.themes import assemble_theme_evidence, load_themes

    # THE VERSION GATE LIVES HERE, not in __main__. This used to be a bare
    # json.load, so the check the module docstring lists FIRST among guardrails
    # fired only on the CLI path -- every programmatic caller (a test, a
    # notebook, a future record pipeline) paid for a run against a stale
    # contract. A stale snapshot does no visible damage, which is how it cost
    # this project a paid run and a false eval finding once already.
    snapshot = load_snapshot(path)

    results = run_all_themes(snapshot, **kwargs)
    # The computed envelope rides BESIDE the model's output, never inside it, so
    # nothing downstream mistakes a derived field for a model assertion.
    #
    # The envelope is built from the SAME assembled unit the desk was shown, not
    # from `snapshot["buckets"][unit]` -- a theme id does not index that dict at
    # all, and staleness/benchmark flags have to be computed against the evidence
    # actually put in front of the model.
    cfg = load_themes()
    # The SAME context the desks were shown, so a cbank id resolves to the item
    # that carried it.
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
        "product": PRODUCT,                  # which read this is; see paths.py
        "source_run": path.name,             # provenance: which snapshot this interprets
        "as_of": snapshot.get("as_of"),      # lets the Record join without the source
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

        # judgment_abstains is the only fixture valid against all eleven theme
        # schemas -- see its docstring.
        out_path = interpret_run_file(
            tmp_path,
            research_model=fx.research_no_tool(), judgment_model=fx.judgment_abstains(),
        )
        with open(out_path, "r", encoding="utf-8") as f:
            sibling = json.load(f)

        _check(out_path.name == "run_selftest_interpretations.json",
               "output is a sibling file, not the source")

        # E5: the gate must bite for a LIBRARY caller, not only the CLI. A
        # negative probe, because the happy path passes identically whether the
        # check is there or not -- which is exactly how it went unnoticed.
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

        # The version gate + product stamp. Assert both are WRITTEN and that
        # load_interpretations accepts its own output while refusing the other
        # product's -- the happy path alone passes with the gate commented out.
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

        # The computed envelope: derived here, never asked of the model.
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

        # POSITIONAL HANDLES ARE RESOLVED BEFORE ANYTHING DURABLE SEES THEM.
        # Built directly rather than via the mock run, so the assertion pins the
        # resolution itself instead of whatever refs a fixture happens to cite.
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
    # Same cp1252-on-redirect hazard as the package's other CLIs.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if "--self-test" in sys.argv:
        # Import-surface guard, checked BEFORE the self-test imports fixtures,
        # which legitimately pull the stage-2 stack. Only the live path has been
        # imported here, so that stack must be absent: stage 3 has no business
        # holding a BigQuery client, which would look for credentials this
        # process must not carry.
        _leaked = sorted({m.split(".")[0] for m in sys.modules
                          if m.split(".")[0] in ("google", "yfinance", "spacy", "fredapi")})
        print(f"[{'PASS' if not _leaked else 'FAIL'}] live import path pulls no "
              f"stage-2 stack" + (f" -- leaked {_leaked}" if _leaked else ""))
        sys.exit(0 if (_run_selftest() and not _leaked) else 1)

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    skip_confirm = "--yes" in sys.argv
    path = Path(args[0]) if args else latest_run()
    taxonomy = load_taxonomy()

    # `--tool-calls=N` overrides the per-bucket cap for ONE run. The `=` form is
    # required: the split above drops `--`-prefixed tokens, so a space-separated
    # value would survive as args[0] and be read as the snapshot path.
    tool_calls_limit = DEFAULT_TOOL_CALLS_LIMIT
    for _a in sys.argv[1:]:
        if _a.startswith("--tool-calls="):
            tool_calls_limit = int(_a.split("=", 1)[1])

    _snapshot = load_snapshot(path)

    # The human gate before ANY paid call. It states the CEILINGS, never a
    # predicted cost -- the run budget is what actually binds, and it holds
    # whether or not anyone reads this.
    from news.processing.themes import TIERS as _TIERS
    from news.processing.themes import load_themes as _load_themes
    _tiers = {t: len(_load_themes().get(t) or {}) for t in _TIERS}

    print(f"[interpreters] PAID run -- about to interpret {path.name}")
    # Themes by tier, and what each COSTS: only the base tier carries a research
    # pass, so a bare unit count overstates the run.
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
    # The EFFECTIVE cap, never the default constant: the gate must describe the
    # run it is asking approval for.
    print(f"  hard ceilings:       {MAX_TOTAL_TOKENS_PER_PASS:,} tokens/pass, "
          f"{tool_calls_limit} tool calls/theme"
          + ("" if tool_calls_limit == DEFAULT_TOOL_CALLS_LIMIT
             else f" (OVERRIDE, default {DEFAULT_TOOL_CALLS_LIMIT})")
          + f", {TOOL_BUDGETS['read_article']} article reads/theme")

    if not skip_confirm:
        # isatty() alone is NOT sufficient: it returns True under some
        # non-interactive parents, where input() then raises EOFError -- safe,
        # but a traceback rather than the intended message. Anything other than
        # an explicit "y" means no.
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
    # Split by pass: two different providers, so one merged number cannot say
    # which to tune.
    for _pass, _model in (("research", RESEARCH_MODEL_NAME), ("judgment", JUDGMENT_MODEL_NAME)):
        p = u.get(_pass) or {}
        print(f"    {_pass:9s} ({_model}): input {p.get('input_tokens', 0):,}, "
              f"output {p.get('output_tokens', 0):,}, {p.get('requests', 0)} requests")
    # Report the budget that actually BOUND. Under per-tier reservations a run
    # stops with the run total unspent, so naming the run ceiling points the
    # reader at a limit that did not fire.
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

    # Surface the fetch layer: without this line, refusals (robots,
    # off-allowlist, blocked redirects) are silent and the strict-hop policy's
    # cost is invisible.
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

    # Suspected-injection flags, surfaced for the same reason. TWO sources,
    # covering different channels: `tools_used` carries what a model was served,
    # while INJECTION_LOG also covers prompt-time titles, which have no tool
    # result to ride on.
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
