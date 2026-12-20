"""Connection, schema, migrations and source guards for the Record.

Older versions are migrated forward, never rejected; only a future version is
refused. Rules live in the schema (UNIQUE, CHECK, FOREIGN KEY) so no caller can
bypass them. Two source checks cover what SQLite cannot:

  * `string_sql_offenders`: no SQL built from runtime values (injection).
  * `mutation_offenders`: no UPDATE or DELETE; the Record is append-only.
"""

import ast
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
RECORD_PATH = PROJECT_ROOT / "data" / "record.db"
PACKAGE_DIR = Path(__file__).resolve().parent

# First version with window functions (LAG).
MIN_SQLITE = (3, 25)

# Append a new version; never edit an existing one (it has already run).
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
        # One row per ingested file; sha256 ties it to the exact file.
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
        # One row per read. No status column: `unchanged` is derived at query
        # time from material_key.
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
        # A table, since some themes carry a second state.
        """
        CREATE TABLE read_states (
            event_id INTEGER NOT NULL REFERENCES read_events(event_id),
            name     TEXT NOT NULL,
            slot     TEXT NOT NULL,
            PRIMARY KEY (event_id, name)
        )
        """,
        # url/title resolve article ids like `3.2`, which mean nothing next week.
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
        # A revert is a new row; the original read is never changed.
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
    # v2: the plain-language summary shown to the reader.
    (2, [
        "ALTER TABLE read_events ADD COLUMN plain_summary TEXT",
    ]),
]

RECORD_VERSION = MIGRATIONS[-1][0]


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path | str = RECORD_PATH) -> sqlite3.Connection:
    """A connection with foreign keys on (SQLite's default is off) and named rows."""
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
    """The schema version; 0 for a new file."""
    try:
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key = ?", ("record_version",)
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row["value"]) if row else 0


def migrate(conn: sqlite3.Connection) -> int:
    """Migrate to the latest version in one transaction; returns the starting
    version."""
    target = MIGRATIONS[-1][0]
    started = current_version(conn)
    if started > target:
        raise RuntimeError(
            f"this record is version {started}, but this code knows {target}. "
            f"A record from the FUTURE is refused -- we cannot know what its rows "
            f"mean. Update the code; do not rebuild the file.")
    if started == target:
        return started

    # Explicit BEGIN: Python's sqlite3 runs DDL in autocommit, so `with conn:`
    # would not make the migration atomic.
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for version, statements in MIGRATIONS:
            if version <= started:
                continue
            for statement in statements:
                # sql-guard: static -- DDL from MIGRATIONS; no runtime values.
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
        # BaseException, so Ctrl+C also rolls back.
        conn.execute("ROLLBACK")
        raise
    return started


def open_record(path: Path | str = RECORD_PATH) -> sqlite3.Connection:
    """Connect and migrate. The only way callers should open the Record."""
    conn = connect(path)
    migrate(conn)
    return conn


def backup(conn: sqlite3.Connection, dest: Path) -> Path:
    """A consistent copy (safe during writes, unlike copying the file). The
    Record is not in git, so this is its only backup."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    # `with` does not close a connection; on Windows that locks the file.
    out = sqlite3.connect(str(dest))
    try:
        conn.backup(out)
    finally:
        out.close()
    return dest


# --- Source guards

_EXECUTORS = {"execute", "executemany", "executescript"}

# Exempts one execute call; `__main__` asserts the full list of exemptions.
SQL_GUARD_PRAGMA = "sql-guard: static"


def _module_string_constants(tree: ast.Module) -> set[str]:
    """Names bound to string literals at module level (still static SQL)."""
    names = set()
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
    return names


def _is_static_sql(node: ast.AST, constants: set[str]) -> bool:
    """True if no runtime value can reach the SQL: literals, module string
    constants and `+` over them only. f-strings, `%`, `.format()` and calls fail.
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
            # The call's lines plus the comment block above it.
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
    """`file:line` for every execute call whose SQL is not static."""
    return _scan_executes(package_dir)[0]


def pragma_exemptions(package_dir: Path = PACKAGE_DIR) -> list[str]:
    """`file:line` for every call carrying `SQL_GUARD_PRAGMA`."""
    return _scan_executes(package_dir)[1]


# A string counts as SQL only if it starts with one of these.
_SQL_OPENERS = {"SELECT", "INSERT", "UPDATE", "DELETE", "CREATE", "DROP",
                "ALTER", "WITH", "PRAGMA", "REPLACE"}
_DESTRUCTIVE = {"UPDATE", "DELETE", "DROP", "ALTER"}


def mutation_offenders(package_dir: Path = PACKAGE_DIR) -> list[str]:
    """`file:line` for any SQL literal that modifies or deletes rows. The one
    exception is the schema version upsert (`ON CONFLICT ... DO UPDATE`)."""
    allowed = "ON CONFLICT(KEY) DO UPDATE SET VALUE = EXCLUDED.VALUE"
    offenders = []
    for source in _package_sources(package_dir):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            text = " ".join(node.value.upper().split())
            words = text.replace("(", " ( ").split()
            if len(words) < 3 or words[0] not in _SQL_OPENERS:
                continue
            if allowed in text:
                continue
            # ADD COLUMN is additive; any other ALTER is a mutation.
            if words[0] == "ALTER" and "ADD COLUMN" in text:
                continue
            if words[0] in _DESTRUCTIVE or "DELETE FROM" in text:
                offenders.append(f"{source.name}:{node.lineno}")
    return offenders
