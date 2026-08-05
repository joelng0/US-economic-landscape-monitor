---
paths:
  - "news/processing/scoring.py"
  - "news/processing/evaluate_dedup.py"
---

# `scoring.py` — signals + triage, NOT a blended score

- **It computes facts and shortlists; it does NOT rank importance.** No score, no
  weights, no boosts — that judgment is stage 3's. A deliberate reframe; don't
  reintroduce a weighted score.
- **Surprise = conditional-vol z-score** (EWMA, RiskMetrics λ=0.94). `kind="ret"`
  for prices, `kind="diff"` for daily FRED series — **getting this wrong
  scrambles the units.**
- **The move sorts; the co-occurring event does not.** An in-line release ranks
  low (level ≠ surprise). `co_occurring_events` is co-occurrence, **never
  causation** — daily close-to-close data cannot prove what drove a move.
- **A `release` event fires only for the `releases` group**, not every
  `release_stats` series — `GDPNOW` is a continuously-revised nowcast and would
  otherwise fake a fresh print every run.
- **`fresh_prints`** is a deterministic per-ref staleness flag; it grounds the
  interpreter's "unclear when no fresh print" fields.
- **`has_primary` does real work** — measured 12/70 shortlisted clusters (17%)
  on 2026-07-30, and it is the FIRST key in the sort chain. Don't assume it
  rarely fires.
