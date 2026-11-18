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
SNAPSHOT_VERSION = 13

# The STAGE-3 sibling's contract and the product that wrote it. Same
# invalidate-never-migrate rule; bump on any shape change to what
# `interpreters/run.py` writes, schema changes included.
#
# THE PRODUCT STAMP IS THE POINT. The two products' reads share this file's name
# and most of its shape and fork INSIDE stage 3, so two siblings differing only
# in the meaning of their judgment fields is a mix-up nothing downstream could
# detect -- hence written and checked before the second product exists.
INTERPRETATIONS_VERSION = 3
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


def sandbox_path(run_path: Path, kind: str, unit: str, model: str | None = None) -> Path:
    """Where a PAID sandbox run records itself, beside the snapshot it used.
    Sibling to `interpretations_path`: the snapshot is never written to.

    The MODEL and a UTC stamp are in the name: a sweep runs the same kind and
    unit once per candidate, and a name without them let each paid run
    overwrite the last."""
    import secrets
    from datetime import datetime, timezone

    # The random suffix, not the clock, guarantees uniqueness: Windows can hand
    # two back-to-back calls the same microsecond.
    stamp = (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
             + "_" + secrets.token_hex(3))
    tag = "".join(c if c.isalnum() or c in "-." else "-" for c in model) if model else ""
    return run_path.with_name(
        f"{run_path.stem}_sandbox_{kind}_{unit}{'_' + tag if tag else ''}_{stamp}.json")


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


def _run_selftest() -> bool:
    """Offline. Both gates are REJECTION paths, and a rejection path is only
    known to work when it has been seen to reject -- the happy path passes
    identically whether the check is present or not, which is how the library
    entry point went years without one (DEVLOG 2026-09-24)."""
    import tempfile

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    def _refuses(fn, path, why: str) -> bool:
        try:
            fn(path)
        except RuntimeError as exc:
            return why in str(exc)
        return False

    tmp = Path(tempfile.mkdtemp())

    def _write(name: str, payload: dict) -> Path:
        q = tmp / name
        with open(q, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        return q

    good = _write("run_ok.json", {"snapshot_version": SNAPSHOT_VERSION, "as_of": "x"})
    _check(load_snapshot(good).get("as_of") == "x",
           "a current snapshot loads")
    _check(_refuses(load_snapshot,
                    _write("run_old.json", {"snapshot_version": SNAPSHOT_VERSION - 1}),
                    "snapshot_version"),
           "a STALE snapshot_version is refused")
    _check(_refuses(load_snapshot,
                    _write("run_ahead.json", {"snapshot_version": SNAPSHOT_VERSION + 1}),
                    "snapshot_version"),
           "a FUTURE snapshot_version is refused too -- this contract does not "
           "migrate in either direction")
    _check(_refuses(load_snapshot, _write("run_none.json", {"as_of": "x"}),
                    "snapshot_version"),
           "an UNSTAMPED snapshot is refused -- absent is not the same as valid")

    ok_interp = {"interpretations_version": INTERPRETATIONS_VERSION,
                 "product": PRODUCT, "interpretations": {}}
    _check(load_interpretations(_write("i_ok.json", ok_interp)) is not None,
           "a current sibling loads")
    _check(_refuses(load_interpretations,
                    _write("i_old.json", {**ok_interp,
                                          "interpretations_version":
                                              INTERPRETATIONS_VERSION - 1}),
                    "interpretations_version"),
           "a STALE interpretations_version is refused")
    _check(_refuses(load_interpretations,
                    _write("i_other.json", {**ok_interp, "product": "shadow_book"}),
                    "product"),
           "a sibling the OTHER product wrote is refused -- the two share a "
           "field shape and not a meaning")
    _check(_refuses(load_interpretations, _write("i_bare.json", {"x": 1}),
                    "interpretations_version"),
           "an unstamped sibling is refused")

    # The sibling names must not collide with what `latest_run` globs, or a
    # sibling gets read back as a snapshot and fails the gate above.
    run = Path("data/runs/run_20260101T000000Z.json")
    sib = interpretations_path(run)
    sand = sandbox_path(run, "consistency", "growth")
    _check(sib.name == "run_20260101T000000Z_interpretations.json",
           f"interpretations_path names the sibling predictably", sib.name)
    _check(sib != run and sand != run,
           "neither sibling is ever the source snapshot -- a failed write must "
           "not corrupt a paid-for run")
    _check("_sandbox_" in sand.name and sand.name.endswith(".json"),
           f"sandbox_path is distinguishable from the interpretations sibling",
           sand.name)
    _a = sandbox_path(run, "consistency", "growth", "deepseek-v4-pro")
    _b = sandbox_path(run, "consistency", "growth", "claude-sonnet-5-5")
    _check(_a != _b and "deepseek-v4-pro" in _a.name
           and sandbox_path(run, "placebo", "growth", "x") != sandbox_path(run, "placebo", "growth", "x"),
           "two candidates -- or one candidate twice -- never share a sandbox file",
           f"{_a.name} / {_b.name}")

    print(f"[paths self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    if [a for a in sys.argv[1:] if a != "--self-test"]:
        print("usage: python -m news.interpreters.paths [--self-test]",
              file=sys.stderr)
        sys.exit(2)
    sys.exit(0 if _run_selftest() else 1)
