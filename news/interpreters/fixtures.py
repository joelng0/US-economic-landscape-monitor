"""Offline fixtures + mock-model factories for the interpreter self-tests.

No network, no API key, no spend: the real models are replaced by pydantic-ai's
FunctionModel/TestModel, which let us SCRIPT a model's turn-by-turn behavior
(call a tool, then answer) deterministically. The interpreter input is the
scoring layer's own ground-truth fixture, run through annotate_snapshot so it
has the exact shape a real run produces (anchor + triaged clusters).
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

# The annotated snapshot an interpreter actually consumes (anchor + clusters +
# bucket_ranking), built from the scoring fixture so it stays in lockstep with
# the real annotate_snapshot output shape.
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
        return ModelResponse(parts=[TextPart("- Pre-fetched anchor + clusters are sufficient; no gap.")])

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
            parts=[TextPart("- Pre-fetched anchor + clusters are sufficient; no gap.")],
            usage=RequestUsage(input_tokens=input_tokens, output_tokens=output_tokens),
        )

    return FunctionModel(fn)


# --- Mock JUDGMENT-tier model (output_type=per-bucket schema) ----------------

def judgment_model() -> TestModel:
    """Auto-generates a schema-valid instance of whatever per-bucket output_type
    the judgment agent declares -- proves the parse/validation wiring end to end
    without asserting model quality."""
    return TestModel()
