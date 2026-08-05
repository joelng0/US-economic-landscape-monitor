---
paths:
  - "news/interpreters/paths.py"
  - "news/processing/join.py"
  - "news/sources/article.py"
  - "news/run.py"
  - "news/interpreters/run.py"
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
- **The interpretations sibling has NO version gate yet** (`TODO.md` item 4).
  `load_snapshot` rejects a stale snapshot; nothing checks
  `run_*_interpretations.json`. Needs `INTERPRETATIONS_VERSION` +
  `load_interpretations` + a product stamp before two products consume it.
