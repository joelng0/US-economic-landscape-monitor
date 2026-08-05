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
- **`dedup.py`'s cost is spaCy `en_core_web_trf` NER**, not the merge loop. No
  GPU path exists (Thinc has no Intel/XPU device).
- **Rates live in FRED, not yfinance** — yfinance has no clean 2y, the most
  Fed-sensitive point.
- **Fix the retrieval window, not the analysis window.** Fetch ~2y + a standard
  ladder; keep raw `history` so any custom window/z-score is computable later.
  Which horizon is "the story" is stage 3's call, never retrieval's.
- Shared price math (`compute_horizon_ladder`, `_as_of`, `compute_move_zscore`)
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
