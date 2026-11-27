"""Offline fixtures + mock-model factories for the interpreter self-tests.

No network, no API key, no spend: the real models are replaced by pydantic-ai's
FunctionModel/TestModel, which let us SCRIPT a model's turn-by-turn behavior
(call a tool, then answer) deterministically. The interpreter input is the
scoring layer's own ground-truth fixture, run through annotate_snapshot so it
has the exact shape a real run produces (evidence + triaged clusters).
"""

from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel, AgentInfo
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RequestUsage

from news.processing.fixtures import (
    SCORING_FAKE_PRIMARY,
    SCORING_FAKE_SNAPSHOT,
    SCORING_FAKE_WEIGHTS,
)
from news.processing.scoring import annotate_snapshot

# The annotated snapshot an interpreter actually consumes (evidence + clusters +
# the snapshot-wide levels layer), built by calling the real annotate_snapshot on
# the scoring fixture so it stays in lockstep with the shape stage 2 emits.
INTERP_SNAPSHOT = annotate_snapshot(
    SCORING_FAKE_SNAPSHOT,
    source_weights=SCORING_FAKE_WEIGHTS,
    primary_domains=SCORING_FAKE_PRIMARY,
)


# --- Mock RESEARCH-tier models (output_type=str, may call tools) ------------

def research_no_tool() -> FunctionModel:
    """Answers immediately with a digest, calling no tool (the common case:
    pre-fetched evidence is sufficient)."""

    def fn(messages: list, info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart("- Pre-fetched evidence + clusters are sufficient; no gap.")])

    return FunctionModel(fn)


def research_calls_tool(ref: str = "DGS2") -> FunctionModel:
    """Calls extended_history once to close a gap, then writes a digest."""
    state = {"called": False}

    def fn(messages: list, info: AgentInfo) -> ModelResponse:
        if not state["called"]:
            state["called"] = True
            return ModelResponse(parts=[
                ToolCallPart(tool_name="extended_history",
                             args={"ref": ref, "lookback_days": 365})
            ])
        return ModelResponse(parts=[TextPart(f"- Checked {ref} over 1y; move is large vs history.")])

    return FunctionModel(fn)


def research_always_tool(ref: str = "DGS2") -> FunctionModel:
    """Never stops calling a tool -- used to prove the tool_calls_limit cap
    actually fires (raises UsageLimitExceeded) instead of looping forever."""
    n = {"i": 0}

    def fn(messages: list, info: AgentInfo) -> ModelResponse:
        n["i"] += 1
        return ModelResponse(parts=[
            ToolCallPart(tool_name="extended_history",
                         args={"ref": ref, "lookback_days": n["i"]})
        ])

    return FunctionModel(fn)


def research_reporting_usage(input_tokens: int = 10_000, output_tokens: int = 500) -> FunctionModel:
    """Answers immediately, but reports token usage the way a real provider does.
    The other mocks report zero, so the run-level token budget -- which reads
    reported usage -- can never be tripped against them."""

    def fn(messages: list, info: AgentInfo) -> ModelResponse:
        return ModelResponse(
            parts=[TextPart("- Pre-fetched evidence + clusters are sufficient; no gap.")],
            usage=RequestUsage(input_tokens=input_tokens, output_tokens=output_tokens),
        )

    return FunctionModel(fn)


# --- Mock JUDGMENT-tier model (output_type=the interpreter schema) -----------

# A minimal read SATISFYING every validator: one numeric citation, status
# 'read', and exactly one substantive judgment field. Minimal on purpose --
# abstaining everywhere would trip the "read that abstains on everything" rule,
# and judging everything would hide which validator a future edit broke.
VALID_JUDGMENT = {
    "theme": "placeholder",              # interpret.py overwrites this anyway
    "evidence": [{"ref": "DGS2", "role": "change"}],
    "status": "read",
    "persistence": "too_early",
    "measure_breadth": "cant_tell",
    "growth_impulse": "cant_tell",
    "inflation_impulse": "cant_tell",
    "importance": "moderate",
    "importance_rationale": "The front-end move is the only thing that changed.",
    "read": "Front-end rates moved; nothing else in this unit did.",
    "flags": [],
    "plain_summary": "Short-term interest rates moved; nothing else did.",
}


def judgment_model(**overrides) -> TestModel:
    """A judgment model returning a fixed, schema-valid output.

    Bare `TestModel()` cannot be used: it picks the first enum member for every
    field, producing `status='read'` with empty evidence, which the schema
    rejects. Pinning the args also makes each self-test state the shape it
    exercises rather than depending on generator behaviour."""
    return TestModel(custom_output_args={**VALID_JUDGMENT, **overrides})


def judgment_abstains(status: str = "too_thin") -> TestModel:
    """A desk that saw nothing: every judgment field at its abstention member,
    no evidence. The output the eighth base theme returns every week until its
    anchor is wired -- so it must be a first-class fixture, not an edge case.

    THE ONE FIXTURE THAT VALIDATES AGAINST ALL ELEVEN THEME SCHEMAS: every
    theme's slot list is required to contain `cant_tell`, so a full abstention is
    the only output shape that is theme-agnostic. Unknown keys are dropped by the
    shared base, so this one fixture serves both the bucket era and the theme
    loop.

    EVERY `extra_states` FIELD MUST BE LISTED HERE TOO -- a second state is
    required like any other, so a theme that declares one and is not represented
    below fails validation and arrives as `output: None`. `run.py --self-test` is
    the guard and fails loudly."""
    return TestModel(custom_output_args={
        **VALID_JUDGMENT,
        "evidence": [],
        "status": status,
        "state": "cant_tell",
        "announced_policy": "cant_tell",     # trade_restriction's second state
        "rstar_sensitivity": "cant_tell",    # policy_stance's second state
        "persistence": "too_early",
        "measure_breadth": "cant_tell",
        "growth_impulse": "cant_tell",
        "inflation_impulse": "cant_tell",
        "importance": "cant_tell",
        "importance_rationale": "No measure is routed to this unit.",
        "read": "Unmeasured rather than neutral.",
        "plain_summary": "Not enough evidence to tell this week.",
    })
