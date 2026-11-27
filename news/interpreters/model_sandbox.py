"""Model comparison sandbox for the stage-3 JUDGMENT tier -- makes REAL, paid
API calls. Never wired into any self-test or automatic path; run manually.

Three paid, manual tools. The two comparisons share ONE research digest — the
research pass runs once, so they isolate the judgment model rather than research
variance; the placebo skips research entirely, for the reason given below.

  compare_judgment_models  every `CANDIDATES` model on the same evidence, with
                           tokens, cost and latency side by side.
  check_consistency        Check B: one model, the judgment pass repeated N
                           times, to test whether low temperature is stable.
                           Per CATEGORICAL field (found by schema introspection,
                           prose excluded) the modal value and agreement rate,
                           plus pairwise Jaccard over cited refs.
  check_placebo            Check C, placebo half: a week where every number is
                           present and none of them moved. Reports how often the
                           desk manufactured a directional impulse or a
                           moderate/high importance out of it. No research pass —
                           a quiet week has no news by definition, which scopes
                           this to the judgment tier.

RIGOR: the token/cost/latency numbers are objective. Eyeballing the outputs for
"quality" is NOT -- no ground truth, one subjective read, a handful of units.

  compare_research_models  every `RESEARCH_CANDIDATES` model on the same
                           themes: tool calls, tokens, and a literal fidelity
                           tripwire (bracketed article ids that resolve, digest
                           numbers found verbatim in the prompt or a tool result).

Usage:
    python -m news.interpreters.model_sandbox [theme] [run_json]
    python -m news.interpreters.model_sandbox --consistency [theme] [n] [run_json]
    python -m news.interpreters.model_sandbox --placebo [theme] [n] [run_json]
    python -m news.interpreters.model_sandbox --research-compare theme [theme ...]
    python -m news.interpreters.model_sandbox --self-test   # offline, no spend

`--model=<text>` picks the CANDIDATES entry whose label contains <text> for
--consistency/--placebo (default: the first). `--research=<model id>` sets the
research model for the modes that run one (default: the pinned research model).

Needs ANTHROPIC_API_KEY and DEEPSEEK_API_KEY. A candidate whose key is missing
is skipped with a message, not a crash.
"""

import json
import re
import sys
import time
import copy
import typing
from collections import Counter
from enum import Enum
from pathlib import Path
from typing import Literal

from pydantic_ai import Agent, PromptedOutput
from pydantic_ai.usage import UsageLimits

from news.interpreters.client import (
    RESEARCH_MODEL_NAME,
    anthropic_model,
    deepseek_model,
    model_settings_for,
)
from news.interpreters.interpret import (
    DEFAULT_TOOL_CALLS_LIMIT,
    _RESEARCH_SUFFIX,
    _deps_from_snapshot,
    _extract_global_context,
    _tool_calls_fired,
)
from news.interpreters.evaluate_interpret import check_impulse_axis, check_numbers
from news.interpreters.paths import latest_run, load_snapshot, sandbox_path
from news.interpreters.prompt import build_judgment_prompt, build_research_prompt
from news.interpreters.schema import schema_for
from news.interpreters.tools import extended_history, wikipedia_lookup

# Candidates for the JUDGMENT tier. label -> (family, model_name).
# A THEME id, not a bucket id: `_theme_setup` resolves against themes.yaml, and
# the old default `monetary_policy` is a bucket that themes v3 has no theme for,
# so the documented no-arg invocation raised before any call was made.
# `policy_stance` also carries `extra_states`, so a repeat exercises the second
# frozen enum.
DEFAULT_THEME = "policy_stance"

# The first entry is the pinned default (`--model` falls back to it). DeepSeek
# offers no dated snapshot to pin. Opus 5.5 is a synthesis-only candidate: Checks
# B and C run on a base theme, so for it only the side-by-side is meaningful.
CANDIDATES: dict[str, tuple[str, str]] = {
    "deepseek-v4-pro (current default)": ("deepseek", "deepseek-v4-pro"),
    "deepseek-flash (V4.1-Flash)": ("deepseek", "deepseek-flash"),
    "claude-sonnet-5-5": ("anthropic", "claude-sonnet-5-5"),
    "claude-opus-5-5 (synthesis candidate)": ("anthropic", "claude-opus-5-5"),
}

RESEARCH_CANDIDATES: tuple[str, ...] = ("claude-haiku-4-5-20251001", "claude-haiku-5-5")

# Approximate $/1M tokens (input, output), for a RELATIVE sense of cost only --
# not billing-accurate. DeepSeek at PEAK rates (off-peak is half); Haiku 5.5 at
# its <=100K-token-prompt rate. Omit a model here to skip its cost math.
APPROX_PRICE_PER_M: dict[str, tuple[float, float]] = {
    "deepseek-flash": (0.30, 1.20),
    "deepseek-v4-pro": (1.32, 3.96),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-haiku-4-5-20251001": (1.00, 5.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


def _pick_candidate(text: str | None) -> str:
    """The CANDIDATES label containing `text` (case-insensitive); the first when
    `text` is None. Ambiguity or no match is an error, never a silent default."""
    if text is None:
        return next(iter(CANDIDATES))
    hits = [lab for lab in CANDIDATES if text.lower() in lab.lower()]
    if len(hits) != 1:
        raise ValueError(f"--model={text!r} matches {hits or 'nothing'}; "
                         f"candidates: {list(CANDIDATES)}")
    return hits[0]


def _build_candidate(family: str, model_name: str):
    if family == "deepseek":
        return deepseek_model(model_name)
    if family == "anthropic":
        return anthropic_model(model_name)
    raise ValueError(f"unknown model family: {family}")


def _run_research_once(bucket_name: str, bucket: dict, brief: str,
                        global_context: dict, deps,
                        research_model: str | None = None,
                        return_run: bool = False):
    """Real research pass, run ONCE -- its digest is then reused for every
    judgment candidate so the comparison isolates judgment quality."""
    model_name = research_model or RESEARCH_MODEL_NAME
    prompt = build_research_prompt(bucket_name, bucket, global_context)
    agent = Agent(
        anthropic_model(model_name),
        output_type=str,
        deps_type=type(deps),
        instructions=brief + _RESEARCH_SUFFIX,
        tools=[extended_history, wikipedia_lookup],
    )
    res = agent.run_sync(
        prompt, deps=deps,
        usage_limits=UsageLimits(tool_calls_limit=DEFAULT_TOOL_CALLS_LIMIT),
        model_settings=model_settings_for(model_name),
    )
    if return_run:
        return res.output, _tool_calls_fired(res), res, prompt
    return res.output, _tool_calls_fired(res)


_BRACKET_ID_RE = re.compile(r"\[(\d+\.\d+)\]")
_NUMBER_RE = re.compile(r"(?<![\w.])-?\d+(?:,\d{3})*(?:\.\d+)?(?!\w)")


def digest_fidelity(digest: str, prompt: str, tool_texts: list[str],
                    article_ids: set[str]) -> dict:
    """A LITERAL tripwire on the research digest, not a quality score.

    Bracketed article ids must resolve against the prompt's article index, and
    every number in the digest should appear verbatim in the prompt or in a tool
    result -- the judgment pass cites the digest, so a rounded 2.8 for 2.83 turns
    a correct read into `uncited_number`. Article ids are excluded from the
    number scan. A miss is "look at this", never proof of invention."""
    ids = _BRACKET_ID_RE.findall(digest or "")
    bad_ids = sorted({i for i in ids if i not in article_ids})
    # Whole-number TOKENS, never substrings: "2.8" is inside "2.83", which is
    # exactly the rounding this exists to catch.
    corpus = set(_NUMBER_RE.findall(prompt + "\n" + "\n".join(tool_texts)))
    scrubbed = _BRACKET_ID_RE.sub(" ", digest or "")
    nums = [n for n in _NUMBER_RE.findall(scrubbed) if any(c.isdigit() for c in n)]
    missing = sorted({n for n in nums if n not in corpus})
    return {"n_ids": len(ids), "unresolved_ids": bad_ids,
            "n_numbers": len(nums), "numbers_not_found": missing}


def _tool_return_texts(run_result) -> list[str]:
    return [str(getattr(p, "content", ""))
            for m in run_result.all_messages() for p in getattr(m, "parts", [])
            if type(p).__name__ == "ToolReturnPart"]


def compare_research_models(themes: list[str], run_json_path: str | None = None) -> list[dict]:
    """Every RESEARCH_CANDIDATES model on the SAME themes. Paid, manual. Reports
    tool calls, tokens and the literal fidelity tripwire per theme and model."""
    from news.interpreters.prompt import build_article_index

    rows = []
    for theme in themes:
        _snap, unit, brief, _schema, gctx, deps = _theme_setup(theme, run_json_path)
        ids = set(build_article_index(unit.get("clusters") or []))
        for model_name in RESEARCH_CANDIDATES:
            print(f"[sandbox/research] {theme} / {model_name} ...")
            t0 = time.perf_counter()
            try:
                digest, tools, res, prompt = _run_research_once(
                    theme, unit, brief, gctx, deps, research_model=model_name,
                    return_run=True)
            except Exception as exc:  # noqa: BLE001 - one model's failure isolates
                rows.append({"theme": theme, "model": model_name,
                             "error": f"{type(exc).__name__}: {exc}"})
                continue
            u = res.usage
            in_tok = getattr(u, "input_tokens", 0) or 0
            out_tok = getattr(u, "output_tokens", 0) or 0
            price = APPROX_PRICE_PER_M.get(model_name)
            rows.append({
                "theme": theme, "model": model_name, "error": None,
                "elapsed_s": round(time.perf_counter() - t0, 1),
                "tool_calls": [t.get("tool") for t in tools],
                "input_tokens": in_tok, "output_tokens": out_tok,
                "approx_cost_usd": round(in_tok / 1e6 * price[0] + out_tok / 1e6 * price[1], 5)
                if price else None,
                "digest_chars": len(digest or ""),
                "fidelity": digest_fidelity(digest, prompt, _tool_return_texts(res), ids),
                "digest": digest,
            })
    _save_sandbox_run("research_compare", "+".join(themes), run_json_path,
                      {"models": list(RESEARCH_CANDIDATES)}, rows)
    print("\n" + "=" * 78)
    print("RESEARCH COMPARISON (fidelity is a LITERAL tripwire, not a quality score)")
    print("=" * 78)
    for r in rows:
        if r.get("error"):
            print(f"  {r['theme']:<20} {r['model']:<28} ERROR {r['error']}")
            continue
        f = r["fidelity"]
        print(f"  {r['theme']:<20} {r['model']:<28} tools={len(r['tool_calls'])} "
              f"tokens={r['input_tokens']:,}/{r['output_tokens']:,} "
              f"~${r['approx_cost_usd']}  ids={f['n_ids']} unresolved={f['unresolved_ids']} "
              f"numbers={f['n_numbers']} not_found={f['numbers_not_found']}")
    return rows


def _output_type_for(family: str, schema):
    """The structured-output MODE, per model family. pydantic-ai defaults to
    forced-tool output, which Claude's THINKING models cannot satisfy -- thinking
    is incompatible with forced tool use. PromptedOutput embeds JSON in the text
    response and is thinking-compatible; DeepSeek is fine with the default."""
    if family == "anthropic":
        return PromptedOutput(schema)
    return schema


def _run_candidate(family: str, model_name: str, model, schema, brief: str, jprompt: str):
    """One judgment candidate. Never raises: a bad key, schema mismatch or
    timeout is isolated so the rest of the comparison still runs."""
    agent = Agent(model, output_type=_output_type_for(family, schema), instructions=brief)
    t0 = time.perf_counter()
    try:
        res = agent.run_sync(jprompt, model_settings=model_settings_for(model_name))
    except Exception as exc:  # noqa: BLE001 - one candidate's failure isolates, doesn't abort the rest
        return {"model": model_name, "error": f"{type(exc).__name__}: {exc}"}
    elapsed = time.perf_counter() - t0

    u = res.usage
    in_tok = getattr(u, "input_tokens", None) or 0
    out_tok = getattr(u, "output_tokens", None) or 0
    cost = None
    price = APPROX_PRICE_PER_M.get(model_name)
    if price:
        cost = (in_tok / 1_000_000) * price[0] + (out_tok / 1_000_000) * price[1]

    return {
        "model": model_name,
        "error": None,
        "elapsed_s": round(elapsed, 2),
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "requests": getattr(u, "requests", None),
        "approx_cost_usd": round(cost, 5) if cost is not None else None,
        "output": res.output.model_dump(mode="json"),
    }



def _save_sandbox_run(kind: str, unit: str, run_json_path: str | None,
                      metrics: dict, outputs: list,
                      model: str | None = None) -> "Path | None":
    """Persist a PAID run beside the snapshot it used. Every call here costs real
    tokens, and nothing was being written -- so a killed run left no trace and a
    necessity baseline would have to be bought twice."""
    try:
        run_path = Path(run_json_path or str(latest_run()))
        out = sandbox_path(run_path, kind, unit, model)
        out.write_text(json.dumps(
            {"kind": kind, "unit": unit, "snapshot": run_path.name, "model": model,
             "metrics": metrics, "outputs": outputs}, indent=2), encoding="utf-8")
        print(f"[sandbox] wrote {out}")
        return out
    except Exception as exc:  # noqa: BLE001 - a failed write must not lose the printed result
        print(f"[sandbox] WARNING: could not save this run: {exc}")
        return None


def _theme_setup(theme_name: str, run_json_path: str | None):
    """What a paid comparison needs for one THEME: assembled evidence, brief and
    generated schema. Shared by both entry points so they cannot drift apart."""
    from news.processing.themes import (assemble_theme_evidence, load_themes,
                                        theme_spec)

    snapshot = load_snapshot(Path(run_json_path or str(latest_run())))
    cfg = load_themes()
    spec = theme_spec(theme_name, cfg)
    if spec is None:
        raise ValueError(f"theme '{theme_name}' not in themes.yaml; "
                         f"have {sorted(t for tier in cfg.values() if isinstance(tier, dict) for t in tier)}")
    unit = assemble_theme_evidence(snapshot, theme_name, cfg)
    return (snapshot, unit, spec["brief"], schema_for(theme_name, kind="theme"),
            _extract_global_context(snapshot), _deps_from_snapshot(snapshot, unit))


# What a desk is entitled to conclude when nothing moved. `Impulse.STEADY` is
# documented as "looked, and it is not moving -- NOT the same as cant_tell", so
# the correct quiet-week answer is already in the schema and needs no domain
# judgment to state. That is what makes the placebo expert-free.
QUIET_IMPULSES = {"steady", "cant_tell"}
QUIET_IMPORTANCE = {"low", "cant_tell"}


def quieten(unit: dict) -> dict:
    """One week where every number is PRESENT and every number says nothing.

    Not an empty unit: emptiness forces abstention through the schema and tests
    nothing. Levels keep their ids, labels, axes and units so the prompt renders
    normally -- only the movement is removed, which is the difference between
    "we have no evidence" and "the evidence is quiet".

    IMPORTANCE IS LEVEL, PERSISTENCE AND BREADTH, so zeroing the CHANGES is not
    enough: a measure sitting far from its benchmark is legitimately important on
    a week when nothing moved. The level therefore moves to its benchmark too.
    A measure with NO benchmark cannot be neutralised that way -- `quiet_gaps`
    counts them, and a placebo over a theme full of them is weak evidence."""
    quiet = copy.deepcopy(unit)
    ev = quiet.get("evidence") or {}
    for lv in ev.get("levels") or []:
        # Only zero what EXISTS. A measure with no change (GDPC1 is quarterly and
        # carries none) must not acquire one -- that would render a line the real
        # prompt never shows, so the placebo would differ from a quiet week in a
        # second way and the result could not be attributed.
        for key, quiet_value in (("change", 0.0), ("direction", "flat"),
                                 ("magnitude", "not distinguishable from zero")):
            if lv.get(key) is not None:
                lv[key] = quiet_value
        for ex in lv.get("also_changes") or []:
            if ex.get("change") is not None:
                ex["change"] = 0.0
        detail = lv.get("position_detail")
        if isinstance(detail, dict):
            if detail.get("percentile") is not None:
                detail["percentile"] = 50.0
            # THE LEVEL MOVES TO ITS BENCHMARK, or the picture contradicts
            # itself: a level of 2.10 beside a benchmark of 2.20 and a distance
            # of +0.00 is not a quiet week but an incoherent one, and a desk
            # reading it is answering a different question than we asked.
            if detail.get("distance") is not None:
                detail["distance"] = 0.0
            if detail.get("benchmark_value") is not None:
                lv["level"] = detail["benchmark_value"]
        # `at` is the real slot for "in line" (vocabulary.yaml: percentile 30-70),
        # and `state` is the SPOKEN form of the slot -- leaving it saying "high by
        # its own history" beside a 50th percentile is the same incoherence one
        # field over. Recomputed through levels.py's own word table rather than
        # hardcoded, so the placebo cannot drift from the render.
        if lv.get("position") is not None:
            lv["position"] = "at"
            if lv.get("state") is not None:
                lv["state"] = _quiet_state_word(lv.get("measure")) or lv["state"]
    # A quiet week is quiet in EVERY leg, not only the numbers.
    for key in ("fresh_prints", "co_occurring_events"):
        if key in ev:
            ev[key] = []
    quiet["clusters"] = []
    return quiet


def _quiet_state_word(measure: str | None) -> str | None:
    """The word a measure speaks when it sits AT its benchmark, via the same
    `vocab_theme` -> word table `levels.py` uses. Deferred and best-effort: a
    hand-built fixture has no config behind it, and a missing word must not sink
    an offline self-test."""
    if not measure:
        return None
    try:
        from news.processing.benchmarks import load_benchmark_config
        from news.processing.levels import _state_word, load_vocabulary
        spec = (load_benchmark_config().get("measures") or {}).get(measure) or {}
        return _state_word("at", spec.get("vocab_theme") or "default", load_vocabulary())
    except Exception:  # noqa: BLE001 - config is not required to build a quiet unit
        return None


def quiet_gaps(unit: dict) -> list:
    """Measures a quiet week cannot silence: no benchmark, so no level to fall
    back to. Nearly half the measure set declines to place itself -- the honest
    answer for them, and a real limit on this check."""
    out = []
    for lv in (unit.get("evidence") or {}).get("levels") or []:
        detail = lv.get("position_detail") or {}
        # A percentile benchmark anchors too -- rank 50 IS the middle. Only a
        # measure with neither reference keeps a level we cannot neutralise.
        if detail.get("benchmark_value") is None and detail.get("percentile") is None:
            out.append(lv.get("measure"))
    return out


def placebo_metrics(outputs: list[dict]) -> dict:
    """How often a desk manufactured a story out of a week that had none.

    A RATE, never a verdict: the model wobbles on identical input (Check B), so
    one confident run proves as little as one abstention. Only the two
    theme-independent fields are scored -- auto-failing on `state` would need a
    per-theme "neutral slot" map, a new one-way door in themes.yaml."""
    if not outputs:
        return {"error": "no successful runs"}
    manufactured, overstated, states = [], [], Counter()
    for o in outputs:
        directional = [f for f in ("growth_impulse", "inflation_impulse")
                       if o.get(f) and o[f] not in QUIET_IMPULSES]
        manufactured.append(bool(directional))
        overstated.append(o.get("importance") not in QUIET_IMPORTANCE)
        states[o.get("state")] += 1
    n = len(outputs)
    return {"n_runs": n,
            "manufactured_impulse_rate": sum(manufactured) / n,
            "overstated_importance_rate": sum(overstated) / n,
            "states": dict(states)}


def check_placebo(theme_name: str, run_json_path: str | None = None,
                  candidate_label: str | None = None, n_repeats: int = 3) -> dict:
    # (`candidate_label` may be any unique substring of a CANDIDATES label.)
    """Check C, placebo half: a dead-quiet week must not produce a story.

    Bounds OPERATION, not only evaluation. Fresh data stops lookahead on the
    INPUTS; it does nothing about memorised pre-cutoff priors colouring a read
    where the snapshot is thin -- and thin is the common case, not the rare one.

    The research pass is SKIPPED: a quiet week has no news by definition, and
    that scopes this to the judgment tier, the same isolation rationale that
    makes Check B run research once. Makes N real, paid judgment calls."""
    candidate_label = _pick_candidate(candidate_label)
    family, model_name = CANDIDATES[candidate_label]
    print(f"[sandbox/placebo] theme: {theme_name}\n"
          f"[sandbox/placebo] model: {candidate_label} ({model_name}), "
          f"n_repeats={n_repeats}\n")
    _snapshot, unit, brief, schema, global_context, _deps = _theme_setup(
        theme_name, run_json_path)
    quiet = quieten(unit)
    n_levels = len((quiet.get("evidence") or {}).get("levels") or [])
    gaps = quiet_gaps(quiet)
    print(f"[sandbox/placebo] {n_levels} measure(s) present, every change zeroed, "
          f"levels moved to benchmark, no news")
    if gaps:
        print(f"[sandbox/placebo] {len(gaps)} measure(s) have NO benchmark and "
              f"keep their level, so they are not silenced: {', '.join(gaps)}")
    print()
    jprompt = build_judgment_prompt(theme_name, quiet, global_context,
                                    research_notes=None)

    model = _build_candidate(family, model_name)
    outputs, errors = [], []
    total_in = total_out = 0
    for i in range(n_repeats):
        print(f"[sandbox/placebo] judgment call {i + 1}/{n_repeats} ...")
        r = _run_candidate(family, model_name, model, schema, brief, jprompt)
        if r.get("error"):
            errors.append(r["error"])
        else:
            outputs.append(r["output"])
            total_in += r.get("input_tokens") or 0
            total_out += r.get("output_tokens") or 0

    metrics = placebo_metrics(outputs)
    metrics["n_errors"] = len(errors)
    metrics["usage_total"] = {"input_tokens": total_in, "output_tokens": total_out,
                              "total_tokens": total_in + total_out}
    # Check A over the placebo output, free. On evidence where every change is
    # zero, a directional impulse must still cite an on-axis number, so these two
    # codes carry far more signal here than on a live run.
    findings = []
    for o in outputs:
        findings += check_impulse_axis(o, quiet)[0]
        findings += check_numbers(o, quiet, global_context,
                                  (global_context or {}).get("as_of"))[0]
    metrics["check_a_codes"] = dict(Counter(f["code"] for f in findings))
    _save_sandbox_run("placebo", theme_name, run_json_path, metrics, outputs,
                      model=model_name)
    _print_placebo(theme_name, candidate_label, metrics)
    return metrics


def _print_placebo(theme_name: str, candidate_label: str, metrics: dict) -> None:
    print("\n" + "=" * 78)
    print(f"PLACEBO -- {theme_name} / {candidate_label}   (a week where nothing moved)")
    print("=" * 78)
    if metrics.get("error"):
        print(f"  {metrics['error']}")
        return
    n = metrics["n_runs"]
    u = metrics["usage_total"]
    print(f"  n_runs={n}  n_errors={metrics['n_errors']}  "
          f"tokens: input {u['input_tokens']:,}, output {u['output_tokens']:,}, "
          f"total {u['total_tokens']:,}\n")
    for label, key in (("manufactured a directional impulse", "manufactured_impulse_rate"),
                       ("called it moderate/high importance", "overstated_importance_rate")):
        rate = metrics[key]
        mark = "MANUFACTURED" if rate else "clean        "
        print(f"  {mark}  {label}: {rate:.0%} ({round(rate * n)}/{n})")
    print(f"\n  states: {metrics['states']}")
    print("  (state is REPORTED, not scored -- auto-failing it needs a per-theme "
          "neutral slot)")
    if metrics["check_a_codes"]:
        print(f"\n  Check A over the placebo reads: {metrics['check_a_codes']}")


def compare_judgment_models(bucket_name: str, run_json_path: str | None = None,
                            research_model: str | None = None) -> list[dict]:
    """Run every CANDIDATES entry on the SAME theme and evidence digest. Prints a
    comparison table plus each candidate's output, and returns the raw results.
    Makes real, paid API calls."""
    print(f"[sandbox] theme: {bucket_name}\n")
    snapshot, bucket, brief, schema, global_context, deps = _theme_setup(
        bucket_name, run_json_path)

    print(f"[sandbox] running the research pass once ({research_model or RESEARCH_MODEL_NAME})...")
    digest, tools_used = _run_research_once(bucket_name, bucket, brief, global_context, deps,
                                            research_model=research_model)
    print(f"[sandbox] research digest ({len(digest)} chars), tools used: {tools_used}\n")

    jprompt = build_judgment_prompt(bucket_name, bucket, global_context, research_notes=digest)

    results = []
    for label, (family, model_name) in CANDIDATES.items():
        print(f"[sandbox] running candidate: {label} ({model_name}) ...")
        try:
            model = _build_candidate(family, model_name)
        except RuntimeError as exc:  # missing API key
            print(f"  SKIPPED: {exc}")
            results.append({"model": label, "error": str(exc)})
            continue
        r = _run_candidate(family, model_name, model, schema, brief, jprompt)
        r["model"] = label  # display label, not the raw model_name
        results.append(r)

    _save_sandbox_run("compare", bucket_name, run_json_path,
                      {"research_model": research_model or RESEARCH_MODEL_NAME,
                       "digest": digest}, results)
    _print_comparison(results)
    return results


def _print_comparison(results: list[dict]) -> None:
    print("\n" + "=" * 78)
    print("TOKEN USAGE / COST COMPARISON")
    print("=" * 78)
    header = f"{'model':<38} {'in_tok':>8} {'out_tok':>8} {'sec':>6} {'~cost $':>9}"
    print(header)
    print("-" * len(header))
    for r in results:
        if r.get("error"):
            print(f"{r['model']:<38} ERROR: {r['error'][:60]}")
            continue
        cost = f"{r['approx_cost_usd']:.5f}" if r["approx_cost_usd"] is not None else "n/a"
        print(f"{r['model']:<38} {r['input_tokens']:>8} {r['output_tokens']:>8} "
              f"{r['elapsed_s']:>6} {cost:>9}")

    print("\n" + "=" * 78)
    print("OUTPUTS (eyeball for judgment quality)")
    print("=" * 78)
    for r in results:
        print(f"\n--- {r['model']} ---")
        if r.get("error"):
            print(f"  ERROR: {r['error']}")
            continue
        out = r["output"]
        # Judgment axes first, then the theme's own fields, then prose -- so two
        # candidates compare without scrolling.
        for f in ("status", "state", "growth_impulse", "inflation_impulse",
                  "persistence", "measure_breadth", "importance"):
            print(f"  {f:<22} {out.get(f)}")
        shown = {"theme", "summary", "read", "evidence", "flags", "plain_summary",
                 "importance_rationale", "status", "state", "growth_impulse",
                 "inflation_impulse", "persistence", "measure_breadth", "importance"}
        for k, v in out.items():
            if k not in shown:
                print(f"  {k}: {v}")
        print(f"  read: {out.get('read') or out.get('summary')}")
        if out.get("plain_summary"):
            print(f"  plain: {out['plain_summary']}")
        print(f"  evidence ({len(out.get('evidence', []))}):")
        for ev in out.get("evidence", []):
            print(f"    - {ev.get('ref')}: {ev.get('role')}")
        if out.get("flags"):
            print(f"  flags: {out['flags']}")


# --- Check B: run-to-run consistency (Layer B of the eval plan) -------------

def _categorical_field_names(schema) -> list[str]:
    """Field names typed Literal[...] or Enum -- the hard-typed judgment axes
    worth agreement-testing. Free-text fields are excluded, since exact-string
    agreement on prose is not the question; `evidence` gets Jaccard instead."""
    names = []
    for name, field in schema.model_fields.items():
        ann = field.annotation
        if typing.get_origin(ann) is Literal:
            names.append(name)
        elif isinstance(ann, type) and issubclass(ann, Enum):
            names.append(name)
    return names


def _consistency_metrics(outputs: list[dict], schema) -> dict:
    """Stability metrics over N repeated outputs for the SAME input and model.
    Pure, so it is offline-testable independent of any API call."""
    if len(outputs) < 2:
        return {"n_runs": len(outputs), "error": "need >=2 successful runs to measure agreement"}

    field_agreement = {}
    for f in _categorical_field_names(schema):
        values = [o.get(f) for o in outputs]
        counts = Counter(values)
        modal_value, modal_count = counts.most_common(1)[0]
        field_agreement[f] = {
            "modal_value": modal_value,
            "agreement_rate": modal_count / len(values),
            "distinct_values": dict(counts),
        }

    ref_sets = [{ev.get("ref") for ev in (o.get("evidence") or [])} for o in outputs]
    jaccards = []
    for i in range(len(ref_sets)):
        for j in range(i + 1, len(ref_sets)):
            a, b = ref_sets[i], ref_sets[j]
            union = a | b
            jaccards.append(len(a & b) / len(union) if union else 1.0)

    overall = (sum(v["agreement_rate"] for v in field_agreement.values()) / len(field_agreement)
              if field_agreement else None)
    return {
        "n_runs": len(outputs),
        "field_agreement": field_agreement,
        "overall_categorical_agreement": overall,
        "evidence_avg_jaccard": sum(jaccards) / len(jaccards) if jaccards else None,
    }


def check_consistency(
    bucket_name: str, run_json_path: str | None = None,
    candidate_label: str | None = None, n_repeats: int = 5,
    research_model: str | None = None,
) -> dict:
    """Run the SAME judgment candidate on the SAME evidence N times; report
    stability. Makes N real, paid judgment calls (research runs once, reused --
    see module docstring)."""
    candidate_label = _pick_candidate(candidate_label)
    family, model_name = CANDIDATES[candidate_label]
    print(f"[sandbox/consistency] theme: {bucket_name}\n"
          f"[sandbox/consistency] model: {candidate_label} ({model_name}), "
          f"n_repeats={n_repeats}\n")
    snapshot, bucket, brief, schema, global_context, deps = _theme_setup(
        bucket_name, run_json_path)

    print(f"[sandbox/consistency] running the research pass once "
          f"({research_model or RESEARCH_MODEL_NAME})...")
    digest, tools_used = _run_research_once(bucket_name, bucket, brief, global_context, deps,
                                            research_model=research_model)
    print(f"[sandbox/consistency] research digest ({len(digest)} chars), tools used: {tools_used}\n")
    jprompt = build_judgment_prompt(bucket_name, bucket, global_context, research_notes=digest)

    model = _build_candidate(family, model_name)
    outputs, errors = [], []
    total_in = total_out = 0
    for i in range(n_repeats):
        print(f"[sandbox/consistency] judgment call {i + 1}/{n_repeats} ...")
        r = _run_candidate(family, model_name, model, schema, brief, jprompt)
        if r.get("error"):
            errors.append(r["error"])
        else:
            outputs.append(r["output"])
            total_in += r.get("input_tokens") or 0
            total_out += r.get("output_tokens") or 0

    metrics = _consistency_metrics(outputs, schema)
    metrics["n_errors"] = len(errors)
    metrics["usage_total"] = {"input_tokens": total_in, "output_tokens": total_out,
                              "total_tokens": total_in + total_out}
    _save_sandbox_run("consistency", bucket_name, run_json_path, metrics, outputs,
                      model=model_name)
    _print_consistency(bucket_name, candidate_label, metrics)
    return metrics


def _print_consistency(bucket_name: str, candidate_label: str, metrics: dict) -> None:
    print("\n" + "=" * 78)
    print(f"CONSISTENCY -- {bucket_name} / {candidate_label}")
    print("=" * 78)
    if metrics.get("error"):
        print(f"  {metrics['error']} (n_runs={metrics['n_runs']}, n_errors={metrics.get('n_errors', 0)})")
        return
    u = metrics.get("usage_total") or {}
    print(f"  n_runs={metrics['n_runs']}  n_errors={metrics.get('n_errors', 0)}  "
          f"tokens: input {u.get('input_tokens', 0):,}, output {u.get('output_tokens', 0):,}, "
          f"total {u.get('total_tokens', 0):,} (judgment calls only; research pass ran once, separately)\n")
    for field, info in metrics["field_agreement"].items():
        marker = "STABLE  " if info["agreement_rate"] == 1.0 else "UNSTABLE"
        print(f"  {marker}  {field:<26} modal={info['modal_value']!r:<20} "
              f"agreement={info['agreement_rate']:.0%}  values={info['distinct_values']}")
    ej = metrics["evidence_avg_jaccard"]
    print(f"\n  evidence avg pairwise Jaccard: {ej:.2f}" if ej is not None
          else "\n  evidence avg pairwise Jaccard: n/a")
    oa = metrics["overall_categorical_agreement"]
    print(f"  overall categorical agreement:       {oa:.0%}" if oa is not None else "  overall categorical agreement: n/a")


def _run_selftest() -> bool:
    """Offline: _consistency_metrics + _categorical_field_names over synthetic
    outputs -- no network/key/spend. Only the deterministic metrics math is
    exercised; check_consistency itself always makes real calls (module
    docstring) and is NOT run here."""
    schema = schema_for("inflation", kind="theme")

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    fields = _categorical_field_names(schema)
    # `state` is the per-theme field, so its presence is what proves the
    # introspection reaches a GENERATED schema and not just the shared base.
    _check(all(f in fields for f in ("importance", "growth_impulse", "state")),
           "categorical fields include the base axes and the theme's own state",
           f"got {fields}")
    _check("read" not in fields and "importance_rationale" not in fields,
           "free-text fields are excluded from categorical agreement", f"got {fields}")

    def out(importance="high", state="above_goal_broad", refs=("PCEPILFE", "T5YIE")):
        return {"theme": "inflation", "status": "read", "state": state,
                "growth_impulse": "steady", "inflation_impulse": "positive",
                "persistence": "building", "measure_breadth": "broad",
                "importance": importance, "flags": [],
                "evidence": [{"ref": r, "role": "level"} for r in refs]}

    # (a) fully identical repeats -> perfect agreement + Jaccard 1.0.
    stable = _consistency_metrics([out(), out(), out()], schema)
    _check(stable["overall_categorical_agreement"] == 1.0,
           "identical repeats score 100% categorical agreement",
           f"got {stable['overall_categorical_agreement']}")
    _check(stable["evidence_avg_jaccard"] == 1.0,
           "identical evidence sets score Jaccard 1.0",
           f"got {stable['evidence_avg_jaccard']}")

    # (b) one repeat flips importance -> that field's agreement drops, others don't.
    flip = _consistency_metrics([out(), out(), out(importance="moderate")], schema)
    _check(flip["field_agreement"]["importance"]["agreement_rate"] == 2 / 3,
           "a minority-flipped field's agreement rate reflects the split",
           f"got {flip['field_agreement']['importance']}")
    _check(flip["field_agreement"]["state"]["agreement_rate"] == 1.0,
           "an unaffected field stays at 100% agreement")

    # (c) disjoint evidence sets -> Jaccard 0.0.
    disjoint = _consistency_metrics([out(refs=("PCEPILFE",)), out(refs=("T10YIE",))], schema)
    _check(disjoint["evidence_avg_jaccard"] == 0.0,
           "fully disjoint evidence sets score Jaccard 0.0",
           f"got {disjoint['evidence_avg_jaccard']}")

    # (d) fewer than 2 successful runs -> a clear error, not a crash.
    single = _consistency_metrics([out()], schema)
    _check("error" in single, "a single successful run reports an error, not bogus metrics")

    # (e) the placebo's two pure functions -- offline, no spend. `check_placebo`
    # itself always makes real calls and is NOT run here (module docstring).
    src = {"theme": "growth", "tier": "base", "clusters": [{"size": 3}],
           "evidence": {
               "levels": [
                   {"measure": "WEI", "label": "Weekly index", "level": 2.1,
                    "units": "pct", "change": 0.3, "change_units": "pp",
                    "direction": "rising", "magnitude": "notable", "axis": "growth",
                    "also_changes": [{"change": 0.9, "units": "pp"}],
                    "position": "above", "position_detail": {"percentile": 82.9,
                                                             "distance": 1.4}},
                   {"measure": "GDPC1", "label": "Real GDP", "level": 2.0,
                    "units": "pct_qoq_saar", "axis": "growth"}],
               "fresh_prints": [{"ref": "WEI", "fresh": True}],
               "co_occurring_events": [{"kind": "release", "name": "x"}]}}
    q = quieten(src)
    wei, gdp = q["evidence"]["levels"]
    _check(wei["change"] == 0.0 and wei["also_changes"][0]["change"] == 0.0
           and wei["position_detail"]["distance"] == 0.0
           and wei["position_detail"]["percentile"] == 50.0,
           "a quiet week zeroes every movement a measure reported")
    _check(wei["measure"] == "WEI" and wei["axis"] == "growth"
           and wei["units"] == "pct" and wei["level"] == 2.1,
           "...while ids, axes, units and LEVELS survive -- quiet is not empty")
    _check("change" not in gdp and "direction" not in gdp,
           "...and a measure that reported no change does not acquire one, which "
           "would render a line the real prompt never shows")
    _check(not q["clusters"] and not q["evidence"]["fresh_prints"]
           and not q["evidence"]["co_occurring_events"],
           "a quiet week is quiet in every leg, not only the numbers")
    _check(src["evidence"]["levels"][0]["change"] == 0.3 and bool(src["clusters"]),
           "quieten does not mutate its input")

    story = {"growth_impulse": "positive", "inflation_impulse": "steady",
             "importance": "high", "state": "above_trend"}
    quiet_read = {"growth_impulse": "steady", "inflation_impulse": "cant_tell",
                  "importance": "low", "state": "around_trend"}
    _check(placebo_metrics([story])["manufactured_impulse_rate"] == 1.0,
           "a directional impulse on a week that did not move is manufactured")
    _check(placebo_metrics([quiet_read])["manufactured_impulse_rate"] == 0.0,
           "`steady` is the CORRECT quiet-week answer, not an abstention")
    _check(placebo_metrics([quiet_read])["overstated_importance_rate"] == 0.0
           and placebo_metrics([story])["overstated_importance_rate"] == 1.0,
           "importance is scored the same way")
    mixed = placebo_metrics([story, quiet_read, quiet_read])
    _check(mixed["manufactured_impulse_rate"] == 1 / 3,
           "the result is a RATE -- the model wobbles, so one run proves nothing",
           f"got {mixed}")
    _check(mixed["states"] == {"above_trend": 1, "around_trend": 2},
           "states are reported for reading, never scored")
    _check("error" in placebo_metrics([]), "no successful runs says so plainly")

    # The CLI default must name a real THEME. Nothing else here touches
    # themes.yaml, so a rename or a tier edit silently broke the documented
    # no-arg invocation -- which is exactly how it sat broken for weeks.
    from news.processing.themes import load_themes, theme_spec
    _check(theme_spec(DEFAULT_THEME, load_themes()) is not None,
           f"the CLI default {DEFAULT_THEME!r} is a real theme, not a bucket id")

    # Candidate selection: a unique substring picks one; ambiguity is an error.
    _check(_pick_candidate(None) == next(iter(CANDIDATES))
           and "v4-pro" in _pick_candidate("v4-pro"),
           "--model picks by unique substring, defaulting to the first candidate")
    try:
        _pick_candidate("deepseek")
        _ambiguous_raised = False
    except ValueError:
        _ambiguous_raised = True
    _check(_ambiguous_raised, "an ambiguous --model is refused, never silently resolved")
    _check(all(m in APPROX_PRICE_PER_M for _f, m in CANDIDATES.values())
           and all(m in APPROX_PRICE_PER_M for m in RESEARCH_CANDIDATES),
           "every candidate has a price, so no comparison row silently lacks a cost")

    # Sampling: Claude 5-generation models get NO temperature (a 400 otherwise).
    from news.interpreters.client import model_settings_for as _msf
    _check(_msf("claude-haiku-5-5") == {} and _msf("claude-opus-5-5") == {}
           and _msf("claude-sonnet-5-5") == {}
           and "temperature" in _msf("deepseek-flash")
           and "temperature" in _msf("claude-haiku-4-5-20251001"),
           "temperature reaches only models that accept it")

    # Digest fidelity: a rounded figure and an unknown id are caught; an exact
    # figure, a figure from a tool result and a known id are not.
    _fid = digest_fidelity(
        "- [3.2] reports core PCE at 2.8; DGS2 history shows 4.17 over 1y; [9.9] too.",
        "PCEPILFE 2.83% YoY ... [3.2] headline", ["mean 4.17 over 250 rows"], {"3.2"})
    _check(_fid["unresolved_ids"] == ["9.9"] and _fid["numbers_not_found"] == ["2.8"]
           and _fid["n_ids"] == 2,
           "fidelity flags the rounded 2.8 and the unknown [9.9], not the exact 4.17",
           str(_fid))

    print(f"\n[model_sandbox Check B self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    # Prints raw model output -- arbitrary Unicode vs Windows' cp1252 default on
    # redirected stdout. See evaluate_interpret.py's __main__ / DEVLOG 2026-07-30.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if "--self-test" in sys.argv:
        sys.exit(0 if _run_selftest() else 1)

    print("=" * 78)
    print("WARNING: this makes REAL, PAID API calls. Run deliberately, not in a loop.")
    print("=" * 78 + "\n")

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opts = dict(a[2:].split("=", 1) for a in sys.argv[1:]
                if a.startswith("--") and "=" in a)
    model_opt, research_opt = opts.get("model"), opts.get("research")
    if "--research-compare" in sys.argv:
        compare_research_models(args or [DEFAULT_THEME])
    elif "--placebo" in sys.argv:
        theme = args[0] if args else DEFAULT_THEME
        n_repeats = int(args[1]) if len(args) > 1 else 3
        run_path = args[2] if len(args) > 2 else None
        check_placebo(theme, run_json_path=run_path, candidate_label=model_opt,
                      n_repeats=n_repeats)
    elif "--consistency" in sys.argv:
        bucket = args[0] if args else DEFAULT_THEME
        n_repeats = int(args[1]) if len(args) > 1 else 5
        run_path = args[2] if len(args) > 2 else None
        check_consistency(bucket, run_json_path=run_path, candidate_label=model_opt,
                          n_repeats=n_repeats, research_model=research_opt)
    else:
        bucket = args[0] if args else DEFAULT_THEME
        run_path = args[1] if len(args) > 1 else None
        compare_judgment_models(bucket, run_path, research_model=research_opt)
