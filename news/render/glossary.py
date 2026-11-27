"""The reader's glossary: what each measure is, what it is compared with, how to
read it, and what each desk's answer words mean.

THREE SOURCES, each owning one field, so a re-fetch never touches reviewed text:
  * `what`          -- the first sentences of FRED's own series notes, fetched
                       with `--fetch` and cleaned (codes, formulas, urls cut).
                       Official text; we do not write it.
  * `compared_with` -- generated from `benchmarks.yaml` / `derived_measures.yaml`,
                       so the glossary can never disagree with the benchmark the
                       desk was actually shown.
  * `how_to_read`, `states`, `concepts` -- hand-written plain language, reviewed
                       by a person. `--fetch` fills only missing machine fields.

The page reads `news/config/glossary.yaml` and never fetches; a missing file
renders with no definitions rather than failing.

CLI: python -m news.render.glossary [--fetch] [--self-test]
"""

import re
import sys
from pathlib import Path

import yaml

from news.interpreters.paths import PROJECT_ROOT

GLOSSARY_PATH = PROJECT_ROOT / "news" / "config" / "glossary.yaml"
CONFIG_DIR = PROJECT_ROOT / "news" / "config"
MAX_WHAT_CHARS = 320

_DROP_SENTENCE = re.compile(
    r"https?://|www\.|account code|source code is|copyright|\(\(\(|\^|=|"
    r"starting with the update|for more information|see the|please", re.I)


def load_glossary(path: Path = GLOSSARY_PATH) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


def clean_fred_note(text: str | None) -> str:
    """The first one or two plain sentences of a FRED note. Sentences carrying
    a url, an account or source code, a formula or a copyright line are cut;
    what survives is capped, at a sentence boundary where possible."""
    text = re.sub(r"\s+", " ", text or "").strip()
    text = re.sub(r"^BEA Account Code:\s*\S+\s*", "", text, flags=re.I)
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z(])", text)
    kept = [s.strip() for s in sentences if s.strip() and not _DROP_SENTENCE.search(s)]
    out = ""
    for s in kept[:2]:
        if out and len(out) + len(s) + 1 > MAX_WHAT_CHARS:
            break
        out = f"{out} {s}".strip()
    if len(out) > MAX_WHAT_CHARS:
        out = out[:MAX_WHAT_CHARS].rsplit(" ", 1)[0] + "…"
    return out


def compared_with(benchmark: dict | None) -> str:
    """One factual line naming the benchmark a measure is read against."""
    bm = benchmark or {}
    kind = bm.get("kind")
    source = (bm.get("source") or "").split(";")[0].strip()
    if kind in ("target", "neutral", "threshold", "published"):
        value = bm.get("value")
        lead = {"target": "The goal", "neutral": "A neutral level",
                "threshold": "A fixed boundary", "published": "A published estimate"}[kind]
        figure = f" of {value}" if isinstance(value, (int, float)) else ""
        return f"{lead}{figure}" + (f": {source}." if source else ".")
    if kind == "percentile":
        years = bm.get("window_years")
        return (f"Its own history over the last {years} years." if years
                else "Its own history.")
    if kind == "rolling":
        return "Its own recent trailing average."
    if kind == "none":
        return "No benchmark: no single reference level is valid for it."
    return ""


def _measure_index() -> dict:
    """{id: {label, benchmark, fred}} for every measure a desk can cite."""
    with open(CONFIG_DIR / "benchmarks.yaml", encoding="utf-8") as f:
        bench = (yaml.safe_load(f) or {}).get("measures") or {}
    with open(CONFIG_DIR / "derived_measures.yaml", encoding="utf-8") as f:
        derived = (yaml.safe_load(f) or {}).get("measures") or {}
    with open(CONFIG_DIR / "fred_series.yaml", encoding="utf-8") as f:
        fred_cfg = yaml.safe_load(f) or {}
    fred = {}

    def walk(o):
        if isinstance(o, dict):
            if "id" in o:
                fred[o["id"]] = o
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(fred_cfg)

    index = {}
    for mid, spec in bench.items():
        if isinstance(spec, dict) and "benchmark" in spec:
            index[mid] = {"label": (fred.get(mid) or {}).get("label") or mid,
                          "benchmark": spec.get("benchmark"), "fred": mid in fred}
    for mid, spec in derived.items():
        if isinstance(spec, dict):
            index[mid] = {"label": spec.get("label") or mid,
                          "benchmark": spec.get("benchmark"), "fred": False}
    return index


def build(fetch: bool = False, path: Path = GLOSSARY_PATH) -> dict:
    """Fill MACHINE fields (`label`, `what`, `compared_with`) for every measure,
    keeping every hand-written field untouched."""
    glossary = load_glossary(path)
    measures = glossary.setdefault("measures", {})
    client = None
    if fetch:
        # Imported here: only the fetch path needs a FRED key; the page never does.
        from news.sources.fred import _get_client
        client = _get_client()
    for mid, info in _measure_index().items():
        entry = measures.setdefault(mid, {})
        entry["label"] = info["label"]
        entry["compared_with"] = compared_with(info["benchmark"])
        if client is not None and info["fred"] and not entry.get("what"):
            try:
                entry["what"] = clean_fred_note(client.get_series_info(mid).get("notes"))
                if entry["what"]:
                    entry["what_source"] = "FRED series notes"
            except Exception as exc:  # noqa: BLE001 - one series must not sink the rest
                print(f"[glossary] {mid}: FRED notes unavailable ({type(exc).__name__})")
        entry.setdefault("how_to_read", "")
    glossary.setdefault("concepts", {})
    glossary.setdefault("states", {})
    with open(path, "w", encoding="utf-8") as f:
        f.write("# The reader's glossary. `what` comes from FRED's notes and\n"
                "# `compared_with` from benchmarks.yaml (both machine-written by\n"
                "# `python -m news.render.glossary --fetch`); `how_to_read`, `states`\n"
                "# and `concepts` are hand-written and reviewed. A re-fetch never\n"
                "# overwrites a hand-written field.\n")
        yaml.safe_dump(glossary, f, sort_keys=True, allow_unicode=True, width=88)
    return glossary


def _run_selftest() -> bool:
    import tempfile

    passed = True

    def check(name, ok):
        nonlocal passed
        print(f"  [{'ok' if ok else 'FAIL'}] {name}")
        passed &= bool(ok)

    note = ("BEA Account Code: DPCCRG  The PCE price index measures the prices people "
            "pay. It captures inflation across consumer spending. See the release at "
            "https://www.bea.gov/x for detail.")
    check("account codes and urls are cut, the plain sentences kept",
          clean_fred_note(note) == "The PCE price index measures the prices people "
                                   "pay. It captures inflation across consumer spending.")
    check("a formula sentence is cut",
          "^" not in clean_fred_note("This is expected inflation. Built as: "
                                     "((1+x)^10)^0.2. More text here."))
    check("output is capped", len(clean_fred_note("Word " * 300 + ".")) <= MAX_WHAT_CHARS + 1)
    check("compared_with names a target and its source",
          compared_with({"kind": "target", "value": 2.0, "source": "FOMC 2% goal; more"})
          == "The goal of 2.0: FOMC 2% goal.")
    check("compared_with states a percentile window",
          compared_with({"kind": "percentile", "window_years": 23})
          == "Its own history over the last 23 years.")
    with tempfile.TemporaryDirectory() as tmp:
        check("a missing glossary loads as empty", load_glossary(Path(tmp) / "x.yaml") == {})
        path = Path(tmp) / "g.yaml"
        path.write_text("measures:\n  UNRATE:\n    how_to_read: hand text\n", encoding="utf-8")
        built = build(fetch=False, path=path)
        check("build keeps hand-written text and adds machine fields",
              built["measures"]["UNRATE"]["how_to_read"] == "hand text"
              and built["measures"]["UNRATE"]["compared_with"].startswith("A published"))
        check("every benchmarked measure gets an entry",
              len(built["measures"]) >= 60)
    print("[glossary self-test] " + ("PASSED" if passed else "FAILED"))
    return passed


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if "--self-test" in sys.argv:
        sys.exit(0 if _run_selftest() else 1)
    g = build(fetch="--fetch" in sys.argv)
    filled = sum(1 for m in g["measures"].values() if m.get("what"))
    print(f"[glossary] wrote {GLOSSARY_PATH} -- {len(g['measures'])} measures, "
          f"{filled} with FRED text")
