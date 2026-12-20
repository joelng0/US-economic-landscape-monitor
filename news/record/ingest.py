"""Writes one interpretations file into the Record: materiality, quarantine,
idempotence.

Only judgments are stored. Regenerable data (measure history, article bodies)
stays in the snapshot and caches; cited articles keep url + title so the
citation stays meaningful.
"""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from news.interpreters.paths import PRODUCT, load_interpretations

from news.record.store import utc_now

# InterpreterOutput's own fields; anything else is a per-theme state slot.
# Copied, not imported (stdlib only); the self-test checks they match.
BASE_OUTPUT_FIELDS = frozenset({
    "theme", "evidence", "status", "persistence", "measure_breadth",
    "growth_impulse", "inflation_impulse", "importance",
    "importance_rationale", "read", "flags", "plain_summary",
})

# What counts as a changed read, plus every state slot except
# `rstar_sensitivity`. `persistence` and `rstar_sensitivity` are too unstable on
# identical input (DEVLOG 2026-08-30, 2026-11-17); breadth and prose move weekly.
MATERIAL_FIELDS = ("status", "growth_impulse", "inflation_impulse", "importance")
IMMATERIAL_STATES = frozenset({"rstar_sensitivity"})

# Provisional until a person confirms it. Set by interpreters/run.py.
PROVISIONAL_FLAGS = frozenset({"revision_sensitive", "stale_print"})

# Quarantined reads are still stored, but hidden by default. `prompt_flagged` is
# not here: only a flag on text the desk actually read (a tool result) quarantines.
QUARANTINE_FLAGS = frozenset({"injection_flagged"})


@dataclass
class IngestResult:
    path: Path
    product: str
    source_run: str = ""
    as_of: str = ""
    edition_id: int | None = None
    already_present: bool = False
    events: int = 0
    provisional: int = 0
    quarantined: int = 0
    # Desks that errored, reported rather than silently missing.
    skipped: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.already_present:
            return (f"{self.source_run}: already recorded as edition "
                    f"{self.edition_id} -- no-op")
        parts = [f"{self.source_run}: edition {self.edition_id}, "
                 f"{self.events} reads"]
        if self.provisional:
            parts.append(f"{self.provisional} provisional")
        if self.quarantined:
            parts.append(f"{self.quarantined} QUARANTINED")
        if self.skipped:
            parts.append(f"{len(self.skipped)} skipped (no read)")
        return ", ".join(parts)


def state_names(output: dict) -> list[str]:
    """The per-theme state slots in an output, sorted for a stable digest."""
    return sorted(set(output) - BASE_OUTPUT_FIELDS)


def material_key(output: dict) -> str:
    """Digest of the material fields of this read alone; `unchanged` is derived
    from it at query time."""
    payload = {f: output.get(f) for f in MATERIAL_FIELDS}
    payload["states"] = {n: output.get(n) for n in state_names(output)
                         if n not in IMMATERIAL_STATES}
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _load_theme_config() -> tuple[dict | None, str]:
    """(config, error), read once per ingest. Imported here to keep the package
    stdlib-only."""
    try:
        from news.processing.themes import load_themes
        return load_themes(), ""
    except Exception as exc:  # noqa: BLE001 - validation is a check, not a gate
        return None, f"themes.yaml unreadable ({type(exc).__name__}); slots unchecked"


def _slot_warnings(config: dict | None, theme: str, tier: str,
                   states: dict) -> list[str]:
    """Check theme, tier and slots against themes.yaml. Warns, never refuses."""
    if config is None:
        return []
    from news.processing.themes import TIERS

    spec, found_tier = None, None
    for candidate in TIERS:
        themes = config.get(candidate) or {}
        if theme in themes:
            spec, found_tier = themes[theme], candidate
            break
    if spec is None:
        return [f"{theme}: not a theme in themes.yaml -- history will be orphaned"]

    out = []
    if found_tier != tier:
        out.append(f"{theme}: recorded tier {tier!r}, themes.yaml says {found_tier!r}")
    allowed = {"state": set(spec.get("state_slots") or [])}
    for name, extra in (spec.get("extra_states") or {}).items():
        allowed[name] = set(extra.get("slots") or [])
    for name, slot in states.items():
        if name not in allowed:
            out.append(f"{theme}: state {name!r} is not declared in themes.yaml")
        elif slot not in allowed[name]:
            out.append(f"{theme}.{name}: slot {slot!r} is not in the frozen set")
    return out


def _insert_read(conn, edition_id: int, as_of: str, theme: str, unit: dict) -> dict:
    output = unit["output"]
    computed = unit.get("computed") or {}
    pipeline_flags = list(computed.get("pipeline_flags") or [])
    articles = computed.get("cited_articles") or {}
    states = {n: output.get(n) for n in state_names(output)}

    provisional = int(bool(PROVISIONAL_FLAGS & set(pipeline_flags)))
    quarantined = int(bool(QUARANTINE_FLAGS & set(pipeline_flags)))

    cursor = conn.execute(
        "INSERT INTO read_events ("
        "edition_id, theme, tier, as_of, data_as_of, model_status, material_key, "
        "persistence, measure_breadth, growth_impulse, inflation_impulse, "
        "importance, importance_rationale, read, provisional, quarantined, "
        "plain_summary) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (edition_id, theme, unit.get("tier") or "", as_of,
         computed.get("data_as_of"), output.get("status"), material_key(output),
         output.get("persistence"), output.get("measure_breadth"),
         output.get("growth_impulse"), output.get("inflation_impulse"),
         output.get("importance"), output.get("importance_rationale"),
         output.get("read"), provisional, quarantined,
         output.get("plain_summary")))
    event_id = cursor.lastrowid

    for name, slot in states.items():
        conn.execute("INSERT INTO read_states (event_id, name, slot) VALUES (?, ?, ?)",
                     (event_id, name, slot))

    # A model may cite the same ref twice.
    seen = set()
    for item in output.get("evidence") or []:
        ref, role = item.get("ref"), item.get("role")
        if (ref, role) in seen:
            continue
        seen.add((ref, role))
        article = articles.get(ref) or {}
        conn.execute(
            "INSERT INTO read_evidence (event_id, ref, role, url, title) "
            "VALUES (?, ?, ?, ?, ?)",
            (event_id, ref, role, article.get("url"), article.get("title")))

    for flag in dict.fromkeys(output.get("flags") or []):
        conn.execute("INSERT INTO read_flags (event_id, kind, flag) VALUES (?, ?, ?)",
                     (event_id, "model", flag))
    for flag in dict.fromkeys(pipeline_flags):
        conn.execute("INSERT INTO read_flags (event_id, kind, flag) VALUES (?, ?, ?)",
                     (event_id, "pipeline", flag))

    return {"event_id": event_id, "provisional": provisional,
            "quarantined": quarantined, "states": states,
            "tier": unit.get("tier") or ""}


def ingest_file(conn, path: Path, product: str = PRODUCT) -> IngestResult:
    """Record one interpretations file, in one transaction. Re-ingesting the
    same run is a no-op (UNIQUE in the schema)."""
    path = Path(path)
    doc = load_interpretations(path, product)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    source_run = doc.get("source_run") or path.name
    result = IngestResult(path=path, product=product, source_run=source_run,
                          as_of=doc.get("as_of") or "")

    existing = conn.execute(
        "SELECT edition_id FROM editions WHERE product = ? AND source_run = ?",
        (product, source_run)).fetchone()
    if existing:
        result.edition_id = existing["edition_id"]
        result.already_present = True
        return result

    config, config_error = _load_theme_config()
    if config_error:
        result.warnings.append(config_error)

    with conn:
        cursor = conn.execute(
            "INSERT INTO editions (product, source_run, as_of, "
            "interpretations_version, ingested_at, sha256) VALUES (?, ?, ?, ?, ?, ?)",
            (product, source_run, result.as_of,
             doc.get("interpretations_version"), utc_now(), digest))
        result.edition_id = cursor.lastrowid

        for theme, unit in (doc.get("interpretations") or {}).items():
            if not unit.get("output"):
                result.skipped.append((theme, unit.get("error") or "no output"))
                continue
            recorded = _insert_read(conn, result.edition_id, result.as_of,
                                    theme, unit)
            result.events += 1
            result.provisional += recorded["provisional"]
            result.quarantined += recorded["quarantined"]
            result.warnings.extend(
                _slot_warnings(config, theme, recorded["tier"], recorded["states"]))
    return result
