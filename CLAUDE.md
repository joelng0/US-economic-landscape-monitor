# CLAUDE.md

## What this project is

An agentic macroeconomic tracker. One shared retrieval + interpretation pipeline
(stages 1-3) feeding **two products** that diverge only at the consumer end:

- **Product 1 — the economic landscape monitor. THE ACTIVE PRODUCT.** An
  economist's read of what the economy is doing: data releases in context,
  central-bank tracking, economically-filtered geopolitics, sector breadth, and
  a rolling record of how the picture changed. Unfalsifiable by design — value
  is explanatory, so evaluation grades honesty and consistency, not accuracy.
- **Product 2 — the shadow book. DEFERRED** until Product 1 ships. A market
  participant's scored prediction journal against a priced baseline. Do not
  build toward it; see `TODO.md` Parked and `DEVLOG.md` 2026-08-03.

**Economist, NOT market participant** (Product 1's governing rule). It reads
market prices as *information about the economy* — breakevens for anchoring, the
curve for the expected path, spreads for financing conditions — and never hunts
mispricings. "What's priced" is Product 2's question.

**Design principle: run only when triggered. No background polling.**

## Documentation conventions

| File | Job | Rule |
|---|---|---|
| `CLAUDE.md` | Durable facts + gotchas an LLM needs **every** session | Auto-loaded, so keep under ~200 lines. A fact that's still true belongs; the story of how it was found doesn't. |
| `TODO.md` | What to do next | Two lists only: `Next steps` (numbered, actionable *now*) and `Parked` (blocked/awaiting a forcing function). Never-happening goes under `_Explicitly not planned_`. |
| `DEVLOG.md` | How we got here | Append-only. Debugging journeys, evidence, validation output, decision reasoning. Length is free. |
| `OVERVIEW.md` | Human orientation | Plain-language guide to the pipeline for a person, not an LLM. Update on structural change only. |

Code documentation:
- **Module docstring = what the file does and why it's shaped that way.** Modules
  over ~300 lines or with interacting layers get a **flow block** — a numbered
  walkthrough of the entry point naming each step and the library behind it
  (`article.py`'s "HOW A FETCH FLOWS"); checker-style modules enumerate their
  checks and codes instead (`evaluate_interpret.py`).
- **Comments explain code; add context only where code can't carry it** — a
  non-obvious ordering, a security consequence, a rejected alternative. A comment
  restating the docstring should be deleted.
- **No history, measurements, or dates in comments** — those go to `DEVLOG.md`; a
  pointer (`See DEVLOG 2026-08-01`) is the way to reach them. Stale comments
  mislead silently; nothing errors when a comment stops being true.

## Environment

- Windows, PowerShell, VS Code. Flat domain-organized folders (no `src/`).
- Activate venv: `agent.venv\Scripts\Activate.ps1`
- **Run modules from project root** so imports resolve: `python -m news.run`
- **BigQuery Sandbox** (no billing account; 1TB/month free, permanent). Auth via
  `gcloud auth application-default login`. **Always filter on the partition/date
  column** — unfiltered queries against GDELT's multi-TB tables are the only
  realistic way to blow the free tier. No API gives a monthly running total; sum
  per-job `total_bytes_processed`, or check Cloud Console → Quotas.

## Repo structure

```
news/
├── config/            taxonomy.yaml (buckets->gkg_themes), source_tiers.yaml
│                      (credibility), fred_series.yaml + market_instruments.yaml
│                      (list `buckets` pre-sort), cbank_sources.yaml
├── sources/           gdelt.py (BigQuery discovery), market.py (yfinance +
│                      shared price math), fred.py, cbank_rss.py, wikipedia.py,
│                      article.py (guarded full-text fetch), sanitize.py +
│                      source_tiers.py (stdlib-only leaves)
├── processing/        dedup.py (clustering), join.py (-> one snapshot),
│                      scoring.py (objective signals + triage)
├── interpreters/      STAGE 3, Pydantic AI. schema.py, client.py, config.py,
│                      paths.py, tools.py, prompt.py, interpret.py (the seam),
│                      run.py (PAID CLI), evaluate_interpret.py (Check A),
│                      model_sandbox.py (Check B, paid)
└── run.py             stage-1/2 entry point -> data/runs/

data/runs/          snapshot + sibling _interpretations.json
data/raw/articles/  content-addressed body cache (CACHE_VERSION-gated)
```
Also `*/fixtures.py` (offline test data), `processing/evaluate_dedup.py` +
`ground_truth_*.json`. Everything is built and live-tested unless noted below.

## Target architecture

**Stages 1-3 are SHARED by both products; the split happens after stage 3.**

1. Orchestrator — **not built**
2. Retrieval + processing — **complete**
3. Interpreter sub-agents — **complete**, live-verified end-to-end 2026-08-01
4. Synthesis/editor → the landscape assessment — **not built, next up**
5. Persistent state (rolling themes) — **not built. THE ACTUAL PRODUCT**, not an
   enhancement: any single day's note is mostly noise, and the value is the
   accumulated record of what we believed, when it changed, and what changed it.
   Design stage 4's output as the state-update record stage 5 consumes, or
   stage 5 becomes a rewrite instead of a diff.

**Fork the CONSUMER, never the repo.** One `sources/`, one `processing/`, one
snapshot, one article cache, one security boundary, one paid stage-3 run feeding
both products. Only schemas, prompts, stage 4/5 and evals may diverge — and
those are mostly config and prompt strings, not code. The deciding test for any
file: *would you want to fix this once and have both products benefit?* Two
copies of `article.py`/`sanitize.py`/`tools.py` means two security boundaries to
audit and a patch applied to one and forgotten in the other.

**Three legs, not one: data, price, news.** News measures *salience*, a weak
proxy for *importance*. Importance comes from surprise + market reaction, so
**price reaction is our best free surprise detector** — the market already
computed actual-minus-consensus and printed it. Hence `scoring.py` computes
signals, and *judgment* is deferred to stage 3. (`DEVLOG.md` 2026-07-19.)

**Buckets are a generous pre-sort, not routing.** Each item is tagged into
*every* bucket it legitimately informs (a hot CPI is both `inflation` and
`monetary_policy`), with a rationale per tag in config. Stage 3 makes the final
relevance call — optimize for not missing, not for precision. Universal gauges
(NFCI, VIX, MOVE) stay **untagged** and travel as global context to every desk.

## Data sources

Organized by *epistemic role*, which drives how each is used downstream.

**Tier 1 — hard/primary** (structured ground truth; never dedup'd or scored):
- **FRED** (`fred.py`) — releases with MoM/YoY, the **rates curve**
  (`DGS2/5/10/30`), consensus substitutes (GDPNow, breakevens), credit spreads
  (HY/IG OAS), conditions (`NFCI`, broad dollar), and the release calendar.
- **yfinance** (`market.py`) — risk-asset prices (FX, equities, vol,
  commodities) + horizon ladder. Rates/credit deliberately excluded → FRED.
- **Central-bank RSS** (`cbank_rss.py`) — Fed + ECB statement text, unfiltered by
  media. **Always included** regardless of ranking.

**Tier 2 — noisy discovery** (the entire reason `dedup.py`/`scoring.py` exist):
- **GDELT BigQuery mirror** (`gdelt-bq.gdeltv2.gkg_partitioned`). `V2Themes`
  beats freetext keywords. Does **not** catch named data releases — that's
  FRED's job. Raw output is ~90% content-farm junk; the credible-source filter
  drops it pre-dedup. The live DOC 2.0 API was **deleted** 2026-07-16 (no
  guaranteed quota); don't re-litigate without reading `DEVLOG.md` 2026-07-11/13.

**Tier 3 — cross-check/reference** (never report content):
- **Wikipedia Current Events** — independent significance corroboration.
- **Wikipedia encyclopedia search** — background for `wikipedia_lookup`.

Explicitly rejected: commercial news APIs (free tiers too thin), headless-browser
scraping (unnecessary), generic wire RSS as discovery (GDELT ingests it).

## Hard-won gotchas — don't re-discover these

Evidence for every item below is in `DEVLOG.md`; only the rule lives here.

**Product 1 — the economist lens** (all measured/sourced in DEVLOG 2026-08-03)
- **Revisions are huge for PAYEMS/GDPC1 and negligible for CPI/UNRATE.** Since
  2024: 26 of 30 payroll months revised >50k, largest **1,246k**, with the 2024
  months each cut 570-756k; GDP quarters revised up to **+368bn**. CPI's largest
  was 0.2 index points. So a vintage layer is NOT an all-or-nothing decision —
  scope it to payrolls/GDP (and the JOLTS family) first. Every series in
  `fred_series.yaml` has ALFRED vintages; coverage is not the constraint.
- **Vintage COUNT is not revision risk.** `DGS2` shows 5,081 vintages — ~one per
  business day, because daily series get a new vintage when data is *appended*,
  not revised. Reading that as "heavily revised" sends the work the wrong way.
- **Seasonal-adjustment factors are re-estimated annually**, so past values move
  even when the underlying collection didn't. Compounds with vintages.
- **The present is never observed.** GDP lands ~1 month after the quarter and is
  revised twice; payrolls a week; CPI two weeks. "What is the economy doing now"
  is always an inference — the formal name is **nowcasting**, and it is a solved
  literature with public reference implementations. `GDPNOW` is one.
- **Mixed frequency = a ragged edge.** Weekly (`ICSA`/`WEI`/`NFCI`), monthly,
  and quarterly (`GDPC1`/ECI/SLOOS) series in one snapshot under one `as_of`
  need an explicit alignment decision. Deciding it implicitly yields a snapshot
  nobody can reason about.
- **The controlled vocabulary is a ONE-WAY DOOR.** Once a word maps to a z-band,
  changing the mapping breaks comparability across history — which is the only
  reason to have one. Fix it before the first real run, not after.
- **Diffusion indices need a FROZEN component set.** Change the components and
  the index stops being comparable over time. Version it.
- **Buckets are a filing system, not an economic framework.** No aggregate
  demand/supply split, no flow-of-funds, no reaction function as an object. They
  are a generous pre-sort over news themes that *correlates* with shock types.
  Never let them start being treated as a model of the economy.
- **The z-score surprise proxy is SECOND-BEST.** The literature standard is
  high-frequency identification (30-minute windows around FOMC on rate futures);
  daily close-to-close cannot isolate an announcement. For *scheduled releases*
  the better measure is **nowcast-surprise** — actual minus GDPNow or the
  Cleveland Fed's daily CPI/PCE nowcast — which needs no price reaction at all.
- **LLMs have MEMORISED pre-cutoff macro data.** Instructing them to respect
  historical boundaries does not work, and masking does not work. So evaluating
  interpreter *judgment* on historical snapshots is non-identified. Restrict
  eval checks C/D to POST-CUTOFF snapshots and treat any pre-cutoff score as a
  ceiling. Live runs are safe by construction — "run only when triggered" means
  fresh data — so this bounds evaluation, not operation.

**Retrieval**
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

**`scoring.py` — signals + triage, NOT a blended score**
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

**Stage 3 interpreters**
- **Framework is Pydantic AI, NOT Google ADK.** Don't reintroduce `google-adk`.
- **Two passes per bucket**: research (Claude Haiku, has tools, `output_type=str`)
  then judgment (DeepSeek, NO tools, structured output). The cheap model burns
  the tool-loop tokens. Each pass gets its **own** task prompt — never one shared.
- **Structured-output mode is per model family.** pydantic-ai's default forced
  tool call fails on Claude *thinking* models; they need `PromptedOutput(schema)`.
- **Every schema field must be a READ of evidence, never a forecast.**
  Transmission logic goes in free-text `summary`. Abstention is first-class.
- **`APPROVED_TOOL_NAMES` is THE security boundary** — what the model can *do*
  versus say. A `__main__` assertion fails if the registry drifts or a tool grows
  a free-form url/path/host/command parameter. Widening it must be deliberate.
- **The model may choose WHICH of N pre-authorized destinations, never WHAT the
  destination is.** N is fixed before the model runs, from data it didn't
  produce. This is what keeps two legs of the "lethal trifecta" structurally
  absent rather than filtered.
- **`read_article` takes an ARTICLE ID, never a url.** `prompt.build_article_index`
  is the single source of truth for both rendering and resolution. Ids are
  meaningful only within ONE prompt build — persist the resolved url or
  `(source_run, id)`, never the id alone.
- **`article.py` must NEVER import `gdelt.py`** — that pulls bigquery+pandas and
  runs `load_dotenv` at module scope, breaking both the import guard and
  credential separation. Credibility config comes from `source_tiers.py`.
- **`client.py` reads ONLY the two model keys** via `dotenv_values`. **Never
  reintroduce `load_dotenv` here** — it exports every project secret into the
  paid process to obtain two. Loader and redaction scrubber stay in the same
  module: splitting them silently blinded redaction once.
- **Caps live in code, never in the prompt.** `TOOL_BUDGETS` (`tools.py`) is the
  working budget: per-tool, cost-aware, and it REFUSES. `UsageLimits` RAISES and
  kills the bucket, so it is a runaway backstop only — hence
  `DEFAULT_TOOL_CALLS_LIMIT` is **derived** (`sum(TOOL_BUDGETS) + 3`, asserted in
  `interpret.py`'s `__main__`), never a literal. The headroom is load-bearing: a
  refused call still consumes a `UsageLimits` tick.
- **Spend is bounded on REPORTED tokens, never on an estimate.**
  `MAX_TOTAL_TOKENS_PER_RUN` is checked after each bucket in `run_all_buckets`;
  buckets past it are recorded unattempted while completed ones keep their
  output. A pre-run estimate of a multi-turn tool loop can't be accurate enough
  to gate spend (the old `estimate_run` was 2.2x low), so it was deleted rather
  than fixed. Usage is reported **split by pass**, because the two passes are
  two different providers.
- **The judgment model id is pinned, never an alias** — `deepseek-chat` was an
  alias that DeepSeek retired; `client.py` pins `deepseek-v4-flash`. Choosing
  v4-pro or a thinking mode is an eval-sweep decision (`TODO.md` item 4), and a
  thinking model also needs `PromptedOutput(schema)`.
- **Stage 4's report must load NO remote resources.** A remote image/link in a
  rendered report is an exfiltration channel that fires when the *human* opens
  it — the standard way injected content escapes an agent pipeline.
- **`run_all_buckets` returns `{bucket: {output, tools_used, usage, error}}`** —
  the stage-4 seam, per-bucket failures isolated. `tools_used` records
  `{tool, args, result}` read from real run messages, not model self-report.
  Stage 3 writes a **sibling** file; the snapshot stays immutable.

**Untrusted text (`sanitize.py`)**
- **Four channels**: article bodies, article titles, wikipedia snippets,
  central-bank titles. All go through `sanitize()`; bodies also get `fence()`.
- **Order is load-bearing: strip THEN scan.** A zero-width space inside
  `ig<ZWSP>nore` defeats any scan that runs first.
- **Two detectors, because one has a blind spot.** The keyword scan reads the
  PAYLOAD; `smuggled_invisible_chars` reads the CARRIER. Stripping *deletes* a
  Tags-block payload, so the scan alone would report it clean — a silent drop.
- **`fence()` after truncation, never before** — truncating a fenced body severs
  the closing marker. The nonce is generated after the text is known.
- **FLAG, NEVER DROP.** Flagged content is still shown; the flag rides
  `tools_used[].result` and surfaces in `run.py` + Check A. Never `hard` — a
  legitimate article *about* injection flags too.
- Extraction already strips every carrier, so on **bodies** the carrier check is
  defence-in-depth and the keyword scan is live; on the other three channels the
  carrier check is **primary**. A test pins the extractor's behaviour.
- **DNS rebinding is DEFERRED, not solved** (TOCTOU between validate and
  connect). Safe ONLY because every redirect hop is credibility-allowlisted;
  three `TRIPWIRE:` assertions freeze that. If one fails, build pinned-IP connect.
- **The fetcher tells the model one of four codes and nothing else** —
  `blocked_by_policy`/`fetch_failed`/`not_an_article`/`budget_exhausted`. Blind
  SSRF is read off response differentials. Real detail → `REFUSAL_LOG`, locally.

**Saved runs and cached bodies are DISPOSABLE**
- A file in `data/runs/` or `data/raw/articles/` is a frozen dump of that day's
  code. **Write no code that adapts to an older file** — no shape negotiation, no
  migrations. In practice none stays current for long.
- **`SNAPSHOT_VERSION` (`paths.py`) invalidates, never migrates.** Every snapshot
  is stamped by `join.build_snapshot`; `paths.load_snapshot` REJECTS any other
  version, and it is the only way a snapshot should be opened. Bump it on any
  shape change to `build_snapshot` or `annotate_snapshot`. Without it, "newest
  file" silently was not "current schema" — that cost a paid run and a false
  eval finding (DEVLOG 2026-07-27).
- **`CACHE_VERSION` invalidates, never migrates.** Bump it whenever a change
  alters the text or flags an entry should hold. **A cache HIT skips
  allowlist/robots/IP checks**, so dropping a domain from `source_tiers.yaml`
  doesn't retire its cached articles without a bump.

## Process conventions

- Build processing modules against small hand-built fixtures with known ground
  truth first, then validate against real saved runs.
- **Picking between two working algorithms needs real human-verified ground
  truth**, not fixtures + eyeballing (`evaluate_dedup.py`). An LLM proposing
  groupings for a human to *verify* is a legitimate shortcut. Metrics from the
  same family the algorithms optimize (e.g. silhouette vs centroid distance) are
  biased and don't count as independent validation.
- The interpreter package must stay **independently importable** — no stage-2
  stack (spacy/bigquery/yfinance). `run.py --self-test` asserts this;
  `interpreters/fixtures.py` is the one deliberate, test-only exception.

## Where things stand

See `TODO.md`.
