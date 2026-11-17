"""The read API: current reads, a theme's history, who cited what, dispositions.

`unchanged` IS DERIVED HERE, NEVER STORED. `material_key` is computed from a read
alone; this module compares it to the previous read of the same theme with
`LAG() OVER (PARTITION BY product, theme ORDER BY edition_as_of)`. Two
consequences: nothing derived is ever mutated, and ingesting an old edition after
a newer one is automatically correct rather than silently producing a wrong
status.

THE SEQUENCE IS ORDERED ON THE EDITION'S `as_of`, NEVER ON `read_events.as_of`.
The latter is written from the former for every read in an edition, so it is a
denormalised copy with nothing constraining the two to agree -- and ordering the
one derivation this module exists for on an unpinned duplicate is how a backfill
or a corrected re-ingest would silently walk a different clock. The join to
`editions` was already here, so the authoritative value costs nothing. The column
still exists and is now carried by nobody; `__main__` asserts the two cannot
diverge. Dropping it is NOT the fix -- that needs `ALTER TABLE ... DROP COLUMN`,
which `store.mutation_offenders` forbids by design, so satisfying the audit
literally would mean weakening the append-only guard to delete a redundancy.
DEVLOG 2026-09-26.

NO THEME PROMPT READS FROM HERE. A desk shown its own prior read stops reading
this week's evidence and starts deciding whether to overturn a previous call --
the information cascade the base tier's independence exists to prevent, extended
across time instead of across desks. It would also destroy the drift detector: a
read correlated with last week's can no longer distinguish a stable economy from
a stubborn model. The week-over-week comparison happens HERE, after the read, and
the render displays it.
"""

import sqlite3

from news.interpreters.paths import PRODUCT

from news.record.store import utc_now

# One shared spine. The quarantine filter is applied BEFORE the window, so the
# prior a status is compared against is a read the same caller can see -- an
# audit view walks the full sequence, the default view walks the trusted one.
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
    """The newest edition's reads, each carrying its derived `record_status`.

    Quarantined reads are absent by DEFAULT and present for audit -- the one
    difference between the two readers, which is how FLAG-NEVER-DROP and a
    human-facing render coexist.
    """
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
    """Every recorded read of one theme, oldest first. The question the shape
    exists for: has this state actually moved, or has it read the same for
    months?"""
    return conn.execute(
        _SCORED + "SELECT * FROM scored WHERE theme = ? ORDER BY as_of, edition_id",
        (product, int(include_quarantined), theme)).fetchall()


def reads_citing(conn: sqlite3.Connection, ref: str,
                 product: str = PRODUCT) -> list[sqlite3.Row]:
    """Which reads have ever leaned on this ref — the accountability query, and
    what you need the moment a published estimate is revised."""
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
    """Confirms against reverts. A MECHANISM USED ASYMMETRICALLY IS VISIBLE IN
    THE RECORD IT KEEPS -- the third structural guard against quietly retiring
    the reads that turned out embarrassing, and the reason this appears in the
    CLI's `show` output rather than only being available.

    Scoped by product like every other query here: two products' rates summed
    into one figure would hide exactly the asymmetry this is watching for."""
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
    """Append a disposition. A revert NEVER edits or hides the original; the read
    keeps its text, evidence and date permanently.

    An empty reason is refused by the CHECK constraint in the schema, not here --
    so a second caller cannot bypass it.
    """
    with conn:
        cursor = conn.execute(
            "INSERT INTO dispositions (event_id, kind, reason, at, actor) "
            "VALUES (?, ?, ?, ?, ?)", (event_id, kind, reason, utc_now(), actor))
    return cursor.lastrowid


def find_event(conn: sqlite3.Connection, theme: str, product: str = PRODUCT,
               source_run: str | None = None) -> sqlite3.Row | None:
    """One read, by theme and edition. Defaults to the newest edition holding
    that theme, which is what a human confirming or reverting means."""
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
    """Every read whose `as_of` disagrees with its own edition's.

    `ingest` writes the edition's `as_of` onto every read in it, so this is
    always empty and is asserted so in `__main__`. It exists because the column
    is a denormalised copy that no constraint pins: SQLite cannot express a
    cross-table CHECK, and a trigger would be a mutation path in an append-only
    store. So the invariant is checked rather than enforced, which is the same
    posture as the two source guards in `store.py`.

    Nothing derived reads the copy any more (see this module's docstring), so a
    divergence is no longer a wrong `unchanged` -- it is a sign that some writer
    other than `ingest_file` has appeared.
    """
    return conn.execute(
        "SELECT e.event_id, e.theme, e.as_of AS read_as_of, d.as_of AS edition_as_of "
        "  FROM read_events e JOIN editions d ON d.edition_id = e.edition_id "
        " WHERE e.as_of <> d.as_of "
        " ORDER BY e.event_id").fetchall()
