"""Interpreter output schemas (stage 3) — per-bucket, sharing a common base.

Defines what each per-bucket interpreter agent must return. Each of the 7
taxonomy buckets has its OWN pydantic output model (its agent's `output_type`),
so a desk can speak in its own vocabulary -- `monetary_policy` emits
hawkish/dovish, `commodities_energy` emits supply-vs-demand, etc. All 7
subclass one `InterpreterOutput` base, giving the stage-4 editor a stable
common contract to aggregate on (`net_risk_posture`, `importance`,
`evidence_basis`, `summary`, `flags`) without type-dispatching on 7 shapes.

Design principles every field here must satisfy:
  * Read, don't forecast. A field must be answerable by READING the supplied
    evidence (anchor z-scores = observed market reaction, FRED data values,
    central-bank text, news headlines) -- never by predicting an outcome.
    Economic transmission logic (e.g. "tariffs are typically stagflationary")
    belongs in the free-text `summary`, never as a structured field that
    reads as a forecast.
  * A structured field exists only for something downstream will aggregate,
    filter/sort on, or must guarantee was considered; everything else is prose.
  * Grounded-or-abstain: every enum carries an "unclear"/"not_addressed" member
    so the model abstains rather than fabricates. Each specialist field below
    is commented with the snapshot evidence that grounds it.
  * Staleness: several fields read the latest scheduled data print (CPI,
    payrolls). Those prints are monthly, so most days carry none -- each such
    field's description instructs "unclear" absent a fresh print, grounded by
    `scoring.py`'s deterministic `fresh_prints` flag (not repeated per-field
    here).
  * `evidence_basis` cites what a read RESTS ON, never a causal claim -- on
    daily data we cannot prove causation (`scoring.py`'s own rule), so entries
    record association/co-occurrence, not "X caused Y".

Per-bucket specialist fields are an ongoing domain-review draft; the base
contract is settled. See DEVLOG.md for the design history behind specific
field choices (why a field was added, renamed, or cut).
"""

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class NetRiskPosture(str, Enum):
    """The single normalized directional axis every bucket maps onto, so stage 4
    can compare desks with different native vocabularies. This reads the risk
    CHARACTER of the observed evidence/reaction -- NOT a forward return call."""

    POSITIVE_FOR_RISK = "positive_for_risk"  # risk-on / supportive of risk assets
    NEGATIVE_FOR_RISK = "negative_for_risk"  # risk-off / defensive
    NEUTRAL = "neutral"
    MIXED = "mixed"


class Evidence(BaseModel):
    """One cited basis for a read — provenance, not a causation claim."""

    ref: str = Field(description="An anchor per_ref_z ref (ticker/series id), a "
                                 "cluster article URL, or a tool-result identifier.")
    role: str = Field(description="How this evidence informs the read (e.g. "
                                  "'co-moved with', 'stated in policy text') -- an "
                                  "association/observation, NOT a claim of proven cause.")


class InterpreterOutput(BaseModel):
    """Shared base — the stage-4 contract every bucket subclass must satisfy.
    Every field is a READ of the supplied evidence; none is a forecast."""

    bucket: str
    # Significance of what HAPPENED (grounded in the anchor surprise/z-scores),
    # not a prediction. Summarizing significance is the core job of this stage.
    importance: Literal["low", "moderate", "high"]
    importance_rationale: str
    net_risk_posture: NetRiskPosture
    directional_confidence: Literal["low", "moderate", "high"]
    # Classifies WHAT KIND of thing drove this bucket (a fact about the evidence),
    # replacing a "how long will it matter" horizon (which would be a forecast).
    catalyst_type: Literal["scheduled_data", "policy_communication",
                           "market_move", "news_event", "unclear"]
    evidence_basis: list[Evidence] = Field(
        default_factory=list,
        description="The specific evidence this read rests on (provenance / "
                    "'show your work'), not a causal proof.")
    summary: str = Field(
        description="2-4 sentence desk-note read. Economic transmission logic "
                    "(e.g. 'tariffs are typically stagflationary') belongs HERE "
                    "as interpretation, not in a structured forecast field.")
    flags: list[str] = Field(
        default_factory=list,
        description='Optional signals, e.g. "insufficient_evidence", '
                    '"stale_data", "conflicting_signals".',
    )


# --- Per-bucket specialist subclasses -----------------------------------------
# Each field is annotated with the snapshot evidence that grounds it. All are
# READS of present evidence; none forecasts an outcome.


class MonetaryPolicyOutput(InterpreterOutput):
    # Reads the policy stance from the central-bank text + the front-end rates
    # reaction. A summary of communicated stance, not a prediction of the vote.
    hawkish_dovish: Literal["hawkish", "dovish", "neutral", "mixed", "unclear"]
    # Describes the repricing EVIDENT in the front-end move + statement language
    # (e.g. "cuts priced out"), NOT a forecast of what the Fed will do.
    policy_path_bias: str = Field(
        description="The rate-path repricing evident in the front-end move + "
                    "central-bank text. Describe what the evidence SHOWS, not a "
                    "forecast of policy.")
    # Grounded in the central_bank RSS text; a distinct lever from the rate path.
    balance_sheet_stance: Literal["expansion", "runoff_qt", "unchanged",
                                  "not_addressed", "unclear"]
    # Grounded in the central_bank feed carrying BOTH Fed and ECB items (TEXT
    # only -- market reaction here is US rates, so text-, not price-grounded).
    fed_ecb_divergence: Literal["diverging", "converging", "aligned",
                                "not_addressed", "unclear"]


class InflationOutput(InterpreterOutput):
    # Reads the direction of the latest prints (needs a fresh print; else unclear).
    inflation_trajectory: Literal["accelerating", "decelerating", "stable", "unclear"]
    # Pure fact when a fresh CPI print is in-window: CPIAUCSL (headline) vs
    # CPILFESL (core). "unclear" when no fresh print -- do NOT read stale data.
    core_vs_headline: Literal["core_hotter", "headline_hotter", "aligned", "unclear"]
    # Reads the breakevens (T5YIE/T10YIE) move -- are longer-run expectations
    # drifting (the un-anchoring signal)? A read of the observed move, not a call.
    expectations_anchoring: Literal["anchored", "rising", "falling", "unclear"]


class GeopoliticalConflictOutput(InterpreterOutput):
    # Reads the direction of events AS REPORTED in the clusters (headline-based).
    escalation_state: Literal["escalating", "de_escalating", "stable", "unclear"]
    # Reads whether a supply-risk premium is being PRICED (oil/energy z-score)
    # given the reported situation -- ties the story to an observed market move,
    # not a forecast of a disruption.
    oil_supply_risk: Literal["priced_in", "some", "none", "unclear"]
    # Pure read of the safe-haven complex z-scores (gold, dollar, equity/bond
    # vol): is the market actually paying up for protection, or is this a loud
    # headline with no cross-asset reaction (salience != importance)?
    safe_haven_bid: Literal["present", "absent", "unclear"]


class TradePolicyOutput(InterpreterOutput):
    # Reads the direction of trade news (headline-based).
    trade_tension: Literal["rising", "easing", "stable", "unclear"]
    # The brief's real factual question: is the measure IMPLEMENTED, a credible
    # threat, or just rhetoric markets discount? Read from the news content.
    # (Replaces growth_drag_risk / inflation_impulse, which forecast outcomes --
    # that transmission logic now lives in `summary`.)
    policy_concreteness: Literal["implemented", "credible_threat", "rhetoric", "unclear"]


class GrowthAndLaborOutput(InterpreterOutput):
    # Read the direction of the latest activity/labor prints (fresh print; else unclear).
    growth_momentum: Literal["improving", "deteriorating", "stable", "unclear"]
    labor_market: Literal["tightening", "loosening", "stable", "unclear"]
    # The "good news is bad news" regime, READ from the observed co-movement of
    # rates vs equities in the anchor (strong data + rates up + equities down ==
    # policy_lens). A read of the tape, not a forecast.
    market_lens: Literal["growth_lens", "policy_lens", "mixed", "unclear"]


class FiscalPolicyOutput(InterpreterOutput):
    # Reads whether the long end (DGS10/30) + credit spreads (HY/IG OAS) actually
    # moved -- a real fiscal shock prints in the term premium; noise doesn't.
    long_end_reaction: Literal["disorderly_selloff", "orderly", "muted", "unclear"]
    # Structural shock vs routine political brinkmanship the market discounts --
    # read from whether the market reacted at all (above) + the news content.
    # (Replaces issuance_pressure / sustainability_concern, which forecast.)
    nature: Literal["structural", "political_noise", "unclear"]


class CommoditiesEnergyOutput(InterpreterOutput):
    # DIAGNOSES the present move from evidence: supply (OPEC/outage news) vs
    # demand (growth). A read of what drove the observed move, not a forecast.
    supply_vs_demand_driven: Literal["supply", "demand", "both", "unclear"]
    # Reads whether the energy move is large (z-score) AND breakevens co-moved --
    # i.e. is a pass-through to inflation OBSERVABLE now, not a forecast of it.
    # (Replaces price_direction_bias, which forecast where prices go next.)
    inflation_passthrough: Literal["observed", "limited", "unclear"]


# Bucket name -> its output schema. Keys MUST match taxonomy.yaml's buckets.
BUCKET_SCHEMAS: dict[str, type[InterpreterOutput]] = {
    "monetary_policy": MonetaryPolicyOutput,
    "inflation": InflationOutput,
    "geopolitical_conflict": GeopoliticalConflictOutput,
    "trade_policy": TradePolicyOutput,
    "growth_and_labor": GrowthAndLaborOutput,
    "fiscal_policy": FiscalPolicyOutput,
    "commodities_energy": CommoditiesEnergyOutput,
}


def schema_for(bucket_name: str) -> type[InterpreterOutput]:
    """The per-bucket output schema, or the base `InterpreterOutput` for an
    unknown bucket (lets a not-yet-specialized bucket still run)."""
    return BUCKET_SCHEMAS.get(bucket_name, InterpreterOutput)
