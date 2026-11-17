---
paths:
  - "news/interpreters/paths.py"
  - "news/processing/join.py"
  - "news/sources/article.py"
  - "news/run.py"
  - "news/interpreters/run.py"
  - "news/record/**"
---

# Saved runs and cached bodies are DISPOSABLE

- A file in `data/runs/` or `data/raw/articles/` is a frozen dump of that day's
  code. **Write no code that adapts to an older file** — no shape negotiation, no
  migrations. In practice none stays current for long. Both directories are
  gitignored for the same reason.
- **`SNAPSHOT_VERSION` (`paths.py`) invalidates, never migrates.** Every snapshot
  is stamped by `join.build_snapshot`; `paths.load_snapshot` REJECTS any other
  version, and it is the only way a snapshot should be opened. Bump it on any
  shape change to `build_snapshot` or `annotate_snapshot`. Without it, "newest
  file" silently was not "current schema" — that cost a paid run and a false
  eval finding (DEVLOG 2026-07-27).
- **`CACHE_VERSION` invalidates, never migrates.** Bump it whenever a change
  alters the text or flags an entry should hold. **A cache HIT skips
  allowlist/robots/IP checks**, so dropping a domain from `source_tiers.yaml`
  doesn't retire its cached articles without a bump.
- **`data/release_calendar_cache.json` invalidates too**, stamped
  `CALENDAR_CACHE_VERSION`. A missing, corrupt or stale-versioned file is an
  EMPTY cache, never an error — it is regenerable from FRED, and deleting it
  costs one cold leg. Written atomically (tmp + replace) so a killed run leaves
  the old cache rather than half of one. Its two halves expire differently; see
  `.claude/rules/retrieval.md`.
- **`INTERPRETATIONS_VERSION` + `PRODUCT` gate the stage-3 sibling** (built
  2026-08-10). `load_interpretations` is the only sanctioned way to open
  `run_*_interpretations.json`, and it refuses both a stale version and a file
  the OTHER product wrote. The product stamp is not future-proofing: the two
  products' judgment fields share a shape and not a meaning, so scoring one with
  the other's checks fails silently and plausibly — the same failure mode the
  snapshot gate exists for, one file over. An unstamped file is refused too;
  every such file predates the fields the current checks read.

## The RECORD is the one exception — it MIGRATES

Everything above invalidates because regenerating is cheap. The Record
(`docs/product-1-landscape-monitor.md` §7) accumulates judgments made on a date
from evidence available on that date, and **those cannot be regenerated** —
asking a model today what it would have concluded in 2024 measures recall, not
judgment. So:

- **A shape change to the record MIGRATES it in place. Never drop and rebuild.**
  The rule above inverts here; do not apply `SNAPSHOT_VERSION`'s pattern to it.
  BUILT 2026-09-07 as `news/record/` (`data/record.db`). `store.MIGRATIONS` is
  applied in order inside one transaction, gated on `schema_meta.record_version`.
  A PAST version is migrated forward and logged; only a FUTURE version is
  refused, because **rejecting a record is data loss** — there is deliberately no
  `load_snapshot`-style rejection path. A new version APPENDS a tuple and never
  edits an existing one, since an existing one has already run somewhere.
- **`unchanged` is DERIVED, never stored.** Each read carries a `material_key`
  computed from that read alone; `query.py` compares it to the prior with `LAG`.
  So nothing derived is ever mutated, and ingesting an old edition after a newer
  one is automatically correct rather than silently producing a wrong status.
- **THE SEQUENCE IS ORDERED ON `editions.as_of`, NEVER ON `read_events.as_of`.**
  The latter is a copy `ingest` writes onto every read in an edition, with no
  constraint pinning the two together, and ordering the one derivation the Record
  exists for on an unpinned duplicate is how a backfill or a corrected re-ingest
  walks a different clock in silence. **Do not "fix" this by dropping the
  column** — that needs `ALTER TABLE ... DROP COLUMN`, which `mutation_offenders`
  forbids by design, so it would mean weakening the append-only guard to delete a
  redundancy. `query.as_of_divergences` asserts the two cannot diverge, and a
  self-test builds the columns in OPPOSITE orders to prove the ordering bites.
  DEVLOG 2026-09-26.
- **Two source guards run in `python -m news.record --self-test`** and are the
  reason the rules hold: SQL must be STATICALLY DETERMINED (no f-string, `%`,
  `.format()` or runtime name — the store ingests refs derived from untrusted
  article text), and the package's own SQL carries no `UPDATE`, `DELETE` or
  `DROP`. `ALTER TABLE ... ADD COLUMN` is allowed on purpose: banning the
  canonical additive migration pushes the next one toward drop-and-recreate.
- **Fix the theme set before the record ships.** A renamed theme orphans its
  history, and orphaned history is the exact loss the record exists to prevent.
- Point-in-time nowcast values are durable for the same reason and must start
  accumulating early, even though they pay off late.
- Levels and benchmark history are **cached, not durable** — regenerable from
  source, so they follow the ordinary invalidate rule.
- **`data/bq_ledger.jsonl` is also not regenerable** — nothing reconstructs what
  a query billed last month, and no Google API reports a running total. It is a
  small append-only operational log, not the record, so it needs no migration
  machinery; `rolling_total` just tolerates older lines carrying fewer keys.
  Don't delete it with the run artifacts.
