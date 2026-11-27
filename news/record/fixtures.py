"""Hand-built interpretation siblings with KNOWN material diffs.

Following `processing/fixtures.py`: build against small fixtures with known
ground truth first, then validate against real saved runs. These exist so the
`unchanged` derivation can be tested on differences chosen deliberately —
`measure_breadth` and `persistence` moving while the read holds, versus a state
actually changing — which no real pair of runs would hand us on demand.

Every theme, tier and slot here is real (`themes.yaml` v3), so ingesting a
fixture exercises the slot validation rather than routing around it. The
documents carry the current version and product stamps so they pass
`load_interpretations`, which is the door ingest must come through.
"""

import json
from pathlib import Path

from news.interpreters.paths import INTERPRETATIONS_VERSION, PRODUCT

_LEVEL = [{"ref": "UNRATE", "role": "level"}]


def read_unit(theme: str, state: str, *, tier: str = "base",
              status: str = "read", persistence: str = "persistent",
              measure_breadth: str = "broad",
              growth_impulse: str = "cant_tell",
              inflation_impulse: str = "cant_tell",
              importance: str = "moderate",
              evidence: list | None = None,
              flags: list | None = None,
              pipeline_flags: list | None = None,
              cited_articles: dict | None = None,
              data_as_of: str = "2026-08-21",
              extra_states: dict | None = None,
              plain_summary: str | None = None,
              error: str | None = None) -> dict:
    """One unit in the stage-3 seam shape: `{output, tools_used, usage, error,
    tier, computed}`."""
    output = {
        "theme": theme,
        "evidence": _LEVEL if evidence is None else evidence,
        "status": status,
        "persistence": persistence,
        "measure_breadth": measure_breadth,
        "growth_impulse": growth_impulse,
        "inflation_impulse": inflation_impulse,
        "importance": importance,
        "importance_rationale": f"fixture rationale for {theme}",
        "read": f"fixture read for {theme}.",
        "flags": flags or [],
        "state": state,
        **(extra_states or {}),
        "plain_summary": plain_summary or f"plain summary for {theme}.",
    }
    return {
        "output": None if error else output,
        "tools_used": [],
        "usage": {},
        "error": error,
        "tier": tier,
        "computed": {"data_as_of": data_as_of,
                     "pipeline_flags": pipeline_flags or [],
                     "cited_articles": cited_articles or {}},
    }


def document(source_run: str, as_of: str, units: dict) -> dict:
    return {
        "interpretations_version": INTERPRETATIONS_VERSION,
        "product": PRODUCT,
        "source_run": source_run,
        "as_of": as_of,
        "usage_total": {},
        "interpretations": units,
    }


def edition_one() -> dict:
    """Week one. `policy_stance` carries both of its states; `growth` carries a
    revision-sensitive flag, so it lands provisional."""
    return document("run_20260101T000000Z.json", "2026-01-01T00:00:00Z", {
        "growth": read_unit("growth", "around_trend", growth_impulse="negative",
                            importance="high",
                            pipeline_flags=["revision_sensitive"]),
        "policy_stance": read_unit(
            "policy_stance", "modestly_restrictive", importance="high",
            extra_states={"rstar_sensitivity": "sensitive_to_rstar"}),
        "trade_restriction": read_unit(
            "trade_restriction", "modest_restriction",
            extra_states={"announced_policy": "substantial_new"}),
    })


def edition_two() -> dict:
    """Week two, built to separate material from immaterial movement:

    * `growth` — `measure_breadth`, `persistence` and the plain wording move,
      nothing else.
      MUST derive `unchanged`; these are the two fields excluded on measured
      grounds, and including either would report a change most weeks.
    * `policy_stance` — `rstar_sensitivity` flips and nothing else. Also
      `unchanged`: 60% self-agreement on identical input (DEVLOG 08-30).
    * `trade_restriction` — the primary `state` moves. A real change.
    """
    return document("run_20260108T000000Z.json", "2026-01-08T00:00:00Z", {
        "growth": read_unit("growth", "around_trend", growth_impulse="negative",
                            importance="high", persistence="building",
                            measure_breadth="mixed",
                            pipeline_flags=["revision_sensitive"],
                            plain_summary="Reworded: growth is normal."),
        "policy_stance": read_unit(
            "policy_stance", "modestly_restrictive", importance="high",
            extra_states={"rstar_sensitivity": "robust_to_rstar"}),
        "trade_restriction": read_unit(
            "trade_restriction", "substantial_restriction",
            extra_states={"announced_policy": "substantial_new"}),
    })


def edition_prompt_flagged() -> dict:
    """A read whose PROMPT carried flagged text -- stored and surfaced, not
    quarantined."""
    return document("run_20260122T000000Z.json", "2026-01-22T00:00:00Z", {
        "growth": read_unit("growth", "below_trend", growth_impulse="negative",
                            importance="high", pipeline_flags=["prompt_flagged"]),
    })


def edition_flagged() -> dict:
    """One injection-flagged read beside a clean one — the quarantine case."""
    return document("run_20260115T000000Z.json", "2026-01-15T00:00:00Z", {
        "growth": read_unit("growth", "below_trend", growth_impulse="negative",
                            importance="high",
                            pipeline_flags=["injection_flagged"],
                            cited_articles={"3.2": {"url": "https://example.invalid/a",
                                                    "title": "A cited story"}},
                            evidence=[{"ref": "UNRATE", "role": "level"},
                                      {"ref": "3.2", "role": "reported_in_news"}]),
        "policy_stance": read_unit(
            "policy_stance", "restrictive", importance="high",
            extra_states={"rstar_sensitivity": "sensitive_to_rstar"}),
    })


def write(doc: dict, directory: Path) -> Path:
    """Write a fixture where `ingest_file` can open it. The name matches the
    sibling convention, since ingest resolves nothing from it but a human
    reading a failure will."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    stem = Path(doc["source_run"]).stem
    path = directory / f"{stem}_interpretations.json"
    path.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return path
