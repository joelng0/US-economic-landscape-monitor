"""`python -m news.record` — ingest, show, history, citing, confirm/revert, backup.

The CLI is a caller of the store, never the place a rule lives: double-ingest is
refused by `UNIQUE(product, source_run)`, a reasonless revert by a CHECK
constraint, an orphaned evidence row by a FOREIGN KEY. Anything the CLI could
"enforce" a second caller could bypass.

`--self-test` is offline and free; the Record touches no model.
"""

import argparse
import sys
import tempfile
from pathlib import Path

from news.interpreters.paths import PRODUCT, latest_interpretations

from news.record import fixtures, query, store
from news.record.ingest import ingest_file

DEFAULT_ACTOR = "cli"


# --- rendering --------------------------------------------------------------

def _print_reads(conn, rows, *, detail: bool = False) -> None:
    if not rows:
        print("  (no reads)")
        return
    for row in rows:
        states = query.states_for(conn, row["event_id"])
        marks = "".join(("P" if row["provisional"] else "",
                         "Q" if row["quarantined"] else ""))
        print(f"  {row['theme']:<21} {row['record_status']:<12} "
              f"{states.get('state', '-'):<24} imp={row['importance'] or '-':<9} "
              f"g={row['growth_impulse'] or '-':<10} i={row['inflation_impulse'] or '-':<10}"
              f"{' [' + marks + ']' if marks else ''}")
        extra = {k: v for k, v in states.items() if k != "state"}
        if extra:
            print(f"    {'':19}{', '.join(f'{k}={v}' for k, v in extra.items())}")
        if detail:
            flags = query.flags_for(conn, row["event_id"])
            evidence = query.evidence_for(conn, row["event_id"])
            print(f"    data_as_of {row['data_as_of']}  "
                  f"evidence {', '.join(e['ref'] for e in evidence) or '-'}")
            if flags["model"] or flags["pipeline"]:
                print(f"    flags model={flags['model']} pipeline={flags['pipeline']}")
            for disposition in query.dispositions_for(conn, row["event_id"]):
                print(f"    {disposition['kind']} by {disposition['actor']} "
                      f"at {disposition['at']}: {disposition['reason']}")


def cmd_show(conn, args) -> int:
    edition = query.latest_edition(conn, args.product)
    if edition is None:
        print(f"[record] nothing recorded for product {args.product!r} yet -- "
              f"`python -m news.record ingest`")
        return 0
    print(f"[record] {args.product} | edition {edition['edition_id']} | "
          f"{edition['source_run']} | as_of {edition['as_of']} | "
          f"{len(query.editions(conn, args.product))} editions recorded")
    # Two queries, deliberately. The visible set is NOT `audit` minus
    # `quarantined`: a `review_cleared` disposition puts a quarantined read back
    # in, and that lives in the SQL. Filtering here would silently re-hide every
    # read a human had cleared.
    audit = query.current_reads(conn, args.product, include_quarantined=True)
    visible = query.current_reads(conn, args.product)
    rows = audit if args.include_quarantined else visible
    if args.theme:
        rows = [r for r in rows if r["theme"] == args.theme]
    _print_reads(conn, rows, detail=args.detail)

    rates = query.disposition_rates(conn, args.product)
    # Printed unconditionally: a mechanism used asymmetrically should be visible
    # without anyone having to go looking for it.
    print(f"[record] dispositions: {rates['confirm']} confirmed, "
          f"{rates['revert']} reverted, {rates['review_cleared']} review-cleared")
    if not args.include_quarantined:
        hidden = len(audit) - len(visible)
        if hidden:
            print(f"[record] {hidden} quarantined read(s) hidden -- "
                  f"--include-quarantined to audit them")
    return 0


def cmd_ingest(conn, args) -> int:
    path = Path(args.path) if args.path else latest_interpretations()
    result = ingest_file(conn, path, args.product)
    print(f"[record] {path.name}")
    print(f"[record] {result.summary()}")
    for theme, reason in result.skipped:
        print(f"[record]   skipped {theme}: {reason}")
    for warning in result.warnings:
        print(f"[record]   WARNING {warning}")
    return 0


def cmd_history(conn, args) -> int:
    rows = query.theme_history(conn, args.theme, args.product,
                               include_quarantined=args.include_quarantined)
    if not rows:
        print(f"[record] no recorded reads for theme {args.theme!r}")
        return 0
    for row in rows:
        states = query.states_for(conn, row["event_id"])
        print(f"  {row['as_of']:<22} {row['record_status']:<12} "
              f"{states.get('state', '-'):<24} imp={row['importance'] or '-'}")
    return 0


def cmd_citing(conn, args) -> int:
    rows = query.reads_citing(conn, args.ref, args.product)
    if not rows:
        print(f"[record] no read has cited {args.ref!r}")
        return 0
    print(f"[record] {len(rows)} read(s) cite {args.ref!r}:")
    for row in rows:
        print(f"  {row['as_of']:<22} {row['theme']:<21} role={row['role']}")
        if row["url"]:
            print(f"    {row['title']} -- {row['url']}")
    return 0


def _disposition(conn, args, kind: str) -> int:
    event = query.find_event(conn, args.theme, args.product, args.run)
    if event is None:
        print(f"[record] no recorded read for theme {args.theme!r}"
              + (f" in {args.run}" if args.run else ""))
        return 1
    disposition_id = query.add_disposition(conn, event["event_id"], kind,
                                           args.reason, args.actor)
    print(f"[record] {kind} #{disposition_id} on {args.theme} "
          f"(event {event['event_id']}, as_of {event['as_of']})")
    print("[record] the original read is untouched -- a disposition never edits it")
    return 0


def cmd_backup(conn, args) -> int:
    dest = Path(args.dest) if args.dest else (
        store.RECORD_PATH.parent / f"record_{store.utc_now().replace(':', '')}.db")
    store.backup(conn, dest)
    print(f"[record] backed up to {dest}")
    return 0


# --- self-test --------------------------------------------------------------

def _run_selftest() -> bool:
    passed = True

    def check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}"
              + (f" -- {detail}" if detail and not ok else ""))

    from news.record.ingest import (BASE_OUTPUT_FIELDS, IMMATERIAL_STATES,
                                    MATERIAL_FIELDS, material_key)

    # (a) the source guards -- the rules SQLite cannot hold.
    offenders = store.string_sql_offenders()
    check(not offenders, "every SQL argument is statically determined -- no "
                         "f-string, % format, .format() or runtime value",
          f"offenders: {offenders}")
    exempt = store.pragma_exemptions()
    check(len(exempt) == 1 and exempt[0].startswith("store.py:"),
          "exactly ONE call carries the guard pragma (the migration runner, "
          "executing DDL from MIGRATIONS) -- exemptions cannot accumulate "
          "quietly", f"exempt: {exempt}")
    mutations = store.mutation_offenders()
    check(not mutations, "the package's SQL contains no UPDATE, DELETE or DROP "
                         "-- append-only is a property of the code",
          f"offenders: {mutations}")

    # A guard that passes on clean code proves nothing. `_is_static_sql` ALLOWS
    # literal concatenation, so what it still refuses is asserted directly.
    with tempfile.TemporaryDirectory() as probe_dir:
        probe = Path(probe_dir) / "probe.py"
        probe.write_text(
            'PREFIX = "SELECT * FROM t "\n'
            'def bad(conn, ref, sql):\n'
            '    conn.execute(f"SELECT {ref}")\n'
            '    conn.execute("SELECT %s" % ref)\n'
            '    conn.execute("SELECT {}".format(ref))\n'
            '    conn.execute("SELECT " + ref)\n'
            '    conn.execute(sql)\n'
            '    conn.execute(PREFIX + "WHERE x = ?", (ref,))\n'
            '    conn.execute("DELETE FROM read_events WHERE x = ?", (ref,))\n',
            encoding="utf-8")
        lines = [int(o.split(":")[1]) for o in
                 store.string_sql_offenders(Path(probe_dir))]
        check(lines == [3, 4, 5, 6, 7],
              "the guard still refuses an f-string, a % format, .format(), "
              "concatenation with a VARIABLE, and a SQL string passed in -- "
              "while allowing a literal prefix", f"flagged lines {lines}")
        check([int(o.split(":")[1]) for o in
               store.mutation_offenders(Path(probe_dir))] == [9],
              "...and the append-only guard still finds a DELETE")

    # (b) the field list is written out to keep this package stdlib-only, so it
    #     is asserted against the pydantic model rather than trusted.
    try:
        from news.interpreters.schema import schema_for
        # `growth` carries one state, so its schema minus `state` is exactly
        # the set of fields every theme shares -- base plus `plain_summary`.
        shared = set(schema_for("growth").model_fields) - {"state"}
        check(BASE_OUTPUT_FIELDS == shared,
              "BASE_OUTPUT_FIELDS matches a theme schema's non-state fields "
              "exactly -- anything else in an output is a per-theme state",
              f"diff: {BASE_OUTPUT_FIELDS ^ shared}")
        from news.interpreters.schema import ModelStatus, RecordStatus
        check({m.value for m in ModelStatus} | {"unchanged"}
              == {m.value for m in RecordStatus},
              "the status this module derives ('unchanged') is exactly what "
              "RecordStatus adds to ModelStatus")
    except ImportError as exc:  # noqa: BLE001 - pydantic is not a record dependency
        check(False, "the interpreter schema is importable for the field check",
              repr(exc))

    check("persistence" not in MATERIAL_FIELDS
          and "measure_breadth" not in MATERIAL_FIELDS
          and "rstar_sensitivity" in IMMATERIAL_STATES,
          "the two 60%-self-agreement fields and measure_breadth are NOT "
          "material -- including them would report a change most weeks")

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)

        # (c) migration: rows written under one version survive a forward step.
        db = tmp / "migrate.db"
        conn = store.open_record(db)
        first = ingest_file(conn, fixtures.write(fixtures.edition_one(), tmp))
        before = conn.execute("SELECT * FROM read_events ORDER BY theme").fetchall()
        original = store.MIGRATIONS
        try:
            store.MIGRATIONS = original + [
                (original[-1][0] + 1, ["CREATE TABLE probe (x TEXT)"])]
            started = store.migrate(conn)
            after = conn.execute("SELECT * FROM read_events ORDER BY theme").fetchall()
            check(started == original[-1][0]
                  and store.current_version(conn) == original[-1][0] + 1,
                  "a past-version record is MIGRATED FORWARD, never rejected -- "
                  "rejecting a record is data loss")
            check([dict(r) for r in before] == [dict(r) for r in after],
                  "THE ASSERTION THE DESIGN EXISTS FOR: every row survives the "
                  "migration with its values intact")
            logged = conn.execute("SELECT * FROM migrations ORDER BY applied_version"
                                  ).fetchall()
            check(len(logged) == len(original) + 1
                  and logged[-1]["from_version"] == original[-1][0],
                  "the migration is logged as a row", f"got {len(logged)}")
        finally:
            store.MIGRATIONS = original
        try:
            store.migrate(conn)
        except RuntimeError:
            check(True, "a record from a FUTURE version is REFUSED -- we cannot "
                        "know what its rows mean")
        else:
            check(False, "a future-version record is refused", "accepted")
        conn.close()

        # (c1) the REAL v1 -> v2 step: a v1 row survives and gains an empty
        #      plain_summary column.
        v1_db = tmp / "v1.db"
        original = store.MIGRATIONS
        try:
            store.MIGRATIONS = original[:1]
            v1 = store.open_record(v1_db)
            v1.execute("INSERT INTO editions (product, source_run, as_of, "
                       "interpretations_version, ingested_at, sha256) "
                       "VALUES ('p', 'run_x.json', '2026-01-01T00:00:00Z', 3, 'now', 'h')")
            v1.execute("INSERT INTO read_events (edition_id, theme, tier, as_of, "
                       "model_status, material_key, read) VALUES "
                       "(1, 'growth', 'base', '2026-01-01T00:00:00Z', 'read', 'k', 'old read')")
            v1.commit()
            v1.close()
        finally:
            store.MIGRATIONS = original
        v2 = store.open_record(v1_db)
        row = v2.execute("SELECT * FROM read_events").fetchone()
        check(store.current_version(v2) == 2 and row["read"] == "old read"
              and "plain_summary" in row.keys() and row["plain_summary"] is None,
              "a real v1 record migrates to v2: rows intact, plain_summary added empty")
        v2.close()

        # (c2) MIGRATION ATOMICITY, tested by making one FAIL. The happy path
        #      above passes just as well when the statements run in autocommit,
        #      which is what `with conn:` actually did -- a half-applied
        #      migration then left the record unopenable through its own CLI.
        broken_db = tmp / "atomic.db"
        original = store.MIGRATIONS
        try:
            first = original[0][1]
            store.MIGRATIONS = [(1, first[:4] + ["CREATE TABLE ("] + first[4:])]
            broken = store.connect(broken_db)
            try:
                store.migrate(broken)
            except Exception:  # noqa: BLE001 - the failure is the point
                pass
            survivors = [r[0] for r in broken.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")]
            check(not survivors,
                  "a migration that dies part-way leaves NO table behind -- the "
                  "record is the one artifact that cannot be rebuilt",
                  f"survivors: {sorted(survivors)}")
            broken.close()
        finally:
            store.MIGRATIONS = original
        # ...and the file is still usable afterwards, which is what a caller
        # actually needs: the failure must be retryable, not terminal.
        retried = store.open_record(broken_db)
        check(store.current_version(retried) == store.RECORD_VERSION,
              "...and the SAME file migrates cleanly on the next attempt")
        retried.close()

        # (d) ingest, idempotence, and the material diff.
        db = tmp / "record.db"
        conn = store.open_record(db)
        one = ingest_file(conn, fixtures.write(fixtures.edition_one(), tmp))
        check(one.events == 3 and not one.warnings,
              "the fixture edition ingests, and every slot validates against "
              "themes.yaml", f"events={one.events} warnings={one.warnings}")
        check(one.provisional == 1,
              "a revision_sensitive read lands PROVISIONAL")

        again = ingest_file(conn, fixtures.write(fixtures.edition_one(), tmp))
        check(again.already_present and again.edition_id == one.edition_id
              and conn.execute("SELECT COUNT(*) c FROM read_events").fetchone()["c"] == 3,
              "a second ingest of the same source_run is a reported NO-OP -- the "
              "schema's UNIQUE makes it impossible, not merely discouraged")

        two = ingest_file(conn, fixtures.write(fixtures.edition_two(), tmp))
        check(two.events == 3, "the second edition ingests")
        current = {r["theme"]: r["record_status"]
                   for r in query.current_reads(conn)}
        check(current.get("growth") == "unchanged",
              "measure_breadth AND persistence both moving derives `unchanged`",
              f"got {current.get('growth')}")
        check(current.get("policy_stance") == "unchanged",
              "an rstar_sensitivity flip alone derives `unchanged`",
              f"got {current.get('policy_stance')}")
        check(current.get("trade_restriction") == "read",
              "a moved `state` is NOT unchanged", f"got {current.get('trade_restriction')}")
        check(current.get("growth") == "unchanged",
              "rewording plain_summary alone never makes a read `changed`")
        g = next(r for r in query.current_reads(conn) if r["theme"] == "growth")
        check(g["plain_summary"] == "Reworded: growth is normal."
              and "plain_summary" not in query.states_for(conn, g["event_id"]),
              "plain_summary is stored as text, never as a state slot")

        first_reads = query.theme_history(conn, "growth")
        check(first_reads[0]["record_status"] == "read",
              "the FIRST read of a theme has no prior, so it keeps the model's "
              "own status")

        # (e) states round-trip, both of them.
        policy = query.find_event(conn, "policy_stance")
        check(query.states_for(conn, policy["event_id"])
              == {"state": "modestly_restrictive", "rstar_sensitivity": "robust_to_rstar"},
              "a theme with extra_states round-trips BOTH states")

        # (f) THE OUT-OF-ORDER CASE that material_key + LAG exists for: ingest an
        #     OLDER edition last and the derivation is still right.
        ooo = store.open_record(tmp / "ooo.db")
        ingest_file(ooo, fixtures.write(fixtures.edition_two(), tmp))
        ingest_file(ooo, fixtures.write(fixtures.edition_one(), tmp))
        history = {r["as_of"]: r["record_status"]
                   for r in query.theme_history(ooo, "growth")}
        check(history.get("2026-01-01T00:00:00Z") == "read"
              and history.get("2026-01-08T00:00:00Z") == "unchanged",
              "ingesting an OLD edition after a newer one still derives the "
              "right status -- nothing stored had to be corrected", f"got {history}")
        ooo.close()

        # (g) quarantine.
        flagged = ingest_file(conn, fixtures.write(fixtures.edition_flagged(), tmp))
        check(flagged.quarantined == 1, "an injection_flagged read is STORED, "
                                        "counted and quarantined")
        visible = {r["theme"] for r in query.current_reads(conn)}
        audit = {r["theme"] for r in query.current_reads(conn, include_quarantined=True)}
        check("growth" not in visible and "growth" in audit,
              "a quarantined read is absent from current_reads and present for "
              "audit -- the readers differ by one default, nothing was dropped")

        # A PROMPT-time flag is surfaced, never quarantined: the desk may never
        # have cited the flagged headline.
        pf = store.open_record(tmp / "prompt_flagged.db")
        pf_res = ingest_file(pf, fixtures.write(fixtures.edition_prompt_flagged(), tmp))
        pf_flags = {row[0] for row in pf.execute("SELECT flag FROM read_flags")}
        check(pf_res.quarantined == 0
              and "growth" in {r["theme"] for r in query.current_reads(pf)}
              and "prompt_flagged" in pf_flags,
              "a prompt_flagged read is STORED with its flag and NOT quarantined",
              f"quarantined={pf_res.quarantined} flags={pf_flags}")
        pf.close()

        event = query.find_event(conn, "growth")
        query.add_disposition(conn, event["event_id"], "review_cleared",
                              "reviewed by hand; the flagged page was a false "
                              "positive", "selftest")
        check("growth" in {r["theme"] for r in query.current_reads(conn)},
              "a review_cleared disposition lifts the quarantine")

        # (h) the disposition guard.
        try:
            query.add_disposition(conn, event["event_id"], "revert", "   ",
                                  "selftest")
        except Exception as exc:  # noqa: BLE001 - the database must be what refuses
            check(type(exc).__name__ == "IntegrityError",
                  "a revert with an EMPTY REASON is refused by the DATABASE, not "
                  "by the CLI", f"got {type(exc).__name__}")
        else:
            check(False, "an empty-reason revert is refused", "accepted")

        query.add_disposition(conn, event["event_id"], "revert",
                              "the print was revised away", "selftest")
        rates = query.disposition_rates(conn)
        check(rates["revert"] == 1 and rates["review_cleared"] == 1,
              "disposition_rates counts every kind -- an asymmetric mechanism is "
              "visible in the record it keeps", f"got {rates}")
        reverted = conn.execute(
            "SELECT read, importance FROM read_events WHERE event_id = ?",
            (event["event_id"],)).fetchone()
        check(reverted["read"] and reverted["importance"] == "high",
              "the reverted read keeps its text and its judgment permanently")

        # (h2) the FOREIGN KEY is only enforced while `PRAGMA foreign_keys` is
        #      ON, which is per-CONNECTION and OFF by default -- so the DDL
        #      constraint can be entirely inert with nothing to notice. Asserted
        #      rather than assumed.
        try:
            with conn:
                conn.execute("INSERT INTO read_states (event_id, name, slot) "
                             "VALUES (?, ?, ?)", (10 ** 9, "state", "orphan"))
        except Exception as exc:  # noqa: BLE001 - the database must be what refuses
            check(type(exc).__name__ == "IntegrityError",
                  "an evidence/state row pointing at NO event is refused -- the "
                  "FOREIGN KEY is live, not just declared",
                  f"got {type(exc).__name__}")
        else:
            check(False, "an orphan child row is refused", "accepted")

        # (h3) backup, and that it does not leave the copy locked.
        copy_path = tmp / "copy.db"
        store.backup(conn, copy_path)
        copied = store.open_record(copy_path)
        check(len(query.current_reads(copied, include_quarantined=True))
              == len(query.current_reads(conn, include_quarantined=True)),
              "a backup is a readable, complete copy")
        copied.close()
        copy_path.unlink()  # fails on Windows if backup leaked the handle

        # (i) evidence, and the article resolution that makes a citation durable.
        article = conn.execute(
            "SELECT url, title FROM read_evidence WHERE ref = ?", ("3.2",)).fetchone()
        check(article and article["url"] == "https://example.invalid/a",
              "a cited article handle is stored RESOLVED to url + title")
        check(all("body" not in k for k in
                  [d[0] for d in conn.execute("SELECT * FROM read_evidence").description]),
              "no article body column exists -- bodies stay in the article cache")
        citing = query.reads_citing(conn, "UNRATE")
        check(len(citing) >= 3, "reads_citing answers the accountability question",
              f"got {len(citing)}")

        # (j) a unit that errored has no read to record, and says so.
        errored = fixtures.document("run_20260122T000000Z.json",
                                    "2026-01-22T00:00:00Z",
                                    {"growth": fixtures.read_unit(
                                        "growth", "cant_tell", error="tier budget")})
        result = ingest_file(conn, fixtures.write(errored, tmp))
        check(result.events == 0 and result.skipped == [("growth", "tier budget")],
              "a unit that produced no read is SKIPPED and REPORTED, never "
              "silently absent", f"got {result.skipped}")

        # (k) material_key is computed from the read alone.
        unit = fixtures.read_unit("growth", "around_trend")["output"]
        same = fixtures.read_unit("growth", "around_trend",
                                  persistence="one_off",
                                  measure_breadth="narrow")["output"]
        moved = fixtures.read_unit("growth", "below_trend")["output"]
        check(material_key(unit) == material_key(same)
              and material_key(unit) != material_key(moved),
              "material_key ignores the immaterial fields and moves with `state`")

        # (l) E9: the sequence is ordered on the EDITION's `as_of`, never on the
        #     denormalised copy `ingest` writes onto every read.
        check(not query.as_of_divergences(conn),
              "every read's `as_of` equals its own edition's -- the copy cannot "
              "have drifted from the value the sequence is ordered on",
              f"divergent: {[dict(r) for r in query.as_of_divergences(conn)]}")

        # A guard that only ever passes proves nothing. This record is built by
        # hand with the two columns deliberately in OPPOSITE orders, which
        # `ingest_file` cannot produce -- so it tests the ordering directly
        # rather than testing that ingest is well behaved.
        forged = store.open_record(tmp / "asof.db")
        with forged:
            for eid, edition_as_of, read_as_of in (
                    (1, "2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z"),
                    (2, "2026-01-08T00:00:00Z", "2026-01-02T00:00:00Z")):
                forged.execute(
                    "INSERT INTO editions (edition_id, product, source_run, "
                    "as_of, interpretations_version, ingested_at, sha256) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (eid, PRODUCT, f"run_{eid}", edition_as_of, 2, "now", "x"))
                forged.execute(
                    "INSERT INTO read_events (edition_id, theme, tier, as_of, "
                    "model_status, material_key) VALUES (?, ?, ?, ?, ?, ?)",
                    (eid, "growth", "base", read_as_of, "read", "SAME_KEY"))
        status = {r["edition_id"]: r["record_status"]
                  for r in query.theme_history(forged, "growth")}
        check(status.get(1) == "read" and status.get(2) == "unchanged",
              "...and with the two dates in OPPOSITE orders the derivation "
              "follows the EDITION -- ordering on the copy would have called "
              "the FIRST edition unchanged", f"got {status}")
        check(len(query.as_of_divergences(forged)) == 2,
              "...while the divergence itself is FOUND rather than passed over")
        forged.close()

        conn.close()

    print(f"\n[record self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


# --- entry point ------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m news.record",
                                     description="the durable register")
    parser.add_argument("--self-test", action="store_true",
                        help="offline checks; touches no model and no network")
    parser.add_argument("--db", default=None, help="record path (default data/record.db)")
    parser.add_argument("--product", default=PRODUCT)
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("ingest", help="record one interpretations sibling")
    p.add_argument("path", nargs="?", help="default: the newest sibling on disk")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("show", help="the current edition's reads")
    p.add_argument("--theme")
    p.add_argument("--detail", action="store_true")
    p.add_argument("--include-quarantined", action="store_true")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("history", help="every recorded read of one theme")
    p.add_argument("theme")
    p.add_argument("--include-quarantined", action="store_true")
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("citing", help="which reads have ever cited a ref")
    p.add_argument("ref")
    p.set_defaults(func=cmd_citing)

    for kind, helptext in (("confirm", "a provisional read held up"),
                           ("revert", "a read did not survive a revision"),
                           ("clear", "lift a quarantine after review")):
        p = sub.add_parser(kind, help=helptext)
        p.add_argument("theme")
        p.add_argument("--reason", required=True)
        p.add_argument("--run", help="source_run; default the newest edition")
        p.add_argument("--actor", default=DEFAULT_ACTOR)
        p.set_defaults(func=(lambda conn, args, k=kind: _disposition(
            conn, args, "review_cleared" if k == "clear" else k)))

    p = sub.add_parser("backup", help="a consistent copy; the record is gitignored")
    p.add_argument("dest", nargs="?")
    p.set_defaults(func=cmd_backup)

    args = parser.parse_args(argv)
    if args.self_test:
        return 0 if _run_selftest() else 1
    if not getattr(args, "func", None):
        parser.print_help()
        return 0

    conn = store.open_record(args.db or store.RECORD_PATH)
    try:
        return args.func(conn, args)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
