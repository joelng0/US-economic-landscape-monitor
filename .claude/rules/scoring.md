---
paths:
  - "news/processing/scoring.py"
  - "news/processing/evaluate_dedup.py"
---

# `scoring.py` — signals + triage, NOT a blended score

- **It computes facts and shortlists; it does NOT rank importance.** No score, no
  weights, no boosts — that judgment is stage 3's. A deliberate reframe; don't
  reintroduce a weighted score.
- **NO MARKET-REACTION MAGNITUDE IS EMITTED, and re-adding one is a decision,
  not a fix.** Standardising a move against the instrument's own recent
  volatility measures its distance from what was already PRICED — a fact about
  the consensus, not about the economy — and this project judges on level,
  persistence and breadth. A fully anticipated tariff still raises prices; six
  months of restrictive policy generates no surprises at all. The `per_ref_z`,
  `max_abs_z`, `reaction_breadth`, `n_scored_refs` and `bucket_ranking` fields
  are **retired**; a self-test asserts no bucket carries one and that no
  top-level ranking exists. (`DEVLOG.md` 2026-08-06, 2026-08-18.)
- **The primitive survives, uncalled, in `sources/market.py`** — it is the right
  tool for Product 2's priced-vs-mispriced read, and a plausible future data-QC
  check. Its own `__main__` is its only caller. Do not import it here.
- **It filtered nothing anyway.** News triage sorts by credibility and primary
  source, and `co_occurring_events` is a pure calendar join — so the "surprise
  filters the inbox" framing described an intent this module never implemented.
  Deleting the fields cost no filtering behaviour.
- **BREADTH IS ECONOMIC, and there is no longer a second thing called breadth.**
  Dispersion across a unit's measures is one of the three legs of importance and
  belongs to the model's `measure_breadth`, read off the routed measures and the
  published diffusion series among them. A count of markets that moved must not
  be reintroduced under any name — it put a number labelled *breadth* in front of
  a desk filling the field this project reserves for importance.
- **A PRICE REACHES THE DESK ONLY AS A BENCHMARKED LEVEL.** Instruments carrying
  expectations (breakevens, curve slope, real rate vs r\*, credit spreads, the
  conditions composites) have levels and benchmarks and route normally. An
  instrument with no benchmark now contributes nothing to `evidence` — its only
  former output was a reaction magnitude. That is the intended loss.
- **`all_levels` IS THE AUTHORITATIVE LEVELS LAYER; `_bucket_levels` IS A VIEW.**
  Levels were computed only per bucket, off `data_refs` — and a bucket tag is
  NEWS routing, which the universal gauges deliberately do not carry. So an
  untagged measure got **no level at all**, reaching the prompt as a bare value
  with no benchmark, no percentile and no state word. `financial_conditions` was
  missing NFCI and ANFCI while its own brief says to start from the composites.
  Every benchmarked measure is now placed ONCE at `snapshot["levels"]`; the
  per-bucket list is a filtered view. Measured: 98 bucket rows for 59 measures,
  four of them placed nowhere.
- **`fresh_prints` must carry VALUES, not just a staleness flag.** `release_stats`
  computes `latest_value`/`change`/`yoy` upstream, and today none of it reaches
  the prompt — so the inflation theme is asked to judge inflation without ever
  being shown the inflation rate. Levels and their benchmarks are the point; the
  flag alone is not.
- **`co_occurring_events` IS A CALENDAR JOIN — co-occurrence, never causation.**
  It says a release or a statement landed in the window, and nothing more; daily
  close-to-close data cannot prove what drove anything, which is why nothing is
  ranked or paired here. It is context for the levels, not evidence about them.
- **A `release` event fires only for the `releases` group**, not every
  `release_stats` series — `GDPNOW` is a continuously-revised nowcast and would
  otherwise fake a fresh print every run.
- **`fresh_prints`** is a deterministic per-ref staleness flag; it grounds the
  interpreter's "unclear when no fresh print" fields.
- **TWO WINDOWS IN `_bucket_evidence`, NEVER ONE.** `freshness_window_days` ("is
  this print new since we last looked") is the RUN INTERVAL, 7 under weekly
  cadence. `event_window_days` ("did this happen near the move") is market
  mechanics, 3, and must NOT follow the run interval — at 7 days every release
  in the week attaches to every move and `co_occurring_events` becomes noise.
  They are separate parameters on `_bucket_evidence` precisely so passing one
  value for both is impossible. **Neither may read the news-crawl window.** The
  old `snapshot["days_back"]` fallback made abstention behaviour depend on a
  BigQuery cost decision: a Tuesday CPI print read `fresh: False` on a Friday
  run, and `check_abstention` (retired 2026-11-18) hard-failed any theme that read it. A self-test
  asserts a stray `days_back` key cannot narrow either window.
- **`has_primary` does real work, and at a 7-day window it does TOO MUCH.** The
  FIRST key in the sort chain: 17% of shortlisted clusters on 2026-07-30, but
  **49% (34/70) on the first 7-day run — and all 34 were `ecb.europa.eu`**, with
  `federalreserve.gov` contributing zero GDELT articles. It tests CONTAINMENT,
  so one ECB page promotes a 23-filing blob above a 16-source Fed story. Known
  and DEFERRED, with `best_credibility` (degenerate at 1.0) and the
  `TOP_N`/`MAX_CLUSTERS` double cut — `TODO.md` Parked, `DEVLOG.md` 2026-08-09.
  Don't re-derive it; don't build on the current ordering either.
- **Picking between two working algorithms needs real human-verified ground
  truth**, not fixtures + eyeballing (`evaluate_dedup.py`). An LLM proposing
  groupings for a human to *verify* is a legitimate shortcut. Metrics from the
  same family the algorithms optimize (e.g. silhouette vs centroid distance) are
  biased and don't count as independent validation.

- **`fresh_prints` covers `rate_stats` too.** The branch tests
  `transform in ("release_stats", "rate_stats")`; keying it on `release_stats`
  alone silently left the three inflation-detail series with no freshness flag,
  which is what grounds the interpreter's "unclear absent a fresh print".
- **`_bucket_published` resolves `published_refs` INTO the evidence block**, the
  same way `levels` are, so `prompt.py` reads only its own bucket and the
  snapshot never has to be threaded through four prompt signatures. It DROPS
  `history` — Cleveland's recession probability reaches 1960 and the prompt needs
  the latest reading, not the series — and reduces `forecast` to a boolean, since
  the render must caveat a third-party projection, not quote it.
- **Weekly series stay OUT of `SCHEDULED_RELEASE_GROUPS`.** `ICSA`/`CCSA`/`WEI`
  live in `high_frequency`, not `releases`: a weekly series prints inside the
  3-day event window on almost every Friday run, so it would attach to every move
  and turn `co_occurring_events` into noise. Same reasoning that keeps `GDPNOW`
  in `expectations`. They are still freshness-tracked.
