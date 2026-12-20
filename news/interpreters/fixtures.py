"""Mock models and inputs for the interpreter self-tests: no network, no key,
no spend. pydantic-ai's FunctionModel/TestModel script each model turn."""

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

# Built with the real annotate_snapshot so its shape matches a real run.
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
    """Never stops calling a tool, to prove the tool_calls_limit cap fires."""
    n = {"i": 0}

    def fn(messages: list, info: AgentInfo) -> ModelResponse:
        n["i"] += 1
        return ModelResponse(parts=[
            ToolCallPart(tool_name="extended_history",
                         args={"ref": ref, "lookback_days": n["i"]})
        ])

    return FunctionModel(fn)


def research_reporting_usage(input_tokens: int = 10_000, output_tokens: int = 500) -> FunctionModel:
    """Answers immediately but reports token usage, so the run budget can trip."""

    def fn(messages: list, info: AgentInfo) -> ModelResponse:
        return ModelResponse(
            parts=[TextPart("- Pre-fetched evidence + clusters are sufficient; no gap.")],
            usage=RequestUsage(input_tokens=input_tokens, output_tokens=output_tokens),
        )

    return FunctionModel(fn)


# --- Mock JUDGMENT-tier model (output_type=the interpreter schema) -----------

# The smallest read that passes every validator: one citation, one judgment.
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
    """A judgment model with a fixed, valid output (a bare TestModel() fails
    validation)."""
    return TestModel(custom_output_args={**VALID_JUDGMENT, **overrides})


def judgment_abstains(status: str = "too_thin") -> TestModel:
    """A desk that saw nothing: every field abstains. Valid for all eleven
    themes. Every `extra_states` field must be listed here, or `run.py
    --self-test` fails."""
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
