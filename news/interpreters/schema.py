"""Interpreter output schemas (stage 3) — the contract BOTH products inherit.

`InterpreterOutput` is the shared base; `build_theme_schema` generates one
subclass per theme, differing only in its frozen state enums -- one `state`, plus
any `extra_states` the theme declares. Both products fork at the judgment pass,
so every field must be product-neutral: a read of supplied evidence, never a
forecast and never a claim about what is priced.

A read answers three separate questions, deliberately not collapsed:

  * `status`, and each field's abstention member — CAN I tell?
  * `growth_impulse` / `inflation_impulse` — which WAY?
  * `persistence` / `measure_breadth` / `importance` — how much does it COUNT?

Four things here are easy to break by accident:

  * FIELD ORDER IS GENERATION ORDER — the model conditions on what it already
    emitted, so `evidence` first and `state` last are load-bearing.
  * `ABSTAINABLE` must stay a `ClassVar`, or pydantic makes it a field.
  * `unchanged` is absent from `ModelStatus` on purpose; only the Record sets it.
  * Field text must live in `Field(description=...)` — a `#` comment reaches no
    model.

Why each field exists, and what was rejected: `.claude/rules/interpreters.md`.
"""

from enum import Enum
from typing import ClassVar

from pydantic import BaseModel, Field, model_validator


class EvidenceRole(str, Enum):
    """How a cited item informs the read — and, load-bearing, whether it is
    NUMERIC or TEXT. `NUMERIC_ROLES` enforces that distinction."""

    LEVEL = "level"                            # a measure against its benchmark
    CHANGE = "change"                          # a measure moved
    PUBLISHED_ESTIMATE = "published_estimate"  # a named third party's model output
    STATED_IN_TEXT = "stated_in_text"          # central-bank or official text
    REPORTED_IN_NEWS = "reported_in_news"      # an article
    UPSTREAM_READ = "upstream_read"            # another desk's conclusion


# The roles that count as reading a NUMBER. A judgment field may not stand on
# text alone. `UPSTREAM_READ` is deliberately absent: adding it would let
# "growth said so" ground a direction.
NUMERIC_ROLES = frozenset({
    EvidenceRole.LEVEL, EvidenceRole.CHANGE, EvidenceRole.PUBLISHED_ESTIMATE,
})


class ModelStatus(str, Enum):
    """What stage 3 may emit. `unchanged` is deliberately NOT here."""

    READ = "read"                  # a substantive read
    TOO_THIN = "too_thin"          # an admission about our evidence
    CONFLICTING = "conflicting"    # a finding about the evidence's structure


class RecordStatus(str, Enum):
    """Every `ModelStatus` plus `unchanged`, set by comparing this read to the
    stored prior. A `__main__` assertion pins the subset relationship."""

    READ = "read"
    TOO_THIN = "too_thin"
    CONFLICTING = "conflicting"
    UNCHANGED = "unchanged"


class Impulse(str, Enum):
    """Direction of pressure on one axis. Never a forecast: `positive` says the
    supplied evidence is pushing that way NOW, not that it will continue."""

    POSITIVE = "positive"
    STEADY = "steady"        # looked, and it is not moving -- NOT the same as cant_tell
    NEGATIVE = "negative"
    CANT_TELL = "cant_tell"


class Persistence(str, Enum):
    ONE_OFF = "one_off"
    BUILDING = "building"
    PERSISTENT = "persistent"
    TOO_EARLY = "too_early"    # the abstention member


class MeasureBreadth(str, Enum):
    """Dispersion ACROSS this theme's measures — how widely a move is shared.

    A leg of importance, alongside level and persistence. Read it off the
    measures supplied and the published breadth series among them
    (`CFNAIDIFF`, the BLS employment diffusion, the NFCI subindexes) — never off
    how many markets moved."""

    NARROW = "narrow"
    MIXED = "mixed"
    BROAD = "broad"
    CANT_TELL = "cant_tell"


class Importance(str, Enum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    CANT_TELL = "cant_tell"


class ModelFlag(str, Enum):
    """Flags only a reader of the evidence can set. Anything the pipeline can
    compute is a `PipelineFlag` and is never asked of the model."""

    SINGLE_SOURCE = "single_source"              # the read rests on one source
    SURVEY_ONLY = "survey_only"                  # soft data with no hard confirmation
    MEASURE_CONFLICT = "measure_conflict"        # measures point opposite ways
    MECHANISM_UNCERTAIN = "mechanism_uncertain"  # the transmission story is a guess


class PipelineFlag(str, Enum):
    """Attached by `interpreters/run.py`, never emitted by a model."""

    STALE_PRINT = "stale_print"
    BENCHMARK_ABSENT = "benchmark_absent"
    INJECTION_FLAGGED = "injection_flagged"
    # A sanitizer flag raised while BUILDING the prompt (a headline, a
    # central-bank title, the research digest, an upstream read). Surfaced, never
    # quarantined: the desk may never have cited the flagged item.
    PROMPT_FLAGGED = "prompt_flagged"
    REVISION_SENSITIVE = "revision_sensitive"


# Each judgment field and the value that means "I could not tell". Drives both
# validators below, so the rules cannot drift from the enums.
#
# A DICT, NOT A NAMING CONVENTION: `persistence` abstains with `too_early`, so
# the member cannot be inferred from the field name.
ABSTENTION_MEMBERS = {
    "persistence": Persistence.TOO_EARLY,
    "measure_breadth": MeasureBreadth.CANT_TELL,
    "growth_impulse": Impulse.CANT_TELL,
    "inflation_impulse": Impulse.CANT_TELL,
    "importance": Importance.CANT_TELL,
}

# Per-theme `state` slots. Frozen in `themes.yaml`, not here -- the Record stores
# the slot, so it is a one-way door and belongs beside the theme id it keys on.
STATE_ABSTENTION_SLOT = "cant_tell"


class Evidence(BaseModel):
    """One cited basis for a read — provenance, never a causation claim."""

    ref: str = Field(description="A measure id (e.g. UNRATE, REAL_RATE_2Y), a "
                                 "published-estimate id, or an article id (e.g. "
                                 "3.2). If you were shown UPSTREAM READS, the "
                                 "theme id of one of them (e.g. growth) cites "
                                 "that desk's conclusion. Bare, with no "
                                 "decoration.")
    role: EvidenceRole = Field(description="How this evidence informs the read. "
                                           "An observation, NOT a claim of cause.")


class InterpreterOutput(BaseModel):
    """The shared base. Every field is a READ of supplied evidence; none is a
    forecast. Field order is generation order (see the module docstring)."""

    # Every field whose abstention the validator checks. A CLASS attribute, not
    # the module global: a per-theme subclass adds `state` to its own map, and
    # mutating the global would leak one theme's state into every other theme's
    # validation. ClassVar is load-bearing twice -- without it pydantic makes
    # this a FIELD, refusing the subclass override and serialising the map into
    # the JSON schema sent to the model.
    ABSTAINABLE: ClassVar[dict] = ABSTENTION_MEMBERS

    # Set authoritatively by interpret.py -- never trusted from the model. Named
    # `theme`, not `bucket`: `inflation` is both a bucket id and a theme id, so
    # `bucket` cannot be read back unambiguously, and the Record keys on theme.
    theme: str

    evidence: list[Evidence] = Field(
        default_factory=list,
        description="What this read rests on, listed BEFORE you judge. Cite only "
                    "refs shown above.")
    status: ModelStatus = Field(
        description="'read' only if the evidence supports a substantive answer. "
                    "'too_thin' if there is not enough to tell -- that is a "
                    "finding, not a failure. 'conflicting' if the evidence points "
                    "both ways; say so rather than averaging it.")
    persistence: Persistence = Field(
        description="Is this a one-off, something building, or an established "
                    "state? 'too_early' if you cannot tell.")
    measure_breadth: MeasureBreadth = Field(
        description="How widely is this shared across the economy? A statement "
                    "about dispersion, never about the level. Where you hold a "
                    "measure built to answer this -- a diffusion index, a "
                    "component decomposition -- read it off that and cite it. "
                    "Otherwise report dispersion across your own measures and "
                    "say that is what you did.")
    growth_impulse: Impulse = Field(
        description="Which way is the supplied evidence pushing GROWTH? THIS IS A "
                    "CLAIM ABOUT A CHANGE, NOT A LEVEL, and about the horizon the "
                    "change lines you cite actually name: it is the direction in "
                    "which those measures moved. A level that is high but no "
                    "longer rising is not a positive impulse -- where the level "
                    "SITS belongs in `state` and in `read`. Read it off a measure "
                    "that moved, never off a mechanism you know. 'steady' is a "
                    "DIRECTION -- you looked and it is not moving -- while "
                    "'cant_tell' is the abstention, correct when no measure "
                    "speaks to it.")
    inflation_impulse: Impulse = Field(
        description="Same, for INFLATION, and the same three rules: the direction "
                    "of a change rather than the position of a level, over the "
                    "horizon your change lines name; read off a measure rather "
                    "than a mechanism; 'steady' a direction and 'cant_tell' the "
                    "abstention. A measure of what inflation is EXPECTED to be "
                    "grounds a claim about expectations, not about inflation.")
    importance: Importance = Field(
        description="How much does this matter to the ECONOMY -- level, "
                    "persistence and breadth. It grades a DEPARTURE from normal, "
                    "not the size of this part of the economy: measures at or "
                    "near their benchmark (or, without one, their own history) "
                    "and holding there are 'low', however long and widely that "
                    "calm has held. Importance rises with how far a level sits "
                    "from its benchmark, how long it has stayed there, and how "
                    "widely the departure is shared. NOT how surprising it was, "
                    "NOT how loud the news was, NOT whether markets had "
                    "discounted it.")
    importance_rationale: str = Field(
        description="Why that importance, in one or two sentences, naming the "
                    "evidence it rests on. This is the audit trail for a "
                    "judgment nothing else can check.")
    read: str = Field(
        description="2-4 sentences on what the evidence shows. Economic "
                    "transmission logic ('tariffs are typically stagflationary') "
                    "belongs HERE, never in a structured field.")
    flags: list[ModelFlag] = Field(
        default_factory=list,
        description="Optional caveats about the evidence, from the listed set.")

    @model_validator(mode="after")
    def _abstention_is_coherent(self):
        """Abstention is all-or-nothing at the unit level, and a substantive read
        must rest on something.

        The third rule closes the loophole: without it a desk can set `status:
        read`, cite something irrelevant and abstain on every judgment field --
        an abstention wearing a read's label."""
        abstaining = {f: getattr(self, f) == v for f, v in self.ABSTAINABLE.items()}
        if self.status == ModelStatus.READ:
            if not self.evidence:
                raise ValueError(
                    "status 'read' requires at least one cited evidence item; "
                    "use 'too_thin' if there is nothing to cite")
            if all(abstaining.values()):
                raise ValueError(
                    "status 'read' but every judgment field abstains -- use "
                    "'too_thin' or 'conflicting' instead")
        else:
            named = [f for f, is_abstaining in abstaining.items() if not is_abstaining]
            if named:
                raise ValueError(
                    f"status {self.status.value!r} but {', '.join(sorted(named))} "
                    f"still take a substantive value; abstain on all of them or "
                    f"use status 'read'")
        return self

    @model_validator(mode="after")
    def _impulses_rest_on_a_number(self):
        """A non-abstaining impulse needs a NUMERIC citation -- the memorisation
        control. Deliberately not per-axis: evidence is a flat list, so which
        citation grounds which impulse is not expressible here. Whether the
        number is on the RIGHT axis needs `benchmarks.yaml`'s axis tag and is
        `evaluate_interpret.py`'s `off_axis_impulse`."""
        stated = [f for f in ("growth_impulse", "inflation_impulse")
                  if getattr(self, f) != Impulse.CANT_TELL]
        if stated and not any(e.role in NUMERIC_ROLES for e in self.evidence):
            raise ValueError(
                f"{', '.join(stated)} state a direction but no cited evidence is "
                f"numeric (role level/change/published_estimate). An impulse is "
                f"read off a measure, not off a mechanism -- put the mechanism in "
                f"`read` and abstain here.")
        return self


def _camel(s: str) -> str:
    return "".join(p.title() for p in s.split("_"))


# The reader-facing restatement. Appended AFTER the states, so the desk
# simplifies a judgment it has already made rather than steering one.
PLAIN_SUMMARY_DESCRIPTION = (
    "Written last, for a reader with no economics training: ONE short sentence, "
    "under 30 words, saying what you found. Include the figure that matters "
    "most, in plain units (for example 'unemployment is 4.1%, below the 4.4% "
    "the economy can sustain'), taken from the evidence shown to you. Add no "
    "claim or forecast beyond what you concluded above. Call each measure by a "
    "plain name, not its id. If you could not tell, say so plainly and why.")
SYNTHESIS_PLAIN_SUMMARY_DESCRIPTION = (
    "Written last, for a reader with no economics training: EXACTLY THREE short "
    "sentences giving this week's picture, under 60 words in all -- no lists. "
    "Keep only the few figures that matter most. Add no claim, forecast or "
    "ranking the desks did not make. Where desks disagree, say so rather than "
    "resolving it.")


def build_theme_schema(theme_id: str, state_slots: list[str],
                       state_description: str,
                       extra_states: dict | None = None,
                       tier: str = "base",
                       ) -> type[InterpreterOutput]:
    """The shared base plus the theme's frozen state enum(s). Pure: takes the
    slots as arguments and reads no config, so it stays testable without
    `themes.yaml` and `schema.py` keeps performing no routing.

    States are appended, so they generate AFTER the judgment fields and the
    prose. A regime emitted first would make everything after it a justification.

    `extra_states` ({name: {slots, description}}) gives a theme a SECOND frozen
    enum, for states only meaningful as a PAIR. Splitting a pair across two base
    themes would put it in two desks that cannot see each other, so nobody could
    state the gap -- the only reason to carry both.

    Every enum's `cant_tell` is registered in the subclass's own ABSTAINABLE map,
    or the base validator cannot see the field and `status: too_thin` beside a
    confident regime call validates cleanly.
    """
    specs = {"state": (state_slots, state_description)}
    for name, spec in (extra_states or {}).items():
        if (name in specs or name in InterpreterOutput.model_fields
                or name == "plain_summary"):
            raise ValueError(
                f"{theme_id}: extra state {name!r} collides with an existing "
                f"field; it would shadow it rather than adding a state")
        specs[name] = (spec["slots"], spec["description"])

    annotations: dict = {}
    fields: dict = {}
    abstaining: dict = {}
    for name, (slots, description) in specs.items():
        if STATE_ABSTENTION_SLOT not in slots:
            raise ValueError(
                f"{theme_id}.{name}: slots must include {STATE_ABSTENTION_SLOT!r}, "
                f"or `status: too_thin` can still ship a regime call")
        enum = Enum(  # type: ignore[misc]
            f"{_camel(theme_id)}{'State' if name == 'state' else _camel(name)}",
            {s.upper(): s for s in slots},
            type=str,
        )
        enum.__doc__ = f"Frozen {name} slots for the {theme_id} theme."
        annotations[name] = enum
        fields[name] = Field(description=description)
        abstaining[name] = enum(STATE_ABSTENTION_SLOT)

    annotations["plain_summary"] = str
    fields["plain_summary"] = Field(
        min_length=1,
        description=(SYNTHESIS_PLAIN_SUMMARY_DESCRIPTION if tier == "synthesis"
                     else PLAIN_SUMMARY_DESCRIPTION))

    return type(
        f"{_camel(theme_id)}Output",
        (InterpreterOutput,),
        {
            "__doc__": f"InterpreterOutput + the {theme_id} theme's state(s).",
            "__annotations__": annotations,
            **fields,
            "ABSTAINABLE": {**ABSTENTION_MEMBERS, **abstaining},
        },
    )


_THEME_SCHEMAS: dict[str, type[InterpreterOutput]] = {}


def schema_for(unit_name: str, *, kind: str = "theme") -> type[InterpreterOutput]:
    """The output schema for one unit of judgment.

    `kind` IS REQUIRED INFORMATION, NOT CEREMONY: `inflation` is both a bucket id
    and a theme id, so a bare name does not identify a namespace. Surviving
    bucket callers pass `kind="bucket"` and get the shared base; defaulting to
    `theme` puts the burden on the leg being retired.

    `themes.yaml` is read LAZILY and cached, deferred rather than imported at
    module scope so `news.interpreters` stays importable without the stage-2
    package.
    """
    if kind != "theme":
        return InterpreterOutput
    if not _THEME_SCHEMAS:
        try:
            from news.processing.themes import TIERS, load_themes
            cfg = load_themes()
            for tier in TIERS:
                for tid, spec in (cfg.get(tier) or {}).items():
                    _THEME_SCHEMAS[tid] = build_theme_schema(
                        tid, spec["state_slots"], spec["state_description"],
                        spec.get("extra_states"), tier=tier)
        except Exception:  # noqa: BLE001 - an unreadable config must not sink the base
            _THEME_SCHEMAS["__unavailable__"] = InterpreterOutput
    return _THEME_SCHEMAS.get(unit_name, InterpreterOutput)


if __name__ == "__main__":
    import sys

    from pydantic import ValidationError

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        global passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}"
              + (f" -- {detail}" if detail and not ok else ""))

    def _rejects(kwargs: dict, label: str) -> None:
        try:
            InterpreterOutput(**kwargs)
        except ValidationError:
            _check(True, label)
        else:
            _check(False, label, "accepted, should have raised")

    _num = [{"ref": "UNRATE", "role": "level"}]
    _txt = [{"ref": "3.2", "role": "reported_in_news"}]
    _abstained = {f: v.value for f, v in ABSTENTION_MEMBERS.items()}
    _base = {"theme": "b", "importance_rationale": "r", "read": "r"}

    # (a) the two status enums cannot drift apart.
    _check({m.value for m in ModelStatus} < {m.value for m in RecordStatus},
           "ModelStatus is a strict subset of RecordStatus")
    _check("unchanged" not in {m.value for m in ModelStatus},
           "the model cannot emit 'unchanged' -- only the Record sets it")

    # (b) every judgment field has an abstention member, and it exists.
    _check(set(ABSTENTION_MEMBERS) == {"persistence", "measure_breadth",
                                       "growth_impulse", "inflation_impulse",
                                       "importance"},
           "ABSTENTION_MEMBERS covers exactly the judgment fields")
    _check(all(f in InterpreterOutput.model_fields for f in ABSTENTION_MEMBERS),
           "every abstention field exists on the model")

    # (c) the happy path.
    ok = InterpreterOutput(**_base, evidence=_num, status="read",
                           **{**_abstained, "growth_impulse": "negative",
                              "importance": "moderate"})
    _check(ok.growth_impulse is Impulse.NEGATIVE, "a grounded read validates")

    # (d) status 'read' with no evidence at all.
    _rejects({**_base, "evidence": [], "status": "read", **_abstained,
              "importance": "high"},
             "status 'read' with no evidence is rejected")

    # (e) status 'read' that abstains on everything -- the loophole.
    _rejects({**_base, "evidence": _num, "status": "read", **_abstained},
             "status 'read' abstaining on every judgment field is rejected")

    # (f) an abstaining status that still names a direction.
    _rejects({**_base, "evidence": _num, "status": "too_thin",
              **{**_abstained, "inflation_impulse": "positive"}},
             "status 'too_thin' with a substantive impulse is rejected")

    # (g) THE MEMORISATION CONTROL: an impulse standing on news text alone.
    _rejects({**_base, "evidence": _txt, "status": "read",
              **{**_abstained, "inflation_impulse": "positive"}},
             "an impulse citing only text (no number) is rejected")

    # (g2) THE TIER BOUNDARY, same control one tier out: a derived desk leaning
    # on a parent's conclusion has cited TEXT, not a number. `upstream_read` must
    # stay out of NUMERIC_ROLES or "growth said so" becomes a direction.
    _check(EvidenceRole.UPSTREAM_READ not in NUMERIC_ROLES,
           "`upstream_read` is NOT numeric -- a parent's judgment is not a measure")
    _rejects({**_base, "evidence": [{"ref": "growth", "role": "upstream_read"}],
              "status": "read",
              **{**_abstained, "growth_impulse": "negative"}},
             "an impulse standing only on an upstream read is rejected -- the "
             "derived desk must cite the measure it inherited")

    # ...but the same read abstaining on both impulses is fine on text alone,
    # which is what keeps a news-led theme able to say anything at all.
    text_only = InterpreterOutput(**_base, evidence=_txt, status="read",
                                  **{**_abstained, "importance": "low"})
    _check(text_only.importance is Importance.LOW,
           "a text-only read may still judge importance")

    # (h) a full abstention needs no evidence and no numbers.
    thin = InterpreterOutput(**_base, evidence=[], status="too_thin", **_abstained)
    _check(thin.status is ModelStatus.TOO_THIN,
           "a too_thin abstention validates with no evidence at all")

    # (i) the closed vocabularies actually reject.
    _rejects({**_base, "evidence": _num, "status": "read", **_abstained,
              "importance": "moderate", "flags": ["priced_in"]},
             "an unlisted flag string is rejected (flags are a closed set)")
    _rejects({**_base, "evidence": [{"ref": "X", "role": "vibes"}],
              "status": "read", **_abstained, "importance": "moderate"},
             "an unlisted evidence role is rejected")

    # (j) no participant vocabulary survives anywhere in the schema the model
    #     is sent -- a tripwire on the philosophy, not a behaviour test.
    _schema = repr(InterpreterOutput.model_json_schema()).lower()
    _banned = [w for w in ("risk_posture", "priced_in", "priced in", "positioning",
                           "risk-on", "safe_haven", "consensus", "hawkish")
               if w in _schema]
    _check(not _banned, "no market-participant term appears in the schema",
           f"found {_banned}")

    # --- (k) the per-theme schemas -------------------------------------------
    Infl = build_theme_schema(
        "inflation", ["at_goal", "above_goal_narrow", "cant_tell"],
        "Where inflation sits relative to the 2% goal on the PCE basis.")

    _check(Infl.__name__ == "InflationOutput" and issubclass(Infl, InterpreterOutput),
           "build_theme_schema returns a named subclass of the shared base")
    _check("state" in Infl.model_fields and "state" not in InterpreterOutput.model_fields,
           "the state field is on the SUBCLASS only -- the base is untouched")
    _check(list(Infl.model_fields)[-2:] == ["state", "plain_summary"],
           "state generates after the evidence, the judgment and the prose; "
           "only the plain restatement follows it",
           f"got {list(Infl.model_fields)}")
    _check("ONE short sentence" in repr(Infl.model_json_schema())
           and "EXACTLY THREE" not in repr(Infl.model_json_schema()),
           "a base desk gets the desk plain-summary description")
    _Syn = build_theme_schema("synthesis", ["coherent", "cant_tell"], "d",
                              tier="synthesis")
    _check("EXACTLY THREE" in repr(_Syn.model_json_schema()),
           "the synthesis desk gets the synthesis plain-summary description")
    _check("2% goal" in repr(Infl.model_json_schema()),
           "the state description reaches the model (Field(description=...), "
           "which a `#` comment would not)")

    # The reason `cant_tell` is mandatory in every slot list.
    _check(Infl.ABSTAINABLE.get("state") is not None
           and set(ABSTENTION_MEMBERS) < set(Infl.ABSTAINABLE),
           "the subclass registers `state` in its OWN abstention map")
    _check(set(InterpreterOutput.ABSTAINABLE) == set(ABSTENTION_MEMBERS),
           "...and the BASE's map is not mutated -- otherwise one theme's state "
           "field would leak into every other theme's validation")

    _t = {"theme": "inflation", "importance_rationale": "r", "read": "r",
          "plain_summary": "p"}
    try:
        Infl(**_t, evidence=[], status="too_thin", **_abstained, state="at_goal")
    except ValidationError:
        _check(True, "THE POINT: `too_thin` with a confident state is rejected -- "
                     "without the registration this validated cleanly")
    else:
        _check(False, "`too_thin` with a confident state is rejected",
               "accepted, should have raised")

    thin_ok = Infl(**_t, evidence=[], status="too_thin", **_abstained,
                   state="cant_tell")
    _check(thin_ok.state.value == "cant_tell",
           "...while abstaining on state too is accepted")
    read_ok = Infl(**_t, evidence=_num, status="read",
                   **{**_abstained, "importance": "high"}, state="at_goal")
    _check(read_ok.state.value == "at_goal", "a grounded read carries its state")

    _check(read_ok.model_dump(mode="json")["state"] == "at_goal",
           "state round-trips to its plain string, not an Enum repr")
    try:
        Infl(**{**_t, "plain_summary": ""}, evidence=_num, status="read",
             **{**_abstained, "importance": "high"}, state="at_goal")
    except ValidationError:
        _check(True, "an empty plain_summary is rejected")
    else:
        _check(False, "an empty plain_summary is rejected", "accepted")

    try:
        build_theme_schema("bad", ["a", "b", "c"], "no abstention slot")
    except ValueError:
        _check(True, "a slot list without `cant_tell` is refused at BUILD time, "
                     "not left to fail at validation time")
    else:
        _check(False, "a slot list without `cant_tell` is refused")

    # --- (k2) a theme carrying a SECOND frozen enum ---------------------------
    Pair = build_theme_schema(
        "trade_restriction", ["no_material_restriction", "cant_tell"],
        "What duties actually collected show.",
        {"announced_policy": {"slots": ["no_new_announcements", "substantial_new",
                                        "cant_tell"],
                              "description": "What was announced in this window."}})

    _check(list(Pair.model_fields)[-3:] == ["state", "announced_policy",
                                            "plain_summary"],
           "both states generate last but the restatement, primary first",
           f"got {list(Pair.model_fields)[-3:]}")
    _check(Pair.ABSTAINABLE.keys() == {*ABSTENTION_MEMBERS, "state",
                                       "announced_policy"},
           "every extra state registers its own abstention member")

    _p = {"theme": "trade_restriction", "importance_rationale": "r", "read": "r",
          "plain_summary": "p"}
    try:
        Pair(**_p, evidence=[], status="too_thin", **_abstained,
             state="cant_tell", announced_policy="substantial_new")
    except ValidationError:
        _check(True, "THE SAME POINT, PER ENUM: `too_thin` with a confident "
                     "SECOND state is rejected")
    else:
        _check(False, "`too_thin` with a confident second state is rejected",
               "accepted, should have raised")

    _check(Pair(**_p, evidence=_num, status="read",
                **{**_abstained, "importance": "low"}, state="cant_tell",
                announced_policy="substantial_new").announced_policy.value
           == "substantial_new",
           "...while a real read may abstain on one state and name the other -- "
           "the announced/realised GAP this pair exists to express")

    try:
        build_theme_schema("bad", ["a", "cant_tell"], "d",
                           {"read": {"slots": ["x", "cant_tell"], "description": "d"}})
    except ValueError:
        _check(True, "an extra state shadowing a base field is refused")
    else:
        _check(False, "an extra state shadowing a base field is refused")
    try:
        build_theme_schema("bad", ["a", "cant_tell"], "d",
                           {"plain_summary": {"slots": ["x", "cant_tell"],
                                              "description": "d"}})
    except ValueError:
        _check(True, "an extra state shadowing plain_summary is refused")
    else:
        _check(False, "an extra state shadowing plain_summary is refused")

    # --- (l) the real config builds, and every theme differs ------------------
    live = schema_for("inflation")
    _check(live is not InterpreterOutput and "state" in live.model_fields,
           "schema_for resolves a real theme id to its generated schema")
    _check(schema_for("not_a_theme") is InterpreterOutput,
           "an unknown unit falls back to the shared base")
    try:
        from news.processing.themes import TIERS, load_themes
        _cfg = load_themes()
        _ids = [t for tier in TIERS for t in (_cfg.get(tier) or {})]
        _slots = {t: [s.value for s in schema_for(t).model_fields["state"].annotation]
                  for t in _ids}
        _check(len(_ids) == 11 and all(len(v) >= 3 for v in _slots.values()),
               "all eleven themes build a schema", f"got {len(_ids)}")
        _check(len({tuple(v) for v in _slots.values()}) == 11,
               "every theme's slots are DISTINCT -- an accidentally shared enum "
               "would make two themes' records interchangeable",
               f"got {len({tuple(v) for v in _slots.values()})} distinct sets")
        _check(all(schema_for(t).ABSTAINABLE["state"].value == STATE_ABSTENTION_SLOT
                   for t in _ids),
               "every theme's state registers its abstention member")
    except Exception as exc:  # noqa: BLE001
        _check(False, "live themes.yaml builds all eleven schemas", repr(exc))

    print(f"\n{'ALL PASSED' if passed else 'SOME FAILED'}")
    sys.exit(0 if passed else 1)
