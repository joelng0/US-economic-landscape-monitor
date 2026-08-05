"""news/processing/scoring.py — objective signals + transparent triage.

NOT an importance scorer. It computes *facts* (things a machine measures
reliably) and does *volume reduction* (shortlist the news), then hands off; the
importance *judgment* (what leads the note, and which of the day's events drove
a move) is deferred to the stage-3 interpreter sub-agents. Design + reasoning:
DEVLOG.md 2026-07-22; there is deliberately no blended "importance number."

Two independent tracks per bucket, meeting only in the output:

  Data/price/events track (`_bucket_anchor`) -- NO news:
    * z-score every anchorable ref that has history: market price_refs (kind
      "ret") and daily FRED data_refs (rates/breakevens/credit, kind "diff"),
      via market.compute_move_zscore (EWMA conditional vol).
    * aggregate facts: max_abs_z (the standout move) + breadth (# refs |z|>=1).
    * co_occurring_events: scheduled releases whose last_updated landed in-window
      + central-bank monetary_policy statements in-window -- HONEST CO-OCCURRENCE,
      attached as context, never used to boost any ordering (we cannot prove
      causation on daily data; the move sorts, the event does not).
    * fresh_prints: per release_stats data_ref, a deterministic {fresh: bool,
      last_updated} flag -- so the stage-3 interpreter READS whether the latest
      CPI/payrolls value is a new print or a stale number, instead of guessing
      staleness (grounds the schema's "unclear when no fresh print" fields).

  News track (`_triage_clusters`) -- GDELT only:
    * tag each cluster with facts: best_credibility (max source-tier weight),
      has_primary (a tier_primary/central-bank/gov domain present), and
      n_credible_sources (distinct-domain corroboration proxy, syndication-
      contaminated so kept raw/honest). Tone is dropped on purpose.
    * shortlist top-N per bucket by a lexicographic sort (no weights).

Output: each bucket gains `anchor`, a re-sorted+sliced `clusters`, and
total/surfaced counts; the snapshot gains a top-level `bucket_ranking`
(buckets by max_abs_z). Pure -- input dicts are not mutated.
"""

from datetime import date, timedelta

from news.sources.gdelt import _normalize_domain, load_primary_domains, load_source_weights
from news.sources.market import compute_move_zscore

# --- Tunable priors (documented, not fitted -- no labeled importance truth) ---
TOP_N = 10                  # news clusters surfaced per bucket after triage
BREADTH_Z = 1.0             # |z| threshold for a ref to count toward breadth
DEFAULT_EVENT_WINDOW = 3    # days: how recent a release/statement counts as "co-occurring"
CREDIBILITY_FLOOR = None    # optional: drop clusters below this best_credibility before slicing (None = off)

# Which central-bank RSS category maps to which bucket for the co-occurrence
# gate. Only the Fed's press_monetary carries category "monetary_policy"; ECB's
# mixed "press" feed is intentionally NOT mapped (too noisy to attribute to one
# bucket) -- the full central_bank list still reaches the interpreter.
CBANK_CATEGORY_TO_BUCKET = {"monetary_policy": "monetary_policy"}

# Which FRED groups hold GENUINE discrete scheduled releases (a real calendar
# event, i.e. present in release_calendar). Only these fire a "release"
# co-occurring event. `transform=="release_stats"` alone is NOT enough: it
# describes the *math* we run, not "is a scheduled release" -- GDPNOW lives in
# `expectations` with release_stats math but is a continuously-revised nowcast,
# not a discrete release, so it must not masquerade as one. See DEVLOG 2026-07-22.
SCHEDULED_RELEASE_GROUPS = {"releases"}


def _iso_date(value: str | None) -> str | None:
    """First 10 chars of a date/last_updated string -> 'YYYY-MM-DD', or None.
    We compare dates, not times, so this sidesteps tz-aware-timestamp parsing
    (FRED's last_updated looks like '2026-07-14 08:10:40-05')."""
    if not value or len(value) < 10:
        return None
    try:
        date.fromisoformat(value[:10])
        return value[:10]
    except ValueError:
        return None


def _in_window(value: str | None, as_of: date, window_days: int) -> str | None:
    """Return the iso date if it lands within `window_days` before `as_of`
    (inclusive of the future side, for a same-day print), else None."""
    d = _iso_date(value)
    if d is None:
        return None
    return d if date.fromisoformat(d) >= as_of - timedelta(days=window_days) else None


def _find(entries: list[dict], sid: str) -> dict | None:
    for e in entries:
        if e.get("id") == sid:
            return e
    return None


def _bucket_anchor(
    bucket_name: str, bucket: dict, snapshot: dict, as_of: date, window_days: int,
) -> dict:
    """Data/price/events facts for one bucket (no news). See module docstring."""
    price_by_ticker = {e["ticker"]: e for e in snapshot.get("price", [])}
    data = snapshot.get("data", {})

    per_ref_z: list[dict] = []
    zs: list[float] = []
    events: list[dict] = []

    for ticker in bucket.get("price_refs", []):
        e = price_by_ticker.get(ticker)
        if not e or "error" in e or "history" not in e:
            continue
        r = compute_move_zscore(e["history"], kind="ret")
        per_ref_z.append({"ref": ticker, "kind": "price", "z": r["z"], "move": r["move"]})
        if r["z"] is not None:
            zs.append(r["z"])

    fresh_prints: list[dict] = []
    for ref in bucket.get("data_refs", []):
        e = _find(data.get(ref["group"], []), ref["id"])
        if not e or "error" in e:
            continue
        if e.get("transform") == "ladder" and e.get("history"):
            r = compute_move_zscore(e["history"], kind="diff")
            per_ref_z.append({"ref": ref["id"], "kind": "data", "z": r["z"], "move": r["move"]})
            if r["z"] is not None:
                zs.append(r["z"])
        elif e.get("transform") == "release_stats":
            # Deterministic freshness so the interpreter READS whether the latest
            # value is a new print (news) or a stale number it must not treat as
            # today's event. Monthly/quarterly releases are stale on most run
            # days -- this is the fact behind the schema's "unclear when no fresh
            # print" caveat, computed here instead of trusted to the model.
            stamp = e.get("last_updated") or e.get("latest_date")
            landed = _in_window(stamp, as_of, window_days)
            fresh_prints.append({
                "ref": ref["id"],
                "label": e.get("label", ref["id"]),
                "fresh": landed is not None,
                "last_updated": _iso_date(stamp),
            })
            # A genuine scheduled-release EVENT still fires only for the releases
            # group -- a continuously-revised nowcast (GDPNOW, in `expectations`)
            # is freshness-tracked above but must NOT masquerade as a release.
            if landed and ref["group"] in SCHEDULED_RELEASE_GROUPS:
                events.append({"kind": "release", "name": e.get("label", ref["id"]), "date": landed})

    for item in snapshot.get("central_bank", []):
        if CBANK_CATEGORY_TO_BUCKET.get(item.get("category")) != bucket_name:
            continue
        landed = _in_window(item.get("published"), as_of, window_days)
        if landed:
            events.append({"kind": "cbank", "name": item.get("title"), "date": landed})

    max_abs_z = max((abs(z) for z in zs), default=None)
    breadth = sum(1 for z in zs if abs(z) >= BREADTH_Z)
    return {
        "per_ref_z": per_ref_z,
        "max_abs_z": max_abs_z,
        "breadth": breadth,
        "co_occurring_events": events,
        "fresh_prints": fresh_prints,
    }


def _cluster_signals(cluster: dict, weights: dict, default: float, primary: set) -> dict:
    domains = {_normalize_domain(a.get("source")) for a in cluster.get("articles", [])}
    domains.discard("")
    return {
        "best_credibility": max((weights.get(d, default) for d in domains), default=default),
        "has_primary": any(d in primary for d in domains),
        "n_credible_sources": len(domains),
    }


def _triage_clusters(
    clusters: list[dict], weights: dict, default: float, primary: set, top_n: int,
) -> tuple[list[dict], int]:
    """Tag each cluster with credibility facts, then shortlist top-N by a
    lexicographic sort (has_primary, best_credibility, n_credible_sources, size)
    -- no weighted blend. Returns (surfaced, total_before_slice)."""
    tagged = [{**c, "signals": _cluster_signals(c, weights, default, primary)} for c in clusters]
    if CREDIBILITY_FLOOR is not None:
        tagged = [c for c in tagged if c["signals"]["best_credibility"] >= CREDIBILITY_FLOOR]
    ranked = sorted(
        tagged,
        key=lambda c: (
            c["signals"]["has_primary"],
            c["signals"]["best_credibility"],
            c["signals"]["n_credible_sources"],
            c["size"],
        ),
        reverse=True,
    )
    return ranked[:top_n], len(clusters)


def annotate_snapshot(
    snapshot: dict,
    source_weights: tuple[dict, float] | None = None,
    primary_domains: set | None = None,
    top_n: int = TOP_N,
    event_window_days: int | None = None,
) -> dict:
    """Annotate a join snapshot with objective signals + news triage. Pure --
    builds a new dict; input (incl. its big history arrays) is not mutated or
    deep-copied (unchanged sections are referenced through). Adds `anchor`,
    re-sorted+sliced `clusters`, and total/surfaced counts to each bucket, and a
    top-level `bucket_ranking` (buckets by max_abs_z, None last).
    """
    weights, default = source_weights if source_weights is not None else load_source_weights()
    primary = primary_domains if primary_domains is not None else load_primary_domains()
    as_of = date.fromisoformat(snapshot["as_of"][:10]) if snapshot.get("as_of") else date.today()
    window_days = event_window_days if event_window_days is not None else (
        snapshot.get("days_back") or DEFAULT_EVENT_WINDOW)

    new_buckets = {}
    for name, bucket in snapshot.get("buckets", {}).items():
        surfaced, total = _triage_clusters(bucket.get("clusters", []), weights, default, primary, top_n)
        new_buckets[name] = {
            **bucket,
            "anchor": _bucket_anchor(name, bucket, snapshot, as_of, window_days),
            "clusters": surfaced,
            "total_clusters": total,
            "surfaced_clusters": len(surfaced),
        }

    ranking = sorted(
        new_buckets,
        key=lambda n: (new_buckets[n]["anchor"]["max_abs_z"] is not None,
                       new_buckets[n]["anchor"]["max_abs_z"] or 0.0),
        reverse=True,
    )
    return {**snapshot, "buckets": new_buckets, "bucket_ranking": ranking}


if __name__ == "__main__":
    import sys

    from news.processing.fixtures import SCORING_FAKE_SNAPSHOT, SCORING_FAKE_WEIGHTS, SCORING_FAKE_PRIMARY

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        global passed
        passed &= ok
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    out = annotate_snapshot(
        SCORING_FAKE_SNAPSHOT,
        source_weights=SCORING_FAKE_WEIGHTS,
        primary_domains=SCORING_FAKE_PRIMARY,
        top_n=2,
    )

    ranking = out["bucket_ranking"]
    # monetary_policy has a 3-sigma rate move; inflation had a release land but ~0
    # move; geopolitical_conflict is an unscheduled shock (big move, no event).
    _check(ranking[0] == "monetary_policy",
           "bucket_ranking leads with the biggest abnormal move (monetary_policy)",
           f"got {ranking}")
    _check(ranking.index("geopolitical_conflict") < ranking.index("inflation"),
           "unscheduled shock (big z) outranks event-but-no-move (inflation)", f"got {ranking}")

    infl = out["buckets"]["inflation"]["anchor"]
    _check(infl["max_abs_z"] is not None and infl["max_abs_z"] < 1.0,
           "event-but-no-move bucket has a low max_abs_z (level != surprise)",
           f"got {infl['max_abs_z']}")
    _check(any(e["kind"] == "release" for e in infl["co_occurring_events"]),
           "the in-window CPI release is surfaced as co-occurring context, not a boost")
    # GDPNOW (a freshly-updated `expectations` nowcast) must NOT masquerade as a
    # release event, even though it is in-window and release_stats-typed.
    _check(not any(e["name"] == "Atlanta Fed GDPNow (nowcast)" for e in infl["co_occurring_events"]),
           "a fresh nowcast (expectations/release_stats) fires NO release event",
           f"got {infl['co_occurring_events']}")
    # ...but the nowcast IS freshness-tracked (fresh_prints covers all
    # release_stats series, not just scheduled releases), so the interpreter can
    # read its staleness deterministically.
    fresh_ids = {fp["ref"] for fp in infl["fresh_prints"]}
    _check("CPIAUCSL" in fresh_ids and "GDPNOW" in fresh_ids,
           "fresh_prints tracks every release_stats data_ref (CPI + the nowcast)",
           f"got {fresh_ids}")
    _check(all("fresh" in fp and "last_updated" in fp for fp in infl["fresh_prints"]),
           "each fresh_prints entry carries a deterministic fresh flag + date")

    mp = out["buckets"]["monetary_policy"]["anchor"]
    _check(any(e["kind"] == "cbank" for e in mp["co_occurring_events"]),
           "the in-window FOMC statement is surfaced as a co-occurring event")
    _check(mp["breadth"] >= 2, "monetary_policy move is broad-based (breadth>=2)", f"got {mp['breadth']}")

    # Cluster triage: a tier_primary-sourced cluster surfaces above an
    # otherwise-identical tier_3 one; tone plays no role.
    mp_clusters = out["buckets"]["monetary_policy"]["clusters"]
    _check(mp_clusters[0]["signals"]["has_primary"] is True,
           "the primary-source (central-bank domain) cluster is surfaced first")
    _check(out["buckets"]["monetary_policy"]["surfaced_clusters"] == 2
           and out["buckets"]["monetary_policy"]["total_clusters"] == 3,
           "top_n=2 keeps 2 of 3 clusters and records the total",
           f"got surfaced={out['buckets']['monetary_policy']['surfaced_clusters']} "
           f"total={out['buckets']['monetary_policy']['total_clusters']}")

    # Purity: the input snapshot was not mutated.
    _check("anchor" not in SCORING_FAKE_SNAPSHOT["buckets"]["inflation"],
           "input snapshot is not mutated (annotate builds a new dict)")

    print(f"\n{'ALL PASSED' if passed else 'SOME FAILED'}")
    sys.exit(0 if passed else 1)
