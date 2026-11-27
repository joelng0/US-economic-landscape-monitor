"""news/processing/themes.py — load and VALIDATE the frozen theme set.

The theme ids are a one-way door and the Record keys its history on them, so the
config is validated rather than trusted: every measure id must resolve, every
bucket id must exist, every `reads` edge must name a base theme, and the tier
structure must match the design. Without that a typo sits unnoticed until a theme
silently runs on nine measures instead of ten.

IT LIVES IN `processing/`, NOT `interpreters/`, because stage 3 must stay
independently importable and routing resolves against `benchmarks.yaml` and
`taxonomy.yaml` -- stage-2 concerns. Stage 3 consumes the RESULT of routing.

Pure: yaml only, no network, no pandas. `PUBLISHED_SOURCES` is imported lazily
inside the validator alone, so the module stays importable without `requests`.
"""

import re
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_DIR = PROJECT_ROOT / "news" / "config"
THEMES_PATH = CONFIG_DIR / "themes.yaml"

TIERS = ("base", "derived", "synthesis")

# MARKET-PARTICIPANT FRAMING, SCANNED OVER THE BRIEFS -- text WE authored and
# ship every run. The opposite end of the pipe from evaluate_interpret's
# FORECAST_PATTERNS, and the end that matters more: a bad brief corrupts every
# output rather than one, and prose in YAML has no other test.
#
# IT CANNOT TELL USE FROM MENTION: a brief FORBIDDING "priced in" fails like one
# requiring it, since either way the vocabulary reaches the model's context.
# Rewrite the brief, never soften the scan.
#
# Not imported from evaluate_interpret -- processing/ importing interpreters/
# would invert stage 3's independent-importability rule.
MARKET_PARTICIPANT_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bpriced[- ]in\b",
        r"\bprice[sd]? in the\b",
        r"\bmispric(e|ed|ing)\b",
        r"\bconsensus\b",
        r"\bpositioning\b",
        r"\brisk[- ](on|off)\b",
        r"\bthe market (expects|has discounted|is discounting)\b",
        r"\balready discounted\b",
        r"\bsurprise\b",
        r"\btrade (idea|thesis)\b",
        r"\b(long|short) (position|exposure)\b",
    )
]

# A state enum with two live slots does not discriminate; one with fifteen makes
# no two weeks comparable, which defeats the Record. The floor is asserted; the
# ceiling is a judgement left to review.
MIN_STATE_SLOTS = 3
ABSTENTION_SLOT = "cant_tell"
_SLOT_RE = re.compile(r"^[a-z][a-z0-9_]*$")

# Names an `extra_states` entry may not take -- they would shadow a base schema
# field rather than add a state. Mirrors `schema.build_theme_schema`'s guard, so
# config fails at edit time rather than mid-run.
RESERVED_STATE_NAMES = frozenset({
    "state", "theme", "evidence", "status", "persistence", "measure_breadth",
    "growth_impulse", "inflation_impulse", "importance", "importance_rationale",
    "read", "flags", "plain_summary",
})


def _slot_problems(slots, where: str, label: str) -> list[str]:
    """The one-way-door checks every frozen enum gets, primary or extra."""
    if not slots:
        return [f"{where}: no `{label}`"]
    problems = []
    if len(slots) < MIN_STATE_SLOTS:
        problems.append(f"{where}: {len(slots)} {label}, minimum "
                        f"{MIN_STATE_SLOTS} -- fewer does not discriminate")
    if len(set(slots)) != len(slots):
        problems.append(f"{where}: duplicate slot in {label}")
    if ABSTENTION_SLOT not in slots:
        problems.append(f"{where}: {label} must include {ABSTENTION_SLOT!r} -- a "
                        f"theme that cannot tell must have a slot for it, or "
                        f"`too_thin` ships a regime call anyway")
    bad = [s for s in slots if not (isinstance(s, str) and _SLOT_RE.match(s))]
    if bad:
        problems.append(f"{where}: {label} must be snake_case identifiers -- "
                        f"got {bad}")
    return problems


# The design's shape, asserted rather than assumed: a tier that quietly grew a
# member changes what the synthesiser reads and what the record stores. See
# docs/product-1-landscape-monitor.md §3.
EXPECTED_TIER_SIZES = {"base": 8, "derived": 2, "synthesis": 1}


def load_themes(path: Path = THEMES_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def theme_ids(config: dict | None = None, tier: str | None = None) -> list[str]:
    """Theme ids, optionally for one tier. Order is the config's own -- base
    themes run in it, and the record reads it back."""
    config = config if config is not None else load_themes()
    tiers = [tier] if tier else list(TIERS)
    return [tid for t in tiers for tid in (config.get(t) or {})]


def themes_for_bucket(bucket: str, config: dict | None = None) -> list[str]:
    """Which base themes draw news from `bucket`. The many-to-many join read in
    the direction retrieval cares about."""
    config = config if config is not None else load_themes()
    return [tid for tid, spec in (config.get("base") or {}).items()
            if bucket in (spec.get("buckets") or [])]


def _first_pattern_match(text: str, patterns) -> str | None:
    for pat in patterns:
        m = pat.search(text or "")
        if m:
            return m.group(0)
    return None


def check_briefs(config: dict | None = None) -> list[str]:
    """Market-participant framing found in any brief, as messages; empty means
    clean. Separate from `validate` so it can run alone after a brief edit."""
    config = config if config is not None else load_themes()
    out = []
    for tier in TIERS:
        for tid, spec in (config.get(tier) or {}).items():
            hit = _first_pattern_match(
                f"{spec.get('brief') or ''}\n{spec.get('state_description') or ''}",
                MARKET_PARTICIPANT_PATTERNS)
            if hit:
                out.append(f"{tier}.{tid}: brief contains {hit!r} -- Product 2 "
                           f"framing. Rewrite the brief; do not soften the scan.")
    return out


def shared_measures(config: dict | None = None) -> dict[str, list[str]]:
    """`{measure_id: [theme, ...]}` for measures reaching more than one theme.
    Not a problem -- routing is deliberately generous -- but the SYNTHESIS must
    know: two reads citing one instrument and agreeing are ONE piece of evidence.
    Reported, never failed."""
    config = config if config is not None else load_themes()
    seen: dict[str, list[str]] = {}
    for tier in TIERS:
        for tid, spec in (config.get(tier) or {}).items():
            for mid in (spec.get("measures") or []) + (spec.get("published") or []):
                seen.setdefault(mid, []).append(tid)
    return {mid: ts for mid, ts in seen.items() if len(ts) > 1}


def theme_spec(theme_id: str, config: dict | None = None) -> dict | None:
    """One theme's config, whichever tier it sits in."""
    config = config if config is not None else load_themes()
    for tier in TIERS:
        spec = (config.get(tier) or {}).get(theme_id)
        if spec is not None:
            return {**spec, "tier": tier, "id": theme_id}
    return None


def assemble_theme_evidence(snapshot: dict, theme_id: str,
                            config: dict | None = None) -> dict:
    """Snapshot + theme id -> a unit dict shaped EXACTLY like a bucket's, so
    `prompt.py` builds a theme prompt with no change at all.

    MEASURES AND NEWS ARE ROUTED BY DIFFERENT THINGS, and conflating them is the
    collapse this design exists to prevent:

      * LEVELS and PUBLISHED come from the theme's own `measures`/`published`
        lists, scanned across EVERY bucket. Which bucket a measure was filed
        under is a retrieval artifact, so restricting the scan to the theme's
        buckets would silently drop measures the theme asked for.
      * CLUSTERS come from the theme's `buckets` only -- news IS routed by
        bucket, which is what buckets are for.

    Fresh prints and co-occurring events are per-bucket and DEDUPED over the
    union -- a measure routed to two of a theme's buckets is one print, not two.
    """
    spec = theme_spec(theme_id, config)
    if spec is None:
        raise KeyError(f"{theme_id!r} is not a theme")

    want_measures = list(spec.get("measures") or [])
    want_published = set(spec.get("published") or [])
    news_buckets = spec.get("buckets") or []
    all_buckets = snapshot.get("buckets") or {}

    levels: dict[str, dict] = {}
    published: dict[str, dict] = {}
    fresh_prints: dict[str, dict] = {}
    events: dict[tuple, dict] = {}
    clusters: list = []

    # The snapshot-wide levels layer FIRST: authoritative, and the only place an
    # untagged universal gauge appears at all. The per-bucket scan below is the
    # fallback for a snapshot predating it.
    for lv in snapshot.get("levels") or []:
        mid = lv.get("measure")
        if mid in want_measures and mid not in levels:
            levels[mid] = lv

    for bname, bucket in all_buckets.items():
        ev = bucket.get("evidence") or {}
        for lv in ev.get("levels") or []:
            mid = lv.get("measure")
            if mid in want_measures and mid not in levels:
                levels[mid] = lv
        for pe in ev.get("published") or []:
            pid = pe.get("id")
            if pid in want_published and pid not in published:
                published[pid] = pe
        if bname not in news_buckets:
            continue
        clusters.extend(bucket.get("clusters") or [])
        for fp in ev.get("fresh_prints") or []:
            fresh_prints.setdefault(fp.get("ref"), fp)
        for e in ev.get("co_occurring_events") or []:
            events.setdefault((e.get("kind"), e.get("name"), e.get("date")), e)

    # Theme order, not snapshot order: the config lists measures in the order the
    # brief walks them, and the prompt is a thought process.
    ordered_levels = [levels[m] for m in want_measures if m in levels]

    return {
        "theme": theme_id,
        "tier": spec["tier"],
        "question": spec.get("question"),
        "missing_measures": [m for m in want_measures if m not in levels],
        "clusters": clusters,
        "evidence": {
            "levels": ordered_levels,
            "published": [published[p] for p in sorted(published)],
            "fresh_prints": list(fresh_prints.values()),
            "co_occurring_events": list(events.values()),
        },
    }


def _known_measure_ids() -> set[str]:
    """Every id a theme's `measures` list may name: the benchmarked measures plus
    the derived ones. Read from config rather than from a cache, so validation
    works before any cache is built."""
    ids = set()
    for name in ("benchmarks.yaml", "derived_measures.yaml"):
        with open(CONFIG_DIR / name, "r", encoding="utf-8") as f:
            ids |= set((yaml.safe_load(f).get("measures") or {}))
    return ids


def validate(config: dict | None = None) -> list[str]:
    """Every structural problem with the theme set, as messages; empty means
    valid. Returns rather than raises so a caller reports all of them at once --
    one dangling id per run is a slow way to fix five."""
    config = config if config is not None else load_themes()
    problems: list[str] = []

    with open(CONFIG_DIR / "taxonomy.yaml", "r", encoding="utf-8") as f:
        known_buckets = set(yaml.safe_load(f))
    known_measures = _known_measure_ids()
    try:
        from news.sources.published import PUBLISHED_SOURCES
        known_published = set(PUBLISHED_SOURCES)
    except Exception as exc:  # noqa: BLE001 - validate what we can, say what we couldn't
        known_published = None
        problems.append(f"NOTE: could not import PUBLISHED_SOURCES ({type(exc).__name__}), "
                        f"`published:` ids unchecked")

    base_ids = set(config.get("base") or {})
    all_ids = set(theme_ids(config))

    for tier, expected in EXPECTED_TIER_SIZES.items():
        got = len(config.get(tier) or {})
        if got != expected:
            problems.append(f"tier '{tier}' has {got} themes, expected {expected}")

    seen: set[str] = set()
    for tier in TIERS:
        for tid, spec in (config.get(tier) or {}).items():
            where = f"{tier}.{tid}"
            if tid in seen:
                problems.append(f"{where}: duplicate theme id")
            seen.add(tid)
            if not spec.get("question"):
                problems.append(f"{where}: no `question` -- a theme IS its question")
            # The render reads this to say "not this desk's question" instead of
            # "can't tell"; the brief must say the same thing in words.
            if "impulses" in spec and spec["impulses"] != "not_asked":
                problems.append(f"{where}: `impulses` may only be 'not_asked', "
                                f"got {spec['impulses']!r}")
            if not (spec.get("brief") or "").strip():
                problems.append(f"{where}: no `brief` -- a desk with no brief runs "
                                f"on the placeholder and its speciality is lost")

            # `state_slots` are the second one-way door: the record stores the
            # slot, so a renamed one orphans that theme's state history.
            problems += _slot_problems(spec.get("state_slots"), where, "state_slots")
            # This becomes the state field's Field(description=...), which is the
            # only text about the slots the model ever sees -- a `#` comment here
            # would reach nobody.
            if not (spec.get("state_description") or "").strip():
                problems.append(f"{where}: no `state_description` -- the slots would "
                                f"reach the model as bare words with no meanings")

            # A SECOND frozen enum, for a state that is only meaningful beside the
            # first (schema.build_theme_schema). Same one-way door, same checks.
            for name, extra in (spec.get("extra_states") or {}).items():
                at = f"extra_states.{name}"
                if not (isinstance(name, str) and _SLOT_RE.match(name)):
                    problems.append(f"{where}: {at} is not a snake_case field name")
                if name in RESERVED_STATE_NAMES:
                    problems.append(f"{where}: {at} shadows a base schema field")
                problems += _slot_problems((extra or {}).get("slots"), where,
                                           f"{at}.slots")
                if not ((extra or {}).get("description") or "").strip():
                    problems.append(f"{where}: {at} has no `description` -- its slots "
                                    f"would reach the model as bare words")

            for mid in spec.get("measures") or []:
                if mid not in known_measures:
                    problems.append(f"{where}: measure {mid!r} is in neither "
                                    f"benchmarks.yaml nor derived_measures.yaml")
            for sid in spec.get("published") or []:
                if known_published is not None and sid not in known_published:
                    problems.append(f"{where}: published source {sid!r} is not in "
                                    f"PUBLISHED_SOURCES")
            for b in spec.get("buckets") or []:
                if b not in known_buckets:
                    problems.append(f"{where}: bucket {b!r} is not in taxonomy.yaml")

            # A derived theme reads BASE reads; the synthesiser reads everything
            # below it. Neither may read itself, and nothing may read forward.
            for r in spec.get("reads") or []:
                if r not in all_ids:
                    problems.append(f"{where}: reads {r!r}, which is not a theme")
                elif r == tid:
                    problems.append(f"{where}: reads itself")
                elif tier == "derived" and r not in base_ids:
                    problems.append(f"{where}: derived themes read BASE reads only, "
                                    f"but reads {r!r}")

            # Tier-shape rules: base themes run on evidence and must not read
            # another theme's read -- that is the information cascade the
            # independent base tier exists to prevent.
            if tier == "base" and spec.get("reads"):
                problems.append(f"{where}: a base theme must not `reads` another theme "
                                f"-- base themes run independently on evidence")
            if tier in ("derived", "synthesis") and not spec.get("reads"):
                problems.append(f"{where}: {tier} themes must declare `reads`")

    problems.extend(check_briefs(config))

    synth = next(iter((config.get("synthesis") or {}).values()), {})
    missing = sorted(all_ids - {*(synth.get("reads") or []), *(config.get("synthesis") or {})})
    if missing:
        problems.append(f"synthesis does not read: {missing} -- it runs over ALL nine")

    return problems


def _run_selftest() -> bool:
    """Offline self-test (python -m news.processing.themes)."""
    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    cfg = load_themes()

    # --- the real config is internally coherent ---
    problems = validate(cfg)
    _check(not problems, "themes.yaml validates against benchmarks, derived, "
           "taxonomy and PUBLISHED_SOURCES", "; ".join(problems))

    import copy as _copy
    _bad = _copy.deepcopy(cfg)
    _bad["derived"]["soft_hard_gap"]["impulses"] = "sometimes"
    _check(any("`impulses` may only be" in p for p in validate(_bad)),
           "an `impulses` marker other than 'not_asked' is refused")
    _check({t for tier in TIERS for t, s in (cfg.get(tier) or {}).items()
            if s.get("impulses") == "not_asked"}
           == {"policy_stance", "financial_conditions", "supply_vs_demand",
               "soft_hard_gap", "synthesis"},
           "exactly the five desks whose question is not a direction carry not_asked")

    _check(len(theme_ids(cfg)) == 11, "eleven themes: 8 base + 2 derived + 1 synthesis",
           f"got {len(theme_ids(cfg))}")
    _check(theme_ids(cfg, "base")[:2] == ["growth", "labour"],
           "base tier keeps its config order", f"got {theme_ids(cfg, 'base')[:2]}")

    # --- the routing table is a real many-to-many ---
    _check("inflation" in themes_for_bucket("commodities_energy", cfg),
           "one bucket feeds several themes (energy -> inflation)",
           f"got {themes_for_bucket('commodities_energy', cfg)}")
    _check(len(cfg["base"]["trade_restriction"]["buckets"]) == 3,
           "one theme draws several buckets (trade_restriction)")
    routed = {b for spec in cfg["base"].values() for b in spec["buckets"]}
    with open(CONFIG_DIR / "taxonomy.yaml", "r", encoding="utf-8") as f:
        _check(routed == set(yaml.safe_load(f)),
               "every taxonomy bucket reaches at least one theme -- an unrouted "
               "bucket is news we pay to retrieve and never read",
               f"unrouted: {set(yaml.safe_load(open(CONFIG_DIR / 'taxonomy.yaml', encoding='utf-8'))) - routed}")

    # --- a theme with a DEFERRED anchor still exists and still runs ---
    # fiscal_stance holds the PURCHASES leg only. The routing test that matters is
    # the DELIBERATE EXCLUSION: customs duties are one revenue line against a
    # multi-trillion budget, so generous routing still does not reach them, and
    # the theme abstains on the total impulse rather than assembling one.
    _check("treasury_customs_duties"
           not in (cfg["base"]["fiscal_stance"].get("published") or []),
           "customs duties stay OUT of fiscal_stance -- generous routing means "
           "'does it ANSWER the question', not 'is it fiscal'")

    # CAPPED AT TWO, the `APPROVED_TOOL_NAMES` posture: admission needs a
    # specific factual question with an anchor, and the tier runs on a reserved
    # share of the budget, so it starves as it grows.
    _check(len(cfg.get("derived") or {}) == 2,
           "the derived tier holds exactly TWO themes",
           f"got {sorted(cfg.get('derived') or {})}")
    # A parent must be a REAL theme in a LOWER tier: otherwise a reads-tier desk
    # cites a namespace member that never produced a read, and `synthesis`
    # reading itself would hang the loop.
    _lower = {"derived": {"base"}, "synthesis": {"base", "derived"}}
    for _tier, _allowed in _lower.items():
        _ok = {tid for t in _allowed for tid in (cfg.get(t) or {})}
        for _tid, _spec in (cfg.get(_tier) or {}).items():
            _bad = [p for p in (_spec.get("reads") or []) if p not in _ok]
            _check(not _bad,
                   f"every parent of {_tid!r} is a real theme in a lower tier",
                   f"unknown: {_bad}")

    # --- briefs and state slots ---
    _check(not check_briefs(cfg),
           "no brief contains market-participant framing", "; ".join(check_briefs(cfg)))
    _check(all((s.get("brief") or "").strip() for t in TIERS
               for s in (cfg.get(t) or {}).values()),
           "every theme has a brief")
    _check(all(s["state_slots"][-1] == ABSTENTION_SLOT for t in TIERS
               for s in (cfg.get(t) or {}).values()),
           f"every state_slots list ends in {ABSTENTION_SLOT!r}")
    slot_names = [s for t in TIERS for spec in (cfg.get(t) or {}).values()
                  for s in spec["state_slots"] if s != ABSTENTION_SLOT]
    # A state says WHERE, not HOW IT MOVED -- the schema's impulse pair carries
    # direction, and a slot encoding it too could contradict the impulse with
    # nothing able to notice. Same rule levels.py enforces on word tables.
    change_words = ("rising", "falling", "easing", "tightening", "loosening",
                    "accelerating", "slowing", "improving", "worsening",
                    "increasing", "decreasing", "rebounding", "cooling")
    offenders = [s for s in slot_names if any(w in s for w in change_words)]
    _check(not offenders,
           "no state slot is a CHANGE word -- state says where, the impulse pair "
           "says which way", f"got {offenders}")

    # --- generous routing: measures reach more than one theme, on purpose ---
    shared = shared_measures(cfg)
    _check(bool(shared),
           "measures reach MORE THAN ONE theme -- routing numbers exclusively "
           "while sharing news is backwards")
    _check("ECIALLCIV" in shared and {"labour", "inflation", "expectations"}
           <= set(shared["ECIALLCIV"]),
           "the wage measure reaches labour, inflation AND expectations -- a wage "
           "is a price, and anchoring is judged partly on wages",
           f"got {shared.get('ECIALLCIV')}")
    _check("PCEPILFE" in shared and "expectations" in shared["PCEPILFE"],
           "expectations can see REALISED inflation -- anchoring is a statement "
           "about responsiveness, so expectation series alone cannot settle it",
           f"got {shared.get('PCEPILFE')}")
    _check("shapiro_supply_demand" in shared,
           "the supply/demand decomposition reaches both the inflation desk and "
           "the derived theme, rather than being owned by one")

    # Every published source must reach some theme -- one reaching none is
    # invisible except as a benchmark_source, which is not evidence a desk sees.
    try:
        from news.sources.published import PUBLISHED_SOURCES
        routed_pub = {p for t in TIERS for s in (cfg.get(t) or {}).values()
                      for p in (s.get("published") or [])}
        _check(set(PUBLISHED_SOURCES) <= routed_pub,
               "every published source reaches at least one theme",
               f"unrouted: {sorted(set(PUBLISHED_SOURCES) - routed_pub)}")
    except Exception as exc:  # noqa: BLE001 - offline is fine, say so
        print(f"[SKIP] published routing check ({type(exc).__name__})")

    # --- evidence assembly: measures scan EVERYWHERE, news only the buckets ---
    # A measure filed under a bucket the theme does not draw news from must still
    # reach it -- that is the whole point of routing measures by theme.
    snap = {"buckets": {
        "growth_and_labor": {
            "clusters": [{"size": 1, "articles": [{"title": "jobs"}]}],
            "evidence": {"levels": [{"measure": "CFNAI", "level": 0.1},
                                    {"measure": "UNRATE", "level": 4.2}],
                         "fresh_prints": [{"ref": "CFNAI", "fresh": True}]},
        },
        "monetary_policy": {   # NOT one of growth's news buckets
            "clusters": [{"size": 1, "articles": [{"title": "fomc"}]}],
            "evidence": {"levels": [{"measure": "MORTGAGE30US", "level": 6.8}],
                         "fresh_prints": [{"ref": "DFF", "fresh": True}]},
        },
    }}
    # The snapshot-wide layer is authoritative and is the ONLY place an untagged
    # universal gauge appears -- so a theme must reach it there or lose the
    # measure entirely, which is what happened to financial_conditions' NFCI.
    snap_with_global = {**snap, "levels": [{"measure": "NFCI", "level": -0.4}]}
    fc = assemble_theme_evidence(snap_with_global, "financial_conditions", cfg)
    _check("NFCI" in [lv["measure"] for lv in fc["evidence"]["levels"]],
           "an UNTAGGED universal gauge reaches its theme via the snapshot-wide "
           "levels layer -- it is in no bucket by design",
           f"got {[lv['measure'] for lv in fc['evidence']['levels']]}")
    _check("NFCI" not in fc["missing_measures"],
           "...and is therefore not reported missing")

    unit = assemble_theme_evidence(snap, "growth", cfg)
    got = [lv["measure"] for lv in unit["evidence"]["levels"]]
    _check("MORTGAGE30US" in got,
           "a measure filed under a bucket the theme does NOT draw news from "
           "still reaches it -- measures route by theme, not by bucket", f"got {got}")
    _check(got == [m for m in cfg["base"]["growth"]["measures"] if m in got],
           "levels arrive in the THEME's declared order, not the snapshot's",
           f"got {got}")
    titles = [a["title"] for c in unit["clusters"] for a in c["articles"]]
    _check(titles == ["jobs"],
           "news comes ONLY from the theme's own buckets", f"got {titles}")
    _check({fp["ref"] for fp in unit["evidence"]["fresh_prints"]} == {"CFNAI"},
           "bucket-scoped signals follow the news buckets too -- DFF's print is "
           "monetary_policy's", f"got {unit['evidence']['fresh_prints']}")
    # Assembly must not resurrect a reaction magnitude that stage 2 no longer
    # emits, nor recompute one of its own from a stale snapshot.
    _check(not ({"per_ref_z", "max_abs_z", "reaction_breadth", "n_scored_refs"}
                & set(unit["evidence"])),
           "assembled evidence carries no reaction-magnitude field",
           f"got {sorted(unit['evidence'])}")
    _check("GDPC1" in unit["missing_measures"],
           "a measure the snapshot does not carry is REPORTED as missing, not "
           "silently absent", f"got {unit['missing_measures']}")
    _check(unit["tier"] == "base" and bool(unit["question"]),
           "the unit carries its tier and question")
    # An EMPTY snapshot must still assemble -- and every routed measure must come
    # back as MISSING rather than silently vanishing, which is the whole point of
    # `missing_measures`.
    empty = assemble_theme_evidence({"buckets": {}}, "fiscal_stance", cfg)
    _check(empty["evidence"]["levels"] == []
           and set(empty["missing_measures"]) == set(
               cfg["base"]["fiscal_stance"]["measures"]),
           "a theme assembles cleanly against an empty snapshot, reporting every "
           "routed measure as missing rather than dropping it",
           f"got {empty['missing_measures']}")

    # --- the validator actually catches things (each fault injected alone) ---
    import copy
    for label, mutate in [
        ("a dangling measure id",
         lambda c: c["base"]["growth"]["measures"].append("NOT_A_SERIES")),
        ("a dangling bucket id",
         lambda c: c["base"]["growth"]["buckets"].append("not_a_bucket")),
        ("a dangling published id",
         lambda c: c["base"]["growth"]["published"].append("not_a_source")),
        ("a base theme reading another theme's read",
         lambda c: c["base"]["growth"].update(reads=["labour"])),
        ("a derived theme reading a DERIVED read, not a base one",
         lambda c: c["derived"]["soft_hard_gap"]["reads"].append("supply_vs_demand")),
        ("a theme reading itself",
         lambda c: c["derived"]["soft_hard_gap"]["reads"].append("soft_hard_gap")),
        ("a theme with no question",
         lambda c: c["base"]["growth"].pop("question")),
        ("a tier that grew a member",
         lambda c: c["derived"].update(is_policy_appropriate={"question": "?", "reads": ["growth"]})),
        ("a theme the synthesiser does not read",
         lambda c: c["synthesis"]["synthesis"]["reads"].remove("fiscal_stance")),
        ("a theme with no brief",
         lambda c: c["base"]["growth"].pop("brief")),
        ("a theme with no state_description",
         lambda c: c["base"]["growth"].pop("state_description")),
        ("a brief carrying market-participant framing",
         lambda c: c["base"]["growth"].update(
             brief="Weigh importance by what the market has already discounted.")),
        ("state slots missing the abstention member",
         lambda c: c["base"]["growth"].update(state_slots=["a", "b", "c"])),
        ("too few state slots",
         lambda c: c["base"]["growth"].update(state_slots=["a", "cant_tell"])),
        ("a duplicated state slot",
         lambda c: c["base"]["growth"]["state_slots"].append("cant_tell")),
        ("a state slot that is not an identifier",
         lambda c: c["base"]["growth"]["state_slots"].append("Above Trend")),
    ]:
        bad = copy.deepcopy(cfg)
        mutate(bad)
        _check(bool(validate(bad)), f"validator rejects {label}")

    print(f"\n[themes self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    sys.exit(0 if _run_selftest() else 1)
