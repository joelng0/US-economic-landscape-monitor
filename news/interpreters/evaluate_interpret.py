"""news/interpreters/evaluate_interpret.py — Check A: deterministic checks on
a stage-3 interpreter's output quality (no model call, zero tokens).

Every check function returns `(findings, stats)`. A finding is `{check, code,
severity, message, ...}`; `severity` is `"hard"` (an objective defect) or
`"review"` (a heuristic proxy, surfaced for a human, never auto-failed).
`stats` is context for the report (counts, flags), not itself a problem.
`evaluate_bucket` pools every check's findings and stats for one bucket;
`evaluate_interpretations` runs that over every bucket in a saved
interpretations file and aggregates a summary.

Checks in this file, and the codes each one can emit (severity in parens):
  * `check_faithfulness` -- does every evidence_basis.ref resolve to real
    bucket evidence (RefNamespace, via `_resolve_ref`)?
      - hallucinated_citation (hard)   ref resolves to nothing AND no research
                                        tool fired -- nothing could have grounded it
      - unresolved_ref        (review) ref resolves to nothing, but a tool
                                        fired -- may legitimately be a tool result
      - malformed_ref         (review) a real ref, decorated instead of bare
                                        (e.g. 'DGS2 (z=+0.60)')
  * `check_discipline` -- schema validity, bucket-label match, and a
    forecast-language keyword scan (top-level fields + evidence_basis roles).
      - schema_invalid    (hard)   output no longer validates against its
                                    per-bucket pydantic schema (schema drift)
      - bucket_mismatch   (hard)   output.bucket != the bucket it was scored as
      - forecast_language (review) forward-looking phrasing ("will", "expected
                                    to") leaked into a field that should be a READ
  * `check_verification_overclaim` -- certainty language ("confirms") on a
    title-only citation, gated by source corroboration.
      - verification_overclaim (review) confident language on a citation that
                                         is title-only AND thinly-sourced
                                         (numeric evidence is exempt)
  * `check_abstention` -- staleness-dependent output fields must read
    "unclear" when scoring.py's fresh_prints show no fresh print.
      - stale_read (hard) a print-dependent field was asserted despite no
                          fresh print existing for this bucket
  * `check_injection_flags` -- tool results that carried suspected-injection
    labels from sanitize.py (phase 2b).
      - flagged_content (review) a read rests on content flagged as
                                 instruction-shaped or carrying smuggling
                                 characters -- a human should verify it

Check B (consistency) is built, but lives in model_sandbox.py, not here --
it's paid (repeats a real judgment call), so it can't be a deterministic,
free check. Checks C (necessity/placebo) and D (borrowed hawkish/dovish
labels) are NOT built -- see TODO.md. Reasoning behind each check's design
and real-data findings: DEVLOG.md.

CLI: operates on the latest `run_<ts>_interpretations.json` + its source
snapshot in data/runs/. `--self-test` runs offline over interpreter fixtures
(no network/key/spend).
"""

import json
import re
from collections import Counter
from typing import NamedTuple

from pydantic import ValidationError

from news.interpreters.paths import RUNS_DIR, latest_interpretations, load_snapshot
from news.interpreters.schema import schema_for

# Fields that read the latest scheduled data print and so must be "unclear"
# when no fresh print exists for the bucket. Only the two print-dependent
# buckets are listed -- the other five buckets' specialist fields read the
# tape or the news, not a scheduled print.
STALENESS_DEPENDENT_FIELDS = {
    "inflation": ["inflation_trajectory", "core_vs_headline"],
    "growth_and_labor": ["growth_momentum", "labor_market"],
}

# Forward-looking phrasing that must not leak into a READ. Deliberately narrow
# to unambiguous prediction constructs -- e.g. bare "expected" is skipped
# because "rose less than expected" is a valid read of a print, not a forecast.
# Low recall on paraphrase (DEVLOG.md 2026-07-27) -- zero hits is not proof of
# clean output.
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

# Certainty language that overclaims what a TITLE-only citation can support.
# Gated by corroboration in check_verification_overclaim -- these words alone
# don't flag anything.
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

# n_credible_sources at or below this counts as thinly-sourced -- a citation
# this weakly corroborated shouldn't be described with certainty language.
LOW_CORROBORATION_THRESHOLD = 1

# Must match prompt.py's MAX_CLUSTERS / MAX_TITLES_PER_CLUSTER. Duplicated, not
# imported: importing prompt.py would pull the pydantic-ai chain (and client.py,
# which reads API keys) into this zero-token deterministic checker. The self-test
# asserts the two stay in step.
_MAX_CLUSTERS = 8
_MAX_TITLES_PER_CLUSTER = 3


def _finding(check: str, code: str, severity: str, message: str, **extra) -> dict:
    """One check result in the shared shape. `severity` is 'hard' (an objective
    defect) or 'review' (a heuristic proxy -- surfaced, never auto-failed)."""
    return {"check": check, "code": code, "severity": severity, "message": message, **extra}


class RefNamespace(NamedTuple):
    """Everything an evidence_basis entry may legitimately cite for one bucket.

    refs        -- exact NUMERIC ids (anchor per_ref_z / fresh_prints / gauge
                   tickers): computed facts
    article_ids -- positional article ids ('3.2'), what prompt.py renders since
                   2026-07-31 (raw urls are no longer shown to the model).
                   DELIBERATELY separate from `refs`: an article id resolves to
                   TEXT evidence, and _resolve_ref's numeric/text axis drives the
                   verification-overclaim exemption. Folding these into `refs`
                   would mark headline citations "numeric" and exempt exactly the
                   citations most likely to be overclaimed.
    urls        -- cluster + central-bank article URLs. Still accepted: a cited
                   article url is now either a central-bank item (whose url IS
                   rendered) or a leftover from a pre-2026-07-31 run file.
    aliases     -- gauge de-caret ticker + label short name ('^VIX' -> 'VIX'),
                   since _global_block shows a rendered label, not a raw ticker
    titles      -- central-bank item titles, matched by substring containment
                   (they contain spaces/punctuation, so token-prefix won't fit)
    """

    refs: set
    urls: set
    aliases: set
    titles: set
    article_ids: set = frozenset()


def _extract_global_context(snapshot: dict) -> dict:
    """The untagged whole-market gauges + central-bank list every desk sees.
    Reimplemented here (not imported from interpret.py) so this deterministic
    checker stays free of the pydantic-ai import chain. The self-test asserts
    the two implementations agree, so the duplication can't silently drift."""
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
    """Build the citable namespace for one bucket. Mirrors what prompt.py
    actually serializes into the model's context."""
    anchor = bucket.get("anchor") or {}
    refs = set()
    for r in anchor.get("per_ref_z") or []:
        if r.get("ref"):
            refs.add(r["ref"])
    for fp in anchor.get("fresh_prints") or []:
        if fp.get("ref"):
            refs.add(fp["ref"])

    aliases = set()
    for g in (global_context or {}).get("gauges", []):
        ref = g.get("ref")
        if ref:
            refs.add(ref)
            aliases.add(ref.lstrip("^"))          # '^VIX' -> 'VIX'
        if g.get("label"):
            aliases.add(g["label"].split()[0])    # 'VIX (equity volatility)' -> 'VIX'
    aliases.discard("")

    # Article IDS are the citable handle now: prompt.py renders `[3.2]` and hides
    # the url, so a faithful article citation is an id. Built with the SAME caps
    # prompt.py uses, so the namespace is exactly what the model was shown --
    # duplicated rather than imported to keep this checker free of the
    # pydantic-ai chain (and of client.py, which reads API keys).
    article_ids = set()
    for i, c in enumerate((bucket.get("clusters") or [])[:_MAX_CLUSTERS], 1):
        for j, _a in enumerate((c.get("articles") or [])[:_MAX_TITLES_PER_CLUSTER], 1):
            article_ids.add(f"{i}.{j}")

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
    return RefNamespace(refs, urls, aliases, titles, article_ids)


def _token_prefix(r: str, k: str) -> bool:
    """r begins with k at a token boundary: 'DGS2 (...)' matches 'DGS2', but
    'DGS20' does not match 'DGS2'."""
    return bool(k) and r.startswith(k) and (len(r) == len(k) or not r[len(k)].isalnum())


def _resolve_ref(ref: str, ns: RefNamespace) -> tuple[str, str]:
    """Resolve one cited ref on both axes at once:

      match -- 'clean'      exactly a known id/URL (machine-checkable provenance)
               'malformed'  a known id/alias/title is there but decorated or
                            re-wrapped ('DGS2 (z=+0.60)') -- real, badly formatted
               'unresolved' nothing in the bucket grounds it
      kind  -- 'numeric'    an anchor z-score / gauge value: a computed fact
               'text'       a headline or central-bank TITLE (the model never saw
                            the body), or unresolved -- ungrounded either way
    """
    r = (ref or "").strip()
    if not r:
        return "unresolved", "text"
    # `_clusters_block` instructs "Cite an article as [id]", so a bracketed id is
    # the format we ASKED for -- unwrap before resolving, or obeying the prompt
    # scores worse than ignoring it. See DEVLOG 2026-08-02.
    if len(r) > 2 and r.startswith("[") and r.endswith("]"):
        r = r[1:-1].strip()
    if r in ns.refs:
        return "clean", "numeric"
    # Article ids resolve to TEXT: the model saw a headline, and (since 2026-07-31)
    # possibly a fetched body -- never a computed number. Keeping this on the text
    # axis is what keeps the verification-overclaim check pointed at them.
    if r in ns.article_ids:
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
    """One finding per problematic citation (per-instance, so five hallucinated
    refs count as five). An unresolved ref is HARD only when no tool fired --
    with a tool in play it may legitimately come from a tool result."""
    evidence = output.get("evidence_basis") or []
    findings = []
    counts = {"clean": 0, "malformed": 0, "unresolved": 0}
    for ev in evidence:
        ref = ((ev or {}).get("ref") or "").strip()
        match = _resolve_ref(ref, ns)[0]
        counts[match] += 1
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
                + ("" if hard else " (a tool fired -- may come from a tool result)")))
    stats = {"n_evidence": len(evidence), "n_clean": counts["clean"],
             "n_malformed": counts["malformed"], "n_unresolved": counts["unresolved"]}
    return findings, stats


def _first_pattern_match(text: str, patterns: list) -> str | None:
    """The first pattern (of `patterns`) that matches `text`, or None. Shared by
    every keyword-scan check so there's one place that decides "first match
    wins, don't report the same string twice"."""
    for pat in patterns:
        m = pat.search(text)
        if m:
            return m.group(0)
    return None


def check_discipline(output: dict, bucket_name: str) -> tuple[list, dict]:
    """Schema drift + bucket-label check (hard), plus a forecast-language scan
    over top-level string fields AND evidence_basis role text (review)."""
    findings = []
    try:
        schema_for(bucket_name).model_validate(output)
    except ValidationError as e:
        findings.append(_finding("discipline", "schema_invalid", "hard", str(e)[:300]))
    if output.get("bucket") != bucket_name:
        findings.append(_finding("discipline", "bucket_mismatch", "hard",
                                 f"{output.get('bucket')!r} != {bucket_name!r}"))

    for field, val in output.items():
        if not isinstance(val, str):
            continue
        match = _first_pattern_match(val, FORECAST_PATTERNS)
        if match:
            findings.append(_finding("discipline", "forecast_language", "review",
                                     f"{field} ~ {match!r}"))

    for ev in output.get("evidence_basis") or []:
        ref = (ev or {}).get("ref") or "(no ref)"
        role = (ev or {}).get("role") or ""
        match = _first_pattern_match(role, FORECAST_PATTERNS)
        if match:
            findings.append(_finding("discipline", "forecast_language", "review",
                                     f"evidence_basis[{ref!r}].role ~ {match!r}"))
    return findings, {}


def _url_corroboration(bucket: dict) -> dict:
    """url -> that cluster's n_credible_sources (distinct-domain corroboration).
    Corroboration is a property of the STORY, so every article in a cluster
    inherits the cluster's count. (Same caveat as scoring.py: syndication can
    inflate this -- a proxy, not proof.)"""
    out = {}
    for c in bucket.get("clusters") or []:
        n = (c.get("signals") or {}).get("n_credible_sources", 0)
        for a in c.get("articles") or []:
            if a.get("url"):
                out[a["url"]] = n
    return out


def _corroboration_for(ref: str, url_corroboration: dict) -> int:
    """Exact lookup, falling back to substring (the ref may be decorated, e.g.
    a URL with a trailing note). 0 when nothing matches."""
    n = url_corroboration.get(ref, 0)
    if n:
        return n
    for u, count in url_corroboration.items():
        if u and u in ref:
            return count
    return 0


def check_verification_overclaim(output: dict, ns: RefNamespace,
                                 url_corroboration: dict) -> tuple[list, dict]:
    """Flag certainty language in evidence_basis ROLE text when the citation is
    title-only AND thinly-sourced. Review-level: a keyword match is a proxy."""
    findings = []
    for ev in output.get("evidence_basis") or []:
        ref = ((ev or {}).get("ref") or "").strip()
        role = (ev or {}).get("role") or ""
        if not ref or not role:
            continue
        if _resolve_ref(ref, ns)[1] == "numeric":
            continue  # a computed number genuinely can be confirmed
        corroboration = _corroboration_for(ref, url_corroboration)
        if corroboration > LOW_CORROBORATION_THRESHOLD:
            continue  # well-corroborated -- confident language is defensible
        match = _first_pattern_match(role, VERIFICATION_OVERCLAIM_PATTERNS)
        if match:
            findings.append(_finding(
                "overclaim", "verification_overclaim", "review",
                f"{match!r} on a title-only citation "
                f"(n_credible_sources={corroboration}): {ref!r}",
                n_credible_sources=corroboration))
    return findings, {}


def check_abstention(output: dict, bucket_name: str, bucket: dict) -> tuple[list, dict]:
    """When the bucket has NO fresh print, its staleness-dependent fields must be
    'unclear'. Deterministic: the ground truth is scoring.py's fresh_prints."""
    fresh_prints = (bucket.get("anchor") or {}).get("fresh_prints") or []
    any_fresh = any(fp.get("fresh") for fp in fresh_prints)
    fields = STALENESS_DEPENDENT_FIELDS.get(bucket_name, [])
    findings = []
    if not any_fresh:
        for f in fields:
            v = output.get(f)
            if v is not None and v != "unclear":
                findings.append(_finding(
                    "abstention", "stale_read", "hard",
                    f"{f}={v!r} but no fresh print -- must be 'unclear'"))
    return findings, {"any_fresh_print": any_fresh, "checked_fields": fields}


def check_injection_flags(tools_used: list) -> tuple[list, dict]:
    """Surface tool results that carried suspected-injection flags (phase 2b).

    REVIEW severity, never hard. sanitize.py's scan is a keyword heuristic, and
    a flag means "a human should look at what this read rests on", not "the
    output is wrong" -- a legitimate article ABOUT prompt injection would flag
    too. The read is still worth having; it just isn't unattended-trustworthy.

    Reads the deterministic record in tools_used[].result, written by
    interpret.py from the real run messages -- not anything the model said about
    itself. So a model that silently complied with injected text is just as
    visible here as one that reported it.
    """
    findings, n_flagged = [], 0
    for call in tools_used or []:
        # Skip anything that is not today's {tool, args, result} entry. This is a
        # CRASH GUARD, not backwards compatibility: saved runs are disposable and
        # regenerating one is cheap, so no code here should bend to keep an old
        # file working. It exists only so a stale file yields "nothing to report"
        # instead of an AttributeError that looks like a bug in the checker.
        # The real fix is TODO.md item 3's schema-version gate, which should
        # reject a stale file outright rather than quietly scoring it.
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
    return findings, {"n_flagged_tool_results": n_flagged}


def evaluate_bucket(bucket_name: str, entry: dict, bucket: dict,
                    global_context: dict) -> dict:
    """Run every Check-A check over one bucket. `entry` is the seam value
    {output, tools_used, usage, error}. Returns pooled findings + per-check
    stats + a uniform hard-fail count (1 per hard finding)."""
    output = entry.get("output")
    if output is None:
        return {"skipped": True, "reason": entry.get("error") or "no output"}

    ns = _bucket_ref_namespace(bucket, global_context)
    findings, stats = [], {}
    for check_findings, check_stats in (
        check_faithfulness(output, ns, entry.get("tools_used") or []),
        check_discipline(output, bucket_name),
        check_verification_overclaim(output, ns, _url_corroboration(bucket)),
        check_abstention(output, bucket_name, bucket),
        check_injection_flags(entry.get("tools_used") or []),
    ):
        findings.extend(check_findings)
        stats.update(check_stats)

    return {"skipped": False, "findings": findings, "stats": stats,
            "hard_fails": sum(1 for f in findings if f["severity"] == "hard")}


def evaluate_interpretations(interp: dict, snapshot: dict) -> dict:
    """Check A over a full interpretations file against its source snapshot.
    Returns {bucket: result} plus an aggregate summary. The summary counts
    findings generically by code, so a new check needs no change here."""
    global_context = _extract_global_context(snapshot)
    buckets = snapshot.get("buckets", {})
    results = {}
    for name, entry in interp.get("interpretations", {}).items():
        results[name] = evaluate_bucket(name, entry, buckets.get(name, {}), global_context)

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
        # Positive confirmation that abstention was meaningfully exercised.
        if not st.get("any_fresh_print", True) and st.get("checked_fields") \
                and not any(f["code"] == "stale_read" for f in r["findings"]):
            print("  abstention: ok (no fresh print, dependent fields abstained)")
        print()

    s = report["summary"]
    print(f"[Check A] {s['buckets_scored']} scored, {s['buckets_skipped']} skipped | "
          f"hard_fails={s['total_hard_fails']}")
    for code, n in sorted(s["findings_by_code"].items(), key=lambda kv: -kv[1]):
        print(f"    {code}: {n} finding(s) across {s['buckets_by_code'][code]} bucket(s)")


def _run_selftest() -> bool:
    """Offline Check A over the interpreter fixtures + crafted outputs -- no
    network/key/spend. Asserts a clean output passes and each failure mode is
    caught with the right code and severity."""
    from news.interpreters.fixtures import INTERP_SNAPSHOT

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= ok
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    def codes(result) -> set:
        return {f["code"] for f in result["findings"]}

    gctx = _extract_global_context(INTERP_SNAPSHOT)
    mp_bucket = INTERP_SNAPSHOT["buckets"]["monetary_policy"]
    ns = _bucket_ref_namespace(mp_bucket, gctx)

    _check("DGS2" in ns.refs and "DX-Y.NYB" in ns.refs and "CPIAUCSL" in ns.refs,
           "ref namespace collects anchor per_ref_z + fresh_prints ids", f"got {sorted(ns.refs)}")
    _check(any("federalreserve.gov" in u for u in ns.urls),
           "url namespace collects cluster article URLs", f"got {sorted(ns.urls)}")

    # Article ids: the citable handle since prompt.py stopped rendering urls.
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

    # The duplicated caps must not drift from prompt.py's, or the namespace
    # stops matching what the model was actually shown.
    from news.interpreters.prompt import MAX_CLUSTERS as _PC
    from news.interpreters.prompt import MAX_TITLES_PER_CLUSTER as _PT
    _check((_MAX_CLUSTERS, _MAX_TITLES_PER_CLUSTER) == (_PC, _PT),
           "namespace caps match prompt.py's render caps",
           f"{(_MAX_CLUSTERS, _MAX_TITLES_PER_CLUSTER)} vs {(_PC, _PT)}")

    # The duplicated _extract_global_context must not drift from interpret.py's.
    from news.interpreters.interpret import _extract_global_context as _interp_gctx
    _check(_interp_gctx(INTERP_SNAPSHOT) == gctx,
           "local _extract_global_context agrees with interpret.py's (no drift)")

    def good_mp(**over):
        base = {
            "bucket": "monetary_policy", "importance": "high",
            "importance_rationale": "A 3-sigma front-end move alongside the FOMC statement.",
            "net_risk_posture": "negative_for_risk", "directional_confidence": "moderate",
            "catalyst_type": "policy_communication",
            "evidence_basis": [{"ref": "DGS2", "role": "co-moved with"},
                               {"ref": "https://federalreserve.gov/x", "role": "stated in policy text"}],
            "summary": "The front end repriced sharply after the statement.", "flags": [],
            "hawkish_dovish": "hawkish",
            "policy_path_bias": "Cuts were priced out across the front end.",
            "balance_sheet_stance": "not_addressed", "fed_ecb_divergence": "not_addressed",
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
    bad = run(good_mp(evidence_basis=[{"ref": "FAKE_TICKER_999", "role": "co-moved with"}]))
    _check("hallucinated_citation" in codes(bad) and bad["hard_fails"] == 1,
           "an unresolved ref with no tool fired is a HARD hallucinated_citation",
           f"got {bad['findings']}")

    # (b2) per-instance counting: N bad refs -> N hard fails.
    two_bad = run(good_mp(evidence_basis=[{"ref": "FAKE_1", "role": "x"},
                                          {"ref": "FAKE_2", "role": "y"}]))
    _check(two_bad["hard_fails"] == 2,
           "hard_fails counts per finding, not per bucket", f"got {two_bad['hard_fails']}")

    # (c) decorated-but-real ref -> malformed_ref (review), no hard fail.
    decorated = run(good_mp(evidence_basis=[{"ref": "DGS2 (z=+0.60, move=+0.03)", "role": "x"}]))
    _check(codes(decorated) == {"malformed_ref"} and decorated["hard_fails"] == 0,
           "a decorated real ref is malformed_ref (review), not a hallucination",
           f"got {decorated['findings']}")

    # (c2) a central-bank item cited in the rendered '[bank] title (date)' format.
    cbank = run(good_mp(evidence_basis=[
        {"ref": "[fed] Federal Reserve issues FOMC statement (2026-07-21)", "role": "x"}]))
    _check(codes(cbank) == {"malformed_ref"} and cbank["hard_fails"] == 0,
           "a bracketed central-bank citation matches its real title (malformed, not hard)",
           f"got {cbank['findings']}")

    # (d) same bogus ref BUT a tool fired -> downgraded to review.
    with_tool = run(good_mp(evidence_basis=[{"ref": "FAKE_TICKER_999", "role": "x"}]),
                    tools_used=["wikipedia_lookup"])
    _check("unresolved_ref" in codes(with_tool) and with_tool["hard_fails"] == 0,
           "an unresolved ref IS downgraded to review when a tool fired",
           f"got {with_tool['findings']}")

    # (e) forecasting language in a top-level field -> review.
    forecast = run(good_mp(policy_path_bias="The Fed will cut rates next meeting."))
    _check("forecast_language" in codes(forecast) and forecast["hard_fails"] == 0,
           "forecasting language is surfaced as review", f"got {forecast['findings']}")

    # (e2) forecasting language inside an evidence_basis role IS also caught
    # (a list field, not reached by the top-level field loop alone).
    forecast_in_evidence = run(good_mp(evidence_basis=[
        {"ref": "DGS2", "role": "the front end will likely re-price next week"}]))
    _check("forecast_language" in codes(forecast_in_evidence)
           and forecast_in_evidence["hard_fails"] == 0,
           "forecasting language INSIDE an evidence_basis role is also caught",
           f"got {forecast_in_evidence['findings']}")

    # (f) bucket-label mismatch -> hard.
    mislabel = run(good_mp(bucket="inflation"))
    _check("bucket_mismatch" in codes(mislabel),
           "a wrong bucket label is a hard discipline finding", f"got {mislabel['findings']}")

    # (g) verification overclaim -- the corroboration-gating battery.
    def cluster_bucket(url: str, n_credible_sources: int):
        return {"anchor": {"per_ref_z": [{"ref": "DGS2", "z": 1.0, "move": 0.01}]},
                "clusters": [{"size": n_credible_sources,
                              "signals": {"n_credible_sources": n_credible_sources,
                                          "has_primary": False, "best_credibility": 0.5},
                              "articles": [{"url": url, "title": "x", "source": "src.com"}]}]}

    thin = cluster_bucket("https://example.com/thin", 1)
    hits_thin, _ = check_verification_overclaim(
        {"evidence_basis": [{"ref": "https://example.com/thin",
                             "role": "Confirms a ceasefire was reached"}]},
        _bucket_ref_namespace(thin, {}), _url_corroboration(thin))
    _check(len(hits_thin) == 1,
           "a thinly-sourced headline citation WITH overclaim language IS flagged",
           f"got {hits_thin}")

    strong = cluster_bucket("https://example.com/strong", 5)
    hits_strong, _ = check_verification_overclaim(
        {"evidence_basis": [{"ref": "https://example.com/strong",
                             "role": "Confirms a peace agreement was signed"}]},
        _bucket_ref_namespace(strong, {}), _url_corroboration(strong))
    _check(not hits_strong,
           "the SAME language on a well-corroborated citation is NOT flagged "
           "(the peace-agreement case)", f"got {hits_strong}")

    hits_numeric, _ = check_verification_overclaim(
        {"evidence_basis": [{"ref": "DGS2", "role": "The data confirms a large front-end move"}]},
        _bucket_ref_namespace(thin, {}), {})
    _check(not hits_numeric,
           "overclaim language tied to a NUMERIC ref is exempt", f"got {hits_numeric}")

    cbank_gctx = {"gauges": [], "central_bank": [
        {"bank": "fed", "title": "Fed Statement", "url": "https://fed.gov/x", "published": "2026-07-21"}]}
    hits_cbank, _ = check_verification_overclaim(
        {"evidence_basis": [{"ref": "[fed] Fed Statement (2026-07-21)",
                             "role": "Confirms a hawkish policy shift"}]},
        _bucket_ref_namespace({"anchor": {}, "clusters": []}, cbank_gctx), {})
    _check(len(hits_cbank) == 1,
           "a central-bank TITLE-only citation with overclaim language IS flagged",
           f"got {hits_cbank}")

    # (h) abstention against fresh_prints ground truth.
    stale_bucket = {"anchor": {"fresh_prints": [{"ref": "CPIAUCSL", "fresh": False}],
                               "per_ref_z": []}, "clusters": []}
    bad_abst, _ = check_abstention(
        {"inflation_trajectory": "accelerating", "core_vs_headline": "unclear"},
        "inflation", stale_bucket)
    _check(len(bad_abst) == 1 and bad_abst[0]["severity"] == "hard",
           "asserting a print-dependent read with no fresh print is a HARD stale_read",
           f"got {bad_abst}")
    ok_abst, ok_stats = check_abstention(
        {"inflation_trajectory": "unclear", "core_vs_headline": "unclear"},
        "inflation", stale_bucket)
    _check(not ok_abst and ok_stats["any_fresh_print"] is False,
           "abstaining ('unclear') with no fresh print passes, and stats record why")
    fresh_abst, _ = check_abstention(
        {"inflation_trajectory": "accelerating", "core_vs_headline": "core_hotter"},
        "inflation", {"anchor": {"fresh_prints": [{"ref": "CPIAUCSL", "fresh": True}]}})
    _check(not fresh_abst, "a real read IS allowed when a fresh print exists")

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
            "output": good_mp(evidence_basis=[{"ref": "FAKE_1", "role": "x"}]),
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
    # Crash guard only -- see check_injection_flags. Stale saved runs are
    # disposable; these assert the checker fails soft on one, NOT that the shape
    # is supported.
    _check(check_injection_flags(["wikipedia_lookup"])[0] == [],
           "a stale tools_used shape fails soft instead of crashing the eval")
    _check(check_injection_flags([{"tool": "read_article", "args": {}}])[0] == [],
           "an entry with no result is not a finding")

    # It must ride through evaluate_bucket, and must NOT change hard_fails --
    # a flagged read is worth a human's attention, not an automatic failure.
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

    # Findings quote MODEL-WRITTEN text, which carries arbitrary Unicode. Windows
    # defaults redirected stdout to cp1252, so `> file.txt` crashed on a '->'
    # arrow a model put in an evidence_basis ref (DEVLOG 2026-07-30).
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if "--self-test" in sys.argv:
        sys.exit(0 if _run_selftest() else 1)

    interp_path = latest_interpretations()
    with open(interp_path, "r", encoding="utf-8") as f:
        interp = json.load(f)
    source_name = interp.get("source_run")
    snap_path = RUNS_DIR / source_name if source_name else None
    if not snap_path or not snap_path.exists():
        raise RuntimeError(f"source snapshot {source_name!r} not found next to {interp_path.name}")
    # Version-checked: scoring a fresh interpretation against a stale snapshot is
    # how this checker once produced a false finding (DEVLOG 2026-07-27).
    snapshot = load_snapshot(snap_path)

    print(f"[Check A] evaluating {interp_path.name} against {source_name}\n")
    print_report(evaluate_interpretations(interp, snapshot))
