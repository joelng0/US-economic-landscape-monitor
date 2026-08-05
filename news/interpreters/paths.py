"""Project paths + run-file location for the stage-3 interpreters.

One home for the path constants and the "which file do I operate on?" helpers
that were previously copy-pasted across `run.py`, `model_sandbox.py`,
`evaluate_interpret.py`, `client.py` and `config.py` (`PROJECT_ROOT`/`RUNS_DIR`
in five modules; `latest_run` byte-identical in two).

Consolidating matters beyond tidiness: the snapshot version check
(`load_snapshot`) is one function here rather than a copy in every module that
opens a run file.

SAVED RUNS ARE DISPOSABLE. A file in data/runs/ is a frozen dump of whatever the
code was that day, and regenerating one is cheap (stage 2 free; stage 3 a small,
deliberate paid re-run). So NO code should be written to keep an older file
working -- no shape negotiation, no per-version branches, no migrations. In
practice saved files go stale fast: none matched the current seam as of
2026-08-01 (see DEVLOG), so compatibility code would protect nothing.

Consumers MAY fail soft on a stale file -- return "nothing to report" rather than
raise something that reads like a bug in the consumer. That is a crash guard,
not support. The real answer is `load_snapshot`'s SNAPSHOT_VERSION check below,
which REJECTS a stale file rather than quietly scoring it.

STDLIB ONLY, deliberately. `evaluate_interpret.py` is a zero-token deterministic
checker and must stay free of the pydantic-ai import chain (and therefore of
`client.py`, which reads API keys); a leaf module with no project imports is
safe for every module here to depend on.
"""

import glob
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
RUNS_DIR = PROJECT_ROOT / "data" / "runs"
TAXONOMY_PATH = PROJECT_ROOT / "news" / "config" / "taxonomy.yaml"
ENV_PATH = PROJECT_ROOT / ".env"

# The stage-1/2 snapshot CONTRACT. join.build_snapshot stamps it; load_snapshot
# refuses anything else. BUMP IT whenever build_snapshot's or
# scoring.annotate_snapshot's output shape changes. Like CACHE_VERSION it
# INVALIDATES, never migrates -- the response to a mismatch is
# `python -m news.run`, not compatibility code.
#
# Lives in this stdlib-only leaf rather than in join.py because the interpreters
# must never import the stage-2 stack and join.py pulls spaCy via dedup.py.
SNAPSHOT_VERSION = 1


def latest_run() -> Path:
    """Newest stage-1/2 snapshot in data/runs/, by filename. Says nothing about
    whether the file matches the current contract -- pair it with load_snapshot,
    which is what actually enforces that."""
    runs = sorted(glob.glob(str(RUNS_DIR / "run_*.json")))
    # run_*.json also matches the sibling interpretations files -- exclude them.
    runs = [r for r in runs if not r.endswith("_interpretations.json")]
    if not runs:
        raise RuntimeError("no data/runs/run_*.json found -- run `python -m news.run` first")
    return Path(runs[-1])


def load_snapshot(path: Path) -> dict:
    """Load a stage-1/2 snapshot, REFUSING one that does not match the current
    contract (see SNAPSHOT_VERSION). The only sanctioned way to open a snapshot.

    It rejects rather than warns because a stale file does no visible damage:
    .get() returns None, a prompt section silently vanishes, and the output
    stays plausible -- which is how a stale snapshot once produced an eval
    finding against the MODEL on a paid run. See DEVLOG 2026-07-27."""
    with open(path, "r", encoding="utf-8") as f:
        snapshot = json.load(f)
    found = snapshot.get("snapshot_version")
    if found != SNAPSHOT_VERSION:
        raise RuntimeError(
            f"{path.name} is snapshot_version {found!r}, but this code expects "
            f"{SNAPSHOT_VERSION}. Saved runs are disposable frozen dumps and are "
            f"NOT migrated -- regenerate with `python -m news.run` (free) and "
            f"re-run against the new file."
        )
    return snapshot


def interpretations_path(run_path: Path) -> Path:
    """The sibling interpretations file for a given snapshot. The source
    snapshot is never written to -- a failed write must not corrupt a
    paid-for snapshot."""
    return run_path.with_name(f"{run_path.stem}_interpretations.json")


def latest_interpretations() -> Path:
    """Newest interpretations sibling in data/runs/. Same no-contract-check
    caveat as latest_run."""
    files = sorted(RUNS_DIR.glob("run_*_interpretations.json"))
    if not files:
        raise RuntimeError(
            "no data/runs/run_*_interpretations.json found -- "
            "run `python -m news.interpreters.run` first")
    return files[-1]
