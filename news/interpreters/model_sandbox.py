"""Model comparison sandbox for the stage-3 JUDGMENT tier -- makes REAL, paid
API calls. Never wired into any self-test or automatic path; run manually.

Runs several candidate judgment models on the SAME real bucket evidence and
prints their outputs + token usage + cost + latency side by side, so a model
choice can be informed by real output rather than a prior. Candidates cover
both DeepSeek V4 tiers (flash, pro) and the documented Anthropic fallback
(Claude Sonnet 5) -- see CANDIDATES to add/remove models.

NOTE ON RIGOR: the token/cost/latency numbers below are objective. Eyeballing
the printed outputs for "quality" is NOT a rigorous evaluation -- it has no
ground truth, is a single subjective read, and is not statistically meaningful
across a handful of buckets. Treat any quality read from this sandbox as a
weak, informal signal only. A real evaluation needs either automatable checks
(does every evidence_basis ref actually exist in the input; is output stable
across repeated runs of the same input) or a human-labeled gold set to compare
against -- neither is implemented here yet.

Design: the RESEARCH pass runs ONCE (real Claude Haiku + tools), producing one
evidence digest that every judgment candidate then reasons over -- holding the
evidence constant isolates the comparison to judgment-model quality, not
research-pass variance.

Usage:
    python -m news.interpreters.model_sandbox [bucket_name] [run_json_path]
    python -m news.interpreters.model_sandbox --consistency [bucket_name] [n_repeats] [run_json_path]
    python -m news.interpreters.model_sandbox --self-test   (offline, no spend -- metrics math only)

Requires ANTHROPIC_API_KEY (research pass + the Sonnet candidate) and
DEEPSEEK_API_KEY (both DeepSeek candidates) in .env. A candidate whose key is
missing is skipped with a clear message, not a crash -- the rest still run.

Check B (consistency, `check_consistency`): same bucket evidence, same
candidate model, the JUDGMENT pass repeated N times (temperature 0 per
client.py's DEFAULT_TEMPERATURE) -- tests the currently-untested claim that
"low temperature = stable output." Reuses ONE research digest across repeats
(same isolation rationale as compare_judgment_models). Metrics: per
CATEGORICAL field (Literal/Enum-typed, found via schema introspection --
free-text fields like `summary` are excluded, exact-string agreement on prose
isn't the question) the modal value + agreement rate; evidence_basis stability
via average pairwise Jaccard over cited ref sets. Makes real, paid calls
(N judgment calls) -- run deliberately.
"""

import json
import sys
import time
import typing
from collections import Counter
from enum import Enum
from pathlib import Path
from typing import Literal

from pydantic_ai import Agent, PromptedOutput
from pydantic_ai.usage import UsageLimits

from news.interpreters.client import (
    anthropic_model,
    default_model_settings,
    deepseek_model,
    get_research_model,
)
from news.interpreters.interpret import (
    DEFAULT_TOOL_CALLS_LIMIT,
    _RESEARCH_SUFFIX,
    _deps_from_snapshot,
    _extract_global_context,
    _tool_calls_fired,
)
from news.interpreters.paths import latest_run, load_snapshot
from news.interpreters.prompt import build_judgment_prompt, build_research_prompt
from news.interpreters.schema import schema_for
from news.interpreters.tools import extended_history, wikipedia_lookup

# Candidates for the JUDGMENT tier. label -> (family, model_name).
CANDIDATES: dict[str, tuple[str, str]] = {
    "deepseek-v4-flash (current default)": ("deepseek", "deepseek-v4-flash"),
    "deepseek-v4-pro": ("deepseek", "deepseek-v4-pro"),
    "claude-sonnet-5 (documented fallback)": ("anthropic", "claude-sonnet-5"),
}

# Rough, approximate $/1M tokens (input, output) for a relative cost sense only
# -- NOT billing-accurate, pricing changes; omit a model here to skip cost math.
APPROX_PRICE_PER_M: dict[str, tuple[float, float]] = {
    "deepseek-v4-flash": (0.14, 0.28),
    "deepseek-v4-pro": (0.435, 0.87),
    "claude-sonnet-5": (3.00, 15.00),
}


def _build_candidate(family: str, model_name: str):
    if family == "deepseek":
        return deepseek_model(model_name)
    if family == "anthropic":
        return anthropic_model(model_name)
    raise ValueError(f"unknown model family: {family}")


def _run_research_once(bucket_name: str, bucket: dict, brief: str,
                        global_context: dict, deps) -> tuple[str, list[str]]:
    """Real Claude Haiku research pass, run ONCE -- its digest is then reused
    for every judgment candidate so the comparison isolates judgment quality."""
    prompt = build_research_prompt(bucket_name, bucket, global_context)
    agent = Agent(
        get_research_model(),
        output_type=str,
        deps_type=type(deps),
        instructions=brief + _RESEARCH_SUFFIX,
        tools=[extended_history, wikipedia_lookup],
    )
    res = agent.run_sync(
        prompt, deps=deps,
        usage_limits=UsageLimits(tool_calls_limit=DEFAULT_TOOL_CALLS_LIMIT),
        model_settings=default_model_settings(),
    )
    return res.output, _tool_calls_fired(res)


def _output_type_for(family: str, schema):
    """Pick the structured-output MODE per model family. pydantic-ai's default is
    forced-tool output (ToolOutput), which Claude's THINKING models cannot
    satisfy (Anthropic: "thinking isn't compatible with forced tool use") and
    will fail with UnexpectedModelBehavior. PromptedOutput (JSON embedded in the
    text response) is thinking-compatible, so Anthropic candidates use it;
    DeepSeek is fine with the default forced-tool mode."""
    if family == "anthropic":
        return PromptedOutput(schema)
    return schema


def _run_candidate(family: str, model_name: str, model, schema, brief: str, jprompt: str):
    """One judgment candidate. Returns a result dict; never raises -- a
    candidate's failure (bad key, schema mismatch, timeout) is isolated so the
    rest of the comparison still runs."""
    agent = Agent(model, output_type=_output_type_for(family, schema), instructions=brief)
    t0 = time.perf_counter()
    try:
        res = agent.run_sync(jprompt, model_settings=default_model_settings())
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


def compare_judgment_models(bucket_name: str, run_json_path: str | None = None) -> list[dict]:
    """Run every CANDIDATES entry on the SAME real bucket + evidence digest.
    Prints a comparison table + each candidate's full output; returns the raw
    results list too. Makes real, paid API calls -- see module docstring."""
    if run_json_path is None:
        run_json_path = str(latest_run())
    print(f"[sandbox] snapshot: {run_json_path}\n[sandbox] bucket:   {bucket_name}\n")

    snapshot = load_snapshot(Path(run_json_path))
    if bucket_name not in snapshot["buckets"]:
        raise ValueError(f"bucket '{bucket_name}' not in snapshot; have {list(snapshot['buckets'])}")

    from news.interpreters.config import load_taxonomy
    taxonomy = load_taxonomy()
    brief = taxonomy[bucket_name].get("specialist_brief", "")
    bucket = snapshot["buckets"][bucket_name]
    global_context = _extract_global_context(snapshot)
    deps = _deps_from_snapshot(snapshot)
    schema = schema_for(bucket_name)

    print("[sandbox] running the research pass once (real Claude Haiku)...")
    digest, tools_used = _run_research_once(bucket_name, bucket, brief, global_context, deps)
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
        print(f"  importance:            {out.get('importance')}")
        print(f"  net_risk_posture:      {out.get('net_risk_posture')}")
        print(f"  directional_confidence:{out.get('directional_confidence')}")
        for k, v in out.items():
            if k not in ("importance", "net_risk_posture", "directional_confidence",
                         "bucket", "summary", "evidence_basis", "flags", "importance_rationale"):
                print(f"  {k}: {v}")
        print(f"  summary: {out.get('summary')}")
        print(f"  evidence_basis ({len(out.get('evidence_basis', []))}):")
        for ev in out.get("evidence_basis", []):
            print(f"    - {ev.get('ref')}: {ev.get('role')}")
        if out.get("flags"):
            print(f"  flags: {out['flags']}")


# --- Check B: run-to-run consistency (Layer B of the eval plan) -------------

def _categorical_field_names(schema) -> list[str]:
    """Field names on `schema` typed Literal[...] or an Enum -- the hard-typed
    judgment axes worth agreement-testing. Free-text fields (summary,
    importance_rationale, policy_path_bias, ...) are deliberately excluded --
    exact-string agreement on prose is not the interesting question for
    consistency; `evidence_basis` is handled separately via Jaccard."""
    names = []
    for name, field in schema.model_fields.items():
        ann = field.annotation
        if typing.get_origin(ann) is Literal:
            names.append(name)
        elif isinstance(ann, type) and issubclass(ann, Enum):
            names.append(name)
    return names


def _consistency_metrics(outputs: list[dict], schema) -> dict:
    """Stability metrics over N repeated outputs for the SAME input+model.
    Pure function (no I/O) -- offline-testable independent of any API call."""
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

    ref_sets = [{ev.get("ref") for ev in (o.get("evidence_basis") or [])} for o in outputs]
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
        "evidence_basis_avg_jaccard": sum(jaccards) / len(jaccards) if jaccards else None,
    }


def check_consistency(
    bucket_name: str, run_json_path: str | None = None,
    candidate_label: str | None = None, n_repeats: int = 5,
) -> dict:
    """Run the SAME judgment candidate on the SAME evidence N times; report
    stability. Makes N real, paid judgment calls (research runs once, reused --
    see module docstring)."""
    candidate_label = candidate_label or next(iter(CANDIDATES))
    family, model_name = CANDIDATES[candidate_label]
    if run_json_path is None:
        run_json_path = str(latest_run())
    print(f"[sandbox/consistency] snapshot: {run_json_path}\n"
          f"[sandbox/consistency] bucket:   {bucket_name}\n"
          f"[sandbox/consistency] model:    {candidate_label} ({model_name}), n_repeats={n_repeats}\n")

    snapshot = load_snapshot(Path(run_json_path))
    if bucket_name not in snapshot["buckets"]:
        raise ValueError(f"bucket '{bucket_name}' not in snapshot; have {list(snapshot['buckets'])}")

    from news.interpreters.config import load_taxonomy
    taxonomy = load_taxonomy()
    brief = taxonomy[bucket_name].get("specialist_brief", "")
    bucket = snapshot["buckets"][bucket_name]
    global_context = _extract_global_context(snapshot)
    deps = _deps_from_snapshot(snapshot)
    schema = schema_for(bucket_name)

    print("[sandbox/consistency] running the research pass once (real Claude Haiku)...")
    digest, tools_used = _run_research_once(bucket_name, bucket, brief, global_context, deps)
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
    ej = metrics["evidence_basis_avg_jaccard"]
    print(f"\n  evidence_basis avg pairwise Jaccard: {ej:.2f}" if ej is not None
          else "\n  evidence_basis avg pairwise Jaccard: n/a")
    oa = metrics["overall_categorical_agreement"]
    print(f"  overall categorical agreement:       {oa:.0%}" if oa is not None else "  overall categorical agreement: n/a")


def _run_selftest() -> bool:
    """Offline: _consistency_metrics + _categorical_field_names over synthetic
    outputs -- no network/key/spend. Only the deterministic metrics math is
    exercised; check_consistency itself always makes real calls (module
    docstring) and is NOT run here."""
    from news.interpreters.schema import MonetaryPolicyOutput

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= ok
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    fields = _categorical_field_names(MonetaryPolicyOutput)
    _check("importance" in fields and "net_risk_posture" in fields and "hawkish_dovish" in fields,
           "categorical fields include base + specialist Literal fields", f"got {fields}")
    _check("summary" not in fields and "importance_rationale" not in fields,
           "free-text fields are excluded from categorical agreement", f"got {fields}")

    def out(importance="high", hawkish_dovish="hawkish", refs=("DGS2", "T5YIE")):
        return {"bucket": "monetary_policy", "importance": importance,
                "net_risk_posture": "negative_for_risk", "directional_confidence": "moderate",
                "catalyst_type": "policy_communication", "hawkish_dovish": hawkish_dovish,
                "policy_path_bias": "...", "balance_sheet_stance": "not_addressed",
                "fed_ecb_divergence": "not_addressed", "flags": [],
                "evidence_basis": [{"ref": r, "role": "co-moved with"} for r in refs]}

    # (a) fully identical repeats -> perfect agreement + Jaccard 1.0.
    stable = _consistency_metrics([out(), out(), out()], MonetaryPolicyOutput)
    _check(stable["overall_categorical_agreement"] == 1.0,
           "identical repeats score 100% categorical agreement",
           f"got {stable['overall_categorical_agreement']}")
    _check(stable["evidence_basis_avg_jaccard"] == 1.0,
           "identical evidence_basis sets score Jaccard 1.0",
           f"got {stable['evidence_basis_avg_jaccard']}")

    # (b) one repeat flips importance -> that field's agreement drops, others don't.
    flip = _consistency_metrics([out(), out(), out(importance="moderate")], MonetaryPolicyOutput)
    _check(flip["field_agreement"]["importance"]["agreement_rate"] == 2 / 3,
           "a minority-flipped field's agreement rate reflects the split",
           f"got {flip['field_agreement']['importance']}")
    _check(flip["field_agreement"]["hawkish_dovish"]["agreement_rate"] == 1.0,
           "an unaffected field stays at 100% agreement")

    # (c) disjoint evidence_basis sets -> Jaccard 0.0.
    disjoint = _consistency_metrics([out(refs=("DGS2",)), out(refs=("T10YIE",))], MonetaryPolicyOutput)
    _check(disjoint["evidence_basis_avg_jaccard"] == 0.0,
           "fully disjoint evidence sets score Jaccard 0.0",
           f"got {disjoint['evidence_basis_avg_jaccard']}")

    # (d) fewer than 2 successful runs -> a clear error, not a crash.
    single = _consistency_metrics([out()], MonetaryPolicyOutput)
    _check("error" in single, "a single successful run reports an error, not bogus metrics")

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
    if "--consistency" in sys.argv:
        bucket = args[0] if args else "monetary_policy"
        n_repeats = int(args[1]) if len(args) > 1 else 5
        run_path = args[2] if len(args) > 2 else None
        check_consistency(bucket, run_json_path=run_path, n_repeats=n_repeats)
    else:
        bucket = args[0] if args else "monetary_policy"
        run_path = args[1] if len(args) > 1 else None
        compare_judgment_models(bucket, run_path)
