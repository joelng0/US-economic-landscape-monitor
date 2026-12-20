"""Queries over the Record: current reads, a theme's history, citations,
dispositions.

`unchanged` is derived here, never stored: each read's `material_key` is compared
with the previous read of the same theme via LAG(), ordered on the EDITION's
`as_of` (not the copy on `read_events`; DEVLOG 2026-09-26). So an old edition
ingested late is still placed correctly.

No theme prompt reads from here: a desk shown last week's read would anchor on it.
"""

import sqlite3

from news.interpreters.paths import PRODUCT

from news.record.store import utc_now

# Quarantine is filtered BEFORE the window, so each read is compared with a prior
# the same caller can see.
_SCORED = """
WITH ev AS (
    SELECT e.*, d.product, d.source_run, d.as_of AS edition_as_of
      FROM read_events e
      JOIN editions d ON d.edition_id = e.edition_id
     WHERE d.product = ?
       AND (? = 1
            OR e.quarantined = 0
            OR EXISTS (SELECT 1 FROM dispositions p
                        WHERE p.event_id = e.event_id
                          AND p.kind = 'review_cleared'))
),
seq AS (
    SELECT ev.*,
           LAG(material_key) OVER (PARTITION BY product, theme
                           ORDER BY edition_as_of, edition_id) AS prior_key,
           LAG(edition_as_of) OVER (PARTITION BY product, theme
                           ORDER BY edition_as_of, edition_id) AS prior_as_of
      FROM ev
),
scored AS (
    SELECT seq.*,
           CASE WHEN prior_key IS NOT NULL AND prior_key = material_key
                THEN 'unchanged' ELSE model_status END AS record_status
      FROM seq
)
"""


def latest_edition(conn: sqlite3.Connection, product: str = PRODUCT) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM editions WHERE product = ? "
        "ORDER BY as_of DESC, edition_id DESC LIMIT 1", (product,)).fetchone()


def editions(conn: sqlite3.Connection, product: str = PRODUCT) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM editions WHERE product = ? ORDER BY as_of, edition_id",
        (product,)).fetchall()


def current_reads(conn: sqlite3.Connection, product: str = PRODUCT, *,
                  include_quarantined: bool = False) -> list[sqlite3.Row]:
    """The newest edition's reads with their derived `record_status`.
    Quarantined reads appear only with `include_quarantined`."""
    return conn.execute(
        _SCORED + """
        SELECT * FROM scored
         WHERE edition_id = (SELECT edition_id FROM editions
                              WHERE product = ?
                              ORDER BY as_of DESC, edition_id DESC LIMIT 1)
         ORDER BY tier, theme
        """, (product, int(include_quarantined), product)).fetchall()


def theme_history(conn: sqlite3.Connection, theme: str, product: str = PRODUCT, *,
                  include_quarantined: bool = False) -> list[sqlite3.Row]:
    """Every recorded read of one theme, oldest first."""
    return conn.execute(
        _SCORED + "SELECT * FROM scored WHERE theme = ? ORDER BY as_of, edition_id",
        (product, int(include_quarantined), theme)).fetchall()


def reads_citing(conn: sqlite3.Connection, ref: str,
                 product: str = PRODUCT) -> list[sqlite3.Row]:
    """Every read that cited this ref (e.g. when a published estimate is revised)."""
    return conn.execute(
        "SELECT e.event_id, e.theme, e.tier, e.as_of, e.model_status, "
        "       v.role, v.url, v.title, d.source_run "
        "  FROM read_evidence v "
        "  JOIN read_events e ON e.event_id = v.event_id "
        "  JOIN editions d ON d.edition_id = e.edition_id "
        " WHERE v.ref = ? AND d.product = ? "
        " ORDER BY e.as_of DESC, e.theme", (ref, product)).fetchall()


def states_for(conn: sqlite3.Connection, event_id: int) -> dict[str, str]:
    rows = conn.execute(
        "SELECT name, slot FROM read_states WHERE event_id = ? ORDER BY name",
        (event_id,)).fetchall()
    return {r["name"]: r["slot"] for r in rows}


def evidence_for(conn: sqlite3.Connection, event_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT ref, role, url, title FROM read_evidence WHERE event_id = ? "
        "ORDER BY rowid", (event_id,)).fetchall()


def flags_for(conn: sqlite3.Connection, event_id: int) -> dict[str, list[str]]:
    rows = conn.execute(
        "SELECT kind, flag FROM read_flags WHERE event_id = ? ORDER BY kind, flag",
        (event_id,)).fetchall()
    out: dict[str, list[str]] = {"model": [], "pipeline": []}
    for row in rows:
        out[row["kind"]].append(row["flag"])
    return out


def dispositions_for(conn: sqlite3.Connection, event_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM dispositions WHERE event_id = ? ORDER BY at, disposition_id",
        (event_id,)).fetchall()


def disposition_rates(conn: sqlite3.Connection,
                      product: str = PRODUCT) -> dict[str, int]:
    """Confirms vs reverts, per product, so selective reverting shows up."""
    rows = conn.execute(
        "SELECT d.kind, COUNT(*) AS n FROM dispositions d "
        "  JOIN read_events e ON e.event_id = d.event_id "
        "  JOIN editions ed ON ed.edition_id = e.edition_id "
        " WHERE ed.product = ? GROUP BY d.kind", (product,)).fetchall()
    counts = {"confirm": 0, "revert": 0, "review_cleared": 0}
    for row in rows:
        counts[row["kind"]] = row["n"]
    return counts


def add_disposition(conn: sqlite3.Connection, event_id: int, kind: str,
                    reason: str, actor: str) -> int:
    """Append a disposition. A revert never edits or hides the original read.
    The schema refuses an empty reason."""
    with conn:
        cursor = conn.execute(
            "INSERT INTO dispositions (event_id, kind, reason, at, actor) "
            "VALUES (?, ?, ?, ?, ?)", (event_id, kind, reason, utc_now(), actor))
    return cursor.lastrowid


def find_event(conn: sqlite3.Connection, theme: str, product: str = PRODUCT,
               source_run: str | None = None) -> sqlite3.Row | None:
    """One read by theme and edition (default: the newest)."""
    if source_run:
        return conn.execute(
            "SELECT e.* FROM read_events e JOIN editions d "
            "  ON d.edition_id = e.edition_id "
            " WHERE d.product = ? AND d.source_run = ? AND e.theme = ?",
            (product, source_run, theme)).fetchone()
    return conn.execute(
        "SELECT e.* FROM read_events e JOIN editions d "
        "  ON d.edition_id = e.edition_id "
        " WHERE d.product = ? AND e.theme = ? "
        " ORDER BY e.as_of DESC, e.edition_id DESC LIMIT 1",
        (product, theme)).fetchone()


def as_of_divergences(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Reads whose `as_of` disagrees with their edition's. Should always be
    empty; a hit means something other than `ingest_file` wrote to the Record."""
    return conn.execute(
        "SELECT e.event_id, e.theme, e.as_of AS read_as_of, d.as_of AS edition_as_of "
        "  FROM read_events e JOIN editions d ON d.edition_id = e.edition_id "
        " WHERE e.as_of <> d.as_of "
        " ORDER BY e.event_id").fetchall()
