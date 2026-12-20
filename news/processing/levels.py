"""Places each measure against its benchmark and gives it a controlled word.

A level says where something is; a change says how it moved. Both are reported,
on separate lines (unemployment can be above u* and falling).

HOW A MEASURE FLOWS
  1. resolve_level()   pick the level from the snapshot entry (`level_from`).
  2.                   read the measure's cached benchmark.
  3. _position()       one of five slots, by percentile or by distance.
  4. _state_word()     the slot in the theme's own words (the word table holds
                       the economics, including the sign).
  5. _change_words()   direction and size of the change, against the measure's
                       own bands.

Also computes derived measures (e.g. the real rate, V/U) from series already
held. Stdlib only.
"""

from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
VOCABULARY_PATH = PROJECT_ROOT / "news" / "config" / "vocabulary.yaml"

# Five purely numeric slots. Their meaning (and sign) lives in vocabulary.yaml's
# word tables; there is deliberately no inversion flag.
SLOTS = ["far_below", "below", "at", "above", "far_above"]


def load_vocabulary(path: Path = VOCABULARY_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _band(value: float, ladder: list) -> str | None:
    """The word for `value` on an ordered [upper_edge, word] ladder."""
    if value is None or not ladder:
        return None
    for edge, word in ladder:
        if edge is None or value < edge:
            return word
    return ladder[-1][1]


def _edge_distance(value: float, ladder: list) -> tuple[float, float] | None:
    """(edge, distance) to the nearest closed edge of the slot, or None. Shown so
    the reader can see when a word sits right next to a boundary."""
    if value is None or not ladder:
        return None
    edges = [e for e, _ in ladder if e is not None]
    if not edges:
        return None
    nearest = min(edges, key=lambda e: abs(value - e))
    return nearest, abs(value - nearest)


def _position(level: float, bench: dict, vocab: dict) -> tuple[str | None, dict]:
    """(slot, detail): the position and the numbers behind it."""
    from news.processing.benchmarks import percentile_of

    kind = bench.get("kind")
    pos_cfg = vocab.get("position") or {}

    if kind == "percentile":
        pct = percentile_of(level, bench.get("quantiles") or {})
        if pct is None:
            return None, {"reason": "no cached quantiles for this measure"}
        detail = {
            "percentile": round(pct, 1),
            "window_start": bench.get("window_start"),
            "window_end": bench.get("window_end"),
            "window_years_actual": bench.get("window_years_actual"),
        }
        if bench.get("exclude_years"):
            detail["exclude_years"] = bench["exclude_years"]
            detail["n_excluded"] = bench.get("n_excluded")
        if bench.get("window_short"):
            detail["window_short"] = True
            detail["window_short_note"] = bench.get("window_short_note")
        if bench.get("note"):
            detail["note"] = bench["note"]
        _ladder = pos_cfg.get("by_percentile") or []
        _edge = _edge_distance(pct, _ladder)
        if _edge is not None:
            from news.processing.benchmarks import value_at_percentile
            _edge_pct, _ = _edge
            _edge_value = value_at_percentile(_edge_pct, bench.get("quantiles") or {})
            detail["nearest_edge_percentile"] = round(_edge_pct, 1)
            if _edge_value is not None:
                detail["nearest_edge_value"] = round(float(_edge_value), 4)
                detail["distance_to_edge"] = round(level - float(_edge_value), 4)
        return _band(pct, _ladder), detail

    # Same arithmetic, different claims, so the kind is passed on.
    if kind in ("target", "neutral", "published", "threshold", "rolling"):
        ref_value = bench.get("value")
        if ref_value is None:
            return None, {"reason": "benchmark has no resolved value"}
        # The benchmark's units (UNRATE is a percent; its gap to u* is points).
        # Refuse if missing rather than borrow another ladder.
        units = bench.get("units")
        if not units:
            return None, {"reason": "benchmark declares no `units`, so no distance "
                                    "ladder can be chosen"}
        family = _unit_family(units)
        ladder = (pos_cfg.get("by_distance") or {}).get(family)
        if not ladder:
            return None, {"reason": f"no distance ladder for unit family {family!r}"}
        distance = level - float(ref_value)
        detail = {
            "benchmark_value": float(ref_value),
            "distance": round(distance, 4),
            "benchmark_kind": kind,
            # Name the source of the benchmark.
            "benchmark_source": bench.get("source"),
        }
        if bench.get("ref"):
            detail["benchmark_ref"] = bench["ref"]
        if bench.get("value_date"):
            detail["benchmark_as_of"] = bench["value_date"]
        # Say when the published benchmark itself was revised.
        if bench.get("prior_value") is not None and bench["prior_value"] != ref_value:
            detail["benchmark_revised"] = True
            detail["benchmark_prior_value"] = bench["prior_value"]
            detail["benchmark_prior_as_of"] = bench.get("prior_value_date")
            detail["benchmark_revision"] = round(float(ref_value) - float(bench["prior_value"]), 4)
        if bench.get("note"):
            detail["note"] = bench["note"]
        _edge = _edge_distance(distance, ladder)
        if _edge is not None:
            _edge_at, _edge_gap = _edge
            detail["nearest_edge"] = _edge_at
            detail["distance_to_edge"] = round(_edge_gap, 4)
        return _band(distance, ladder), detail

    if kind == "none":
        # Say why there is no benchmark, where config says.
        return None, {"reason": bench.get("note")
                      or "no benchmark exists for this measure"}
    return None, {"reason": f"unknown benchmark kind {kind!r}"}


def dig(entry: dict, path: str | None):
    """Value at a dotted path such as `yoy.pct`, or None. (For a price index,
    `latest_value` is the index; the level is `yoy.pct`.)"""
    if not path:
        return None
    cur = entry
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _unit_family(units: str) -> str:
    """Unit family for the distance ladder and the bp rescale."""
    u = (units or "").lower()
    # Exact names first, so the substring rules below cannot capture them.
    if u in ("pct_yoy", "pct_mom", "pct", "pct_qoq_saar", "bp", "pp", "pp_rstar",
             "pp_utilisation", "index_sd", "index", "ratio", "count_k",
             "net_share", "net_balance", "pct_quantity", "diffusion", "money_mn"):
        return u
    if "yoy" in u:
        return "pct_yoy"
    if "sd" in u:
        return "index_sd"
    if "ratio" in u:
        return "ratio"
    if "pct" in u or "%" in u or "percent" in u:
        return "pct"
    return "index"


def _state_word(slot: str | None, theme: str, vocab: dict) -> str | None:
    if slot is None:
        return None
    themes = vocab.get("themes") or {}
    table = themes.get(theme) or themes.get("default") or {}
    return table.get(slot)


# Publisher-stated intervals: a change inside one is "not distinguishable from
# zero" rather than "flat".
PUBLISHED_UNCERTAINTY_KINDS = {"sampling_ci_90", "sampling_ci_95"}


# Units that are rates over a window. A level and change over different windows
# are flagged, since the change is then not a move in the level.
RATE_UNIT_WINDOWS = {
    "pct_yoy": "12 months",
    "pct_mom": "1 month",
    "pct_qoq_saar": "1 quarter, annualised",
}


def _change_words(change: float | None, units: str, vocab: dict,
                  measure_id: str | None = None) -> dict:
    """Direction and size of a change, using only the measure's own bands (no
    word if uncalibrated). `bp` measures are rescaled from points to basis
    points first."""
    if change is None:
        return {}
    if _unit_family(units) == "bp":
        change = change * 100.0
    dir_cfg = vocab.get("direction") or {}
    words = dir_cfg.get("words") or {}

    spec = (vocab.get("measures") or {}).get(measure_id) or {}
    if not spec:
        return {"change": round(change, 4),
                "no_bands": f"no change bands calibrated for {measure_id!r}"}
    deadband = spec.get("deadband") or 0.0
    ladder = spec.get("magnitude") or []

    out = {"change": round(change, 4)}
    unc = spec.get("uncertainty") or {}
    if unc:
        out["uncertainty"] = dict(unc)

    if abs(change) <= deadband:
        # `flat` (it did not move) vs `indistinguishable` (the publisher's
        # interval covers zero).
        key = "indistinguishable" if unc.get("kind") in PUBLISHED_UNCERTAINTY_KINDS else "flat"
        out["direction"] = words.get(key, key)
        out["magnitude"] = None
        if key == "indistinguishable":
            out["indistinguishable"] = True
        return out

    out["direction"] = words.get("up", "rising") if change > 0 else words.get("down", "falling")
    out["magnitude"] = _band(abs(change), ladder)
    return out


def resolve_level(
    measure_id: str,
    entry: dict,
    bench: dict | None,
    theme: str | None = None,
    vocab: dict | None = None,
) -> dict:
    """Place one measure. Never raises: a measure with no benchmark still
    reports its level and why it has no position."""
    vocab = vocab if vocab is not None else load_vocabulary()
    bench = bench or {}
    # The measure's config picks the word table; `theme` overrides it.
    theme = theme or bench.get("vocab_theme") or "default"

    level_path = bench.get("level_from", "latest_value")
    level_units = bench.get("level_units") or bench.get("units") or entry.get("units") or ""

    out = {
        "measure": measure_id,
        "label": entry.get("label", measure_id),
        "level": dig(entry, level_path),
        "level_from": level_path,
        "as_of": entry.get("latest_date"),
        "units": level_units,
        # Which impulse this measure may ground (read by evaluate_interpret.py).
        "axis": bench.get("axis"),
    }
    # A derived measure's inputs and the month each was read for.
    if entry.get("inputs"):
        out["inputs"] = entry["inputs"]
    if entry.get("input_dates"):
        out["input_dates"] = entry["input_dates"]

    if entry.get("error"):
        out["error"] = entry["error"]
        return out

    change = dig(entry, bench.get("change_from"))
    if change is not None:
        out["change_label"] = bench.get("change_label")
        out["change_units"] = _unit_family(bench.get("change_units") or level_units)
        out.update(_change_words(
            float(change), bench.get("change_units") or level_units, vocab,
            measure_id=measure_id))
        # Two rates over different spans: flagged, not annualised.
        _lw = RATE_UNIT_WINDOWS.get(level_units)
        _cw = RATE_UNIT_WINDOWS.get(bench.get("change_units") or level_units)
        if _lw and _cw and _lw != _cw:
            out["change_scope"] = {"level_window": _lw, "change_window": _cw}

    # Other horizons as numbers only (bands are calibrated for one horizon).
    extras = []
    for spec in (bench.get("also_changes") or []):
        val = dig(entry, spec.get("from"))
        if val is None:
            continue
        val = float(val)
        if _unit_family(bench.get("change_units") or level_units) == "bp":
            val *= 100.0
        extras.append({"from": spec.get("from"), "label": spec.get("label"),
                       "change": round(val, 4)})
    if extras:
        out["also_changes"] = extras

    if not bench or bench.get("kind") is None:
        out["position"] = None
        out["position_detail"] = {"reason": "measure has no configured benchmark"}
    elif out["level"] is None:
        out["position"] = None
        out["position_detail"] = {
            "reason": f"no value at `{level_path}` on this entry "
                      f"(the series may have no prior-year observation yet)"}
    else:
        slot, detail = _position(float(out["level"]), bench, vocab)
        out["position"] = slot
        out["position_detail"] = detail
        out["state"] = _state_word(slot, theme, vocab)

    return out


# --- Derived measures: arithmetic over series already held, with frozen inputs.

DERIVED_PATH = PROJECT_ROOT / "news" / "config" / "derived_measures.yaml"

# The only operations config may use.
DERIVED_OPS = {
    "subtract": lambda vs: None if any(v is None for v in vs) else vs[0] - vs[1],
    "divide": lambda vs: None if (any(v is None for v in vs) or not vs[1]) else vs[0] / vs[1],
}


def load_derived_config(path: Path = DERIVED_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _month_key(iso: str | None) -> tuple[int, int] | None:
    """(year, month) from an ISO date (publishers stamp months differently)."""
    if not iso:
        return None
    parts = str(iso).split("-")
    if len(parts) < 2:
        return None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None


def _value_for_month(src: dict, key: tuple[int, int]) -> tuple[float | None, str | None]:
    """(value, date) for one month from history, or (None, None)."""
    for obs_date, obs_value in (src.get("history") or []):
        if _month_key(obs_date) == key and obs_value is not None:
            return obs_value, obs_date
    # A leg may carry no retained history yet still be the month we want.
    if _month_key(src.get("latest_date")) == key:
        return src.get("latest_value"), src.get("latest_date")
    return None, None


def compute_derived(snapshot_data: dict, config: dict | None = None) -> dict:
    """{id: entry} for every derived measure, shaped like a fetched series. A
    missing input gives an `error` entry. `align: reference_month` reads every
    input for the same month."""
    config = config if config is not None else load_derived_config()
    out = {}
    for mid, spec in (config.get("measures") or {}).items():
        entry = {"label": spec.get("label", mid), "id": mid,
                 "units": spec.get("level_units")}
        try:
            op = DERIVED_OPS.get(spec.get("op"))
            if op is None:
                raise ValueError(f"unknown op {spec.get('op')!r}; "
                                 f"known: {sorted(DERIVED_OPS)}")
            legs, dates = [], []
            for inp in spec.get("inputs") or []:
                src = None
                for e in snapshot_data.get(inp["group"], []):
                    if e.get("id") == inp["id"]:
                        src = e
                        break
                if src is None or src.get("error"):
                    raise ValueError(f"input {inp['id']} unavailable")
                legs.append((inp, src))
                if src.get("latest_date"):
                    dates.append(src["latest_date"])

            align = spec.get("align")
            input_dates = {}
            if align == "reference_month":
                if not dates:
                    raise ValueError("align: reference_month needs dated inputs")
                target = _month_key(min(dates))
                vals = []
                for inp, src in legs:
                    if inp.get("from", "latest_value") != "latest_value":
                        raise ValueError(
                            f"align: reference_month requires from: latest_value, "
                            f"but {inp['id']} reads {inp.get('from')!r}")
                    val, obs_date = _value_for_month(src, target)
                    if val is None:
                        raise ValueError(
                            f"{inp['id']} has no observation for "
                            f"{target[0]:04d}-{target[1]:02d}; refusing to pair it "
                            f"with another month")
                    vals.append(val)
                    input_dates[inp["id"]] = obs_date
            elif align is not None:
                raise ValueError(f"unknown align {align!r}; known: reference_month")
            else:
                vals = [dig(src, inp.get("from", "latest_value")) for inp, src in legs]

            value = op(vals)
            if value is None:
                raise ValueError("an input had no value")
            entry["latest_value"] = value
            # Dated by the oldest input.
            entry["latest_date"] = min(dates) if dates else None
            entry["inputs"] = [f"{i['id']}" for i in spec.get("inputs") or []]
            if input_dates:
                entry["input_dates"] = input_dates
        except Exception as exc:  # noqa: BLE001 - see docstring
            entry["error"] = f"{type(exc).__name__}: {exc}"
        out[mid] = entry
    return out


def real_rate(nominal: float | None, breakeven: float | None) -> float | None:
    """Nominal yield minus the matched-maturity breakeven."""
    if nominal is None or breakeven is None:
        return None
    return nominal - breakeven


def vacancies_per_unemployed(openings: float | None, unemployed: float | None) -> float | None:
    """Job openings per unemployed person (both in thousands)."""
    if openings is None or unemployed is None or not unemployed:
        return None
    return openings / unemployed


# Breadth comes from published diffusion indexes; do not compute one here.


def soft_hard_gap(soft: list[float | None], hard: list[float | None]) -> dict | None:
    """Survey composite minus hard-data composite (inputs already
    standardised); None if either side is empty."""
    s = [v for v in soft if v is not None]
    h = [v for v in hard if v is not None]
    if not s or not h:
        return None
    s_mean = sum(s) / len(s)
    h_mean = sum(h) / len(h)
    return {
        "gap": s_mean - h_mean,
        "soft_mean": s_mean,
        "hard_mean": h_mean,
        "n_soft": len(s),
        "n_hard": len(h),
        "n_soft_missing": len(soft) - len(s),
        "n_hard_missing": len(hard) - len(h),
    }


def _run_selftest() -> bool:
    """Offline, with hand-built inputs and hand-worked answers."""
    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    vocab = load_vocabulary()

    # --- The level of a price index is its YoY rate, not the index.
    core = {"label": "Core CPI (index)", "latest_value": 332.568,
            "latest_date": "2026-06-01",
            "change": {"abs": -1.411, "pct": -0.4225},
            "yoy": {"from_date": "2025-06-01", "from_value": 321.4,
                    "abs": 11.13, "pct": 3.1}}
    bench = {"kind": "target", "value": 2.0, "units": "pct_yoy",
             "level_from": "yoy.pct", "level_units": "pct_yoy",
             "change_from": "change.pct", "change_units": "pct_mom",
             "change_label": "month-over-month",
             "source": "FOMC 2% goal"}
    r = resolve_level("CPILFESL", core, bench, theme="inflation", vocab=vocab)
    _check(r["level"] == 3.1,
           "the LEVEL is the YoY rate, not the 332.6 index print", f"got {r['level']}")
    _check(r["position"] == "far_above" and r["state"] == "well above target",
           "3.1% against a 2% target reads 'well above target'", f"got {r}")
    _check(r["position_detail"]["distance"] == 1.1,
           "...and shows the distance behind the word", f"got {r['position_detail']}")
    naive = resolve_level("CPILFESL", core, {**bench, "level_from": "latest_value"},
                          theme="inflation", vocab=vocab)
    _check(naive["level"] == 332.568 and naive["position"] == "far_above",
           "the index path still COMPUTES -- which is exactly why level_from is "
           "explicit config and never a guess", f"got {naive['level']}")
    _check(r["direction"] == "falling" and r["magnitude"] == "substantial"
           and r["change_label"] == "month-over-month",
           "a -0.42% MoM print is 'falling, substantial' on the MONTHLY scale",
           f"got {r}")

    at_target = resolve_level(
        "PCEPI", {"label": "PCE", "yoy": {"pct": 2.15}, "change": {"pct": 0.02}},
        bench, theme="inflation", vocab=vocab)
    _check(at_target["position"] == "at" and at_target["state"] == "around target",
           "2.15% sits inside the at-target band, and the word is a TOLERANCE "
           "('around'), not a claim of equality", f"got {at_target}")
    _check(at_target["direction"] == "flat" and at_target["magnitude"] is None,
           "a 0.02% move is FLAT, not 'rising slightly'", f"got {at_target}")
    # A value benchmark with no `units` is refused.
    no_units = resolve_level("GAPLIKE", {"label": "Gap (pp)", "latest_value": -0.03},
                             {"kind": "threshold", "value": 0.50, "level_units": "pp",
                              "level_from": "latest_value", "vocab_theme": "default"})
    _check(no_units["position"] is None
           and "units" in (no_units.get("position_detail") or {}).get("reason", ""),
           "a value benchmark with no `units` refuses to place itself rather than "
           "silently borrowing index's ladder",
           f"got {no_units.get('position')} / {no_units.get('position_detail')}")

    # A series with no prior-year observation has no yoy at all.
    noyoy = resolve_level("NEW", {"label": "New series", "latest_value": 1.0},
                          bench, theme="inflation", vocab=vocab)
    _check(noyoy["level"] is None and "no value at `yoy.pct`" in noyoy["position_detail"]["reason"],
           "a missing yoy degrades to a stated reason naming the path", f"got {noyoy}")

    # --- A payroll change inside BLS's 90% interval is "not distinguishable".
    pay_b = {"kind": "none", "level_from": "latest_value", "level_units": "count_k",
             "change_from": "change.abs", "change_units": "count_k",
             "change_label": "month-over-month"}
    inside = resolve_level("PAYEMS",
                           {"label": "Payrolls", "latest_value": 159_400.0,
                            "change": {"abs": 80.0}}, pay_b, vocab=vocab)
    _check(inside["direction"] == "not distinguishable from zero"
           and inside["magnitude"] is None,
           "an +80k print inside a +/-122k interval is unsignable, not 'modest'",
           f"got {inside.get('direction')}/{inside.get('magnitude')}")
    _check(inside["change"] == 80.0,
           "...and the SIGNED point estimate survives -- dropping it would "
           "discard what the print does carry", f"got {inside.get('change')}")
    _check(bool((inside.get("uncertainty") or {}).get("source")),
           "...and the interval names its publisher, or the word is uncheckable",
           f"got {inside.get('uncertainty')}")
    outside = resolve_level("PAYEMS",
                            {"label": "Payrolls", "latest_value": 159_400.0,
                             "change": {"abs": 200.0}}, pay_b, vocab=vocab)
    _check(outside["direction"] == "rising" and outside["magnitude"] == "modest",
           "a +200k print clears the interval and bands on payrolls' own history",
           f"got {outside.get('direction')}/{outside.get('magnitude')}")

    # Same units, different horizons: the same number gets different words.
    _cf = _change_words(0.25, "index_sd", vocab, measure_id="CFNAI")
    _nf = _change_words(0.25, "index_sd", vocab, measure_id="NFCI")
    _check(_cf["magnitude"] == "slight" and _nf["magnitude"] == "modest",
           "one number, two horizons, two words -- which is the whole point of "
           "per-measure bands", f"CFNAI {_cf['magnitude']} / NFCI {_nf['magnitude']}")
    # An uncalibrated measure gets a number and no word.
    _fb = _change_words(0.25, "index_sd", vocab, measure_id="NOT_CALIBRATED")
    _check(_fb.get("magnitude") is None and _fb.get("direction") is None
           and _fb.get("change") == 0.25 and "NOT_CALIBRATED" in _fb.get("no_bands", ""),
           "an uncalibrated measure keeps its number and loses only the word, "
           "naming itself so the gap is visible", f"got {_fb}")
    # Without a published interval, the word stays `flat`.
    _flatw = _change_words(0.01, "index_sd", vocab, measure_id="CFNAI")
    _check(_flatw["direction"] == "flat",
           "a measure with no published interval reads 'flat', not 'not "
           "distinguishable' -- they are a finding and an admission",
           f"got {_flatw['direction']}")

    # --- ladder entries: absolute change, not percent-of-percent ---
    lad = {"label": "2Y", "latest_value": 4.18, "latest_date": "2026-08-05",
           "changes": {"1y": {"from_value": 3.72, "abs": 0.46, "pct": 12.37}}}
    lbench = {"kind": "percentile", "quantiles": {f"{q:.2f}": float(q * 10) for q in
                                                  (0.0, 0.10, 0.50, 0.90, 1.0)},
              "window_years": 25, "window_start": "2001-08-01",
              "window_end": "2026-08-05", "window_years_actual": 25.0,
              "level_from": "latest_value", "level_units": "pct",
              "change_from": "changes.1y.abs", "change_units": "bp",
              "change_label": "year-over-year"}
    lr = resolve_level("DGS2", lad, lbench, theme="policy_stance", vocab=vocab)
    _check(lr["level"] == 4.18 and lr["change"] == 46.0,
           "a ladder entry resolves changes.1y.abs and rescales to bp -- 46bp, "
           "not 0.46 and not 12.37%", f"got {lr}")
    _check(lr["magnitude"] == "slight",
           "...and bands it on DGS2's OWN bp edges, where the median 12-month "
           "move is 70bp, so 46bp is slight", f"got {lr}")

    # --- Unemployment above u* reads as slack.
    ustar = {"kind": "published", "value": 4.4, "units": "pp", "ref": "NROU",
             "level_from": "latest_value", "level_units": "pct",
             "source": "CBO u*", "value_date": "2026-07-01"}
    loose = resolve_level("UNRATE", {"label": "Unemployment", "latest_value": 5.8},
                          ustar, theme="labour", vocab=vocab)
    _check(loose["position"] == "far_above" and loose["state"] == "substantial slack",
           "unemployment far ABOVE u* reads slack, not tight", f"got {loose}")
    # No change words in state tables.
    _CHANGE_WORDS = ("loosening", "tightening", "rising", "falling", "contracting",
                     "improving", "worsening", "widening", "narrowing", "drifting")
    _leaks = [(t, s, w) for t, tbl in (vocab.get("themes") or {}).items()
              for s, w in tbl.items()
              if any(c in str(w).lower() for c in _CHANGE_WORDS)]
    _check(not _leaks, "no state word is a CHANGE word -- that is the direction "
           "line's job", f"leaked {_leaks}")

    # Every vocab_theme must exist.
    import yaml as _yaml
    _defined = set((vocab.get("themes") or {}))
    _cfgs = [PROJECT_ROOT / "news" / "config" / "benchmarks.yaml", DERIVED_PATH]
    _refs = {}
    for _cfg in _cfgs:
        with open(_cfg, "r", encoding="utf-8") as _f:
            for _mid, _spec in (_yaml.safe_load(_f)["measures"] or {}).items():
                if _spec.get("vocab_theme"):
                    _refs[_mid] = _spec["vocab_theme"]
    _dangling = {m: t for m, t in _refs.items() if t not in _defined}
    _check(not _dangling, "every configured vocab_theme exists in vocabulary.yaml",
           f"dangling {_dangling}")

    # A percentile or rolling benchmark may not feed a verdict table ("around
    # balance"): a rank says nothing about equilibrium.
    from news.processing.benchmarks import KIND_REFERENCE, VALID_KINDS
    _claims = vocab.get("theme_claims") or {}
    _kinds = {}
    for _cfg in _cfgs:
        with open(_cfg, "r", encoding="utf-8") as _f:
            for _mid, _spec in (_yaml.safe_load(_f)["measures"] or {}).items():
                _kinds[_mid] = (_spec.get("benchmark") or {}).get("kind", "none")

    # Every table and kind must be classified.
    _unclassed_t = sorted(_defined - set(_claims))
    _check(not _unclassed_t,
           "every vocabulary table is classified verdict/position in theme_claims",
           f"unclassified: {_unclassed_t}")
    _stray_t = sorted(set(_claims) - _defined)
    _check(not _stray_t, "theme_claims names no table that does not exist",
           f"stray: {_stray_t}")
    _bad_claim = {t: c for t, c in _claims.items() if c not in ("verdict", "position")}
    _check(not _bad_claim, "every theme_claims value is verdict or position",
           f"bad: {_bad_claim}")
    _unclassed_k = sorted(VALID_KINDS - set(KIND_REFERENCE))
    _check(not _unclassed_k,
           "every benchmark kind declares what reference it supplies",
           f"unclassified: {_unclassed_k}")

    _violations = {
        _mid: f"{_kinds[_mid]}({KIND_REFERENCE.get(_kinds[_mid])}) -> {_t}"
        for _mid, _t in _refs.items()
        if KIND_REFERENCE.get(_kinds.get(_mid)) == "distributional"
        and _claims.get(_t) == "verdict"
    }
    _check(not _violations,
           "no distributional benchmark feeds a verdict table -- a rank cannot "
           "support a claim about equilibrium", f"violations: {_violations}")

    # Every measure needs an `axis`.
    _VALID_AXES = {"growth", "inflation", "neither"}
    _axes = {}
    for _cfg in _cfgs:
        with open(_cfg, "r", encoding="utf-8") as _f:
            for _mid, _spec in (_yaml.safe_load(_f)["measures"] or {}).items():
                _axes[_mid] = _spec.get("axis")
    _bad_axis = {m: a for m, a in _axes.items() if a not in _VALID_AXES}
    _check(not _bad_axis, "every measure carries a valid axis (growth/inflation/neither)",
           f"bad or missing: {_bad_axis}")
    # All three axis values are in use.
    _check(len(set(_axes.values())) == 3,
           "all three axis values are in use", f"got {sorted(set(_axes.values()))}")

    # `bp`: 4.18 -> 4.65 is +47bp, looked up in basis points.
    _bp = _change_words(0.47, "bp", vocab, measure_id="DGS2")
    _check(_bp["change"] == 47.0 and _bp["direction"] == "rising",
           "a pp change on a bp measure is converted to basis points", f"got {_bp}")
    _check(_bp["magnitude"] == "slight",
           "...and banded on DGS2's own bp edges, not read as 0.47", f"got {_bp}")
    _check(_change_words(0.03, "bp", vocab, measure_id="DGS2")["direction"] == "flat",
           "3bp is inside DGS2's 9bp deadband -- flat, not rising")
    _check(_change_words(0.47, "pp", vocab, measure_id="UNRATE")["change"] == 0.47,
           "a pp measure is NOT rescaled")

    # --- Two rates over two windows are flagged.
    _mm = {"label": "Core CPI", "latest_value": 328.0,
           "yoy": {"pct": 2.47}, "change": {"pct": 0.2154}}
    _mmb = {"kind": "none", "level_from": "yoy.pct", "level_units": "pct_yoy",
            "change_from": "change.pct", "change_units": "pct_mom",
            "change_label": "month-over-month"}
    _mr = resolve_level("CPILFESL", _mm, _mmb, vocab=vocab)
    _check(_mr.get("change_scope") == {"level_window": "12 months",
                                       "change_window": "1 month"},
           "a 12-month level beside a 1-month change is flagged as two windows, "
           "so the direction word cannot read as a move in the level",
           f"got {_mr.get('change_scope')}")
    # ...but a quantity with a YoY change is not.
    _q = resolve_level("JTSJOL", {"label": "Openings", "latest_value": 7200.0,
                                  "yoy": {"pct": -8.0}},
                       {"kind": "none", "level_from": "latest_value",
                        "level_units": "index", "change_from": "yoy.pct",
                        "change_units": "pct_quantity"}, vocab=vocab)
    _check("change_scope" not in _q,
           "a QUANTITY level with a rate change is not flagged -- the two are "
           "different kinds of thing, not two windows on one kind",
           f"got {_q.get('change_scope')}")
    _check(all(u in RATE_UNIT_WINDOWS for u in ("pct_yoy", "pct_mom")),
           "the rate-unit window map covers the units actually configured; a "
           "missing one disables the flag silently")

    # `threshold` places a level like the other value kinds.
    _thr = _position(0.46, {"kind": "threshold", "value": 0.0, "units": "pp"}, vocab)
    _check(_thr[0] == "above" and _thr[1]["benchmark_kind"] == "threshold",
           "a threshold benchmark places the level and keeps its kind", f"got {_thr}")
    tight = resolve_level("UNRATE", {"label": "Unemployment", "latest_value": 3.2},
                          ustar, theme="labour", vocab=vocab)
    _check(tight["position"] == "far_below" and tight["state"] == "very tight",
           "unemployment far BELOW u* reads 'very tight'", f"got {tight}")
    # ...while a theme whose economics runs WITH the number is untouched by it.
    hot = resolve_level("CPILFESL", {"label": "Core CPI", "yoy": {"pct": 4.0}},
                        bench, theme="inflation", vocab=vocab)
    _check(hot["state"] == "well above target",
           "a with-the-number theme is unaffected by the labour convention", f"got {hot}")
    _check(loose["position_detail"]["benchmark_source"] == "CBO u*"
           and loose["position_detail"]["benchmark_ref"] == "NROU",
           "a published benchmark NAMES whose estimate it is", f"got {loose['position_detail']}")

    # --- percentile ladder, and the window riding along with the claim ---
    quants = {f"{q:.2f}": float(q * 100) for q in
              (0.0, 0.01, 0.05, 0.10, 0.20, 0.30, 0.40, 0.50,
               0.60, 0.70, 0.80, 0.90, 0.95, 0.99, 1.0)}
    pbench = {"kind": "percentile", "quantiles": quants, "window_years": 25,
              "window_start": "2001-08-01", "window_end": "2026-08-05",
              "window_years_actual": 25.0, "units": "pct"}
    p = resolve_level("DGS10", {"label": "10Y", "latest_value": 95.0}, pbench, vocab=vocab)
    _check(p["position"] == "far_above" and p["position_detail"]["percentile"] > 90,
           "a value at the 95th percentile reads 'far_above'", f"got {p}")
    _check(p["position_detail"]["window_start"] == "2001-08-01",
           "the percentile ALWAYS carries its window -- the claim is meaningless without it")

    short = {**pbench, "window_short": True, "window_years_actual": 3.0,
             "window_short_note": "Requested 25y; the source holds only 3.0y"}
    ps = resolve_level("BAMLH0A0HYM2", {"label": "HY OAS", "latest_value": 95.0},
                       short, vocab=vocab)
    _check(ps["position_detail"].get("window_short") is True,
           "a shortened window is carried through to the consumer, not dropped here",
           f"got {ps['position_detail']}")

    # --- honest degradation ---
    nb = resolve_level("PAYEMS", {"label": "Payrolls", "latest_value": 159400.0},
                       {"kind": "none"}, vocab=vocab)
    _check(nb["level"] == 159400.0 and nb["position"] is None and "reason" in nb["position_detail"],
           "a measure with no benchmark still reports its LEVEL and says why", f"got {nb}")
    missing = resolve_level("XX", {"label": "X", "latest_value": None}, bench, vocab=vocab)
    _check(missing["position"] is None and "reason" in missing["position_detail"],
           "a missing value degrades to a stated reason, never an invented position")
    errored = resolve_level("YY", {"label": "Y", "error": "HTTPError: 500"}, bench, vocab=vocab)
    _check(errored.get("error") and "position" not in errored,
           "an errored entry passes its error through and claims nothing")

    # --- derived measures ---
    _check(real_rate(4.2, 2.4) is not None and abs(real_rate(4.2, 2.4) - 1.8) < 1e-9,
           "real_rate is nominal minus breakeven")
    _check(real_rate(4.2, None) is None, "a missing leg makes the real rate None, not a guess")
    _check(abs(vacancies_per_unemployed(7600.0, 6900.0) - 1.1014) < 1e-3,
           "V/U divides openings by unemployed")
    _check(vacancies_per_unemployed(7600.0, 0) is None, "V/U guards divide-by-zero")

    _check("diffusion" not in globals(),
           "breadth is CONSUMED (CFNAIDIFF), not computed here -- no diffusion "
           "helper survives to be wired to an inadequate component set")

    g = soft_hard_gap([1.0, 2.0], [0.0, 0.0])
    _check(abs(g["gap"] - 1.5) < 1e-9 and g["n_soft"] == 2 and g["n_hard"] == 2,
           "soft_hard_gap differences the two standardised means", f"got {g}")
    _check(soft_hard_gap([1.0], []) is None,
           "a gap computed from ONE side is not a gap -- returns None")

    # --- the vocabulary config is internally coherent ---
    for theme, table in (vocab.get("themes") or {}).items():
        missing_slots = [s for s in SLOTS if s not in table]
        _check(not missing_slots, f"theme '{theme}' defines all five position slots",
               f"missing {missing_slots}")
    # No family-level change bands (they would be read by nothing).
    _check("magnitude" not in vocab and "flat_within" not in (vocab.get("direction") or {}),
           "no unit-family change bands remain -- bands are per measure, and a "
           "family table here would be read by nothing")
    for family, ladder in ((vocab.get("position") or {}).get("by_distance") or {}).items():
        _check(ladder[-1][0] is None,
               f"distance ladder '{family}' ends in a catch-all", f"got {ladder[-1]}")

    # --- the theme comes from CONFIG, not from the caller ---
    themed = resolve_level("CPILFESL", core, bench, vocab=vocab)   # no theme= passed
    _check(themed["state"] is None or themed["state"] == "well below its benchmark"
           or "benchmark" in (themed["state"] or ""),
           "with no vocab_theme configured, wording falls back to the generic default",
           f"got {themed.get('state')}")
    cfg_themed = resolve_level("CPILFESL", core, {**bench, "vocab_theme": "inflation"},
                               vocab=vocab)
    _check(cfg_themed["state"] == "well above target",
           "a configured vocab_theme selects that theme's words without the caller "
           "naming it", f"got {cfg_themed.get('state')}")

    # --- the real config is coherent with the vocabulary and the ladders ---
    from news.processing.benchmarks import load_benchmark_config
    real_cfg = load_benchmark_config()

    # Every measure with a change line has calibrated bands...
    _cal = set(vocab.get("measures") or {})
    _needs = {mid for mid, s in real_cfg["measures"].items() if s.get("change_from")}
    _check(_needs <= _cal,
           "every measure with a change line has its own bands",
           f"uncalibrated: {sorted(_needs - _cal)}")
    # ...and no bands exist for a measure without one.
    _check(_cal <= _needs,
           "...and no calibrated measure lacks a change line",
           f"orphaned bands: {sorted(_cal - _needs)}")
    _orphan_units = {mid: s.get("change_units") for mid, s in real_cfg["measures"].items()
                     if s.get("change_units") and not s.get("change_from")}
    _check(not _orphan_units,
           "no measure carries change_units without a change_from -- units for a "
           "line that does not exist", f"got {_orphan_units}")
    # Distance ladders exist for every benchmark's units.
    dist_families = set(((vocab.get("position") or {}).get("by_distance") or {}))
    DIST_KINDS = ("target", "neutral", "published", "threshold")
    bad_dist = {}
    for _cfg in (real_cfg, load_derived_config()):
        for _mid, _sp in (_cfg.get("measures") or {}).items():
            _bm = _sp.get("benchmark") or {}
            if _bm.get("kind") in DIST_KINDS:
                _fam = _unit_family(_bm.get("units") or "")
                # A distance is in points, never `pct`.
                if _fam not in dist_families:
                    bad_dist[_mid] = f"{_bm.get('units')!r} -> {_fam!r}"
    _check(not bad_dist,
           "every distance-benchmarked measure has a by_distance ladder for its "
           "BENCHMARK units, and none of them is the relative-percent family",
           f"got {bad_dist}")
    # A change path identical to the level path reports the same number twice.
    dup = {mid: s["level_from"] for mid, s in real_cfg["measures"].items()
           if s.get("change_from") and s.get("change_from") == s.get("level_from")}
    _check(not dup, "no measure's change_from duplicates its level_from", f"got {dup}")

    # --- per-measure change bands -------------------------------------------
    per_measure = vocab.get("measures") or {}
    _all_specs = {}
    for _cfg in (real_cfg, load_derived_config()):
        _all_specs.update(_cfg.get("measures") or {})

    _dangling_m = sorted(set(per_measure) - set(_all_specs))
    _check(not _dangling_m,
           "every calibrated measure exists in benchmarks.yaml or "
           "derived_measures.yaml", f"unknown: {_dangling_m}")

    # fred_series.yaml and benchmarks.yaml hold the same series.
    with open(PROJECT_ROOT / "news" / "config" / "fred_series.yaml", "r",
              encoding="utf-8") as _f:
        _fred_cfg = _yaml.safe_load(_f) or {}
    _fred_ids = {_e["id"] for _k, _v in _fred_cfg.items()
                 if isinstance(_v, list)
                 for _e in _v if isinstance(_e, dict) and _e.get("id")}
    _bench_ids = set(real_cfg.get("measures") or {})
    _derived_ids = set((load_derived_config().get("measures") or {}))
    _unbenchmarked = sorted(_fred_ids - _bench_ids)
    _check(not _unbenchmarked,
           "every fetched FRED series has a benchmarks.yaml entry -- one that "
           "does not is fetched and retained but reaches no desk",
           f"fetched but unbenchmarked: {_unbenchmarked}")
    _unfetched = sorted(_bench_ids - _fred_ids - _derived_ids)
    _check(not _unfetched,
           "every benchmarked measure is either fetched or derived",
           f"benchmarked but never fetched: {_unfetched}")

    for _mid, _spec in per_measure.items():
        _lad = _spec.get("magnitude") or []
        _check(bool(_lad) and _lad[-1][0] is None,
               f"'{_mid}' magnitude ladder ends in a catch-all", f"got {_lad[-1:]}")
        _check(_spec.get("deadband") is not None,
               f"'{_mid}' states a deadband -- a missing one defaults to 0.0 and "
               f"reports rounding as a move")

    # Bands describe the same horizon as the rendered change.
    _hz_mismatch = {
        mid: f"vocab {spec.get('horizon')!r} vs benchmarks "
             f"{_all_specs.get(mid, {}).get('change_from')!r}"
        for mid, spec in per_measure.items()
        if spec.get("horizon") != _all_specs.get(mid, {}).get("change_from")}
    _check(not _hz_mismatch,
           "every calibrated measure's horizon matches its change_from",
           f"got {_hz_mismatch}")

    # A published interval states its value and publisher.
    _bad_unc = {}
    for _mid, _spec in per_measure.items():
        _u = _spec.get("uncertainty") or {}
        if _u.get("kind") in PUBLISHED_UNCERTAINTY_KINDS:
            if _u.get("value") is None or not _u.get("source"):
                _bad_unc[_mid] = _u
        elif _u and _u.get("kind") != "none_published":
            _bad_unc[_mid] = _u
    _check(not _bad_unc,
           "every published-uncertainty block carries a value and a source, and "
           "no unknown uncertainty kind is used", f"got {_bad_unc}")

    # Print calibration coverage.
    print(f"\n[levels] {len(per_measure)} measures calibrated, "
          f"{len(_needs)} render a change line, "
          f"{len(_needs - _cal)} uncalibrated")

    print(f"\n[levels self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    sys.exit(0 if _run_selftest() else 1)
