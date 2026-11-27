"""Connection, schema, migrations and the source guards for the Record.

THE RECORD MIGRATES. There is no `SNAPSHOT_VERSION`-style rejection path for an
older file, because rejecting a record is data loss: a past version is migrated
forward and the migration is logged; only a FUTURE version is refused, since we
cannot know what it means.

EVERY GUARD LIVES IN THE SCHEMA, NOT IN THE CLI, so a second caller cannot route
around it — `UNIQUE(product, source_run)` makes double-ingest impossible rather
than discouraged, `CHECK(length(trim(reason)) > 0)` makes a reasonless revert a
database error, and `FOREIGN KEY` stops an evidence row pointing at no event.

Two source-level guards run in `__main__` for the rules SQLite cannot hold:

  * `string_sql_offenders` — no `execute` may take an f-string, `%` format or
    concatenated SQL. This store ingests model output and refs derived from
    untrusted article text, which is exactly where a hostile string comes from.
  * `mutation_offenders` — the package's own SQL contains no UPDATE or DELETE.
    Append-only is a property of the code, not an intention.
"""

import ast
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
RECORD_PATH = PROJECT_ROOT / "data" / "record.db"
PACKAGE_DIR = Path(__file__).resolve().parent

# Window functions (LAG) carry the `unchanged` derivation. 3.25 is where they
# landed; every supported CPython ships well past it, so this is a clear failure
# rather than a mystery about a status column that is always the model's.
MIN_SQLITE = (3, 25)

# Applied in order, inside one transaction, gated on `schema_meta.record_version`.
# NEVER a drop-and-recreate step. A new version APPENDS a tuple; it never edits
# an existing one, since an existing one has already run somewhere.
MIGRATIONS: list[tuple[int, list[str]]] = [
    (1, [
        """
        CREATE TABLE schema_meta (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE migrations (
            applied_version INTEGER NOT NULL,
            from_version    INTEGER NOT NULL,
            at              TEXT NOT NULL
        )
        """,
        # One row per interpretations sibling ingested. `sha256` is of the file
        # bytes, so an edition can be tied back to the exact artifact it came
        # from even after that disposable file is regenerated away.
        """
        CREATE TABLE editions (
            edition_id              INTEGER PRIMARY KEY,
            product                 TEXT NOT NULL,
            source_run              TEXT NOT NULL,
            as_of                   TEXT NOT NULL,
            interpretations_version INTEGER NOT NULL,
            ingested_at             TEXT NOT NULL,
            sha256                  TEXT NOT NULL,
            UNIQUE (product, source_run)
        )
        """,
        # One read is one parent row plus a few child rows. Prose is not the
        # difficulty -- `read` and `importance_rationale` are TEXT and hold any
        # length. The LISTS are: a read cites eight refs one week and five the
        # next.
        #
        # `material_key` and NOT a `record_status` column: the status is derived
        # in the query with LAG, so nothing stored is ever mutated and ingesting
        # an old edition after a newer one is automatically correct.
        """
        CREATE TABLE read_events (
            event_id             INTEGER PRIMARY KEY,
            edition_id           INTEGER NOT NULL REFERENCES editions(edition_id),
            theme                TEXT NOT NULL,
            tier                 TEXT NOT NULL,
            as_of                TEXT NOT NULL,
            data_as_of           TEXT,
            model_status         TEXT NOT NULL,
            material_key         TEXT NOT NULL,
            persistence          TEXT,
            measure_breadth      TEXT,
            growth_impulse       TEXT,
            inflation_impulse    TEXT,
            importance           TEXT,
            importance_rationale TEXT,
            read                 TEXT,
            provisional          INTEGER NOT NULL DEFAULT 0 CHECK (provisional IN (0, 1)),
            quarantined          INTEGER NOT NULL DEFAULT 0 CHECK (quarantined IN (0, 1)),
            UNIQUE (edition_id, theme)
        )
        """,
        # A table rather than columns because `extra_states` is per-theme
        # (`policy_stance.rstar_sensitivity`, `trade_restriction.announced_policy`)
        # -- a column per theme would make every new theme a migration.
        """
        CREATE TABLE read_states (
            event_id INTEGER NOT NULL REFERENCES read_events(event_id),
            name     TEXT NOT NULL,
            slot     TEXT NOT NULL,
            PRIMARY KEY (event_id, name)
        )
        """,
        # `url`/`title` are populated from `computed.cited_articles` for article
        # handles only. A bare `3.2` points at a different story next week, so
        # the resolution is what makes the citation durable. Bodies stay in the
        # article cache.
        """
        CREATE TABLE read_evidence (
            event_id INTEGER NOT NULL REFERENCES read_events(event_id),
            ref      TEXT NOT NULL,
            role     TEXT NOT NULL,
            url      TEXT,
            title    TEXT,
            PRIMARY KEY (event_id, ref, role)
        )
        """,
        """
        CREATE TABLE read_flags (
            event_id INTEGER NOT NULL REFERENCES read_events(event_id),
            kind     TEXT NOT NULL CHECK (kind IN ('model', 'pipeline')),
            flag     TEXT NOT NULL,
            PRIMARY KEY (event_id, kind, flag)
        )
        """,
        # A revert NEVER edits or hides the original -- it is a new row here, and
        # the read keeps its text, evidence and date permanently. `reason` is
        # NOT NULL and CHECKed non-empty in the SCHEMA so the constraint holds
        # for every caller, not just the CLI.
        """
        CREATE TABLE dispositions (
            disposition_id INTEGER PRIMARY KEY,
            event_id       INTEGER NOT NULL REFERENCES read_events(event_id),
            kind           TEXT NOT NULL CHECK (kind IN ('confirm', 'revert', 'review_cleared')),
            reason         TEXT NOT NULL CHECK (length(trim(reason)) > 0),
            at             TEXT NOT NULL,
            actor          TEXT NOT NULL
        )
        """,
        "CREATE INDEX idx_events_theme ON read_events (theme, as_of)",
        # The accountability query: which reads have ever leaned on `hlw_rstar`?
        "CREATE INDEX idx_evidence_ref ON read_evidence (ref)",
        "CREATE INDEX idx_dispositions_event ON dispositions (event_id)",
    ]),
    # The reader-facing restatement each desk writes last. Kept so the Record
    # holds what the human was TOLD, beside what the desk judged.
    (2, [
        "ALTER TABLE read_events ADD COLUMN plain_summary TEXT",
    ]),
]

RECORD_VERSION = MIGRATIONS[-1][0]


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path | str = RECORD_PATH) -> sqlite3.Connection:
    """A connection with foreign keys ON and rows addressable by name.

    `PRAGMA foreign_keys` is per-connection and OFF by default, so a schema-level
    FOREIGN KEY is inert without it -- the guard would exist in the DDL and not
    in the database.
    """
    if sqlite3.sqlite_version_info < MIN_SQLITE:
        raise RuntimeError(
            f"sqlite3 {sqlite3.sqlite_version} is too old for the Record; "
            f"window functions (>= {'.'.join(map(str, MIN_SQLITE))}) derive "
            f"`unchanged`.")
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def current_version(conn: sqlite3.Connection) -> int:
    """0 for a database with no schema at all -- the fresh-file case, which is
    migration 1's starting point rather than an error."""
    try:
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key = ?", ("record_version",)
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row["value"]) if row else 0


def migrate(conn: sqlite3.Connection) -> int:
    """Bring the record forward to `RECORD_VERSION`, returning the version it
    started at. Idempotent; the whole run is one transaction, so a killed
    migration leaves the version it started at rather than half a schema."""
    # Read off MIGRATIONS rather than the constant so the list is the single
    # source of truth -- and so the self-test can exercise a real forward step.
    target = MIGRATIONS[-1][0]
    started = current_version(conn)
    if started > target:
        raise RuntimeError(
            f"this record is version {started}, but this code knows {target}. "
            f"A record from the FUTURE is refused -- we cannot know what its rows "
            f"mean. Update the code; do not rebuild the file.")
    if started == target:
        return started

    # AN EXPLICIT BEGIN, NOT `with conn:`. Python's sqlite3 opens an implicit
    # transaction only before DML, so a migration made of DDL runs in AUTOCOMMIT
    # and `with conn:` wraps nothing. A migration that died halfway then left
    # tables created, `record_version` unwritten, and every retry failing on
    # `table ... already exists` -- and since every entry point comes through
    # `open_record`, `backup` included, the record was unreachable through its
    # own CLI. SQLite is fully transactional for DDL; it was Python that was not
    # starting the transaction.
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for version, statements in MIGRATIONS:
            if version <= started:
                continue
            for statement in statements:
                # sql-guard: static -- DDL from the MIGRATIONS constant above,
                # the one place SQL is not written at its call site. No runtime
                # value reaches it; it carries no parameters by construction.
                conn.execute(statement)
            conn.execute(
                "INSERT INTO migrations (applied_version, from_version, at) "
                "VALUES (?, ?, ?)", (version, started, utc_now()))
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("record_version", str(version)))
        conn.execute("COMMIT")
    except BaseException:
        # BaseException, not Exception: a KeyboardInterrupt mid-migration is
        # exactly the case this exists for.
        conn.execute("ROLLBACK")
        raise
    return started


def open_record(path: Path | str = RECORD_PATH) -> sqlite3.Connection:
    """The sanctioned entry point: connect and migrate in one step, so no caller
    can operate on an unmigrated record."""
    conn = connect(path)
    migrate(conn)
    return conn


def backup(conn: sqlite3.Connection, dest: Path) -> Path:
    """A consistent copy via `sqlite3.Connection.backup` -- safe against a
    concurrent writer, unlike copying the file. The record is gitignored (a
    binary blob git cannot merge), so this is the only thing protecting it."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    # try/finally, not `with connect(...)`: a connection used as a context
    # manager commits on exit but does NOT close, which leaks the handle -- and
    # on Windows a held handle keeps the backup file locked.
    out = sqlite3.connect(str(dest))
    try:
        conn.backup(out)
    finally:
        out.close()
    return dest


# --- source guards ---------------------------------------------------------
# Checked, not merely intended -- the same species as `prompt.py`'s render
# assertions and `interpreters/run.py`'s import-surface guard.

_EXECUTORS = {"execute", "executemany", "executescript"}

# The one sanctioned way past the scan, written at the call site so the exemption
# is a visible decision rather than a hole. `__main__` asserts the FULL list of
# exempt sites, so a second one cannot appear quietly.
SQL_GUARD_PRAGMA = "sql-guard: static"


def _module_string_constants(tree: ast.Module) -> set[str]:
    """Module-level `NAME = "..."` bindings. A shared CTE assigned once at module
    scope is still statically determined text; a function parameter is not."""
    names = set()
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
    return names


def _is_static_sql(node: ast.AST, constants: set[str]) -> bool:
    """THE RULE IS THAT NO RUNTIME VALUE MAY REACH A SQL STRING, not that the
    string is one token. Literals and `+` over literals are statically
    determined; an f-string, a `%` format, `.format()`, a call or any other name
    is not, and every one of those is a way a hostile ref could arrive.

    Composing a query from a shared literal prefix stays allowed, so the guard
    does not push the codebase into duplicating a CTE three times to satisfy it —
    which is how a check ends up being loosened later.
    """
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.Name):
        return node.id in constants
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return (_is_static_sql(node.left, constants)
                and _is_static_sql(node.right, constants))
    return False


def _package_sources(package_dir: Path = PACKAGE_DIR) -> list[Path]:
    return sorted(package_dir.glob("*.py"))


def _scan_executes(package_dir: Path) -> tuple[list[str], list[str]]:
    """(offenders, pragma-exempt sites) over every `execute*` call."""
    offenders, exempt = [], []
    for source in _package_sources(package_dir):
        text = source.read_text(encoding="utf-8")
        lines = text.splitlines()
        tree = ast.parse(text, filename=str(source))
        constants = _module_string_constants(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr not in _EXECUTORS:
                continue
            if _is_static_sql(node.args[0], constants):
                continue
            site = f"{source.name}:{node.lineno}"
            # The call's own lines, plus the comment block directly above it --
            # the exemption must be readable beside the reason for it.
            span = lines[node.lineno - 1:(node.end_lineno or node.lineno)]
            above = node.lineno - 2
            while above >= 0 and lines[above].strip().startswith("#"):
                span.append(lines[above])
                above -= 1
            if any(SQL_GUARD_PRAGMA in line for line in span):
                exempt.append(site)
            else:
                offenders.append(site)
    return offenders, exempt


def string_sql_offenders(package_dir: Path = PACKAGE_DIR) -> list[str]:
    """`file:line` for every `execute*` call whose SQL is not statically
    determined. Parameterised queries only, and this is what makes it hold."""
    return _scan_executes(package_dir)[0]


def pragma_exemptions(package_dir: Path = PACKAGE_DIR) -> list[str]:
    """`file:line` for every call carrying `SQL_GUARD_PRAGMA`. Asserted as an
    exact list in `__main__`, so an exemption is a change someone has to make
    deliberately and defend."""
    return _scan_executes(package_dir)[1]


# A string literal is treated as SQL only if it OPENS with one of these, so
# prose about the rule is not mistaken for a breach of it.
_SQL_OPENERS = {"SELECT", "INSERT", "UPDATE", "DELETE", "CREATE", "DROP",
                "ALTER", "WITH", "PRAGMA", "REPLACE"}
_DESTRUCTIVE = {"UPDATE", "DELETE", "DROP", "ALTER"}


def mutation_offenders(package_dir: Path = PACKAGE_DIR) -> list[str]:
    """`file:line` for any SQL literal in the package that MUTATES. The record is
    append-only: a correction is a new row pointing at the old one, never an
    edit, and a migration never drops and recreates.

    `schema_meta`'s version upsert is the one sanctioned exception -- it holds a
    scalar, not a judgment -- and is allowed by its `ON CONFLICT ... DO UPDATE`
    spelling rather than by weakening the check.
    """
    allowed = "ON CONFLICT(KEY) DO UPDATE SET VALUE = EXCLUDED.VALUE"
    offenders = []
    for source in _package_sources(package_dir):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            text = " ".join(node.value.upper().split())
            words = text.replace("(", " ( ").split()
            # Three words minimum: a bare verb is this module's own vocabulary
            # set, not a statement.
            if len(words) < 3 or words[0] not in _SQL_OPENERS:
                continue
            if allowed in text:
                continue
            # `ALTER TABLE ... ADD COLUMN` is the canonical ADDITIVE migration
            # and is the one ALTER that is not a mutation. Every other spelling
            # (DROP COLUMN, RENAME) discards or orphans a stored judgment.
            if words[0] == "ALTER" and "ADD COLUMN" in text:
                continue
            if words[0] in _DESTRUCTIVE or "DELETE FROM" in text:
                offenders.append(f"{source.name}:{node.lineno}")
    return offenders
