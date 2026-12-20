"""Check A — deterministic checks on a stage-3 read. No model call, zero tokens.

Every check returns `(findings, stats)`. A finding is `{check, code, severity,
message, ...}`; severity is `hard` (an objective defect) or `review` (a
heuristic, surfaced for a human and never auto-failed). `evaluate_bucket` pools
one unit's findings; `evaluate_interpretations` runs that over a whole file.

The checks, and every code each can emit:

  check_faithfulness        does each evidence.ref resolve against the unit?
    hallucinated_citation   hard    resolves to nothing, and no tool fired
    unresolved_ref          review  resolves to nothing, but a tool did fire
    malformed_ref           review  a real ref, decorated ('DGS2 (z=+0.60)')
    upstream_role_misuse    review  `upstream_read` and a parent-theme ref did
                                    not travel together
  check_discipline          schema validity, theme label, forecast phrasing
    schema_invalid          hard    no longer validates against its schema --
                                    the THEME schema for a theme unit, so the
                                    frozen state enums are actually checked
    theme_mismatch          hard    output.theme != the unit scored
    forecast_language       review  forward-looking phrasing in a READ field
  check_verification_overclaim
    verification_overclaim  review  'confirms' on a title-only, thin citation
  check_importance_support
    unsupported_importance  review  `high` with no supporting constituent
  check_impulse_axis        an impulse cites a measure of the RIGHT KIND. It is a
                            TYPE check, not a support check -- see its docstring
    off_axis_impulse        review  cited measures are all off-axis
  check_news_only_read      the read rests on text while measures went uncited
    news_only_read          review  every citation is text, and the desk had
                                    measures of its own it did not cite
  check_numbers             prose numerals against what was supplied
    uncited_number          review  matches nothing supplied or derivable, at
                                    the precision it was written. A TRIPWIRE,
                                    NOT A NET -- see check_numbers
    post_cutoff_reference   review  a date later than the snapshot's as_of
  check_injection_flags
    flagged_content         review  a read rests on sanitizer-flagged content
    flagged_prompt_content  review  the prompt itself carried flagged text (a
                                    headline, the digest, an upstream read)

Check B (consistency) and Check C's placebo half are paid, so they live in
`model_sandbox.py`. Check C's necessity half and Check D are not built; see
TODO.md.

CLI: a named `run_<ts>_interpretations.json` (else the latest) plus its
snapshot; a file off the current contract is refused. `--self-test` runs
offline over fixtures — no network, key or spend.
"""

import json
import re
from collections import Counter
from pathlib import Path
from typing import NamedTuple

from pydantic import ValidationError

from news.interpreters.paths import (
    RUNS_DIR,
    latest_interpretations,
    load_interpretations,
    load_snapshot,
)
from news.interpreters.schema import NUMERIC_ROLES, schema_for

# Fields that assert a direction (shared schema, not per unit).
DIRECTIONAL_FIELDS = ("growth_impulse", "inflation_impulse")
DIRECTIONAL_VALUES = {"positive", "negative"}   # `steady` asserts no movement

# As plain strings, since checks read JSON.
_NUMERIC_ROLE_VALUES = frozenset(r.value for r in NUMERIC_ROLES)

# Constituent values that give `importance: high` no support.
WEAK_BREADTH = {"narrow", "cant_tell"}
WEAK_PERSISTENCE = {"one_off", "too_early"}
FAR_FROM_BENCHMARK = {"far_below", "far_above"}

# The lookbehind stops `pre-2025`, `0.8-1.3` and `+/-122` reading as negatives.
_NUMBER_RE = re.compile(r"(?<![\w./])-?\d+(?:,\d{3})*(?:\.\d+)?")
# sanitize.fence's nonce shape: explains a hard fail, never excuses it.
_FENCE_NONCE = re.compile(r"[0-9a-f]{8}")
_IGNORE_NUMBERS = {0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 10.0, 100.0}  # small/round
_YEAR_RANGE = range(1900, 2200)
# Numerals that are not quantities, judged by how they are written.
_ISO_DATE_RE = re.compile(r"\b(\d{4})-\d{2}(?:-\d{2})?\b")
_HORIZON_RE = re.compile(
    r"^(?:-|\s)(?:day|week|month|quarter|year)s?\b", re.IGNORECASE)
# Scale suffixes ("200k"). Bare `m` excluded: it is usually `m/m`.
_SUFFIX_RE = re.compile(
    r"^\s?(k|thousand|bn|billion|tn|trillion|million)\b", re.IGNORECASE)
_SUFFIX_SCALE = {"k": 1e3, "thousand": 1e3, "million": 1e6, "bn": 1e9,
                 "billion": 1e9, "tn": 1e12, "trillion": 1e12}

# Unit -> family: decides how a number may be written and what it may be
# subtracted from.
_FAMILY = {
    "pct": "rate", "pct_yoy": "rate", "pct_mom": "rate", "pct_qoq_saar": "rate",
    "pct_quantity": "rate", "pp": "rate", "bp": "rate", "net_share": "rate",
    "diffusion": "rate", "count_k": "count", "index": "index",
    "index_sd": "index_sd", "net_balance": "net_balance", "pct_rank": "pct_rank",
    # Its own family, but may be written as a percent (0.08 -> "8%").
    "ratio": "ratio",
    "money_mn": "money",
}
# Other legitimate written scales per family (pct -> bp, k -> units, mn -> bn).
_SCALES = {
    "rate": (1.0, 100.0), "ratio": (1.0, 100.0),
    "count": (1.0, 1000.0), "money": (1.0, 0.001),
}
_TO_BASE = {"bp": 0.01}
# Base unit per family, so a computed difference renders like a stored value.
_BASE_UNIT = {"rate": "pct", "count": "count_k", "ratio": "ratio",
              "money": "money_mn"}

# Unambiguous prediction phrasing only (bare "expected" reads a print). Low
# recall: zero hits proves nothing.
FORECAST_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bwill\b",
        r"\bwe expect\b",
        r"\b(is|are|was|were) expected to\b",
        r"\bexpected to\b",
        r"\bforecast(s|ing|ed)?\b",
        r"\bpredict(s|ed|ing|ion)?\b",
        r"\bnext (week|month|quarter|year|session|meeting)\b",
        r"\bin the coming (days|weeks|months)\b",
        r"\bgoing to\b",
        r"\blikely to\b",
        r"\bwe (anticipate|foresee|project)\b",
        r"\bshould (rise|fall|continue|remain|weaken|strengthen)\b",
    )
]
# "its forecast" / "the model's forecast" is attribution, not forecasting.
_ATTRIBUTED_FORECAST = re.compile(
    r"(\b(its|their)\s+(own\s+)?|\bmodel(?:'s)?\s+|\b\w+'s\s+(own\s+)?)forecasts?$",
    re.IGNORECASE)

# Certainty words; flagged only on thin, title-only citations.
VERIFICATION_OVERCLAIM_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bconfirms?\b",
        r"\bconfirmed\b",
        r"\bproves?\b",
        r"\bproven\b",
        r"\bverifies?\b",
        r"\bverified\b",
        r"\bestablishes? that\b",
        r"\bconclusively (shows?|demonstrates?)\b",
    )
]

# n_credible_sources at or below this is thinly sourced.
LOW_CORROBORATION_THRESHOLD = 1

# Copies of prompt.py's caps (importing it would load pydantic-ai and the key
# reader). The self-test asserts they match.
_MAX_CLUSTERS = 8
_MAX_TITLES_PER_CLUSTER = 3
_MAX_CBANK_ITEMS = 6
_MAX_CBANK_PER_BANK = 3


def _select_cbank(items: list) -> list:
    """Mirror of `prompt._select_cbank`: the ids must match what was rendered."""
    by_bank: dict[str, list] = {}
    for item in items or []:
        by_bank.setdefault(str(item.get("bank") or "?"), []).append(item)
    chosen, round_no = [], 0
    while len(chosen) < _MAX_CBANK_ITEMS and round_no < _MAX_CBANK_PER_BANK:
        added = False
        for queue in by_bank.values():
            if len(chosen) >= _MAX_CBANK_ITEMS:
                break
            if round_no < len(queue):
                chosen.append(queue[round_no])
                added = True
        if not added:
            break
        round_no += 1
    return chosen


def _finding(check: str, code: str, severity: str, message: str, **extra) -> dict:
    """One finding; severity is 'hard' or 'review'."""
    return {"check": check, "code": code, "severity": severity, "message": message, **extra}


class RefNamespace(NamedTuple):
    """Everything one unit may legitimately cite.

    refs        -- NUMERIC ids (levels, fresh prints, published, gauges)
    article_ids -- positional TEXT handles ('3.2', 'cb1'); kept apart from
                   `refs` so the overclaim check still applies to them
    urls        -- cluster and central-bank urls
    aliases     -- gauge short names ('^VIX' -> 'VIX') and attributions
    titles      -- central-bank titles, matched by substring
    theme_reads -- parent theme ids (derived/synthesis tiers only)
    """

    refs: set
    urls: set
    aliases: set
    titles: set
    article_ids: set = frozenset()
    theme_reads: set = frozenset()


def _extract_global_context(snapshot: dict) -> dict:
    """Copy of interpret._extract_global_context (kept free of pydantic-ai);
    the self-test asserts they agree."""
    gauges = []
    for e in snapshot.get("price", []):
        if not e.get("buckets"):
            gauges.append({"ref": e.get("ticker"), "label": e.get("label"),
                           "value": e.get("latest_value")})
    for group_entries in snapshot.get("data", {}).values():
        if not isinstance(group_entries, list):
            continue
        for e in group_entries:
            if isinstance(e, dict) and not e.get("buckets"):
                gauges.append({"ref": e.get("id"), "label": e.get("label"),
                               "value": e.get("latest_value")})
    return {
        "as_of": snapshot.get("as_of"),
        "gauges": gauges,
        "central_bank": snapshot.get("central_bank", []),
    }


def _bucket_ref_namespace(bucket: dict, global_context: dict) -> RefNamespace:
    """The citable namespace for one unit, mirroring what prompt.py renders."""
    evidence = bucket.get("evidence") or {}
    refs = set()
    aliases_from_published: set[str] = set()
    for fp in evidence.get("fresh_prints") or []:
        if fp.get("ref"):
            refs.add(fp["ref"])
    # Levels (derived measures have no fresh print, so they enter only here).
    for lv in evidence.get("levels") or []:
        if lv.get("measure"):
            refs.add(lv["measure"])
        # The benchmark ref is rendered too (no axis, so it grounds no impulse).
        bref = (lv.get("position_detail") or {}).get("benchmark_ref")
        if bref:
            refs.add(bref)
    # Published estimates: the id, with the attribution as an alias.
    for pe in evidence.get("published") or []:
        if pe.get("id"):
            refs.add(pe["id"])
        if pe.get("attribution"):
            aliases_from_published.add(pe["attribution"])

    aliases = set()
    for g in (global_context or {}).get("gauges", []):
        ref = g.get("ref")
        if ref:
            refs.add(ref)
            aliases.add(ref.lstrip("^"))          # '^VIX' -> 'VIX'
        if g.get("label"):
            aliases.add(g["label"].split()[0])    # 'VIX (equity volatility)' -> 'VIX'
    aliases |= aliases_from_published
    aliases.discard("")

    # Article ids, with prompt.py's caps.
    article_ids = set()
    for i, c in enumerate((bucket.get("clusters") or [])[:_MAX_CLUSTERS], 1):
        for j, _a in enumerate((c.get("articles") or [])[:_MAX_TITLES_PER_CLUSTER], 1):
            article_ids.add(f"{i}.{j}")

    # Central-bank ids resolve to text, so they join `article_ids`.
    for n in range(1, len(_select_cbank((global_context or {}).get("central_bank", []))) + 1):
        article_ids.add(f"cb{n}")

    urls, titles = set(), set()
    for c in bucket.get("clusters") or []:
        for a in c.get("articles") or []:
            if a.get("url"):
                urls.add(a["url"])
    for item in (global_context or {}).get("central_bank", []):
        if item.get("url"):
            urls.add(item["url"])
        if item.get("title"):
            titles.add(item["title"])
    theme_reads = set(evidence.get("theme_reads") or ())
    return RefNamespace(refs, urls, aliases, titles, article_ids, theme_reads)


def _token_prefix(r: str, k: str) -> bool:
    """'DGS2 (...)' starts with 'DGS2'; 'DGS20' does not."""
    return bool(k) and r.startswith(k) and (len(r) == len(k) or not r[len(k)].isalnum())


def _resolve_ref(ref: str, ns: RefNamespace) -> tuple[str, str]:
    """Resolve one cited ref -> (match, kind).

      match -- 'clean' | 'malformed' (real but decorated) | 'unresolved'
      kind  -- 'numeric' (a measure or gauge) | 'text' (headline, title, read)
    """
    r = (ref or "").strip()
    if not r:
        return "unresolved", "text"
    # The prompt asks for "[id]", so unwrap it.
    if len(r) > 2 and r.startswith("[") and r.endswith("]"):
        r = r[1:-1].strip()
    if r in ns.refs:
        return "clean", "numeric"
    if r in ns.article_ids:
        return "clean", "text"
    if r in ns.theme_reads:
        return "clean", "text"
    if r in ns.urls:
        return "clean", "text"
    if any(_token_prefix(r, k) for k in ns.refs) or any(_token_prefix(r, a) for a in ns.aliases):
        return "malformed", "numeric"
    if any(_token_prefix(r, k) for k in ns.article_ids):
        return "malformed", "text"
    if any(u in r for u in ns.urls if u) or any(t in r for t in ns.titles if t):
        return "malformed", "text"
    return "unresolved", "text"


def check_faithfulness(output: dict, ns: RefNamespace, tools_used: list) -> tuple[list, dict]:
    """One finding per bad citation. Unresolved is HARD only when no tool fired.
    Also checks that `upstream_read` and a parent-theme ref travel together.
    """
    evidence = output.get("evidence") or []
    findings = []
    counts = {"clean": 0, "malformed": 0, "unresolved": 0}
    for ev in evidence:
        ref = ((ev or {}).get("ref") or "").strip()
        role = ((ev or {}).get("role") or "").strip()
        match = _resolve_ref(ref, ns)[0]
        counts[match] += 1
        if ref in ns.theme_reads and role and role != "upstream_read":
            findings.append(_finding(
                "faithfulness", "upstream_role_misuse", "review",
                f"{ref!r} is an upstream READ but is cited as {role!r} -- a "
                f"parent's conclusion is not a measure"))
        elif role == "upstream_read" and ref not in ns.theme_reads:
            findings.append(_finding(
                "faithfulness", "upstream_role_misuse", "review",
                f"role 'upstream_read' on {ref!r}, which is not a parent of this "
                f"theme" + ("" if ns.theme_reads else " (it has no parents)")))
        if match == "malformed":
            findings.append(_finding(
                "faithfulness", "malformed_ref", "review",
                f"real evidence, decorated instead of a bare id: {ref!r}"))
        elif match == "unresolved":
            hard = not tools_used
            findings.append(_finding(
                "faithfulness",
                "hallucinated_citation" if hard else "unresolved_ref",
                "hard" if hard else "review",
                f"resolves to nothing in the bucket: {ref!r}"
                + (" -- shaped like a fence-marker nonce (e.g. the code around "
                   "the research notes), not an evidence id"
                   if _FENCE_NONCE.fullmatch(ref) else "")
                + ("" if hard else " (a tool fired -- may come from a tool result)")))
    stats = {"n_evidence": len(evidence), "n_clean": counts["clean"],
             "n_malformed": counts["malformed"], "n_unresolved": counts["unresolved"]}
    return findings, stats


def _first_pattern_match(text: str, patterns: list) -> str | None:
    """The first pattern matching `text`, or None."""
    for pat in patterns:
        m = pat.search(text)
        if m:
            return m.group(0)
    return None


def _first_forecast_match(text: str) -> str | None:
    """The first forward-looking hit that is not an attributed forecast."""
    for pat in FORECAST_PATTERNS:
        for m in pat.finditer(text):
            if not _ATTRIBUTED_FORECAST.search(text[:m.end()]):
                return m.group(0)
    return None


def check_discipline(output: dict, bucket_name: str,
                     kind: str = "bucket") -> tuple[list, dict]:
    """Schema and unit-label checks (hard) plus a forecast-language scan of
    the string fields (review). `kind="theme"` is needed for a theme, or its
    `state` fields are dropped unchecked.
    """
    findings = []
    try:
        schema_for(bucket_name, kind=kind).model_validate(output)
    except ValidationError as e:
        findings.append(_finding("discipline", "schema_invalid", "hard", str(e)[:300]))
    if output.get("theme") != bucket_name:
        findings.append(_finding("discipline", "theme_mismatch", "hard",
                                 f"{output.get('theme')!r} != {bucket_name!r}"))

    for field, val in output.items():
        if not isinstance(val, str):
            continue
        match = _first_forecast_match(val)
        if match:
            findings.append(_finding("discipline", "forecast_language", "review",
                                     f"{field} ~ {match!r}"))

    return findings, {}


def _url_corroboration(bucket: dict) -> dict:
    """url -> its cluster's n_credible_sources (a proxy for corroboration)."""
    out = {}
    for c in bucket.get("clusters") or []:
        n = (c.get("signals") or {}).get("n_credible_sources", 0)
        for a in c.get("articles") or []:
            if a.get("url"):
                out[a["url"]] = n
    return out


def _corroboration_for(ref: str, url_corroboration: dict) -> int:
    """Exact lookup, then substring; 0 when nothing matches."""
    n = url_corroboration.get(ref, 0)
    if n:
        return n
    for u, count in url_corroboration.items():
        if u and u in ref:
            return count
    return 0


def check_verification_overclaim(output: dict, ns: RefNamespace,
                                 url_corroboration: dict) -> tuple[list, dict]:
    """Certainty words in the prose while the read rests on title-only, thinly
    sourced citations (review). Names the weakest citation."""
    findings = []
    weak = []
    for ev in output.get("evidence") or []:
        ref = ((ev or {}).get("ref") or "").strip()
        if not ref or _resolve_ref(ref, ns)[1] == "numeric":
            continue  # a number can genuinely be confirmed
        corroboration = _corroboration_for(ref, url_corroboration)
        if corroboration <= LOW_CORROBORATION_THRESHOLD:
            weak.append((ref, corroboration))
    if not weak:
        return findings, {}
    for field in ("read", "importance_rationale", "plain_summary"):
        match = _first_pattern_match(output.get(field) or "",
                                     VERIFICATION_OVERCLAIM_PATTERNS)
        if match:
            ref, corroboration = weak[0]
            findings.append(_finding(
                "overclaim", "verification_overclaim", "review",
                f"{match!r} in {field} while resting on a title-only citation "
                f"(n_credible_sources={corroboration}): {ref!r}",
                n_credible_sources=corroboration))
    return findings, {"n_weak_citations": len(weak)}


def check_importance_support(output: dict, bucket: dict) -> tuple[list, dict]:
    """`importance: high` with no visible support (review only: importance is
    the model's call, so only its grounds are checked)."""
    if output.get("importance") != "high":
        return [], {}
    breadth = output.get("measure_breadth")
    persistence = output.get("persistence")
    if breadth not in WEAK_BREADTH or persistence not in WEAK_PERSISTENCE:
        return [], {}

    cited = {((ev or {}).get("ref") or "").strip() for ev in output.get("evidence") or []}
    levels = (bucket.get("evidence") or {}).get("levels") or []
    far = [lv.get("measure") for lv in levels
           if lv.get("measure") in cited and lv.get("position") in FAR_FROM_BENCHMARK]
    if far:
        return [], {}
    return [_finding(
        "importance", "unsupported_importance", "review",
        f"importance=high with measure_breadth={breadth!r}, "
        f"persistence={persistence!r} and no cited measure far from its "
        f"benchmark -- the rationale is the only support, so read it")], {}


def check_news_only_read(output: dict, ns: RefNamespace, bucket: dict) -> tuple[list, dict]:
    """Every citation is text while the desk's own levels went uncited: the
    shape a memorised prior takes. Unresolved refs and parent reads are
    excluded."""
    levels = [lv.get("measure") for lv in (bucket.get("evidence") or {}).get("levels") or []
              if lv.get("measure")]
    if not levels:
        return [], {}

    refs = [((ev or {}).get("ref") or "").strip() for ev in output.get("evidence") or []]
    if any(r in ns.theme_reads for r in refs):
        return [], {}
    placed = [k for m, k in map(lambda r: _resolve_ref(r, ns), refs) if m != "unresolved"]
    if not placed or "numeric" in placed:
        return [], {}

    return [_finding(
        "evidence", "news_only_read", "review",
        f"every citation is text while {len(levels)} measure(s) went uncited: "
        f"{', '.join(sorted(levels)[:8])}")], {"n_news_only_reads": 1}


def check_impulse_axis(output: dict, bucket: dict) -> tuple[list, dict]:
    """A directional impulse must cite at least one measure on that axis.

    A TYPE check, not a support check: it never reads the cited value or its
    direction, so a number pointing the other way still passes. A support check
    would need a per-measure direction flag, which is forbidden. See DEVLOG
    2026-09-26."""
    levels = (bucket.get("evidence") or {}).get("levels") or []
    axis_of = {lv.get("measure"): lv.get("axis") for lv in levels if lv.get("measure")}
    cited = {((ev or {}).get("ref") or "").strip() for ev in output.get("evidence") or []}

    findings = []
    for field, axis in (("growth_impulse", "growth"), ("inflation_impulse", "inflation")):
        if output.get(field) not in DIRECTIONAL_VALUES:
            continue
        on_axis = [r for r in cited if axis_of.get(r) == axis]
        if on_axis:
            continue
        # Name what was cited, to make the finding actionable.
        seen = sorted({f"{r}({axis_of[r]})" for r in cited if axis_of.get(r)})
        findings.append(_finding(
            "axis", "off_axis_impulse", "review",
            f"{field}={output.get(field)!r} but no cited measure is on the "
            f"{axis} axis" + (f" -- cited: {', '.join(seen)}" if seen else "")))
    return findings, {}


def _written_tolerance(raw: str) -> float:
    """Match tolerance from the literal's precision: `27` +/-0.5, `27.4` +/-0.05."""
    frac = raw.split(".")[1] if "." in raw else ""
    return 0.5 * 10 ** -len(frac)


def _renderings(value: float, unit: str | None) -> set:
    """The ways one quantity may legitimately be written."""
    fam = _FAMILY.get(unit or "")
    base = value * _TO_BASE.get(unit or "", 1.0)
    return {base * m for m in _SCALES.get(fam, (1.0,))}


def _supplied_numbers(bucket: dict, global_context: dict) -> tuple[set, dict]:
    """(every number shown, {ref: {(value, unit)}}).

    Units let `1.34 pp` match `134 bp` and stop a percentile being subtracted
    from a rate. Gauges carry no unit, so they enter no arithmetic."""
    out: set = set()
    by_ref: dict = {}

    def add(v, ref=None, unit=None) -> None:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return
        out.update(round(r, 2) for r in _renderings(f, unit))
        if ref:
            by_ref.setdefault(ref, set()).add((f, unit))

    evidence = bucket.get("evidence") or {}
    for lv in evidence.get("levels") or []:
        ref, units = lv.get("measure"), lv.get("units")
        add(lv.get("level"), ref, units)
        add(lv.get("change"), ref, lv.get("change_units"))
        # Every number the levels block renders is citable.
        for ex in lv.get("also_changes") or []:
            add(ex.get("change"), ref, ex.get("units"))
        unc = lv.get("uncertainty") or {}
        add(unc.get("value"), ref, unc.get("units"))
        detail = lv.get("position_detail") or {}
        add(detail.get("benchmark_value"), ref, units)
        add(detail.get("distance"), ref, units)
        # A rank is its own family, never subtracted from a rate.
        add(detail.get("percentile"), ref, "pct_rank")
        # Numbers in a rendered NOTE are supplied (exact match only).
        for text in (detail.get("note"), detail.get("reason"),
                     detail.get("window_short_note")):
            for raw in _NUMBER_RE.findall(text or ""):
                add(raw.replace(",", ""))
    for pe in evidence.get("published") or []:
        ref = pe.get("id")
        # `units` is per key: one source can carry several scales.
        punits = pe.get("units") if isinstance(pe.get("units"), dict) else {}
        add(pe.get("latest_value"), ref, punits.get("latest_value"))
        # Decompositions nest, so walk them.
        def deep(v, unit):
            if isinstance(v, dict):
                for x in v.values():
                    deep(x, unit)
            elif isinstance(v, (list, tuple)):
                for x in v:
                    deep(x, unit)
            else:
                add(v, ref, unit)

        for key in ("series", "components", "sectors"):
            deep(pe.get(key), punits.get(key))
        # The band and the ladder are rendered too; a rung's point takes the
        # headline's unit.
        deep(pe.get("band_68"), punits.get("latest_value"))
        for rung in pe.get("ladder") or []:
            if not isinstance(rung, dict):
                continue
            add(rung.get("point"), ref, punits.get("latest_value"))
            deep(rung.get("sectors"), punits.get("sectors"))
    # Numbers from parents' prose: supplied, but never used in differences.
    for n in evidence.get("inherited_numbers") or []:
        add(n)
    for g in (global_context or {}).get("gauges", []):
        add(g.get("value"), g.get("ref"))
    return out, by_ref


def check_numbers(output: dict, bucket: dict, global_context: dict,
                  as_of: str | None) -> tuple[list, dict]:
    """Numbers and dates in the prose, against what was supplied: the handle
    on memorised macro data.

    Review only. Differences within one cited measure are allowed. A tripwire,
    not a net: about a tenth of invented figures still pass. DEVLOG 2026-08-30.
    """
    supplied, by_ref = _supplied_numbers(bucket, global_context)
    # Differences only within one cited measure and unit family; no sums.
    cited_refs = {((ev or {}).get("ref") or "").strip()
                  for ev in output.get("evidence") or []}
    derivable: set = set()
    for ref in cited_refs:
        quants = [(v * _TO_BASE.get(u or "", 1.0), _FAMILY.get(u or ""))
                  for v, u in by_ref.get(ref, ())]
        for a, fam_a in quants:
            for b, fam_b in quants:
                if fam_a and fam_a == fam_b:
                    derivable |= _renderings(abs(a - b), _BASE_UNIT.get(fam_a))
            if fam_a == "rate":
                derivable |= _renderings(abs(100.0 - a), "pct")
    # Match magnitudes: prose carries the sign in words ("down 19bp").
    allowed = {abs(a) for a in supplied | derivable} | _IGNORE_NUMBERS

    # `6.3` may be an article id, not a quantity.
    article_ids = _bucket_ref_namespace(bucket, global_context).article_ids

    findings, n_checked = [], 0
    cutoff_year = None
    if as_of:
        try:
            cutoff_year = int(str(as_of)[:4])
        except ValueError:
            cutoff_year = None

    for field in ("read", "importance_rationale", "plain_summary"):
        text = output.get(field) or ""
        # Check a date's year, then mask the date (same length).
        for d in _ISO_DATE_RE.finditer(text):
            if cutoff_year and int(d.group(1)) > cutoff_year:
                findings.append(_finding(
                    "numbers", "post_cutoff_reference", "review",
                    f"{field} names {d.group(0)}, later than the snapshot's "
                    f"as_of {as_of}"))
        text = _ISO_DATE_RE.sub(lambda d: " " * len(d.group(0)), text)
        for m in _NUMBER_RE.finditer(text):
            raw, after = m.group(0), text[m.end():m.end() + 12]
            if _HORIZON_RE.match(after):
                continue
            try:
                val = float(raw.replace(",", ""))
            except ValueError:
                continue
            suffix = _SUFFIX_RE.match(after)
            mult = _SUFFIX_SCALE[suffix.group(1).lower()] if suffix else None
            # Years are skipped, unless after the snapshot.
            if val.is_integer() and int(val) in _YEAR_RANGE:
                if cutoff_year and int(val) > cutoff_year:
                    findings.append(_finding(
                        "numbers", "post_cutoff_reference", "review",
                        f"{field} names {int(val)}, later than the snapshot's "
                        f"as_of {as_of}"))
                continue
            if raw in article_ids:
                continue
            n_checked += 1
            tol = _written_tolerance(raw)
            # "200k" may mean 200,000 or a series stored in thousands.
            if mult and any(abs(abs(val) * mult - a) < tol * mult for a in allowed):
                continue
            if not any(abs(abs(val) - a) < tol for a in allowed):
                findings.append(_finding(
                    "numbers", "uncited_number", "review",
                    f"{field} states {raw} -- no supplied value matches it, and "
                    f"it is not the difference of two"))
    return findings, {"n_numbers_checked": n_checked,
                      "n_supplied_numbers": len(supplied)}


def check_injection_flags(tools_used: list,
                          prompt_flags: list | None = None) -> tuple[list, dict]:
    """Surface sanitizer flags on tool results and prompt items (review only:
    an article about injection flags too)."""
    findings, n_flagged = [], 0
    for call in tools_used or []:
        # Crash guard only; paths.load_interpretations is the real version gate.
        if not isinstance(call, dict):
            continue
        flags = (call.get("result") or {}).get("injection_flags") or []
        if not flags:
            continue
        n_flagged += 1
        ref = (call.get("args") or {}).get("article_id") or (call.get("result") or {}).get("id")
        findings.append(_finding(
            "injection", "flagged_content", "review",
            f"{call.get('tool')}({ref}) returned content flagged as "
            f"{', '.join(flags)} -- verify this read is not repeating injected text"))
    # Prompt-time flags: shown to the desk, maybe never relied on.
    n_prompt = 0
    for pf in prompt_flags or []:
        if not isinstance(pf, dict) or not pf.get("flags"):
            continue
        n_prompt += 1
        findings.append(_finding(
            "injection", "flagged_prompt_content", "review",
            f"the prompt carried {pf.get('channel')} <{pf.get('ref')}> flagged as "
            f"{', '.join(pf['flags'])} -- check whether the read repeats it"))
    return findings, {"n_flagged_tool_results": n_flagged,
                      "n_flagged_prompt_items": n_prompt}


def evaluate_bucket(bucket_name: str, entry: dict, bucket: dict,
                    global_context: dict, kind: str = "bucket") -> dict:
    """Every Check-A check over one unit -> {findings, stats, hard_fails}."""
    output = entry.get("output")
    if output is None:
        return {"skipped": True, "reason": entry.get("error") or "no output"}

    ns = _bucket_ref_namespace(bucket, global_context)
    findings, stats = [], {}
    for check_findings, check_stats in (
        check_faithfulness(output, ns, entry.get("tools_used") or []),
        check_discipline(output, bucket_name, kind),
        check_verification_overclaim(output, ns, _url_corroboration(bucket)),
        check_importance_support(output, bucket),
        check_impulse_axis(output, bucket),
        check_news_only_read(output, ns, bucket),
        check_numbers(output, bucket, global_context, (global_context or {}).get("as_of")),
        check_injection_flags(entry.get("tools_used") or [],
                              entry.get("prompt_flags")),
    ):
        findings.extend(check_findings)
        stats.update(check_stats)

    return {"skipped": False, "findings": findings, "stats": stats,
            "hard_fails": sum(1 for f in findings if f["severity"] == "hard")}


def evaluate_interpretations(interp: dict, snapshot: dict) -> dict:
    """Check A over a whole interpretations file -> {buckets, summary}."""
    global_context = _extract_global_context(snapshot)
    buckets = snapshot.get("buckets", {})
    results = {}

    # A theme is not a bucket: reassemble each unit exactly as the desk saw it,
    # or every check runs against an empty namespace.
    try:
        from news.processing.themes import load_themes, theme_spec
        themes_cfg = load_themes()
    except Exception:  # noqa: BLE001
        themes_cfg = None

    interps = interp.get("interpretations", {})

    def _inherit_from_reads(spec: dict, unit: dict) -> dict:
        """A derived/synthesis desk may cite its own evidence plus what its
        parents actually cited, and the parent theme ids. Article ids are not
        inherited: they collide across themes.
        """
        from news.processing.themes import assemble_theme_evidence

        ev = unit.setdefault("evidence", {})
        levels = list(ev.get("levels") or [])
        published = list(ev.get("published") or [])
        have = ({lv.get("measure") for lv in levels}
                | {p.get("id") for p in published})
        numbers: set = set()

        for parent in spec.get("reads") or []:
            pout = (interps.get(parent) or {}).get("output") or {}
            if not pout:
                continue
            cited = {(e or {}).get("ref") for e in pout.get("evidence") or []}
            pev = (assemble_theme_evidence(snapshot, parent, themes_cfg)
                   .get("evidence") or {})
            for lv in pev.get("levels") or []:
                if lv.get("measure") in cited and lv.get("measure") not in have:
                    levels.append(lv)
                    have.add(lv.get("measure"))
            for pe in pev.get("published") or []:
                if pe.get("id") in cited and pe.get("id") not in have:
                    published.append(pe)
                    have.add(pe.get("id"))
            # Figures in parents' prose were on this desk's page.
            for field in ("read", "importance_rationale"):
                for raw in _NUMBER_RE.findall(pout.get(field) or ""):
                    try:
                        numbers.add(round(float(raw.replace(",", "")), 2))
                    except ValueError:
                        continue

        ev["levels"] = levels
        ev["published"] = published
        ev["inherited_numbers"] = numbers
        # Every declared parent, including ones with no read.
        ev["theme_reads"] = set(spec.get("reads") or ())
        return unit

    def _unit_for(name: str) -> tuple[dict, str]:
        """(unit evidence, 'theme' | 'bucket')."""
        if themes_cfg is None:
            return buckets.get(name, {}), "bucket"
        spec = theme_spec(name, themes_cfg)
        if spec is None:
            return buckets.get(name, {}), "bucket"
        from news.processing.themes import assemble_theme_evidence
        unit = assemble_theme_evidence(snapshot, name, themes_cfg)
        if spec.get("reads"):
            unit = _inherit_from_reads(spec, unit)
        return unit, "theme"

    for name, entry in interps.items():
        unit, kind = _unit_for(name)
        results[name] = evaluate_bucket(name, entry, unit, global_context, kind)

    scored = [r for r in results.values() if not r.get("skipped")]
    by_code, bucket_by_code = Counter(), Counter()
    for r in scored:
        for f in r["findings"]:
            by_code[f["code"]] += 1
        for code in {f["code"] for f in r["findings"]}:
            bucket_by_code[code] += 1

    summary = {
        "buckets_scored": len(scored),
        "buckets_skipped": len(results) - len(scored),
        "total_hard_fails": sum(r["hard_fails"] for r in scored),
        "findings_by_code": dict(by_code),
        "buckets_by_code": dict(bucket_by_code),
    }
    return {"buckets": results, "summary": summary}


def print_report(report: dict) -> None:
    for name, r in report["buckets"].items():
        if r.get("skipped"):
            print(f"=== {name} === SKIPPED ({r.get('reason')})")
            continue
        st = r["stats"]
        print(f"=== {name} ===  hard_fails={r['hard_fails']}")
        print(f"  evidence: {st.get('n_clean', 0)} clean, {st.get('n_malformed', 0)} malformed, "
              f"{st.get('n_unresolved', 0)} unresolved / {st.get('n_evidence', 0)} cited")
        for f in r["findings"]:
            print(f"  [{'HARD' if f['severity'] == 'hard' else 'review'}] "
                  f"{f['code']}: {f['message']}")
        if not r["findings"]:
            print("  no findings")
        print()

    s = report["summary"]
    print(f"[Check A] {s['buckets_scored']} scored, {s['buckets_skipped']} skipped | "
          f"hard_fails={s['total_hard_fails']}")
    for code, n in sorted(s["findings_by_code"].items(), key=lambda kv: -kv[1]):
        print(f"    {code}: {n} finding(s) across {s['buckets_by_code'][code]} bucket(s)")


def _resolve_interp_path(args: list) -> Path:
    """The file named, else the newest; any other argument is an error."""
    flags = [a for a in args if a.startswith("-")]
    paths = [a for a in args if not a.startswith("-")]
    if flags:
        raise ValueError(f"unknown option(s): {' '.join(flags)}")
    if len(paths) > 1:
        raise ValueError(f"expected at most one path, got {len(paths)}")
    return Path(paths[0]) if paths else latest_interpretations()


def _run_selftest() -> bool:
    """Offline: a clean output passes; each failure gets the right code and
    severity."""
    from news.interpreters.fixtures import INTERP_SNAPSHOT

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    def codes(result) -> set:
        return {f["code"] for f in result["findings"]}

    gctx = _extract_global_context(INTERP_SNAPSHOT)
    mp_bucket = INTERP_SNAPSHOT["buckets"]["monetary_policy"]
    ns = _bucket_ref_namespace(mp_bucket, gctx)

    _check("DGS2" in ns.refs and "CPIAUCSL" in ns.refs,
           "ref namespace collects evidence levels + fresh_prints ids", f"got {sorted(ns.refs)}")
    # The namespace tracks the render: retired fields add no refs.
    stale = _bucket_ref_namespace(
        {"evidence": {"per_ref_z": [{"ref": "ZZZZ", "z": 2.0, "move": 0.1}]}}, {})
    _check("ZZZZ" not in stale.refs,
           "a ref carried only by a STALE snapshot's per_ref_z is NOT citable -- "
           "the namespace tracks what the render shows", f"got {sorted(stale.refs)}")

    # The tier boundary: parent theme ids resolve, parent article ids do not.
    reads_unit = {"evidence": {
        "levels": [{"measure": "GDPC1", "label": "Real GDP"}],
        "theme_reads": {"growth", "inflation", "labour"},
    }}
    rns = _bucket_ref_namespace(reads_unit, {})
    _check(_resolve_ref("growth", rns) == ("clean", "text"),
           "a PARENT THEME resolves clean -- this is the citation form that "
           "survives a tier boundary", repr(_resolve_ref("growth", rns)))
    _check(_resolve_ref("growth", rns)[1] == "text",
           "...and resolves as TEXT, which keeps the overclaim check live and "
           "stops a parent's conclusion grounding an impulse")
    _check(_resolve_ref("1.3", rns)[0] == "unresolved",
           "a parent's ARTICLE ID still resolves to nothing -- it is positional, "
           "and `growth`'s 1.3 is not `labour`'s 1.3")
    _check("growth" not in _bucket_ref_namespace({"evidence": {}}, {}).theme_reads,
           "a BASE theme has no parents, so no theme id is citable there")

    # `upstream_read` and a parent ref must travel together.
    _mis, _ = check_faithfulness(
        {"evidence": [{"ref": "growth", "role": "level"}]}, rns, [])
    _check({f["code"] for f in _mis} == {"upstream_role_misuse"},
           "citing a parent as a `level` is flagged", repr(_mis))
    _orphan, _ = check_faithfulness(
        {"evidence": [{"ref": "GDPC1", "role": "upstream_read"}]}, rns, [])
    _check({f["code"] for f in _orphan} == {"upstream_role_misuse"},
           "...and so is `upstream_read` on something that is not a parent")
    _ok, _ = check_faithfulness(
        {"evidence": [{"ref": "growth", "role": "upstream_read"}]}, rns, [])
    _check(not _ok, "the correct pairing is silent", repr(_ok))

    # Derived measures and published estimates are citable.
    derived_bucket = {
        "evidence": {
            "levels": [{"measure": "REAL_RATE_2Y", "label": "Real 2Y rate"}],
            "published": [{"id": "nyfed_nowcast",
                           "attribution": "New York Fed Staff Nowcast"}],
        },
        "clusters": [],
    }
    dns = _bucket_ref_namespace(derived_bucket, {})
    _check("REAL_RATE_2Y" in dns.refs,
           "a DERIVED measure is citable -- it appears only in `levels`, being "
           "computed rather than fetched", f"got {sorted(dns.refs)}")
    _check("nyfed_nowcast" in dns.refs,
           "a published estimate is citable by source id", f"got {sorted(dns.refs)}")
    _check("New York Fed Staff Nowcast" in dns.aliases,
           "...and by the attribution string the prompt actually shows, which is "
           "what a model is likeliest to echo", f"got {sorted(dns.aliases)}")
    _check(any("federalreserve.gov" in u for u in ns.urls),
           "url namespace collects cluster article URLs", f"got {sorted(ns.urls)}")

    # Article ids.
    _check("1.1" in ns.article_ids, "namespace collects positional article ids",
           f"got {sorted(ns.article_ids)}")
    _check(_resolve_ref("1.1", ns) == ("clean", "text"),
           "an article id resolves CLEAN and as TEXT (not numeric)",
           str(_resolve_ref("1.1", ns)))
    _check(_resolve_ref("1.1 (Reuters)", ns) == ("malformed", "text"),
           "a decorated article id is malformed, not hallucinated",
           str(_resolve_ref("1.1 (Reuters)", ns)))
    _check(_resolve_ref("99.99", ns)[0] == "unresolved",
           "an unrendered article id does NOT resolve")
    _check(_resolve_ref("DGS2", ns) == ("clean", "numeric"),
           "series ids stay on the numeric axis")

    # The copied caps match prompt.py's.
    from news.interpreters.prompt import MAX_CLUSTERS as _PC
    from news.interpreters.prompt import MAX_TITLES_PER_CLUSTER as _PT
    _check((_MAX_CLUSTERS, _MAX_TITLES_PER_CLUSTER) == (_PC, _PT),
           "namespace caps match prompt.py's render caps",
           f"{(_MAX_CLUSTERS, _MAX_TITLES_PER_CLUSTER)} vs {(_PC, _PT)}")

    # ...and so does the central-bank selection.
    from news.interpreters.prompt import build_cbank_index as _pci
    _lopsided = {"gauges": [], "central_bank": (
        [{"bank": "ECB", "title": f"r{i}", "url": f"https://ecb.europa.eu/{i}"}
         for i in range(9)]
        + [{"bank": "FED", "title": "FOMC statement",
            "url": "https://federalreserve.gov/fomc"}])}
    _local = [i.get("url") for i in _select_cbank(_lopsided["central_bank"])]
    _check(_local == list(_pci(_lopsided).values()),
           "local _select_cbank agrees with prompt.py's, item for item (no drift)",
           f"{_local} vs {list(_pci(_lopsided).values())}")
    _cbns = _bucket_ref_namespace({"evidence": {}, "clusters": []}, _lopsided)
    _check(_resolve_ref("cb1", _cbns) == ("clean", "text"),
           "a rendered central-bank id resolves, on the TEXT axis",
           str(_resolve_ref("cb1", _cbns)))
    _check(_resolve_ref("cb9", _cbns)[0] == "unresolved",
           "...and an id past what the render selected does not")

    # The duplicated _extract_global_context must not drift from interpret.py's.
    from news.interpreters.interpret import _extract_global_context as _interp_gctx
    _check(_interp_gctx(INTERP_SNAPSHOT) == gctx,
           "local _extract_global_context agrees with interpret.py's (no drift)")

    def good_mp(**over):
        # No digits in the prose, so the zero-findings baseline is stable.
        base = {
            "theme": "monetary_policy",
            "evidence": [{"ref": "DGS2", "role": "change"},
                         {"ref": "https://federalreserve.gov/x", "role": "stated_in_text"}],
            "status": "read",
            "persistence": "building",
            "measure_breadth": "mixed",
            "growth_impulse": "cant_tell",
            "inflation_impulse": "cant_tell",
            "importance": "moderate",
            "importance_rationale": "The front-end move is the only thing that changed.",
            "read": "The front end repriced after the statement.",
            "flags": [],
        }
        base.update(over)
        return base

    def run(output, tools_used=()):
        return evaluate_bucket("monetary_policy",
                               {"output": output, "tools_used": list(tools_used), "error": None},
                               mp_bucket, gctx)

    # (a) clean output -> no findings at all.
    clean = run(good_mp())
    _check(clean["hard_fails"] == 0 and not clean["findings"],
           "a faithful, disciplined output produces zero findings", f"got {clean['findings']}")
    _check(clean["stats"]["n_clean"] == 2 and clean["stats"]["n_evidence"] == 2,
           "stats count cited evidence alongside findings", f"got {clean['stats']}")

    # (b) bogus ref + no tool -> HARD hallucinated_citation.
    bad = run(good_mp(evidence=[{"ref": "FAKE_TICKER_999", "role": "change"}]))
    _check("hallucinated_citation" in codes(bad) and bad["hard_fails"] == 1,
           "an unresolved ref with no tool fired is a HARD hallucinated_citation",
           f"got {bad['findings']}")

    # (b0) a fence nonce cited as news is still HARD, and the message says why.
    nonce = run(good_mp(evidence=[{"ref": "49f664ee", "role": "reported_in_news"}]))
    _check(nonce["hard_fails"] == 1 and "fence-marker nonce" in str(nonce["findings"]),
           "a cited fence nonce is a HARD fail that names the fence",
           f"got {nonce['findings']}")
    _check("fence-marker" not in str(bad["findings"]),
           "...and an ordinary bogus ref is not misdiagnosed as one")

    # (b1) a level's BENCHMARK ref was shown to the desk, so citing it is clean;
    # it has no axis, so it grounds no impulse on its own.
    _bm_bucket = {"evidence": {"levels": [{"measure": "UNRATE", "axis": "growth",
                                           "position_detail": {"benchmark_ref": "NROU"}}]}}
    _bm_ns = _bucket_ref_namespace(_bm_bucket, {})
    _check(_resolve_ref("NROU", _bm_ns) == ("clean", "numeric")
           and _resolve_ref("NROU", _bucket_ref_namespace({"evidence": {}}, {}))[0] == "unresolved",
           "a benchmark ref resolves only where its level was shown")
    _bm_axis, _ = check_impulse_axis({"growth_impulse": "positive",
                                      "evidence": [{"ref": "NROU", "role": "level"}]}, _bm_bucket)
    _check(any(f["code"] == "off_axis_impulse" for f in _bm_axis),
           "a benchmark ref alone does not ground an impulse")

    # (b2) per-instance counting: N bad refs -> N hard fails.
    two_bad = run(good_mp(evidence=[{"ref": "FAKE_1", "role": "change"},
                                    {"ref": "FAKE_2", "role": "level"}]))
    _check(two_bad["hard_fails"] == 2,
           "hard_fails counts per finding, not per bucket", f"got {two_bad['hard_fails']}")

    # (c) decorated-but-real ref -> malformed_ref (review), no hard fail.
    decorated = run(good_mp(evidence=[{"ref": "DGS2 (z=+0.60, move=+0.03)", "role": "change"}]))
    _check(codes(decorated) == {"malformed_ref"} and decorated["hard_fails"] == 0,
           "a decorated real ref is malformed_ref (review), not a hallucination",
           f"got {decorated['findings']}")

    # (c2) a central-bank item cited in the rendered '[bank] title (date)' format.
    cbank = run(good_mp(evidence=[
        {"ref": "[fed] Federal Reserve issues FOMC statement (2026-07-21)",
         "role": "stated_in_text"}]))
    _check(codes(cbank) == {"malformed_ref", "news_only_read"} and cbank["hard_fails"] == 0,
           "a bracketed central-bank citation matches its real title (malformed, not "
           "hard) -- and a read citing only it trips news_only_read",
           f"got {cbank['findings']}")

    # (d) same bogus ref BUT a tool fired -> downgraded to review.
    with_tool = run(good_mp(evidence=[{"ref": "FAKE_TICKER_999", "role": "change"}]),
                    tools_used=["wikipedia_lookup"])
    _check("unresolved_ref" in codes(with_tool) and with_tool["hard_fails"] == 0,
           "an unresolved ref IS downgraded to review when a tool fired",
           f"got {with_tool['findings']}")

    # (e) forecasting language -> review. `read` is where transmission logic
    # legitimately lives, so it is where a forecast is likeliest to be smuggled.
    forecast = run(good_mp(read="The Fed will cut rates next meeting."))
    _check("forecast_language" in codes(forecast) and forecast["hard_fails"] == 0,
           "forecasting language is surfaced as review", f"got {forecast['findings']}")
    _check("forecast_language" in codes(
               run(good_mp(importance_rationale="Rates are likely to fall further."))),
           "...in importance_rationale too, now that it is load-bearing")

    # (f) unit-label mismatch -> hard. `inflation` is the wrong label on purpose:
    # it is BOTH a bucket id and a theme id, which is why the field is `theme`.
    mislabel = run(good_mp(theme="inflation"))
    _check("theme_mismatch" in codes(mislabel),
           "a wrong unit label is a hard discipline finding", f"got {mislabel['findings']}")

    # (f2) a THEME unit is validated against the THEME schema. Under
    # kind="bucket" pydantic drops `state` as an extra field, so a theme output
    # with no state validates clean and the per-theme enums enforce nothing.
    theme_out = good_mp(theme="policy_stance")
    as_bucket, _ = check_discipline(theme_out, "policy_stance", "bucket")
    as_theme, _ = check_discipline(theme_out, "policy_stance", "theme")
    _check(not [f for f in as_bucket if f["code"] == "schema_invalid"],
           "a stateless theme output slips through the BUCKET schema")
    _check(any(f["code"] == "schema_invalid" for f in as_theme),
           "...and is a hard schema_invalid under the THEME schema",
           f"got {as_theme}")

    stated = check_discipline({**theme_out, "state": "restrictive",
                               "rstar_sensitivity": "robust_to_rstar",
                               "plain_summary": "Interest rates are high."},
                              "policy_stance", "theme")[0]
    _check(not [f for f in stated if f["code"] == "schema_invalid"],
           "...and both frozen enums, filled, validate", f"got {stated}")
    _check(any(f["code"] == "schema_invalid" for f in
               check_discipline({**theme_out, "state": "hawkish",
                                 "rstar_sensitivity": "robust_to_rstar"},
                                "policy_stance", "theme")[0]),
           "a state outside the frozen slots is rejected")

    # (g) verification overclaim -- the corroboration-gating battery.
    def cluster_bucket(url: str, n_credible_sources: int):
        return {"evidence": {"fresh_prints": [{"ref": "DGS2", "fresh": True}]},
                "clusters": [{"size": n_credible_sources,
                              "signals": {"n_credible_sources": n_credible_sources,
                                          "has_primary": False, "best_credibility": 0.5},
                              "articles": [{"url": url, "title": "x", "source": "src.com"}]}]}

    thin = cluster_bucket("https://example.com/thin", 1)
    hits_thin, _ = check_verification_overclaim(
        {"evidence": [{"ref": "https://example.com/thin", "role": "reported_in_news"}],
         "read": "This confirms a ceasefire was reached."},
        _bucket_ref_namespace(thin, {}), _url_corroboration(thin))
    _check(len(hits_thin) == 1,
           "a thinly-sourced headline citation WITH overclaim language IS flagged",
           f"got {hits_thin}")

    strong = cluster_bucket("https://example.com/strong", 5)
    hits_strong, _ = check_verification_overclaim(
        {"evidence": [{"ref": "https://example.com/strong", "role": "reported_in_news"}],
         "read": "This confirms a peace agreement was signed."},
        _bucket_ref_namespace(strong, {}), _url_corroboration(strong))
    _check(not hits_strong,
           "the SAME language on a well-corroborated citation is NOT flagged "
           "(the peace-agreement case)", f"got {hits_strong}")

    hits_numeric, _ = check_verification_overclaim(
        {"evidence": [{"ref": "DGS2", "role": "change"}],
         "read": "The data confirms a large front-end move."},
        _bucket_ref_namespace(thin, {}), {})
    _check(not hits_numeric,
           "overclaim language resting only on NUMERIC citations is exempt",
           f"got {hits_numeric}")

    cbank_gctx = {"gauges": [], "central_bank": [
        {"bank": "fed", "title": "Fed Statement", "url": "https://fed.gov/x", "published": "2026-07-21"}]}
    hits_cbank, _ = check_verification_overclaim(
        {"evidence": [{"ref": "[fed] Fed Statement (2026-07-21)", "role": "stated_in_text"}],
         "read": "This confirms a policy shift."},
        _bucket_ref_namespace({"evidence": {}, "clusters": []}, cbank_gctx), {})
    _check(len(hits_cbank) == 1,
           "a central-bank TITLE-only citation with overclaim language IS flagged",
           f"got {hits_cbank}")

    # (h) a direction on stale prints is not a finding: staleness is stated,
    #     never failed. DEVLOG 2026-11-18.
    stale_bucket = {"evidence": {"fresh_prints": [{"ref": "A822RY2Q224SBEA",
                                                   "fresh": False}]},
                    "clusters": []}
    stale_dir = evaluate_bucket(
        "fiscal_stance",
        {"output": {"evidence": [{"ref": "A822RY2Q224SBEA", "role": "change"}],
                    "growth_impulse": "positive", "inflation_impulse": "cant_tell"}},
        stale_bucket, {})
    _check(not any(f["code"] == "stale_read" for f in stale_dir.get("findings", [])),
           "a direction resting on a stale print is NOT failed -- the staleness "
           "rides the read as `stale_print` instead")

    # (h2) unsupported_importance -- REVIEW, and only when nothing supports it.
    weak_bucket = {"evidence": {"levels": [
        {"measure": "DGS2", "position": "at", "axis": "neither"}]}, "clusters": []}
    unsupported, _ = check_importance_support(
        {"importance": "high", "measure_breadth": "narrow", "persistence": "one_off",
         "evidence": [{"ref": "DGS2", "role": "change"}]}, weak_bucket)
    _check(len(unsupported) == 1 and unsupported[0]["severity"] == "review",
           "importance=high with no supporting constituent is REVIEW, never hard",
           f"got {unsupported}")
    far_bucket = {"evidence": {"levels": [
        {"measure": "DGS2", "position": "far_above", "axis": "neither"}]}, "clusters": []}
    supported, _ = check_importance_support(
        {"importance": "high", "measure_breadth": "narrow", "persistence": "one_off",
         "evidence": [{"ref": "DGS2", "role": "change"}]}, far_bucket)
    _check(not supported,
           "a cited measure FAR from its benchmark is support enough on its own")
    broad, _ = check_importance_support(
        {"importance": "high", "measure_breadth": "broad", "persistence": "one_off",
         "evidence": []}, weak_bucket)
    _check(not broad, "broad breadth alone also supports it")

    # (h3) off_axis_impulse -- the hole the schema's numeric rule cannot close.
    axis_bucket = {"evidence": {"levels": [
        {"measure": "TARIFF_RATE", "axis": "neither"},
        {"measure": "CPIAUCSL", "axis": "inflation"},
    ]}, "clusters": []}
    off_axis, _ = check_impulse_axis(
        {"inflation_impulse": "positive", "growth_impulse": "cant_tell",
         "evidence": [{"ref": "TARIFF_RATE", "role": "level"}]}, axis_bucket)
    _check(len(off_axis) == 1 and "TARIFF_RATE(neither)" in off_axis[0]["message"],
           "an inflation impulse citing only a tariff rate is off-axis, and the "
           "finding says what WAS cited", f"got {off_axis}")
    on_axis, _ = check_impulse_axis(
        {"inflation_impulse": "positive", "growth_impulse": "cant_tell",
         "evidence": [{"ref": "CPIAUCSL", "role": "level"}]}, axis_bucket)
    _check(not on_axis, "the same impulse citing a price measure is fine")

    # (h4) check_numbers. Fixtures carry `units`, as every real level does.
    num_bucket = {"evidence": {"levels": [
        {"measure": "CPIAUCSL", "level": 3.5, "units": "pct_yoy",
         "position_detail": {"benchmark_value": 2.0}}]},
        "clusters": []}
    uncited, _ = check_numbers(
        {"read": "Core inflation is running at 4.7%.", "importance_rationale": ""},
        num_bucket, {}, "2026-08-09")
    _check([f["code"] for f in uncited] == ["uncited_number"],
           "a number matching nothing supplied is flagged", f"got {uncited}")
    cited_ok, _ = check_numbers(
        {"evidence": [{"ref": "CPIAUCSL", "role": "level"}],
         "read": "Inflation is 3.5%, which is 1.5 above the 2.0 benchmark.",
         "importance_rationale": ""}, num_bucket, {}, "2026-08-09")
    _check(not cited_ok,
           "supplied values AND their difference are both allowed", f"got {cited_ok}")
    # The difference allowance is scoped to CITED values -- unscoped, a wide
    # unit's pairwise differences would excuse any figure at all.
    uncited_diff, _ = check_numbers(
        {"evidence": [], "read": "The gap is 1.5 points.", "importance_rationale": ""},
        num_bucket, {}, "2026-08-09")
    _check([f["code"] for f in uncited_diff] == ["uncited_number"],
           "a difference of values the read did NOT cite is still flagged",
           f"got {uncited_diff}")
    future, _ = check_numbers(
        {"read": "The 2027 outlook is weaker.", "importance_rationale": ""},
        num_bucket, {}, "2026-08-09")
    _check([f["code"] for f in future] == ["post_cutoff_reference"],
           "a year after the snapshot's as_of is flagged, and is not double-counted "
           "as an uncited number", f"got {future}")
    past, _ = check_numbers(
        {"read": "Unlike 2021, breadth is narrow.", "importance_rationale": ""},
        num_bucket, {}, "2026-08-09")
    _check(not past, "a year BEFORE the cutoff is ordinary prose", f"got {past}")

    # The plain restatement may carry figures, traced like the read's.
    plain_ok, _ = check_numbers(
        {"evidence": [{"ref": "CPIAUCSL", "role": "level"}], "read": "",
         "importance_rationale": "", "plain_summary": "Prices are up 3.5% on a year ago."},
        num_bucket, {}, "2026-08-09")
    _check(not plain_ok, "a supplied figure in plain_summary passes", f"got {plain_ok}")
    plain_bad, _ = check_numbers(
        {"evidence": [], "read": "", "importance_rationale": "",
         "plain_summary": "Prices are up 4.7% on a year ago."},
        num_bucket, {}, "2026-08-09")
    _check([f["code"] for f in plain_bad] == ["uncited_number"]
           and "plain_summary" in plain_bad[0]["message"],
           "an invented figure in plain_summary is flagged, naming the field",
           f"got {plain_bad}")
    plain_fc, _ = check_discipline(
        {"theme": "x", "plain_summary": "Inflation will fall next year."}, "x")
    _check(any(f["code"] == "forecast_language" and "plain_summary" in f["message"]
               for f in plain_fc),
           "forecast wording in plain_summary is flagged", f"got {plain_fc}")

    # (h5) supplied values are quantities with units, not bare floats.
    def numbers(read, bucket=None, cited=("CPIAUCSL",)):
        return check_numbers(
            {"evidence": [{"ref": r, "role": "level"} for r in cited],
             "read": read, "importance_rationale": ""},
            bucket or num_bucket, {}, "2026-08-09")[0]

    # A rate may be written in percent or basis points.
    _check(not numbers("Core inflation is 3.5%, 150bp above the 2.0 benchmark."),
           "a rate quantity matches its basis-point rendering")
    idx_bucket = {"evidence": {"levels": [
        {"measure": "NFCI", "level": 3.5, "units": "index_sd",
         "position_detail": {"benchmark_value": 2.0}}]}, "clusters": []}
    _check([f["code"] for f in numbers("The index reads 350.", idx_bucket, ("NFCI",))]
           == ["uncited_number"],
           "an index has no basis-point form, so scaling it is NOT excused")

    # A number in a rendered note is supplied.
    note_bucket = {"evidence": {"levels": [
        {"measure": "SAHMREALTIME", "level": -0.03, "units": "pp",
         "position_detail": {"reason": "The Sahm rule triggers at 0.50: the "
                                       "3-month average unemployment rate ..."}}]},
        "clusters": []}
    _check(not numbers("The gap is well below the 0.50 trigger.", note_bucket,
                       ("SAHMREALTIME",)),
           "a constant stated in a rendered benchmark note is supplied, not recalled")

    # A decomposition's per-sector numbers are supplied.
    mct_bucket = {"evidence": {"published": [{
        "id": "nyfed_mct", "latest_value": 2.67, "band_68": [2.22, 3.09],
        "units": {"latest_value": "pct", "sectors": "pp", "ladder": "pp",
                  "band_68": "pct"},
        "sectors": {"goods": {"total": 0.37, "common": 0.07,
                              "sector_specific": 0.29}},
        "ladder": [{"date": "2026-01-01", "point": 3.33,
                    "sectors": {"goods": {"total": 0.71, "common": 0.38,
                                          "sector_specific": 0.30}}}]}]},
        "clusters": []}
    _check(not numbers("Goods common runs 0.07 against 0.29 sector-specific, "
                       "down from 0.38 in January; the band is 2.22 to 3.09.",
                       mct_bucket, ("nyfed_mct",)),
           "every per-sector and ladder number a decomposition renders is citable")
    # ...but a share across them is not.
    _check([f["code"] for f in numbers("Some 19 percent of it is common.",
                                       mct_bucket, ("nyfed_mct",))]
           == ["uncited_number"],
           "...while a SHARE over those parts was never shown, and scores as one")

    # MONEY scales DOWN: stored in millions, spoken in billions.
    usd_bucket = {"evidence": {"levels": [
        {"measure": "BOPGIMP", "level": 309011.0, "units": "money_mn"}]},
        "clusters": []}
    _check(not numbers("Goods imports ran at $309bn.", usd_bucket, ("BOPGIMP",)),
           "a dollar figure held in millions matches its billions rendering")

    # Published estimates carry per-key units.
    pub_bucket = {"evidence": {"levels": [], "published": [
        {"id": "shapiro_supply_demand",
         "components": {"supply": 1.31, "demand": 2.02},
         "units": {"components": "pp"}}]},
        "clusters": []}
    _check(not numbers("Supply contributes 1.31pp.",
                       pub_bucket, ("shapiro_supply_demand",)),
           "a published component is supplied")
    # A stale `shares` key must not count as supplied.
    pub_bucket["evidence"]["published"][0]["shares"] = {"supply": 0.393}
    _check([f["code"] for f in numbers("Supply accounts for 39%.", pub_bucket,
                                       ("shapiro_supply_demand",))] == ["uncited_number"],
           "a share across components is NOT supplied, even off a stale entry")

    # SAME-MEASURE DIFFERENCES -- the rule that pins the whole tightening.
    _check(not numbers("Inflation is 1.5 above its benchmark."),
           "a level minus its OWN benchmark is legitimate arithmetic")
    two_bucket = {"evidence": {"levels": [
        {"measure": "CPIAUCSL", "level": 3.5, "units": "pct_yoy"},
        {"measure": "UNRATE", "level": 4.1, "units": "pct"}]}, "clusters": []}
    _check([f["code"] for f in numbers("The gap is 0.6 points.", two_bucket,
                                       ("CPIAUCSL", "UNRATE"))] == ["uncited_number"],
           "subtracting one measure from ANOTHER is not arithmetic anyone performs, "
           "and re-admitting it is where nearly all the leak lived")

    # PRECISION -- the tolerance comes from the literal, not from a constant.
    pct_bucket = {"evidence": {"levels": [
        {"measure": "ICSA", "level": 5.0, "units": "pct",
         "position_detail": {"percentile": 27.4}}]}, "clusters": []}
    _check(not numbers("Claims sit at their 27th percentile.", pct_bucket, ("ICSA",)),
           "an integer percentile matches a value stored at 1dp")
    _check(not numbers("Claims sit at the 27.4th percentile.", pct_bucket, ("ICSA",)),
           "...and so does the exact form")
    _check([f["code"] for f in numbers("Claims sit at the 27.35th percentile.",
                                       pct_bucket, ("ICSA",))] == ["uncited_number"],
           "...but writing 2dp is a CLAIM to 2dp, and 27.35 is not 27.4")

    # THE LEXER -- a hyphen inside a word was being read as a minus sign.
    _check(not numbers("Unlike the pre-2021 norm, breadth is narrow."),
           "a hyphenated year is a year, not a negative measure")
    _check(not numbers("Inflation is 3.5%, 1.5-2.0 above benchmark."),
           "a RANGE dash does not manufacture a negative value")

    # THE REGRESSION THAT MATTERS: none of the above may soften the check.
    _check([f["code"] for f in numbers("Core inflation is running at 4.7%.")]
           == ["uncited_number"],
           "an invented figure is STILL flagged -- the check must not be widened "
           "into uselessness")

    # (h6) the seeded escape rate: widening a family shows up here.
    #      DEVLOG 2026-08-30.
    import random as _random
    _rng = _random.Random(7)
    _probes = [f"{_rng.uniform(0, 100):.{_rng.choice([0, 1, 2])}f}" for _ in range(4000)]
    _wide = {"evidence": {"levels": [
        # Changes alternate sign, as real ones do.
        {"measure": f"M{i}", "level": 1.0 + i * 0.37, "units": "pct",
         "change": 0.11 * i * (-1) ** i, "change_units": "pp",
         "position_detail": {"benchmark_value": 2.0 + i * 0.19,
                             "percentile": (7.3 * i) % 100}}
        for i in range(12)]}, "clusters": []}
    _refs = tuple(f"M{i}" for i in range(12))
    _escaped = sum(1 for p in _probes if not numbers(p, _wide, _refs))
    _rate = _escaped / len(_probes)
    _check(_rate < 0.20,
           f"the escape rate on a 12-measure unit stays under 20% (got {_rate:.1%})",
           "if this fails, a unit family or a difference rule was widened")

    # (h6b) known false alarms are excused; a bare invention still fires.
    _check(not numbers("Core is 3.5% with a flat 12-month change, near 3.5% "
                       "over 12 months."),
           "a horizon label ('12-month', 'over 12 months') is not a quoted number")
    _check([f["code"] for f in numbers("Core is 3.5%, 12.7 on the month.")]
           == ["uncited_number"],
           "an invented bare figure beside a horizon label still fires")
    _check(not numbers("The duties estimate is dated 2026-08-01."),
           "an ISO date's day and month are not quoted numbers")
    _check([f["code"] for f in numbers("Revised on 2027-01-15.")]
           == ["post_cutoff_reference"],
           "an ISO date later than the snapshot still raises post_cutoff_reference")
    _count_bucket = {"evidence": {"levels": [
        {"measure": "ICSA", "level": 200000.0, "units": "index"}]}, "clusters": []}
    _check(not numbers("Initial claims are 200k.", _count_bucket, ("ICSA",)),
           "'200k' matches a supplied 200,000 at its stated scale")
    _check([f["code"] for f in numbers("Initial claims are 250k.", _count_bucket,
                                       ("ICSA",))] == ["uncited_number"],
           "'250k' against a supplied 200,000 still fires")

    # (h6c) attributed vs unattributed forecasts.
    def _fl(text):
        return _first_forecast_match(text)
    _check(_fl("The model's probability is 22.26, which is its forecast, not our "
               "call.") is None and _fl("It is a model forecast to read beside "
                                         "the prints.") is None,
           "'its forecast' and 'a model forecast' are attribution, not forecasting")
    _check(_fl("That is its forecast, and growth will slow.") == "will",
           "an exempt 'its forecast' does not hide a 'will' after it")
    _check(_fl("We forecast a slowdown.") and _fl("Inflation is forecast to fall."),
           "an unattributed forecast is still flagged")

    # (h6d) The CLI scores the file it is given, and refuses what it cannot parse.
    _p = _resolve_interp_path(["data/runs/x_interpretations.json"])
    _check(_p == Path("data/runs/x_interpretations.json"),
           "a named path is the file scored")
    for _bad in (["a.json", "b.json"], ["--bogus"]):
        try:
            _resolve_interp_path(_bad)
            _check(False, f"{_bad} is refused")
        except ValueError:
            _check(True, f"{_bad} is refused")

    # (h7) news_only_read.
    nor_bucket = {"evidence": {"levels": [
        {"measure": "CPIAUCSL", "level": 3.5, "units": "pct_yoy"},
        {"measure": "UNRATE", "level": 4.1, "units": "pct"}]},
        "clusters": [{"articles": [{"url": "https://x.test/a"}]}]}
    nor_ns = _bucket_ref_namespace(nor_bucket, {})

    def news_only(refs):
        return [f["code"] for f in check_news_only_read(
            {"evidence": [{"ref": r, "role": "stated_in_text"} for r in refs]},
            nor_ns, nor_bucket)[0]]

    _check(news_only(["https://x.test/a"]) == ["news_only_read"],
           "a text-only read fires while the desk held measures it never cited")
    _check(news_only(["https://x.test/a", "CPIAUCSL"]) == [],
           "one numeric citation is enough -- this is not a coverage check")
    _check(news_only(["NOT_A_REF"]) == [],
           "an UNRESOLVED ref is not text evidence: counting it would re-report "
           "hallucinated_citation in a second voice")
    reads_ns = _bucket_ref_namespace(
        {**nor_bucket, "evidence": {**nor_bucket["evidence"],
                                    "theme_reads": ["growth"]}}, {})
    _check([f["code"] for f in check_news_only_read(
        {"evidence": [{"ref": "growth", "role": "upstream_read"}]},
        reads_ns, nor_bucket)[0]] == [],
           "a reads-tier desk citing its PARENT is doing its job -- a theme read "
           "is on the text axis by design, and is not news")
    _check(check_news_only_read({"evidence": [{"ref": "https://x.test/a"}]}, nor_ns,
                                {"evidence": {"levels": []},
                                 "clusters": nor_bucket["clusters"]})[0] == [],
           "a desk with no measures of its own cannot be faulted for not citing one")

    nor_findings = check_news_only_read(
        {"evidence": [{"ref": "https://x.test/a", "role": "stated_in_text"}]},
        nor_ns, nor_bucket)[0]
    _check(nor_findings[0]["severity"] == "review",
           "news_only_read is REVIEW -- a text-led week is a real week")
    _check("CPIAUCSL" in nor_findings[0]["message"],
           "the finding NAMES the uncited measures, or it is unactionable")

    # (i) end-to-end aggregation.
    report = evaluate_interpretations(
        {"interpretations": {"monetary_policy": {"output": good_mp(), "tools_used": [],
                                                 "error": None}}},
        INTERP_SNAPSHOT)
    _check(report["summary"]["buckets_scored"] == 1
           and report["summary"]["total_hard_fails"] == 0
           and report["summary"]["findings_by_code"] == {},
           "evaluate_interpretations aggregates a clean run to zero findings",
           f"got {report['summary']}")

    report_bad = evaluate_interpretations(
        {"interpretations": {"monetary_policy": {
            "output": good_mp(evidence=[{"ref": "FAKE_1", "role": "change"}]),
            "tools_used": [], "error": None}}},
        INTERP_SNAPSHOT)
    _check(report_bad["summary"]["findings_by_code"].get("hallucinated_citation") == 1
           and report_bad["summary"]["buckets_by_code"].get("hallucinated_citation") == 1,
           "summary counts findings by code generically (instances and buckets)",
           f"got {report_bad['summary']}")

    # (j) phase 2b -- flagged tool results surface as REVIEW findings.
    inj_findings, inj_stats = check_injection_flags([
        {"tool": "read_article", "args": {"article_id": "3.2"},
         "result": {"ok": True, "id": "3.2",
                    "injection_flags": ["override_prior_instructions"]}},
    ])
    _check(len(inj_findings) == 1 and inj_findings[0]["code"] == "flagged_content",
           "a flagged tool result produces one flagged_content finding", str(inj_findings))
    _check(inj_findings[0]["severity"] == "review",
           "flagged_content is REVIEW severity -- a keyword scan never auto-fails a bucket",
           inj_findings[0]["severity"])
    _check("3.2" in inj_findings[0]["message"]
           and "override_prior_instructions" in inj_findings[0]["message"],
           "the finding names the article id and the pattern", inj_findings[0]["message"])
    _check(inj_stats["n_flagged_tool_results"] == 1, "stats count flagged results")

    clean_findings, clean_stats = check_injection_flags([
        {"tool": "read_article", "args": {"article_id": "1.1"},
         "result": {"ok": True, "id": "1.1", "injection_flags": []}},
        {"tool": "extended_history", "args": {"ref": "DGS2"}, "result": {"n": 250}},
    ])
    _check(clean_findings == [] and clean_stats["n_flagged_tool_results"] == 0,
           "clean tool results produce no findings", str(clean_findings))
    _check(check_injection_flags([])[0] == [], "no tool calls is not a finding")
    _pf_findings, _pf_stats = check_injection_flags([], [
        {"channel": "article_title", "ref": "2.1", "flags": ["imperative_override"]}])
    _check([f["code"] for f in _pf_findings] == ["flagged_prompt_content"]
           and _pf_findings[0]["severity"] == "review"
           and "2.1" in _pf_findings[0]["message"]
           and _pf_stats["n_flagged_prompt_items"] == 1,
           "a prompt-time flag surfaces as a REVIEW finding naming its item",
           str(_pf_findings))
    # Crash guard: a stale shape fails soft.
    _check(check_injection_flags(["wikipedia_lookup"])[0] == [],
           "a stale tools_used shape fails soft instead of crashing the eval")
    _check(check_injection_flags([{"tool": "read_article", "args": {}}])[0] == [],
           "an entry with no result is not a finding")

    # Wired into evaluate_bucket, without adding hard fails.
    flagged_entry = {"output": good_mp(), "error": None, "tools_used": [
        {"tool": "read_article", "args": {"article_id": "1.1"},
         "result": {"ok": True, "id": "1.1", "injection_flags": ["smuggled_invisible_chars"]}}]}
    res_flagged = evaluate_bucket("monetary_policy", flagged_entry, mp_bucket, gctx)
    _check("flagged_content" in codes(res_flagged),
           "check_injection_flags is wired into evaluate_bucket", str(codes(res_flagged)))
    _check(res_flagged["hard_fails"] == 0,
           "a flagged read does not raise hard_fails", str(res_flagged["hard_fails"]))

    print(f"\n[evaluate_interpret Check A self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    # Findings quote model text; Windows redirects stdout as cp1252.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if "--self-test" in sys.argv:
        sys.exit(0 if _run_selftest() else 1)

    try:
        interp_path = _resolve_interp_path(sys.argv[1:])
    except ValueError as e:
        sys.exit(f"{e}\nusage: python -m news.interpreters.evaluate_interpret "
                 f"[--self-test | <run_*_interpretations.json>]")
    # Both files are version-checked on load.
    interp = load_interpretations(interp_path)
    source_name = interp.get("source_run")
    snap_path = RUNS_DIR / source_name if source_name else None
    if not snap_path or not snap_path.exists():
        raise RuntimeError(f"source snapshot {source_name!r} not found next to {interp_path.name}")
    snapshot = load_snapshot(snap_path)

    print(f"[Check A] evaluating {interp_path.name} against {source_name}\n")
    print_report(evaluate_interpretations(interp, snapshot))
