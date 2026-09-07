"""Project paths + run-file location for the stage-3 interpreters.

One home for the path constants, the "which file do I operate on?" helpers, and
the version gates — so the snapshot check is one function rather than a copy in
every module that opens a run file.

SAVED RUNS ARE DISPOSABLE — a frozen dump of that day's code, cheap to
regenerate. Write NO code to keep an older file working: no shape negotiation,
no per-version branches, no migrations. `load_snapshot` and
`load_interpretations` REJECT a stale file rather than quietly scoring it. A
consumer may still fail soft as a crash guard, but that is not support for the
old shape.

STDLIB ONLY, deliberately. `evaluate_interpret.py` must stay free of the
pydantic-ai chain, and therefore of `client.py`, which reads API keys; a leaf
with no project imports is safe for everything here to depend on.
"""

import glob
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
RUNS_DIR = PROJECT_ROOT / "data" / "runs"
TAXONOMY_PATH = PROJECT_ROOT / "news" / "config" / "taxonomy.yaml"
ENV_PATH = PROJECT_ROOT / ".env"

# The stage-1/2 snapshot CONTRACT, stamped by join.build_snapshot and enforced by
# load_snapshot. BUMP IT on any shape change to build_snapshot or
# annotate_snapshot. INVALIDATES, never migrates -- the response to a mismatch is
# `python -m news.run`, not compatibility code.
#
# Lives in this stdlib-only leaf rather than join.py, because the interpreters
# must never import the stage-2 stack and join.py pulls spaCy via dedup.py.
SNAPSHOT_VERSION = 8

# The STAGE-3 sibling's contract and the product that wrote it. Same
# invalidate-never-migrate rule; bump on any shape change to what
# `interpreters/run.py` writes, schema changes included.
#
# THE PRODUCT STAMP IS THE POINT. The two products' reads share this file's name
# and most of its shape and fork INSIDE stage 3, so two siblings differing only
# in the meaning of their judgment fields is a mix-up nothing downstream could
# detect -- hence written and checked before the second product exists.
INTERPRETATIONS_VERSION = 2
PRODUCT = "landscape_monitor"


def latest_run() -> Path:
    """Newest stage-1/2 snapshot in data/runs/, by filename. Says nothing about
    whether the file matches the current contract -- pair it with load_snapshot,
    which is what actually enforces that."""
    runs = sorted(glob.glob(str(RUNS_DIR / "run_*.json")))
    # run_*.json also matches every SIBLING written beside a snapshot. A sibling
    # picked up here is read as a snapshot and fails the version gate, so the
    # exclusion must cover each sibling kind, not just interpretations.
    runs = [r for r in runs if not r.endswith("_interpretations.json")
            and "_sandbox_" not in Path(r).name]
    if not runs:
        raise RuntimeError("no data/runs/run_*.json found -- run `python -m news.run` first")
    return Path(runs[-1])


def load_snapshot(path: Path) -> dict:
    """Load a stage-1/2 snapshot, REFUSING one off the current contract. The only
    sanctioned way to open a snapshot.

    It rejects rather than warns because a stale file does no VISIBLE damage:
    `.get()` returns None, a prompt section vanishes, and the output stays
    plausible -- which is how a stale snapshot once produced an eval finding
    against the MODEL on a paid run. See DEVLOG 2026-07-27."""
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


def sandbox_path(run_path: Path, kind: str, unit: str) -> Path:
    """Where a PAID sandbox run records itself, beside the snapshot it used.
    Sibling to `interpretations_path`: the snapshot is never written to."""
    return run_path.with_name(f"{run_path.stem}_sandbox_{kind}_{unit}.json")


def load_interpretations(path: Path, product: str = PRODUCT) -> dict:
    """Load a stage-3 sibling, REFUSING a stale one or one another product wrote.

    The sibling half of `load_snapshot`, for the same reason: a mismatched file
    does no visible damage -- a check finds nothing to score and the report reads
    as a clean run. Scoring Product 2's file with Product 1's checks would fail
    the same way, silently and plausibly.

    A file with NO stamp is rejected too: every such file predates the fields the
    current checks read."""
    with open(path, "r", encoding="utf-8") as f:
        interp = json.load(f)
    found = interp.get("interpretations_version")
    if found != INTERPRETATIONS_VERSION:
        raise RuntimeError(
            f"{path.name} is interpretations_version {found!r}, but this code "
            f"expects {INTERPRETATIONS_VERSION}. Stage-3 siblings are disposable "
            f"and are NOT migrated -- re-run `python -m news.interpreters.run` "
            f"(PAID) against a current snapshot."
        )
    found_product = interp.get("product")
    if found_product != product:
        raise RuntimeError(
            f"{path.name} was written by product {found_product!r}, but this code "
            f"reads {product!r}. The two products' judgment fields share a shape "
            f"and not a meaning; scoring one with the other's checks is silently "
            f"wrong."
        )
    return interp


def latest_interpretations() -> Path:
    """Newest interpretations sibling in data/runs/. Same no-contract-check
    caveat as latest_run."""
    files = sorted(RUNS_DIR.glob("run_*_interpretations.json"))
    if not files:
        raise RuntimeError(
            "no data/runs/run_*_interpretations.json found -- "
            "run `python -m news.interpreters.run` first")
    return files[-1]
