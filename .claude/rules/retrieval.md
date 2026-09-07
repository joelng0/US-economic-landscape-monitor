---
paths:
  - "news/sources/**"
  - "news/processing/dedup.py"
  - "news/processing/join.py"
---

# Retrieval gotchas

Loads only when working in `news/sources/` or on dedup/join. Evidence for every
item is in `DEVLOG.md`; only the rule lives here.

- **`dedup.py`: use `leader_cluster_articles()`, never `dedup_articles()`** —
  single-linkage chaining merges entity-disjoint stories. Kept only as a fast
  alternative. Ground-truth numbers: DEVLOG 2026-07-17.
- **Never `str.lstrip("www.")`** — it strips *characters*, so `wallstreet.com` →
  `allstreet.com`. Use `source_tiers._normalize_domain`.
- **Domain matching is a SUFFIX match** (`source_tiers.domain_allowed`): GDELT
  reports `cnn.com`, the url is `edition.cnn.com`. The leading dot in
  `host.endswith("." + d)` is what rejects `cnn.com.evil.com`.
- **The prestige wires are absent from GDELT** (reuters/bloomberg/ft/wsj/nyt = 0
  rows; paywalled). The allowlist captures credible *republishers*. Watch
  geographic balance when adding sources — it skews to whatever GDELT crawls.
- **`dedup.py`'s cost was spaCy `en_core_web_trf` NER, not the merge loop —
  measured at n≈225 and NOT re-verified since.** The phases scale differently:
  NER is O(n), the leader loop is O(n × clusters), so at a 7-day window (n≈1800)
  the ranking may have flipped. `leader_cluster_articles` records a phase profile
  (`phase_profile()`, printed by `run.py`) — read it before optimising either.
  No GPU path exists (Thinc has no Intel/XPU device).
- **Rates live in FRED, not yfinance** — yfinance has no clean 2y, the most
  Fed-sensitive point.
- **EVERY LEG IS TIMED AND EVERY LEG IS BOUNDED.** `run.py` prints each leg's
  wall clock AS IT COMPLETES plus a sorted profile; a summary printed at the end
  never arrives if you kill the run at minute thirty. The point is not speed —
  this is weekly and triggered — it is that a slow run must be distinguishable
  from a hung one. Leg timings stay on STDOUT, never in the snapshot: operational
  data, not evidence.
- **`fredapi` calls `urlopen(url)` — no timeout, no retry, no backoff**, and the
  FRED legs are ~83 of a run's ~110 requests. Two COMPLEMENTARY controls, neither
  sufficient alone: `_socket_timeout` bounds one HUNG request (process-global, so
  it is installed and restored around the FRED calls only), and a wall-clock
  deadline checked BETWEEN series bounds N SLOW ones. A read timeout resets per
  operation and cannot bound a slow trickle — same distinction `published.py`
  draws. Budgets are sized with headroom over a healthy leg, never to the last
  measurement; a guard pinned to a good day aborts the Friday run.
- **A BUDGET-TRUNCATED LEG RETURNS PARTIAL DATA THAT SAYS SO.** A skipped series
  stays an entry carrying `SKIPPED_MARKER` on the same `error` key a real failure
  uses, and `run.py` writes `partial: N series skipped` into `errors["fred"]`.
  Failing the whole leg would discard the two-thirds that arrived; dropping the
  rest silently is the FLAG-NEVER-DROP failure — a level that vanishes looks
  identical to a measure that never had one.
- **DO NOT RUN `benchmarks --refresh` IMMEDIATELY BEFORE `news.run`.** They share
  one FRED key and one 120 req/min limit, and the refresh is the heavier of the
  two (deep history for every percentile measure). Back to back, the snapshot's
  FRED leg slows enough to hit its wall-clock budget and returns PARTIAL — a
  correct outcome, loudly flagged, but a wasted run. Refresh well ahead of a
  snapshot, or expect to repeat one.
- **DO NOT PARALLELISE THE FRED FETCHES.** FRED allows 120 req/min per key, so
  concurrency trades a latency problem for a rate-limit one, which is harder to
  diagnose. It also bounds nothing — eight concurrent hung requests are still
  hung — and at a weekly cadence the speedup buys nothing. Sequential-and-bounded.
- **The release calendar is CACHED, and the two halves have different
  lifetimes.** The series→release map never expires (CPI belongs to the CPI
  release permanently — 18 of the leg's 29 requests existed to re-learn a
  constant). Release DATES take a 30-day TTL: FRED publishes them ~12 months
  ahead and the cache holds the whole future list, so `next_date` advances out of
  cache with no request. An exhausted future list forces a refetch regardless of
  TTL, or a long TTL empties the calendar instead of showing a stale date. The
  TTL is only acceptable because the calendar is a watchlist hint — **do not
  reuse it for anything a judgment rests on.**
- **Fix the retrieval window, not the analysis window.** Fetch ~2y + a standard
  ladder; keep raw `history` so any custom window is computable later.
  Which horizon is "the story" is stage 3's call, never retrieval's.
- **`compute_move_zscore` and `_ewma_vol` ARE DORMANT — no production caller, on
  purpose.** They measure a move against the instrument's own recent volatility,
  i.e. its distance from what was already PRICED. That is Product 2's question;
  Product 1 judges on level, persistence and breadth, so stage 2 stopped calling
  them and prices now reach the desk only as benchmarked levels. **Re-wiring them
  into `scoring.py` is a decision, not a fix** — read `.claude/rules/scoring.md`
  first. They stay because Product 2 will want them and because a |z| near 8 is a
  plausible future data-QC check (a garbled or stale series, not news);
  `market.py`'s own `__main__` is their only caller and keeps them honest.
  See DEVLOG 2026-08-18.
- Shared price math (`compute_horizon_ladder`, `_as_of`)
  lives in `market.py` and is reused by `fred.py`. **Scope limit: stage 2 only** —
  `interpreters/tools.py` redoes it pandas-free on purpose, because importing
  `market.py` would drag pandas+yfinance into the paid process.
- **Wikipedia: never fetch `Portal:Current_events/Today`** — a *soft* redirect
  the API won't resolve, returning a near-empty page. Fetch
  `Portal:Current_events` (transcludes 7 days) and parse per `div.current-events-
  main` container. **`.decompose()` the sidebar BEFORE parsing** or an unclosed
  table bleeds it into the oldest day. Use the classic Action API, not RESTBase.
- **ECB serves RSS at `.html` URLs**, not `.xml` — the body is real RSS 2.0.
- **Hand `feedparser` raw bytes; never pre-decode.** Fed feeds carry a BOM and
  stray cp1252 bytes; `feedparser` self-corrects and sets `bozo=True` as a
  warning — don't gate on it.

## Data sources, by epistemic role

- **Tier 1, hard/primary** (never dedup'd or scored): **FRED** (`fred.py`) —
  releases with MoM/YoY, the rates curve (`DGS2/5/10/30`), consensus substitutes
  (GDPNow, breakevens), credit spreads (HY/IG OAS), conditions (`NFCI`, broad
  dollar), release calendar. **yfinance** (`market.py`) — risk-asset prices +
  horizon ladder; rates/credit deliberately excluded → FRED. **Central-bank RSS**
  (`cbank_rss.py`) — Fed + ECB text, always included regardless of ranking.
- **Tier 2, noisy discovery** — GDELT BigQuery mirror
  (`gdelt-bq.gdeltv2.gkg_partitioned`). `V2Themes` beats freetext keywords. Does
  **not** catch named data releases — that's FRED's job. Published evaluations
  put key-field accuracy near 55% with ~20% redundancy, consistent with the ~90%
  junk we measured; the credible-source filter drops it pre-dedup. The live
  DOC 2.0 API was **deleted** 2026-07-16 (no guaranteed quota); don't
  re-litigate without reading `DEVLOG.md` 2026-07-11/13.
- **Tier 3, cross-check** (never report content) — Wikipedia Current Events
  (independent significance corroboration) and encyclopedia search (background
  for `wikipedia_lookup`).

Explicitly rejected: commercial news APIs (free tiers too thin), headless-browser
scraping (unnecessary), generic wire RSS as discovery (GDELT ingests it).
