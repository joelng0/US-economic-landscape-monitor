"""news/record/ — the durable register (stage 4).

The only irregenerable artifact in the project. Snapshots, caches and
interpretations are frozen dumps of that day's code, so a version mismatch
regenerates them; a judgment made on a date from evidence available on that date
cannot be recreated. `disposable-runs.md`'s rule therefore INVERTS here: a shape
change MIGRATES the record in place and never drops it.

STDLIB ONLY at module scope (`sqlite3`, `json`, `hashlib`, `pathlib`). A durable
store anything may read must not drag the stage-2 stack or a credential-reading
module behind it — the same reason `interpreters/paths.py` is a leaf. The one
optional import, `processing/themes.py` for slot validation, is deferred inside
the function that needs it and degrades to a warning.
"""
