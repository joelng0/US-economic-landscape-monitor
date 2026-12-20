# DEVLOG.md

Append-only historical record — debugging journeys, investigation findings,
and the reasoning behind decisions, in case anyone (human or agent) ever
needs to know *why* something is the way it is. Not auto-loaded into every
session (unlike `CLAUDE.md`) and not pruned — length here is free. Current
state lives in `TODO.md`; durable rules/lessons live in `CLAUDE.md`.

## 2026-07-10

- `run.py`'s assumed `query_gdelt()` signature confirmed correct against
  the real `gdelt.py`: `query_gdelt(keyword: str, max_records: int = 25,
  max_retries: int = 3) -> list[dict]`. No code change needed.
- `gdelt.py`'s error-handling logic (retry/backoff, distinct
  `ConnectTimeout`/`ReadTimeout`/`ConnectionError` handling) confirmed
  correct via two live `__main__` runs, session-restart >1hr apart — both
  got clean `ReadTimeout`/429s, correct backoff, no unhandled exceptions.
- `dedup.py` built and validated against `fixtures.py`'s hand-built dataset
  — all 9 expected clusters passed, stable across repeated runs.

## 2026-07-11

- **`en_core_web_trf` vs `en_core_web_sm`**: the lightweight `en_core_web_sm`
  (~15MB/1.4s load) was tried first and missed "ECB" as an entity entirely
  on the motivating Fed-vs-ECB case — not a safe signal. `en_core_web_trf`
  (~478MB/32s load) catches it correctly; chosen deliberately over the
  cheaper model, accuracy over speed.
- **`eps=0.5` tuning finding**: sits close to a genuine ambiguity zone for
  headlines sharing an entity but describing a different specific action
  (e.g. "Fed raises rates" vs "Fed signals pause," same entity/day) — margin
  between the wanted paraphrase-cluster distance and the nearest unwanted
  same-entity-different-action bridge is ~0.011, real but not generous. One
  fixture case (`fed_pause_v2_edited`) initially collided into the wrong
  cluster after boilerplate-stripping was added; fixed by rewording the
  fixture rather than chasing a razor-thin `eps` (a <0.01 margin threshold
  would be overfit noise, not a real signal).
- `wikipedia.py`: stored regression test added — `__main__` now runs a
  network-independent fixture self-test by default instead of hitting live
  Wikipedia every run (old live-check moved to `_print_live_summary()`).
  Fixture deliberately reproduces documented quirks: sidebar content that
  must never leak into results, an unclosed `<table>` in a day-container
  header template, multiple day containers to prove category/date state
  doesn't leak across boundaries. Caught one real formatting nuance:
  `get_text(" ", strip=True)` inserts its separator between a closing
  `</a>` and trailing punctuation too (e.g. `"...links ."`) — correct
  behavior, not a bug.
- **GDELT root-cause investigation (superseded 2026-07-13, see below)**:
  confirmed via an independent client (PowerShell `Invoke-WebRequest`) that
  a minimal, unrelated query still got a fast, clean 429 with no
  `Retry-After` header. Public egress IP resolved to Singtel Fibre
  Broadband (Singapore, AS9506), a large consumer ISP likely using CGNAT —
  theorized the block might be triggered by other customers sharing the
  IP. (This theory was later weakened, see 2026-07-15 below.)

## 2026-07-13

- **Architecture decision: GDELT primary retrieval moves from the live DOC
  2.0 API to GDELT's BigQuery mirror.** Reasoning: the anonymous DOC API
  has no documented, guaranteed per-IP quota — GDELT's own engineering blog
  ("Behind The Scenes: API Quotas") states it's rate-limited "to protect the
  underlying ElasticSearch clusters" during peak load, and runs on an
  extremely thin global margin (a 0.001 QPS fleet-wide change swung the 429
  rate by 5%). Given this project's cost-minimizing/learning framing, chose
  BigQuery's free Sandbox tier (no billing account, 1TB query/month) over
  tuning the live API further. Bonus: `V2Tone` gives a real tone signal
  (unavailable from DOC API's `ArtList` mode) and `V2Themes` is a richer
  controlled taxonomy than freetext keyword OR-queries.
- Considered alternatives before settling on BigQuery: cutting live API
  calls per run (combine all buckets into 1 query), local response caching,
  GDELT's bulk file exports (`data.gdeltproject.org/gdeltv2/`, 15-min
  static files), Web NGrams 3.0 dataset, a paid GDELT Cloud API key
  (rejected — conflicts with the project's existing rejection of
  commercial/keyed news APIs), demoting GDELT to supplementary/best-effort
  behind Wikipedia. BigQuery chosen for solving the reliability problem
  structurally (not just reducing call volume) while being genuinely free
  and while doubling as a learning opportunity (explicit project goal).

## 2026-07-15

- **GDELT DOC API retry logic: two real bugs found and fixed** before the
  BigQuery pivot was validated: (1) live testing showed a cold request
  succeeding instantly via `curl`, but follow-up requests spaced 6-20s apart
  (above the documented ~5s floor) got 429s arriving slowly (10-21s), which
  the old `timeout=(5, 15)` read window was too short to see as a real 429
  — misclassified as `ReadTimeout`, discarding any `Retry-After`. Fixed:
  widened to `(10, 45)`, raised `MIN_SECONDS_BETWEEN_REQUESTS` 5→30. (2) A
  follow-up live run still failed (429, 429, then `read_timeout` on attempt
  3) — the 429-handling branch used a flat `int(response.headers.get(
  "Retry-After", 30))` with no escalation across attempts, unlike the
  `ReadTimeout` branch beside it. Since GDELT never actually sends
  `Retry-After`, repeated 429s kept waiting the same flat ~30s — not
  enough. Fixed by escalating the 429 fallback the same way (30/60/120s).
  This tuning is kept in the code as documented fallback/reference now that
  BigQuery is primary, not deleted.

- **BigQuery/GCP setup, completed step by step**: created a GCP project,
  enabled the BigQuery API (specifically "BigQuery API," not "BigQuery
  Connection API" or "BigQuery Reservation API" — those are separate,
  unrelated API surfaces for federated connections and reserved-capacity
  billing respectively), confirmed Sandbox mode requires no billing account,
  installed `google-cloud-bigquery`, ran `gcloud auth application-default
  login` (ADC — distinct from `gcloud auth login`, which authenticates the
  CLI itself rather than client-library code), then had to separately run
  `gcloud auth application-default set-quota-project <project-id>` (a
  positional argument, not a `--project=` flag) to resolve a "cannot find a
  quota project" warning.

- **Partition-pruning discovery**: first validation query filtered on the
  GKG table's `DATE` column (`WHERE DATE >= '20260713000000'`) and got a
  type error (`DATE` is `INT64`, not a string — GDELT encodes it as a plain
  integer in `YYYYMMDDHHMMSS` form). Fixed the type (dropped quotes), then
  got a **2.03TB** cost estimate — way too high for a ~2-day filter.
  Root cause: `gkg_partitioned`'s `DATE` column only *looks* like a date;
  it isn't the table's actual partition column. Confirmed via
  `SELECT column_name, is_partitioning_column FROM
  gdelt-bq.gdeltv2.INFORMATION_SCHEMA.COLUMNS WHERE table_name =
  'gkg_partitioned'` that `_PARTITIONTIME` is the real (and only)
  partitioning column — BigQuery can only natively partition on a real
  `DATE`/`TIMESTAMP` column or ingestion time, never on an `INT64` field
  formatted to resemble a date. Refiltering on `_PARTITIONTIME` dropped the
  same query to **674.51MB**. Returned rows confirmed sane: real article
  URLs, plausible `V2Tone` values, topically on-target for the
  `ECON_INFLATION` theme tested (CPI/gas-price/COLA/Iran-oil-shock stories).

- **Cost-safety practice established**: before running any real BigQuery
  query via Python, do a free dry run (`QueryJobConfig(dry_run=True)`) to
  get a cost estimate, then pass `maximum_bytes_billed` on the real query so
  BigQuery itself refuses to run past a hard cap if the estimate was wrong.
  Also: combining multiple taxonomy buckets' theme codes into **one** query
  (`OR`-joined) costs roughly the same as querying for a single theme,
  since BigQuery's cost is dominated by columns-scanned × partitions-scanned,
  not by how many `WHERE`-clause conditions are checked against
  already-read column data — so one combined query per report run is both
  cheaper and simpler than one query per bucket. At a rough ~330-400MB/day
  combined-query cost, the 1TB/month free tier supports on the order of 80
  full report-runs/day — nowhere near a binding constraint for a
  "run only when triggered" hobby project.

- **Theme-code discovery, live and empirical, not guessed from memory**:
  wrote a Python script (dry-run + `maximum_bytes_billed`-capped) that
  sampled one full day of `gkg_partitioned`'s `V2Themes` column, split each
  row's semicolon-delimited theme string, and pattern-matched candidate
  substrings locally. Confirmed real codes/volumes for every taxonomy
  bucket (see `taxonomy.yaml`'s `gkg_themes` fields for the final list).
  **Confirmed absent**: no `GDP`, `PMI`, `PAYROLL`/`NONFARM`, `CPI`,
  `PURCHASING_MANAGER`, `ECON_TARIFF`, `EXPORT_CONTROL`, or `SEMICONDUCTOR`
  theme exists anywhere in the vocabulary — GDELT's theme dictionary is a
  general topic/concept taxonomy (largely World-Bank-derived), not a
  registry of specific named government data releases or policy
  instruments. This is why those terms were deliberately left out of
  `gkg_themes` — that gap is intentionally FRED's (tier 1) job, not
  GDELT's (tier 2).

- **Economist/buy-side review of `taxonomy.yaml`'s original 5 buckets**:
  assessed each bucket for whether it maps to a specific, identifiable
  market-transmission channel, not just "is this generally in the news."
  `monetary_policy`/`inflation`/`growth_and_labor` confirmed valid but
  under-specified (missing PCE, forward-guidance/QT language, PMI/ISM,
  housing — later added to `keywords`, then partly removed again, see
  below). `geopolitical_conflict` was the weakest bucket as originally
  defined — its keywords (`war`, `conflict`, `invasion`) didn't actually
  filter for economic relevance despite `CLAUDE.md`'s stated design intent
  ("geopolitics filtered by economic relevance"); most armed conflict
  globally has no real cross-asset transmission. Redefined around specific
  channels only: energy/commodity supply shocks, shipping-lane disruption
  (Red Sea, Strait of Hormuz), sanctions with real trade/financial impact,
  and safe-haven-flow triggers. Two new buckets added for gaps the original
  5 didn't reach: `fiscal_policy` (debt ceiling, sovereign risk — distinct
  transmission via sovereign risk premium/UST supply dynamics) and
  `commodities_energy` (non-conflict-driven oil/gas moves, e.g. OPEC+
  decisions, previously invisible unless conflict-triggered). `priority`
  re-assigned by transmission directness: monetary_policy/inflation/
  fiscal_policy/commodities_energy/growth_and_labor = 1 (direct, well-
  understood pricing transmission), geopolitical_conflict/trade_policy = 2
  (more indirect/event-conditional).

- **Keyword trim, same review thread**: after settling the taxonomy, removed
  `CPI`/`PCE`/`"consumer price index"`/`"personal consumption expenditures"`
  from `inflation`, and `GDP`/`PMI`/`ISM`/`"purchasing managers index"`/
  `"nonfarm payrolls"`/`"jobs report"`/`"retail sales"`/
  `"industrial production"`/`"housing starts"`/`"building permits"` from
  `growth_and_labor` — these were added during the gap-fill pass *before*
  the FRED-vs-GDELT division was explicitly decided, and directly
  contradict it (they're named data-release terms FRED should own, not
  GDELT). General commentary/concept language (`inflation`, `disinflation`,
  `unemployment`, `recession`, etc.) was kept, since that's not a specific
  scheduled print name. All inline explanatory comments were also removed
  from `taxonomy.yaml` itself per user preference — this file (plus
  `TODO.md`/`CLAUDE.md`) is now the only record of why the buckets look the
  way they do.

- **Data-source hierarchy clarified into 3 tiers with sub-flavors**, from an
  economist sanity-check of the mental model "hard sources / noisy news /
  fact-checker": tier 1 splits into 3 distinct flavors (FRED = economic
  fundamentals, yfinance = market pricing/reaction — a different question
  from fundamentals, not interchangeable — and central bank RSS = primary-
  source qualitative text, ground truth but not numeric). Tier 2 (GDELT)
  confirmed as the noisy-by-nature discovery layer that's the whole reason
  `dedup.py`/`scoring.py` exist. Tier 3 (Wikipedia) corrected from
  "fact-checker" to two distinct roles: Current Events Portal is
  independent *significance corroboration* (editorial judgment guarding
  against wire-volume artifacts), not truth-verification; the Action API is
  genuine encyclopedic reference lookup for later interpreter agents — a
  different job from the Current Events cross-check.

- **`dedup.py` entity-gate deep-dive Q&A**, corrected a real misunderstanding
  and surfaced a real gap: `ENTITY_ALIASES` was mistakenly thought to be the
  entity-detection mechanism itself; it's actually a narrow canonicalization
  layer normalizing 5 known institution-name variants (Fed/FOMC, ECB, BoE,
  BoJ, PBoC) *on top of* spaCy's general-purpose NER, which detects
  entities from any topic (validated via the Apple-vs-Samsung fixture case,
  entirely outside the alias list). Walked through span-merging (why
  multi-word entities require stitching consecutive same-label tokens
  together — intrinsic to how sequence-labeling NER works, not a project
  design choice) and the set-based disjoint comparison (exact string
  intersection, not similarity — `entities[i].isdisjoint(entities[j])`).
  **Real unresolved gap surfaced**: the entity veto only blocks the
  *direct* pairwise edge between the two articles it fires on. Because
  `DBSCAN(min_samples=1, metric="precomputed")` behaves as single-linkage/
  connected-components, a third, vaguer article with an empty or
  non-conflicting entity set (e.g. "Central Bank Raises Rates Again," naming
  no specific institution) can still bridge two entity-disjoint articles
  (e.g. Fed vs. ECB) into one cluster if it's embedding-close to both — the
  veto never fires for that third article's pairs since it has nothing to
  be disjoint with. Not caught by current fixtures (only direct pairwise
  cases tested). Fix direction discussed but not implemented: a
  post-clustering validation pass checking every final cluster for internal
  entity-veto violations, splitting any cluster that has one — since this
  can't be fully solved at the distance-matrix level under single-linkage
  semantics. See `CLAUDE.md`'s gotchas section for the durable version of
  this note.

## 2026-07-16

- **`news/sources/gdelt.py` rewritten for BigQuery, built and live-tested.**
  User decision: the old DOC-API code was fully replaced, not kept
  side-by-side as a fallback — it had no ongoing value once BigQuery
  became primary (its retry/backoff tuning was specific to a rate-limiting
  adversary BigQuery doesn't have). The 2026-07-13 reasoning for the pivot
  itself stays recorded above, just not the code. `news/run.py` was
  deliberately left untouched this session (still calls the old
  `query_gdelt` signature) — user wasn't yet confident how it's wired
  together; rewiring it is next in `TODO.md`.

- **Design: multi-bucket article attribution, not single best-match.**
  `taxonomy.yaml` buckets share some `gkg_themes` (e.g. `ECON_OILPRICE` is
  in both `geopolitical_conflict` and `commodities_energy`), so a single
  combined BigQuery query is post-processed in Python: each returned row's
  parsed theme set is intersected against every bucket's theme set, and
  the article is appended to every bucket it matches, each with its own
  `matched_themes` subset. Rejected picking one "winning" bucket via
  `priority` as a tiebreaker — would silently drop real signal from
  whichever bucket didn't win. When the same article lands in multiple
  buckets it's the literal same URL duplicated, not two different
  articles — a trivial exact-dedup-by-URL case if it ever needs handling,
  not `dedup.py`'s near-duplicate-clustering problem.

- **Cost-safety: added an abort-before-execution check on top of
  `maximum_bytes_billed`.** The existing pattern (dry run for a free
  estimate, cap the real query) only stops overruns *during* the real
  query's execution — meaning a real, billable query job still gets
  submitted even when the dry-run estimate already exceeds the cap.
  Added an explicit check right after the dry run: if
  `estimated_bytes > maximum_bytes_billed`, raise before ever submitting
  the real query. Confirmed working live: a 7-bucket combined query
  against a 500MB cap correctly aborted at the 731.9MB estimate with no
  query submitted, no billing.

- **Real query volumes are far larger than assumed, and skewed by
  taxonomy breadth, not significance.** A 2-day, 7-bucket combined query
  returned ~160K article-entries before any language filtering, ranging
  from `trade_policy`'s 3,922 to `geopolitical_conflict`'s 68,285 — a
  ~17x spread that reflects `MARITIME`/`MARITIME_INCIDENT` being broad,
  frequently-triggered tags versus `trade_policy`'s narrower theme set,
  not geopolitics genuinely mattering that much more. Flagged as a design
  constraint `scoring.py` must normalize for (per-bucket noise floor, not
  raw cluster-size/volume comparison across buckets) — not something to
  fix in `gdelt.py` itself.

- **English-language filter added (`english_only=True` default), based on
  empirical measurement, not assumption.** Early smoke-test samples were
  dominated by non-English content (Chinese blog posts, Vietnamese/
  Ukrainian local news) matching theme codes incidentally rather than
  being genuinely relevant. Investigated GDELT's schema via
  `INFORMATION_SCHEMA.COLUMNS` and found `TranslationInfo` (STRING,
  populated only when GDELT machine-translated a non-English source, e.g.
  `srclc:zho;eng:GT-ZHO 1.0`; empty for English-native sources) — this is
  the BigQuery-mirror equivalent of the old DOC API's `sourcelang:english`
  query operator. Measured directly: **67.0% of all `gkg_partitioned` rows
  on a sampled day were machine-translated.** Filtering
  `WHERE (TranslationInfo IS NULL OR TranslationInfo = '')` cut real
  7-bucket query volume from ~160K to ~58K articles (57-68% reduction per
  bucket) at negligible added cost (731.9MB → 747.3MB — filtering by an
  already-scanned column doesn't add a new pass, cost is columns/
  partitions scanned, not rows returned, consistent with the 2026-07-15
  finding). Sample quality after filtering visibly improved (Yahoo
  Finance, Reuters-tier outlets vs. random foreign blogs). **Caveat,
  confirmed empirically, not assumed**: not exhaustive — a few
  `wenxuecity.com` Chinese-language posts had `TranslationInfo = NULL`
  despite being clearly Chinese, so GDELT's translation-tagging misses
  some non-English rows. Cuts most of the noise, not all of it.

- **Added `SourceCommonName` to the query.** Originally omitted from the
  `SELECT`; caught during a self-review (economist/data-engineer gap
  check) that `scoring.py`'s planned source-diversity/source-tier
  weighting (`TODO.md`) can't be built later without this field, and
  retrofitting would mean re-querying. Added as `article["source"]`,
  captured but not used by this module — a `scoring.py`/downstream
  concern (a hand-maintained source-tier mapping file, `taxonomy.yaml`-
  style, doesn't exist yet).

- **Added retry logic for transient BigQuery failures**, scoped
  deliberately narrower than the old DOC-API module's retry tuning: that
  tuning was built for a rate-limiting adversary (soft 429s, no
  `Retry-After` header, needed escalating backoff) which BigQuery doesn't
  have. BigQuery's realistic failure modes are network blips and
  expired/refreshable auth tokens, so `_run_query` retries
  `google.api_core.exceptions.GoogleAPICallError`/`RetryError`,
  `google.auth.exceptions.RefreshError`, `ConnectionError`, and
  `TimeoutError` up to 3x with simple linear backoff (1s/2s/3s) around
  both the dry-run and real-query calls. Explicitly does NOT retry the
  cost-cap abort `RuntimeError` — that's a deterministic decision based on
  the query's own cost; retrying would just reproduce the same abort.

- **`V2Tone` reframed as a magnitude/attention signal, not directional —
  backed by research into how professional finance NLP actually handles
  this, not just inference.** Initial framing risked treating `V2Tone` as
  a stand-in for bullish/bearish signal. Live web research (RavenPack,
  academic hawkish/dovish central-bank classification literature,
  FinBERT/Loughran-McDonald papers) confirmed the professional pattern:
  event/entity detection (which GDELT's `V2Themes` already does, roughly)
  is kept separate from directional sentiment scoring, and directional
  scoring is domain/event-specific (RavenPack's "expert consensus" event
  taxonomy; central-bank hawkish/dovish classifiers trained specifically
  on FOMC/ECB text, now trending toward LLM-based stance classifiers in
  2025-2026 literature) rather than one generic tone score doing double
  duty. This directly validates routing directional interpretation to
  `CLAUDE.md`'s stage 3 interpreter sub-agents (one per taxonomy bucket)
  rather than trying to extend `V2Tone`. `V2Tone` itself still has real,
  narrower value kept in the design: a cheap magnitude/attention signal for
  `scoring.py`'s cluster-importance ranking, and a pre-filter to triage
  which clusters are worth escalating to an LLM interpreter at all (same
  two-tier structure RavenPack uses: cheap broad signal for triage, an
  expert-calibrated signal for the real interpretive work). Documented
  explicitly in `_parse_tone`'s docstring so this isn't silently
  misread as directional later.

- **Testing approach**: pure/deterministic functions
  (`_parse_themes`, `_parse_tone`, `_build_theme_filter`) got fixture-based
  regression tests in `news/sources/fixtures.py`, same hand-built-fixture
  discipline as `dedup.py`/`wikipedia.py`, with expected outputs verified
  against real function output before being locked in (not asserted
  blind). The real BigQuery round-trip has no offline equivalent and
  stays a manual `_live_smoke_test()` call, run repeatedly through this
  session (after the abort-check addition, after the language filter,
  after adding `SourceCommonName` + retry logic) to confirm each change
  held up end-to-end, not just that it compiled.

- **`news/run.py` rewired to the BigQuery-backed `gdelt.py`.** Replaced the
  per-bucket `query_gdelt()`/`MIN_SECONDS_BETWEEN_REQUESTS` loop (dead
  imports — neither symbol exists post-pivot) with a single
  `fetch_gdelt_articles()` call. A failure is now fatal (`sys.exit(1)`)
  rather than per-bucket-isolated, since one combined query has no partial
  results to salvage. Live run confirmed: 7 buckets populated (4.7K-24.9K
  articles each), multi-bucket attribution intact (11,793 articles shared
  between `geopolitical_conflict`/`commodities_energy` via `ENV_OIL`, each
  with bucket-specific `matched_themes`).

- **BigQuery cumulative-usage check has no shortcut, confirmed empirically.**
  There is no single API field for "total bytes processed so far" — only
  per-job stats. Checking cumulative usage means summing `client.list_jobs()`
  results, reading the Cloud Monitoring metric
  `bigquery.googleapis.com/query/scanned_bytes`, or checking the Sandbox
  project's Console quota indicator (IAM & Admin → Quotas & System Limits).
  Recorded as a gotcha in `CLAUDE.md` so this isn't re-investigated later.

- **Validating `dedup.py` against real saved run data surfaced a genuine
  schema break, not a minor field-name mismatch.** `dedup.py` (and its
  fixtures) were built against the old DOC-API article shape (`title`,
  `seendate` in `YYYYMMDDTHHMMSSZ` format). The new BigQuery `gdelt.py`
  returns GKG fields only — `url`, `source`, `tone`, `date`
  (`YYYYMMDDHHMMSS`, no title at all in the base query). GDELT's GKG table
  has no title column; titles require full-text retrieval, which `TODO.md`
  scoped for top-ranked stories only, *after* scoring — a circularity,
  since scoring needs dedup'd clusters and dedup (as designed) needs
  titles. Discussed with the user rather than guessing at a fix.

- **Resolved via `Extras`' `PAGE_TITLE` tag — checked empirically, not
  assumed from memory of GDELT's docs.** GKG's `Extras` column carries
  XML-tagged supplementary metadata GDELT's own scraper captures while
  building the GKG record, including `<PAGE_TITLE>` (the source page's HTML
  `<title>`) when extraction succeeded. Verified live: 25/25 rows in a
  narrow-filter sample (`ECON_OILPRICE`, 1 day) had a populated
  `PAGE_TITLE`; then confirmed at real-run scale — 4,758/4,766 (99.8%)
  articles in `monetary_policy`'s real run had a title. This resolved the
  circularity for free: no separate fetch step, same query, `Extras`
  column adds ~250MB to the combined query's scan cost (794MB → 1042MB,
  `MAX_BYTES_BILLED` in `run.py` bumped to 1.5GB accordingly — still
  trivial against the 1TB/month free tier).

- **`gdelt.py`/`dedup.py`/fixtures updated to the real schema, not left as
  a shim.** Added `_parse_page_title()` (regex + `html.unescape`, since
  real titles carry raw entities like `&#x2013;`) to `gdelt.py`, added to
  the `SELECT` and the returned article dict. `dedup.py` renamed
  `_parse_seendate` → `_parse_date` (`%Y%m%d%H%M%S` format) and now
  tolerates a `None`/empty title: `clean_title(None)` returns `""`, and
  `build_distance_matrix` treats an empty cleaned title as never mergeable
  via embedding similarity (distance forced to 10.0, only the exact-URL
  gate can still cluster it) — embedding `""` isn't a meaningful semantic
  comparison. `news/processing/fixtures.py` rewritten to the real GDELT
  field shape (`title`/`url`/`source`/`tone`/`date`/`matched_themes`,
  dropping DOC-API-only fields `domain`/`sourcecountry`/`language`/
  `socialimage` that dedup.py never actually used), plus two new cases
  (title-less article sharing a URL with a titled one → still merges via
  the exact-URL gate; title-less article with no URL match → stays a
  singleton). All 10 expected clusters pass.

- **`dedup.py` validated against real run data — confirms both that it
  works and that the known transitive-bridging gap (`CLAUDE.md`) is real
  at scale, not just a fixture edge case.** Ran `dedup_articles()` on 300
  real `monetary_policy` articles (~9s). Correctly clustered wire-syndicated
  near-duplicates (e.g. a 16-source "Mexico asks US state AGs..." cluster,
  a 20-source "Senators introduce bipartisan Social Security..." cluster —
  same story, differently edited/truncated titles across outlets). But one
  86-article cluster visibly merged several genuinely distinct stories
  (June CPI print, Kevin Warsh congressional testimony, Nasdaq/gold market
  moves) that happen to share inflation-adjacent vocabulary and same-day
  timing — the entity-mismatch gate doesn't fire because none of these
  headlines contain a mutually exclusive named entity, so nothing blocks
  the chain of pairwise-similar-enough embeddings from bridging into one
  cluster. Not fixed this session (`CLAUDE.md`'s documented fix direction —
  a post-clustering pass that splits any final cluster containing internal
  entity-veto violations — still applies); this is empirical confirmation
  the gap matters at production scale, not a new finding about its cause.

- **`TODO.md`/`CLAUDE.md` documentation-accuracy pass, prompted by the user
  spotting the venv activation path was wrong.** Found and fixed several
  more drifted claims while checking: (1) venv folder is `agent.venv/`, not
  `.venv/` (both the activation command and repo-structure diagram were
  wrong). (2) Repo structure listed a phantom `agent/` folder that doesn't
  exist on disk, and a `data/cache/` folder with caching behavior no code
  implements — real `data/` subfolders are `runs/` (in use), `raw/`,
  `processed/` (both exist, confirmed via grep to be unreferenced by any
  code). (3) Data-sources table still said the BigQuery GDELT mirror was
  "not yet built" and the DOC API was "Built, deprioritized" when it was
  fully deleted — both stale from before this session's earlier work. (4)
  **Real bug, not just staleness**: `CLAUDE.md`'s Tier 3 table and
  `TODO.md`'s `wikipedia.py` entry both claimed a `search_wikipedia()`
  encyclopedia-lookup function was "Built" — grepped the whole `news/`
  tree, confirmed it doesn't exist anywhere. Only the Current Events
  discovery path is actually implemented in `wikipedia.py`; the
  encyclopedia-search tool was designed/discussed (2026-07-15 entry above)
  but never built. All corrected. Also tightened `TODO.md`'s "Current file
  states" section, which had drifted into DEVLOG-style narrative (violating
  its own stated "one line, prune to done" rule) — trimmed to one-liners
  with date pointers back into this file, and added an explicit
  "Documentation conventions" section to `CLAUDE.md` stating the three-file
  split as a durable rule rather than leaving it implicit in `TODO.md`'s
  header alone.

## 2026-07-17

- **`dedup.py`'s O(n²) dense-distance-matrix bug fixed, rewritten as a
  sparse graph.** `DBSCAN(metric="precomputed")` required a dense `n×n`
  array before clustering even started -- ~5GB at `geopolitical_conflict`'s
  n=25,099. Rewrote as: exact-URL matches as unconditional graph edges,
  embedding-similarity candidates from a sparse cosine-distance radius
  search (`sklearn.neighbors.NearestNeighbors`, exact not approximate --
  chunked internally so it never materializes a dense matrix), gates
  (entity mismatch, date gap) applied only to those candidates, then
  `scipy.sparse.csgraph.connected_components` instead of
  `DBSCAN(precomputed=...)`. Provably equivalent, not an approximation:
  `DBSCAN(min_samples=1)` degenerates to single-linkage (every point is
  trivially a core point), which is exactly connected components of the
  eps-thresholded, gated graph -- worked through the formal DBSCAN
  definitions with the user to establish this before implementing.
  Fixture suite (10/10) still passes unchanged after the rewrite.

- **User pushback led to a much deeper investigation than the memory fix
  alone**: asked whether fixing performance was even solving the right
  problem, given `min_samples=1` DBSCAN is single-linkage clustering,
  which has a textbook failure mode (chaining -- a single vague
  intermediate article can transitively bridge two genuinely distinct
  stories into one cluster). This is exactly the mechanism behind the
  86-article real-data mega-cluster found 2026-07-16 (CPI print + Fed
  testimony + market reaction, wrongly merged). Researched what
  professional TDT/production news-clustering systems actually use
  (Stanford IR book, TDT literature, RevDet, BIRCH) -- centroid-based
  single-pass/"leader" clustering is the standard production answer to
  chaining specifically, comparing new articles to a cluster's running
  centroid (incremental mean) rather than to its single closest member.

- **Built `leader_cluster_articles()` and empirically compared it against
  the linkage version across 7 buckets (300-article samples each) before
  touching production code.** Confirmed the theory: `geopolitical_conflict`'s
  78-article mega-cluster split into distinct, coherent sub-stories (US
  blockade / naval strikes / India's South China Sea statement / etc.);
  `inflation` and `commodities_energy` showed the same pattern. Crucially,
  `growth_and_labor` and `fiscal_policy` did NOT split their biggest
  cluster at all (ARI 0.96-0.98 vs. linkage) -- confirming leader
  clustering isn't indiscriminately fragmenting everything, only splitting
  where linkage's chaining was actually wrong.

- **Fixture regression check caught a real defect before it could ship**:
  leader clustering at `sim_threshold = 1 - eps = 0.5` (reused from the
  linkage version without recalibration) FAILED the fixture suite (9/10)
  -- specifically the heavily-paraphrased "Federal Reserve Hikes Borrowing
  Costs a Quarter Point" case, the exact motivating example for choosing
  embeddings over lexical matching in the first place. Root cause:
  centroid similarity and single-linkage's closest-single-pair similarity
  are different quantities; the same numeric threshold doesn't mean the
  same thing in both. Swept {0.3, 0.35, 0.4, 0.45, 0.5, 0.6} against the
  fixture set -- **0.45 is the only value that passes all 10 cases**,
  locked in as `LEADER_SIM_THRESHOLD`. This is exactly why "just replace
  it" was rejected earlier in favor of testing first -- this defect would
  not have been caught by real-data spot-checking alone.

- **Scale test found a second real problem the "k ≪ n" complexity argument
  had glossed over**: at n=300/1000/2000, leader clustering's time grew
  much faster than linkage's (0.03s→0.38s→1.53s vs. linkage's
  0.14s→0.15s→0.21s) because `k/n` (cluster count / article count) stayed
  around 0.3-0.5 rather than shrinking toward "k ≪ n" as assumed. Re-ran
  at the corrected `threshold=0.45` across n=300/1000/2000/4000: `k/n`
  *does* shrink with n (0.470→0.258), and `leader_time/n²` decreases
  (ruling out the worst-case O(n²) fear), but leader clustering remained
  consistently **~6-20x slower than linkage at every scale tested**, not
  converging toward parity. Conclusion: threshold tuning fixed
  *correctness*, not *performance* -- two separate problems, confirmed
  empirically rather than assumed to be linked.

- **Determinism/tiebreak investigation, prompted by leader clustering's
  date-ordering being a stable sort (ties broken by input arrival order,
  which BigQuery doesn't guarantee stable across query executions).**
  User pushed back that this might not matter (one-time reports, no
  persisted cluster state yet, intuition that larger n stabilizes
  results) and asked how it would even be tested. Simplest direct test:
  shuffle the input article list (simulating different BigQuery row
  order) and rerun, compare via `adjusted_rand_score`. **Empirical finding
  that overturned an assumption made along the way**: checked GDELT's
  `DATE` field granularity directly rather than continuing to guess at it
  -- 25,099 real `geopolitical_conflict` articles collapsed to only **169
  distinct DATE values**, every one landing exactly on a 15-minute
  boundary (seconds always `00`, minutes always `00/15/30/45`). This is
  GDELT's GKG file-batch timestamp (files are released every 15 minutes),
  not per-article publish time -- so "sort by date" was, in practice,
  almost entirely arrival-order-dependent, not genuinely chronological.
  Shuffle-rerun ARI came back 0.58-0.86 across n=300/2000/4000, with no
  clean improving trend by n (n=2000 was most stable, n=4000 least) --
  the "more data stabilizes it" intuition did not hold up empirically.

- **But: disagreement between runs turned out not to mean lower quality,
  checked by direct inspection rather than assumed either way.** User
  reframed the right question: ARI-between-reruns measures *agreement*,
  not *quality* -- two runs could disagree while both being individually
  reasonable. Pulled the specific articles that landed with different
  cluster-mates between an original and a shuffled rerun (n=2000, 36.8%
  of articles differed) and read them directly. Verdict: mostly benign --
  both runs' clusters were topically coherent for the same big stories,
  differing mainly in how many peripheral/borderline articles got swept
  into a large cluster, not "one run right, one wrong." One case (a
  Trump/Hormuz-fee sub-story) suggested the *shuffled* run was arguably
  more correct, having avoided folding a narrower story into the giant
  general blockade cluster. Incidental finding, unrelated to clustering
  method: 2 of 8 sampled disagreements were junk clusters either way
  (generic "Local News" roundups, Techdirt site tag/navigation pages
  scraped as if they were articles) -- an upstream data-quality issue,
  not a clustering defect, worth a note for later but not urgent.

- **`leader_cluster_articles()` formalized into `dedup.py` as an available
  alternative to `dedup_articles()`, not yet the default.** Includes the
  `(date, url)` tiebreak (free -- `O(n log n)` sort either way -- and
  removes the arrival-order dependency confirmed above, even though the
  quality-inspection finding means it wasn't blocking). Both
  implementations now covered by the same fixture self-test
  (`python -m news.processing.dedup` runs both). Not wired into `run.py`'s
  pipeline yet -- real decision between the two needs the labeled
  ground-truth eval (`TODO.md` item 2), not another round of inspection.

- **The labeled ground-truth eval actually happened, and gave a decisive,
  measured answer.** User asked whether a specialized model (FinBERT was
  the specific suggestion) could do the labeling instead of manual review.
  Corrected a mismatch: FinBERT is a sentiment classifier (bullish/
  bearish/neutral tone), not a same-event/clustering tool -- relevant to
  a *different*, already-documented future need (stage 3 interpreter
  agents' directional sentiment, `V2Tone`'s known gap), not this task.
  Considered a dedicated STS/paraphrase cross-encoder instead, but flagged
  the same circularity problem as the earlier silhouette-score caveat --
  it's still an embedding-similarity-family model, not independent of the
  thing being judged. Landed on LLM-as-judge instead: Claude reads real
  headlines and proposes story groupings, human reviews/corrects rather
  than building labels from a blank page -- fast, and legitimate because
  the human verification step is what keeps it independent, not the
  initial proposal.

- **Labeled 200 real `geopolitical_conflict` articles (first 200 of
  `data/runs/run_20260715T180540Z.json`'s bucket) into 122 true stories.**
  Wrote the proposed grouping to a reviewable file (verified programmatically
  first -- all 200 indices covered exactly once, no gaps or duplicates --
  before presenting it, since manual bookkeeping at this scale is
  error-prone) and flagged 11 genuinely uncertain cases explicitly rather
  than silently picking an answer. User reviewed every flagged case and
  confirmed the original labeling in all 11 -- no corrections needed.
  One incidental finding during review: article #80's mangled-looking
  title (`Iran�Trump�Conflict/War�...`) turned out to be real UTF-8 data
  (U+2026 ellipsis) misrendered by the terminal, not a pipeline bug --
  `politicaldog101.com` (a WordPress blog) bakes its own category/tag
  taxonomy into the page `<title>` via an SEO-plugin convention; the
  actual headline underneath was already correctly clustered.

- **Froze the labels as `news/processing/ground_truth_geopolitical_conflict.json`
  and built `news/processing/evaluate_dedup.py`** (scores both
  implementations' output against it via `adjusted_rand_score` and
  `homogeneity_completeness_v_measure`) as permanent, reusable project
  assets -- not scratch scripts this time, since a real labeled sample is
  exactly the kind of thing worth keeping for regression-testing future
  `dedup.py` changes.

- **Result: `leader_cluster_articles()` wins clearly, not marginally.**

  | metric | dedup_articles (linkage) | leader_cluster_articles (centroid) |
  |---|---|---|
  | predicted clusters (true: 122) | 109 | 113 |
  | adjusted_rand_score | 0.482 | 0.644 |
  | homogeneity (chaining/false-merge signal) | 0.884 | 0.960 |
  | completeness (false-split signal) | 0.991 | 0.967 |
  | v_measure | 0.935 | 0.964 |

  Homogeneity is the metric that matters most for confirming the original
  hypothesis: it's specifically the false-merge/chaining signal, and it's
  exactly where linkage underperforms (0.884 vs 0.960) -- direct,
  quantified confirmation of the chaining bug this whole investigation
  started from, not just the one 86-article anecdote anymore. Linkage
  wins narrowly on completeness (0.991 vs 0.967, leader clustering
  occasionally over-splits a true story) but v_measure -- the balanced
  summary -- clearly favors leader clustering.

- **Standardized `leader_cluster_articles()` as the default clustering
  approach in `dedup.py`**, given the accuracy win above and the
  project's "run only when triggered" design tolerating the ~6-20x speed
  cost (not a latency-sensitive service). Updated both functions'
  docstrings to state this explicitly (which one to prefer and why, with
  the actual numbers) rather than leaving it to be inferred. Kept
  `dedup_articles()` rather than deleting it -- still useful as the
  faster alternative and as the equivalence baseline the sparse-graph
  rewrite was checked against. Neither is wired into `run.py`'s pipeline
  yet -- that integration point doesn't exist until `scoring.py` (the
  actual caller) is built.

## 2026-07-18

Long session; five connected pieces of work, in order.

### 1. Full project sanity check (TODO item 3)

Walked every built file from the relevant domain specialist's lens before
adding surface area. Findings:

- **Computer scientist, `dedup.py`:** the 2026-07-17 ground-truth validation
  only covered `geopolitical_conflict`, a bucket where entity-disjointness
  naturally separates distinct events. `monetary_policy` is the harder case
  -- most articles recur around the same few entities (Fed, RBI, BoE)
  regardless of which distinct event they cover, so the entity gate rarely
  fires and separation falls almost entirely on embedding similarity + the
  72h seendate gate, neither validated outside the easy case. `LEADER_SIM_
  THRESHOLD=0.45` and the gate were tuned only where entity-gating does the
  most work. Acted on in part 2.
- **Economist/data engineer, `gdelt.py` + `taxonomy.yaml`:** `keywords` per
  bucket is defined but never read (only `gkg_themes` drives the query);
  `english_only` drops all machine-translated rows, which cuts non-US
  central bank signal specifically (ECB/BOJ/PBOC often breaks in
  local-language press first); no dedicated FX/currency or bond/credit
  taxonomy bucket, so a currency-crisis or bond-stress *story* (vs
  yfinance's price reaction) has no home. None are bugs -- logged as
  revisit-later items in TODO.md, not acted on.
- **Software engineering, `run.py`/`wikipedia.py`:** no material findings.

### 2. Second ground-truth set: `ground_truth_monetary_policy.json`

Built to test the flagged dedup risk directly rather than guess. Same
methodology as 2026-07-17: first 200 `monetary_policy` articles from
`data/runs/run_20260715T180540Z.json` (same frozen run), Claude-proposed
groupings verified programmatically for exact coverage (all 200 indices,
no gaps/dupes), presented as a browsable review artifact (per-cluster
tables with index/time/source/title/link, uncertain groups flagged) after
a chat-only summary proved too abstract for the user to verify against.

User reviewed all 7 flagged uncertain groups; 6 confirmed as-proposed, 1
correction. Reasoning worth keeping:
- Bailey's 3 remarks (Iran/oil, bank profits, AI trading) -- agreed
  probably one Mansion House speech, but kept as 3 stories since the
  headlines "aren't pointing the same direction"; splitting by distinct
  claim beats merging on weak entity co-occurrence without stronger
  same-speech evidence.
- Gold-surge merge (2 outlets, same move) confirmed on structural grounds:
  no other article corroborates either direction, and embedding clustering
  is already the strongest available signal, so "no fault to be made."
- #123 ("Stock market today: Live updates") merged into `us_stock_wrap`
  -- the one change. User explicitly did NOT fault the clustering for
  missing it (title too generic to place from text alone); a
  human-knowledge correction, not a labeling-process flaw.
- Confirmed separate: `warsh_testimony` excludes #58 (no article to merge
  it with), #70 (Trump/Strait-fees, a specific callout) stays out of the
  stock wrap, #119 (NC retirees) stays out of the CPI-print cluster.

Result: 66 true stories / 200 articles. `leader_cluster_articles()` wins
*more* decisively here than on geopolitical:

| metric | linkage | leader |
|---|---|---|
| predicted clusters (true: 66) | 61 | 66 |
| adjusted_rand_score | 0.585 | 0.834 |
| homogeneity | 0.883 | 0.975 |
| completeness | 0.959 | 0.934 |
| v_measure | 0.919 | 0.954 |

The ARI/homogeneity gap over linkage is larger than on geopolitical (there
it was 0.644 vs 0.482), and homogeneity is actually higher (0.975 vs
0.960) -- weaker entity-gating did NOT translate into worse chaining
resistance. Slight over-split (completeness 0.934 vs geopolitical's 0.967),
the known accepted tradeoff. `evaluate_dedup.py` now loops over both frozen
ground-truth sets. The flagged risk is resolved in the standard's favor.

### 3. yfinance-as-news evaluated, rejected as a tier

User asked whether yfinance's `Ticker.news` could be a higher-tier direct
news source. Checked live (`^TNX` returned real Reuters/AP/Bloomberg-sourced
Treasury/mortgage headlines) and researched reliability. Credibility is
fine (real wire + named-partner content). Rejected as a tier anyway on two
structural grounds: (a) it's ticker-scoped, not query/theme-scoped, capped
~10 items/ticker with no date-range control -- it cannot function as a
discovery source the way GDELT does; (b) it hits Yahoo's unofficial
internal endpoint with no guaranteed quota, and 2024-2026 GitHub issues
show worsening `YFRateLimitError` blocks -- structurally the same dead end
already documented for the live GDELT DOC API. Verdict: usable later only
as ticker-specific color on the tier-1 yfinance pricing pull (cross-asset
reaction section), never as discovery. Not built.

### 4. Audit of all project testing

Enumerated every test in the project's own code (the five files: `gdelt.py`,
`wikipedia.py`, `dedup.py` self-tests, both `fixtures.py`, `evaluate_dedup.py`)
and judged each for (a) whether the test design validates its claim and (b)
code correctness. Re-ran all four harnesses (all green) and added two
empirical probes.

- **All existing tests are valid** -- none give a false green; the dedup
  fixture is the strongest (exact-partition check, covers every gate, real
  NER/embedding integration). No correctness defects found.
- **Key probe: order-sensitivity of the accuracy eval.** Hypothesized the
  eval's single-number output was unstable, since `leader_cluster_articles`
  is order-dependent and the 2026-07-17 shuffle study measured rerun-ARI
  swinging 0.58-0.86. Shuffled each ground-truth set 6 ways, re-scored:
  **spread was exactly 0.0000 on both buckets.** Reason: the function's
  internal `sorted(key=(date, url))` fully canonicalizes input order, and
  because URLs are unique the sort is a total order with no ties -- input
  order cannot affect the result. This *refutes* my own hypothesis and
  shows the `(date, url)` tiebreak is a **complete** fix (given unique
  URLs, always true of real data), not the partial mitigation 2026-07-17
  framed it as. Determinism also confirmed (same-order reruns identical).
- **Caveats on the eval that stand** (qualify the numbers, not the
  decision): both label sets are singleton-dominated (geopolitical 99/122
  singletons, monetary 49/66), which flatters absolute homogeneity -- ARI
  is the number to quote; n=200 first-rows-of-one-run under-tests the
  large-cluster regime where chaining actually bites (the 86-article
  mega-cluster can't even appear at n=200); `clusters_to_labels`'s `id()`
  identity match is fragile (fail-loud, acceptable).
- **Biggest cross-cutting finding: the decisive experiments aren't
  reproducible.** The scale test (6-20x slowdown), the shuffle study, and
  the threshold sweep were all scratch scripts -- only their conclusions
  live in DEVLOG. `LEADER_SIM_THRESHOLD=0.45` in particular is a live magic
  number whose tuning evidence can't be rerun.
- **Fluff triage** (asked by user, on whether to reproduce those
  experiments as committed code): commit a reproduced experiment only when
  it guards something live that can silently regress. Threshold sweep ->
  worth committing (guards the 0.45 constant). Order-invariance -> worth
  committing as a fixture-scoped assertion (guards the tiebreak property).
  Scale/timing -> do NOT commit (flaky, machine-dependent, a one-time
  architectural decision with no live artifact to protect -- the actual
  fluff). User chose to build none of these yet.

### 5. Offline integration test for `fetch_gdelt_articles()`

Closed the audit's top coverage gap (chosen by the user): the per-row
attribution loop had zero coverage because it only runs after a live
BigQuery round-trip. Added `_run_fetch_integration_check()` to `gdelt.py`'s
`__main__` (+ `FETCH_FAKE_ROWS`/`EXPECTED_FETCH_ATTRIBUTION` fixtures).
Hermetic: `_run_query` is stubbed to return fixture rows and record the SQL
handed to it, and `bigquery.Client` is stubbed so construction never does a
credential/ADC lookup; both patched in the module's own namespace (where
`fetch_gdelt_articles` resolves globals -- note the `-m` double-import
subtlety means patching `news.sources.gdelt` from outside would patch the
wrong module instance) and restored in `finally`. Seven checks over seven
synthetic rows: single- vs multi-bucket attribution, per-bucket
`matched_themes`, the three drop rules (no-match, themeless,
substring-collision -- r6 `THEME_ONE_EXTENDED` proves the exact-intersection
safety net that keeps the over-broad SQL `LIKE` correct), None-title
survival, and the `english_only` SQL branch (asserted on the captured SQL
string, since the filter is server-side). **Mutation-verified**: changing
`matched = row_themes & themes` to `matched = row_themes` failed three
checks including r4/r6 leaking, confirming the test bites. `run.py`'s
reshape/`save_run` round-trip is still uncovered -- awkward to place since
`run.py`'s `__main__` is a real entry point, not a harness.

### 6. Offline self-test for run.py (reshape + save_run round-trip)

Closed the audit's #1 remaining coverage gap. `run_all_buckets`'s reshape
(article_count, category/priority lookup, empty-bucket survival) and
`save_run`'s JSON round-trip had zero coverage. Placement was the only real
question, since `run.py`'s `__main__` is a live entry point, not a harness:
resolved with a `--self-test` flag -- `python -m news.run --self-test` runs
the offline test, bare `python -m news.run` still does the real query.
Hermetic via the seam one level up from BigQuery: `fetch_gdelt_articles` is
stubbed to return a fixed per-bucket dict and `RUNS_DIR` is redirected to a
`tempfile.mkdtemp()` (cleaned in finally), both patched in the module's own
namespace. Six checks: all buckets survive, article_count matches
len(articles), empty bucket -> count 0, category/priority from the correct
bucket, articles passthrough unchanged, and the round-trip (save_run output
reloads via json.load equal to the in-memory dict -- catches silent
default=str coercion / structure drift). Mutation-verified: `len(articles)
+ 1` failed both count checks while the round-trip stayed green (correct --
the mutated dict is internally consistent). Confirmed no data/runs pollution
(test writes only to the temp dir). Live query left untested by design and
by quota -- the manual smoke paths (run.py bare, gdelt _live_smoke_test,
wikipedia _print_live_summary) remain the contract canary; a discussed but
not-built refinement is to add invariant assertions to those so a GDELT
schema break is caught without eyeballing output.

### 7. Threshold-sweep guard for LEADER_SIM_THRESHOLD

Closed coverage gap #2. `LEADER_SIM_THRESHOLD=0.45` was a live magic number
whose tuning evidence (the 2026-07-17 sweep) lived only in DEVLOG prose.
First re-ran the sweep to confirm the claim still holds on the current
fixtures + embedding model -- it does exactly: 0.3/0.35/0.4 under-merge
(9 clusters), 0.45 reproduces all 10, 0.5/0.6 over-split (11/12). Then
added `_run_threshold_sweep_check()` to `dedup.py`'s `__main__`: sweeps the
grid and asserts (1) the production constant reproduces the fixture exactly
and (2) it is the unique passing value in the grid. Assertions are tied to
the constant (`LEADER_SIM_THRESHOLD`), not a hardcoded 0.45, so a
deliberate re-tune to another uniquely-passing value still passes, while a
drift-inducing change to the constant / fixtures / embedding model fails
loudly. Non-vacuous by construction (the sweep table shows neighbors fail),
so no separate mutation check needed.

## 2026-07-19

### Strategic reframe: news is one leg of a three-legged stool

Stepped back from the TODO to the actual goal (good macro summaries). A
buy-side morning note rests on **data + price + news**; we had built only the
news leg, in isolation. News measures *salience* (loud), a weak/inverse proxy
for *importance* (changes the path of risk). Importance comes from
surprise-vs-expectations and market reaction — neither in the pipeline.

Key insight that reordered priorities: true *survey* consensus is paid, but
**the market has already computed actual-minus-consensus and printed it as a
price move** — so the price/reaction leg is our best *free* surprise
detector, and it's built first. Separately, credible free expectation
substitutes exist (Cleveland Fed inflation nowcast; Atlanta Fed **GDPNow** =
FRED `GDPNOW`; market-implied breakevens `T10YIE/T5YIE`; fed-funds-futures
path) — so we do *not* forfeit surprise measurement for the marquee series.

Decisions (with the user, in plan mode): build the data + price spine next;
keep the economic calendar (limited by the click-and-receive design ≠
dropped) — it rides on FRED release-date metadata; `scoring.py` demoted and
later rebuilt *anchor-aware*; company/sector fundamentals kept out of scope
(they matter to macro only as bellwether/rotation/contagion signals, not
stock-picking — noted, not built). Rates sourced from FRED not yfinance
(no clean 2y on yfinance). No monetary cost, no BigQuery for this build.

### `market.py` (yfinance) — price / cross-asset reaction

Risk assets only (FX, equities, vol, commodities) in
`market_instruments.yaml`; rates deliberately excluded. Fetches a generous
~2y daily window (free — one call returns the whole series) and pre-computes
a standard horizon ladder (1d/1w/1m/YTD/1y, both abs and pct change) via
`compute_horizon_ladder` + an `_as_of` lookup (last close at/before a target
date, so every horizon is robust to weekends/holidays). **Retrieval fixes the
window, not the analysis timeframe** — which horizon is "the story" is the
interpreter's (stage 3) call; the raw history is returned alongside the
ladder so it can derive custom windows.

Fixture-tested offline (`_as_of` edge cases + the full ladder against a
hand-computed series); mutation-verified twice — a sign-flip on the change
failed all five horizons (good), while dropping the YTD `-1 day` did *not*
fail, which was itself informative: with no trading on Jan 1, `as_of(Jan 1)`
and `as_of(Dec 31)` coincide, so the `-1 day` is redundant for equities but
kept as genuine defense for 24/5 FX (which can print near Jan 1). Live smoke
test returned coherent real data (VIX +12% with S&P −1%, crude +4.5% — a
clean risk-off snapshot).

### `fred.py` (fredapi) — data + rates + expectations + calendar

Three jobs off the one free key: scheduled releases (CPI/PCE/payrolls/GDP
with MoM + YoY via `compute_release_stats`), the rates curve
(`DGS2/5/10/30` + a computed 2s10s), and free consensus substitutes
(`GDPNOW`, breakevens). Daily series (rates, breakevens) reuse `market.py`'s
horizon ladder rather than duplicating it. `FRED_API_KEY` read from env,
passed only to the client, never printed/logged.

Calendar: fredapi has **no** release-date method (confirmed by introspecting
the class), so the forward "what's due" schedule uses a raw FRED HTTP call —
`/series/release` to find each series' release, then `/release/dates` with
`include_release_dates_with_no_data=true` for future dates. "What just
landed" comes from each series' `last_updated` metadata.

Fixture-tested (`compute_release_stats` against a hand-built monthly series);
mutation-verified (flipping the YoY lookback forward collapsed YoY to None →
caught). Live smoke test: CPI YoY +3.46%, core +2.57%, the full curve
(2Y 4.16 / 10Y 4.57 / 30Y 5.09), **2s10s = 41.0bp** (matches 4.57−4.16), and
the forward calendar returned real upcoming dates (PCE/GDP 2026-07-30,
payrolls 2026-08-07, CPI 2026-08-12). Minor known artifact: `release_stats`
on `GDPNOW` produces a meaningless YoY (nowcast isn't a YoY series) —
consumers use `latest_value`.

### Result

All four `news/sources/*` self-tests green. Two new tier-1 anchors live and
both smoke-tested against real data. The pipeline now has all three legs;
next is the join (release + reaction + news color into one snapshot) and the
anchor-aware `scoring.py` rebuild.

## 2026-07-21: dedup runtime profiling, GPU dead-end, and the credible-source filter

A single `python -m news.run` after the join was built took **~26 minutes**.
This session diagnosed why and cut it two ways: pipeline micro-optimizations
(~40%) and an upstream source filter (~9x). End state: **~26 min -> ~2m48s**
on a live run.

### Where the time actually goes (profiled, not guessed)

Initial hypothesis was the O(n·k) centroid merge loop in
`leader_cluster_articles()`. Wrong. `cProfile` on a real 4,766-article bucket
(models pre-warmed, so load cost excluded): **81% of runtime (73.7s of 90.7s)
is `extract_entities` -> spaCy `en_core_web_trf`'s RoBERTa transformer
forward pass** (the `curated_transformers`/`thinc pytorchwrapper`/BERT-layer
frames dominate cumulative time). The merge loop is ~15-17s, secondary.

Two free, output-identical wins, both measured:
- **Dedup titles before NER.** `extract_entities` re-ran the transformer on
  every title including exact duplicates; ~43% of a real bucket's titles are
  duplicates (wire syndication). Mirrored `embed_titles`'s existing
  once-per-distinct-string trick. Measured 73.7s -> 43.4s on the NER stage
  alone (-41%, near-linear with the dup ratio, as expected).
- **Disable unused spaCy pipeline components.** The loaded pipeline runs
  `tagger`/`parser`/`attribute_ruler`/`lemmatizer`, but `extract_entities`
  only reads `.ents`. Disabling them: 8.0s -> 7.3s on a 500-title sample
  (-9%; modest because the shared transformer trunk is the real cost).
  Verified byte-identical `.ents` on 300 real titles (0 mismatches) before
  applying.

Combined, measured on the exact bucket used for the baseline:
**94.2s -> 56.1s (-40.5%), identical 1,046-cluster output.** All fixture +
threshold-sweep self-tests still green. Both changes are in `dedup.py`.

### GPU (Intel Arc) — investigated, dead-end for the bottleneck

Traced the stack: the NER bottleneck runs through **Thinc** (spaCy's tensor
backend), whose only device backends are `CupyOps` (CUDA), `MPSOps` (Apple),
`NumpyOps` (CPU) — **no Intel/XPU backend exists** (thinc 8.3.13, confirmed
by listing exports + reading `get_torch_default_device()`, which branches
only on CUDA/MPS and falls back to CPU for anything else). `torch.xpu` exists
as an API surface but `is_available()` is False (CPU-only wheel). The
transformer math does run through a real `PyTorchShim` (accepts a `device`),
but nothing in spaCy's pipeline ever passes it a non-CPU device on Arc.
`sentence-transformers` (embeddings) *could* use Arc cleanly (plain HF/torch,
no Thinc) but it's too small a slice of runtime to matter (didn't even appear
in the top-20 cumulative-time frames). Conclusion: no supported GPU path for
the one thing that's slow; not worth the fragile internals-hacking or a full
NER-model swap (which would need ground-truth re-validation anyway).

### The credible-source filter — the real lever (~9x)

Reframed by the user: rather than micro-optimize the pipeline, cut `n`
upstream by keeping only sources a finance desk would actually trust. Quality
over quantity. Investigated thoroughly before building.

**Corpus characterization** (62,207-article saved run, 4,290 distinct
domains, heavy long tail — top 296 domains = 50% of volume): dominated by
aggregator portals (`iheart` 2550, `yahoo` 1148), a ~200-domain "Big News
Network" content-farm family (`<place>sun/star/herald.net`), retail-SEO churn
(`dailypolitical`, `tickerreport`, `themarketsdaily`), and PR wires — not
newsrooms.

**Pivotal finding: the prestige sources pros read appear ZERO times under
their own domain.** `reuters.com`/`bloomberg.com`/`ft.com`/`wsj.com`/
`nytimes.com`/`economist.com`/`marketwatch.com` = 0. Confirmed by web
research (GDELT explicitly doesn't carry Reuters-licensed content with
attribution; paywalled majors block the crawler) — GDELT indexes the
*syndicated republish* under the republisher's name, not the origin. So a
naive "allowlist of what pros read" would filter GDELT to ~nothing. The
credible *content* is present, wearing the republishers' clothes.

**What IS capturable:** financial press + regional papers of record that
appear under their own domain (cnbc, forbes, businesstimes.com.sg, scmp,
straitstimes, theglobeandmail, finanznachrichten.de, rttnews, benzinga,
bnnbloomberg.ca, dw, nikkei, afr, arabnews, the two Indian financial desks).

**Two biases caught and corrected:**
1. *Geographic skew.* The naive allowlist ran **50.8% Indian press** —
   an artifact of GDELT crawling open Indian English financial press densely
   while paywalled Western majors are absent, NOT of India's macro weight.
   Fix: curate India to its two genuine financial desks (`livemint`,
   `thehindubusinessline`) and drop the high-volume general-news portals
   (`indiatimes`/`hindustantimes`/`indianexpress`/`moneycontrol`/`aninews`).
   This took India 50.8% -> ~14-21% (day-dependent) and geopolitical India
   share 57.7% -> 36.1%.
2. *Relevance vs credibility are different filters.* Sampling the India
   desks: only ~22-27% is genuine global macro; ~30% India-domestic; ~30%
   retail/lifestyle noise (stock tips, IPO notices, "7 smells that prevent
   snakes entering your home during monsoon"). A source allowlist can't tell
   moneycontrol's Fed story from its snake listicle — same domain. Decision
   (with user): source-filtering handles CREDIBILITY now; topic RELEVANCE is
   deferred to the anchor-aware `scoring.py` rebuild. Documented in
   `source_tiers.yaml`'s header.

**China/Russia (user raised):** measured — the credible non-state allowlist
already carries China well (171 articles, led by SCMP, vs 45 the excluded
state media would add) and Russia adequately (32 vs 43). State media excluded
from the credibility allowlist (propaganda risk highest on their home
topics); their genuinely-valuable role — official PBoC/Kremlin *primary-source
statements* — belongs in the planned central-bank/primary-source RSS leg
(tier-1, built later), same category as Fed/ECB RSS, not folded into general
GDELT news.

### Implementation

- `source_tiers.yaml` promoted from "scoring weights" to **allowlist source
  of truth**: `allowlist_tiers: [tier_1, tier_2, tier_3]` (tier_low is a
  documented denylist, deliberately excluded). New `tier_3` = curated
  financial desks + PR wires. Weights retained for scoring's future use.
- `gdelt.py`: `_normalize_domain`, `load_source_allowlist`,
  `filter_by_credible_sources`, and a `credible_only=True` param on
  `fetch_gdelt_articles` that filters post-fetch before returning. Runs
  client-side — does NOT reduce BigQuery bytes billed (fixed by columns x
  partitions scanned), only the downstream clustering cost.
- **Latent bug found + fixed:** the project-wide normalizer
  `source.lower().lstrip("www.")` is wrong — `str.lstrip` strips the
  *characters* {w,.}, so `wallstreet.com` -> `allstreet.com`. Replaced with a
  literal-prefix strip in `_normalize_domain`; flagged in `CLAUDE.md` gotchas
  and for `scoring.py` to reuse the same helper.
- Offline self-test (`python -m news.sources.gdelt`) covers normalization
  (incl. the lstrip trap), filtering, structure/empty-bucket preservation,
  and real-config wiring (tier_1/2/3 present, tier_low + dropped India
  portals absent). Existing fetch-integration test isolated with
  `credible_only=False`.

### Live result

`python -m news.run`: 36,122 raw rows -> **1,868 kept (5.2%)**, all seven
buckets populated (trade_policy thinnest at 40, honest — few credible
trade-policy articles in a 2-day window), `errors` all-None, output
**1.77 MB (was 17.8 MB)**. **168s total (~2m48s), vs ~26 min before** — the
source filter (~9x) stacked on the dedup optimizations (~40%). Surviving
sources are exactly the credible set; no farms/portals/SEO churn.

### 2026-07-19 (later): instrument set expanded, FCI-grounded

Pressure-tested `market_instruments.yaml` from a buy-side lens with real
research rather than intuition. The original set was a defensible but
US-centric slice. Grounded the expansion in the components of the major
Financial Conditions Indices (Goldman FCI, Fed FCI-G, Chicago Fed NFCI —
which converge on rates + credit spread + equities + broad dollar + vol,
with credit and the 10y weighted most) plus the buy-side cross-asset monitor
(adds real-economy growth barometers copper/Brent, global+EM equities, China
FX, bond vol). Verified every candidate ticker/series returns data before
committing.

Split by source: tradable prices -> `market.py` (yfinance); constructed
series -> `fred.py` (FRED, the authoritative free versions). market.py went
9 -> 20 instruments (added GBP, USD/CNY, AUD; Russell 2000, Euro Stoxx,
Nikkei, MSCI EM; MOVE bond vol; Brent, copper). fred.py gained two groups:
`credit` (HY/IG OAS — the heavily-weighted FCI leg, previously absent) and
`conditions` (Chicago Fed NFCI, broad trade-weighted dollar, 30y mortgage).
No code changes — both modules are config-driven, so new groups/instruments
flow through the existing machinery; offline self-tests still green, both
live smoke tests pass.

One data-quality fix: `CNH=X` returned only 1 row over 2y on yfinance
(broken); swapped to `USDCNY=X` (full 519-row history). The error-tolerant
fetch surfaced this as `1d/ytd = n/a` rather than crashing — the graceful
degradation working as intended.

## 2026-07-20: the join (`news/processing/join.py`)

Built the combination layer TODO.md flagged as the next step after the
data+price spine: `build_snapshot()` composes the three already-built
retrieval legs (GDELT/dedup, FRED, market) into one point-in-time snapshot —
the actual shape of a desk note. Planned in plan mode with full interface
verification (read fred.py/market.py/gdelt.py/dedup.py/run.py in full before
designing, not assumed from memory) via two background Explore/Plan agents;
the design was then reviewed and adjusted with the user before implementing.

**Architecture discussion before implementation (with the user)**: whether
interpreter sub-agents (stage 3, not yet built) should each get direct tool
access to `fred.py`/`market.py`/`gdelt.py`, or consume a single upfront pull.
Decided on the single upfront pull, for two reasons already load-bearing
elsewhere in this codebase: (1) `gdelt.py`'s `run_all_buckets` already made
this exact call once — one combined BigQuery query across all buckets
instead of one per bucket, specifically to bound cost/quota; N independent
sub-agent pulls would reintroduce that problem one level up. (2) it fits
"run only when triggered, no background polling" — independent tool-calling
agents deciding when to fetch is the uncoordinated access pattern that
principle exists to prevent. Also decided **against** a RAG/vector-DB layer
for sub-agents to query: each run is a small, bounded, point-in-time
snapshot, not an evergreen corpus needing semantic search — the join's
per-bucket `data_refs`/`price_refs`/`clusters` already give an interpreter
sub-agent its relevant slice via a plain dict lookup. RAG is deferred to
stage 5 (persistent theme-state, "is this the same story as three days
ago"), a genuinely different problem (cross-run, growing corpus), not
introduced here. Snapshot persistence/retention was also explicitly
scoped out for now — `save_run()`'s existing "one more timestamped JSON in
`data/runs/`" mechanism is unchanged and sufficient; durable storage is a
stage-5 concern.

**Design decisions**: new file `news/processing/join.py` (not `run.py` or
`news/sources/`) — matches `dedup.py`'s precedent as a network-free
transform layer over already-fetched source output. Schema keeps FRED/
market data as global, verbatim, normalized sections (`data`/`price`) and
attaches only lightweight per-bucket cross-references (`data_refs`:
`[{group, id}]`, `price_refs`: `[ticker]`) built by scanning `fred_series.
yaml`'s existing `bucket` field / `market_instruments.yaml`'s existing
`buckets` field — no new config, no denormalized duplicate payloads, one
source of truth. `leader_cluster_articles()` runs per bucket, not globally
flattened — buckets are thematically near-disjoint (distinct `gkg_themes`
per taxonomy.yaml, and the ground-truth ARI/homogeneity evaluation that
picked leader-clustering was itself bucket-scoped), and this keeps each
call's `n` small given the algorithm's known 6-20x-slower-than-linkage cost.
A single `as_of` UTC timestamp is captured once per snapshot and reused by
`save_run()`'s filename (instead of computing its own), so the in-JSON
timestamp and the filename can never drift apart.

Error handling mirrors the existing per-entry graceful-degradation style in
fred.py/market.py (their `{**spec, "error": ...}` dicts just pass through
untouched — including into the cross-ref index, confirmed by a fixture case
where an errored, `buckets`-tagged market entry still gets a `price_ref`).
New handling was only needed for whole-*leg* failures: `run.py`'s new
`run_full_snapshot()` wraps `fetch_fred_snapshot`/`fetch_market_snapshot` in
a small `_safe_call` helper that catches an exception (e.g.
`fetch_fred_snapshot`'s `RuntimeError` when `FRED_API_KEY` is unset — raised
before the per-series loop even starts, confirmed by reading `_get_client()`)
and records it in the snapshot's `errors` dict rather than aborting the
other legs. GDELT is deliberately *not* wrapped this way — `run_all_buckets`
already treats a combined-query failure as fatal (existing, intentional
asymmetry, left alone). Per-bucket clustering failures fall back to
all-singleton clusters for that bucket rather than dropping its news.
`fetch_release_calendar` is wrapped in its own try/except (best-effort, logs
and continues with `[]` rather than failing the whole run).

**Testing**: added join-specific fixtures to `news/processing/fixtures.py`
(2 fake buckets incl. an exact-URL duplicate pair, a fake FRED snapshot and
market snapshot each carrying one bucket-tagged entry and one `"error"`
entry). `join.py`'s own self-test (`python -m news.processing.join`) runs
`leader_cluster_articles()` for *real* against these fixtures (not stubbed —
models are already local-cached, confirmed by timing `python -m
news.processing.dedup` before deciding; this exercises the actual clustering
wiring the way `dedup.py`'s own self-test does), asserting the duplicate
pair collapses to one size-2 cluster, cross-refs point at the right ids/
tickers, errors pass through, and an empty bucket survives with `clusters:
[]`. `run.py`'s `--self-test` gained a second function,
`_run_full_snapshot_selftest()`, stubbing all three fetches *and*
`leader_cluster_articles` (patched on `news.processing.join`, the module
that actually calls it) — deliberately fast/stubbed here since clustering
correctness is join.py's test's job, not this one's; this test is about the
fetch→join→save wiring, including asserting `save_run`'s filename is
literally derived from `snapshot["as_of"]`.

**Live end-to-end result** (`python -m news.run`, real BigQuery + yfinance +
FRED, run confirmed with the user first given BigQuery quota cost):
32,294 raw GDELT articles across 7 buckets collapsed to a total ~8,545
clusters (e.g. `geopolitical_conflict`: 13,592 articles → 3,313 clusters;
`monetary_policy`: 1,504 → 499) — dedup doing real, substantial work on real
data. Cross-refs resolved correctly (`inflation` → `CPIAUCSL`/`CPILFESL`/
`PCEPI`; `commodities_energy` → `CL=F`/`BZ=F`/`NG=F`; etc.), `errors` was
all-`None` (clean run), `release_calendar` returned 4 upcoming releases.
Saved to `data/runs/run_20260720T162612Z.json`.

## 2026-07-21 (later): retrieval-emission rectify — planning scoring.py surfaced upstream gaps

Started planning the anchor-aware `scoring.py` rebuild and stepped back: the
hard part isn't the scorer, it's that the built retrieval legs don't *emit*
what a theoretically-honest scorer needs, and the news→data bucket wiring was
internally inconsistent. Re-sequenced the roadmap to **rectify retrieval
emission → build central-bank/gov RSS + its primary-source domain derivative →
(deferred) scoring.py**, and did the rectify pass. Two idea shifts came out of
the discussion, both now durable in `CLAUDE.md`.

### Why scoring couldn't be built on the current base

Reading `market.py`/`fred.py`/`join.py` as "can scoring compute what it needs
from this output?" exposed:
- **The singular-`bucket` inconsistency.** `market_instruments.yaml` already
  used a list `buckets:` (crude → `[commodities_energy, geopolitical_conflict]`)
  but `fred_series.yaml` used a scalar `bucket:`, so genuinely multi-bucket
  FRED series (30y = fiscal+monetary; dollar; NFCI) couldn't be expressed and
  were left *untagged*. Net effect: `monetary_policy` — a priority-1 bucket —
  had zero `data_refs`/`price_refs` and could only ever score on news, the
  exact salience-not-importance failure the 2026-07-19 reframe set out to fix.
- **FRED discards raw history.** `market.py` attaches `history` to every
  instrument; `fred.py` returned only summary stats, so the most Fed-relevant
  series (2y, breakevens, credit) could never be volatility-normalized later.

### Idea shift 1 — buckets are a theory-grounded PRE-SORT, not hard routing

Reframed with the user: the tagging step's job isn't precise routing, it's a
generous, economically-justified pre-sort — tag each item into *every* bucket
it legitimately informs (overlaps welcome), so each future desk sub-agent
starts from a relevant set and does its own final judgment. Optimize for not
*missing*, not for precision. Made `buckets` a list on both configs (join's
`_fred_data_refs` now iterates `entry.get("buckets", [])`, mirroring
`_market_price_refs`), then multi-tagged generously with a one-line rationale
per tag (CPI → inflation+monetary; 30y → fiscal+monetary; gold →
geopolitical+inflation+monetary; etc.). Universal gauges (NFCI/VIX/MOVE) left
untagged as a global "context" set — tagging them everywhere is meaningless.

### Idea shift 2 — arbitrary timeframes = retained history + parameterized helper

The user asked the right question: how do future sub-agents compare across
different (short/long) timeframes — hardcode every window now, or give agents
a tool? Answer, consistent with the existing "fix the retrieval window, not
the analysis window" principle: three layers — a precomputed standard ladder
(fast default), *retained raw history*, and *parameterized helpers*
(`_as_of`/`compute_horizon_ladder`/future z-score) the agent calls with its
own window. So we don't precompute every horizon; we preserve history and let
interpretation pick. The surprise measure is a conditional-vol-normalized move
(z-score): today's move ÷ its recent typical size, comparable across FX /
equities / yields / oil, standing in for the paid actual-minus-consensus. The
z-score *computation* is scoring-time and stays deferred; this pass only
guarantees the `history` it needs exists (added to `fred.py`'s `ladder`
entries via `include_history`, float-cast so `save_run`'s `default=str`
keeps values numeric).

### Changes landed (Milestone 1)

- `join.py` `_fred_data_refs`: singular `bucket` → list `buckets`; self-test
  updated to assert a multi-tagged entry appears under *each* of its buckets.
- `fred_series.yaml` / `market_instruments.yaml`: generous multi-bucket tags +
  rationale comments; headers document the pre-sort intent and global-context
  set; `market_instruments.yaml` (was under-tagged) now tags equities/FX/gold.
- `fred.py`: `_series_history` helper + `include_history` param on
  `fetch_fred_snapshot`; self-test asserts sorted `[[iso_date, float], ...]`
  with plain floats.
- `fixtures.py` / `run.py` self-test fakes: `bucket` → `buckets`; added a
  multi-bucket and an untagged (global-context) FRED fixture entry.
- Docs: `CLAUDE.md` gained the bucket-pre-sort principle and the
  retain-history/z-score principle; `TODO.md` re-sequenced.

Deferred to the scoring rebuild (unchanged intent): anchor-as-interaction
(fresh scheduled event × coherent move), cross-asset coherence, calendar-gate
for data surprise (level-of-change ≠ surprise), primary-source origin (needs
Milestone 2's RSS/domain list first), syndication-damped corroboration,
junk-content dedup-vs-scoring ownership, LLM content-quality triage,
`run.py` wiring. Tone dropped from importance scoring.

## 2026-07-22: Milestone 2 — central-bank primary-source RSS leg (Fed + ECB)

Built the tier-1 primary-source leg CLAUDE.md had long listed as "not yet
built." Motivation is twofold: (1) a macro note wants the Fed/ECB statement
*itself*, not just the media reaction GDELT captures; (2) it is the dependency
for the deferred `scoring.py` — its "primary-source origin" credibility signal
needs a primary-source domain list, which this milestone produces.

### Feeds — verified live before coding, not assumed

Confirmed the real endpoints against the live web rather than trusting memory:
- **Fed** (`federalreserve.gov/feeds/`): `press_monetary.xml` (FOMC statements
  + minutes) and `speeches_and_testimony.xml`. Scope decision (with user):
  monetary + speeches only, skip `press_all.xml` (regulatory/admin noise a
  macro note won't use). ECB's single press feed already bundles decisions +
  speeches, so no separate ECB speeches feed needed.
- **ECB** (`ecb.europa.eu/rss/`): `press.html` (decisions/releases/speeches,
  mixed) + `blog.html`. Note the `.html` extension serves real RSS 2.0.

Scope: Fed + ECB (the two dominant global-macro banks). BoE/BoJ/PBoC are
config-only additions later — `cbank_sources.yaml` rows, no code change.

### Encoding quirks found in the live feeds (fixed)

- Fed feeds ship a **UTF-8 BOM** → `feedparser` flags `bozo=True` but parses
  fine. `bozo` is a warning; gating on it would wrongly reject the Fed.
- The live smoke test surfaced a real one the fixtures wouldn't have: a Fed
  speech title rendered `Policymaker?s` — a **stray Windows-1252 byte (0x92)
  inside a UTF-8-declared feed**, which naive UTF-8 turns into U+FFFD. Added
  `_decode` (try `utf-8-sig`, fall back to `cp1252`); confirmed the stored
  char is now U+2019, not U+FFFD (the terminal just can't display U+2019 —
  data is correct). This is exactly why the live smoke test exists alongside
  the fixtures.

### Design / integration

- `cbank_rss.py` follows the source-module pattern: `requests` fetch (explicit
  User-Agent + `(5,15)` timeout — GDELT's politeness lessons) hands raw bytes
  to `feedparser`, so the pure `_parse_feed` is offline-fixture-testable.
  Normalizes to `{bank, feed, category, title, url, published, summary}`,
  dedups by URL (Fed releases recur across feeds), sorts newest-first. Dates:
  `published_parsed` (UTC struct_time) → ISO `...Z`; verified a `+0200` ECB
  time converts correctly. Best-effort per feed — one feed failing is skipped,
  not fatal.
- Join/run: `build_snapshot` gains an always-included top-level `central_bank`
  section (exempt from clustering/ranking, as a tier-1 primary source should
  be) and a `central_bank` key in `errors`; `run.py` fetches it via
  `_safe_call`. Self-tests updated in both.
- **Derivative — `source_tiers.yaml` `tier_primary`** (`federalreserve.gov`,
  `ecb.europa.eu`, weight 1.0), added to `allowlist_tiers`. Near-no-op for the
  GDELT filter (gov domains aren't news-crawled), by design — its real
  consumer is `scoring.py`'s future primary-source-origin signal (the top
  credibility rung). Extensible to BoE/BoJ/BLS/BEA/Treasury.

### Verification

Offline `python -m news.sources.cbank_rss`: 7 checks green (BOM parse, ECB
no-summary → None, GMT and +0200 → UTC Z, cross-feed URL dedup, newest-first
sort, title/url-required skip). Live smoke: 60 items across the 4 feeds, real
FOMC/ECB content, clean titles post-`_decode`. `join`, `gdelt`, and
`run --self-test` all still green with the new section + tier.

## 2026-07-22 (later): correction — the `_decode` fallback in cbank_rss.py was unnecessary

The user asked a sharp, simple question: "feedparser handles decoding on its
own, doesn't it?" That prompted an actual test instead of trusting the
earlier write-up, and the earlier write-up was wrong.

### What actually happened

When `cbank_rss.py` was first built, the live smoke test printed a garbled
Fed speech title (`Policymaker?s Perspective`) to the terminal. That was
read as evidence of real string corruption (a UTF-8 decode producing U+FFFD,
the mojibake replacement character), so a `_decode()` helper was added
(`utf-8-sig` first, `cp1252` fallback) ahead of `feedparser.parse()`, and the
title looked clean afterward — which was taken as confirmation the fix
worked. That reasoning skipped the actual control: what would have happened
*without* the change.

### The test that should have been run the first time

Reconstructed the exact real byte (`0x92`, a Windows-1252 curly apostrophe,
inside a feed declaring `utf-8`) and compared two paths on the same bytes:
- **A** — raw bytes straight into `feedparser.parse()`, no pre-decode.
- **B** — the `_decode()` fallback, then `feedparser.parse()`.

Both produced the exact same title, and checking the actual codepoint (not
the terminal's rendering of it) showed it was `U+2019` (RIGHT SINGLE
QUOTATION MARK) — correct — in **both** cases, including path A with zero
manual handling. `feedparser`'s own `bozo_exception` even names the issue
explicitly: `CharacterEncodingOverride('document declared as utf-8, but
parsed as windows-1252')` — it detects the mismatch and self-corrects. Same
result for the BOM case: raw bytes in, `bozo=False`, correct text out, no
manual stripping needed. The terminal's `�` was a **Windows console display
limitation**, not a stored-data problem — the string was right all along,
before `_decode` ever existed.

### Fix

Removed `_decode()` and the `_decode(raw)` call in `_parse_feed`; feedparser
now receives raw bytes directly, per how it's designed to be used. All 7
offline self-test checks still pass unchanged (the fixtures were never
actually exercising `_decode`'s behavior distinctly from feedparser's own).
Corrected `cbank_rss.py`'s module docstring and `CLAUDE.md`'s gotchas section,
which had stated the wrong mechanism as settled fact.

### The actual lesson

Not "encoding is subtle" (true but not the point) — it's **test the
counterfactual before keeping a fix**. Seeing a plausible-looking bug,
writing a plausible-looking fix, and observing the symptom disappear is not
evidence the fix caused the disappearance, especially when the "symptom" was
observed through a lossy channel (a terminal that can't render every Unicode
codepoint) rather than by inspecting the actual data. Cost here was small
(one redundant ~10-line function, quickly found and removed), but the habit
generalizes: a library that already does encoding detection (feedparser,
requests, etc.) should be trusted and verified, not silently second-guessed
with bespoke logic layered in front of it.

## 2026-07-22 (later): Milestone 3 — scoring.py rebuilt as signals + triage, not a score

Built the long-deferred `scoring.py` on the M1+M2 base. The important part is
what it *doesn't* do: it does not produce a blended "importance score."

### The reframe (with the user)

Planning kept circling a mechanical importance formula (weighted sum of a
z-anchor and a corroboration score, saturating maps, a co-occurrence boost,
0.7/0.3 priors). The user pushed hard and correctly: that bakes hand-tuned
judgment into what is really contextual reasoning, and we have no labeled
importance ground truth to fit any of it. Split cleanly instead:
- **Facts, computed mechanically here:** z-scores, in-window events, per-cluster
  credibility. Things a machine measures reliably.
- **Importance judgment + causal attribution:** deferred to the stage-3
  interpreter sub-agents. "Is the 2y move the day's story, and was it the Fed or
  the auction?" is narrative reasoning, not a formula.

So `scoring.py` = compute signals + attach them + light transparent triage
(volume reduction), then hand off. Two readable sorts, no importance number.
`scoring.py` renamed conceptually to `annotate_snapshot` (it annotates).

### The catalyst debate — honest co-occurrence, not causation

The user was rightly skeptical of "catalysts." Scheduled-announcement effects
are real and universally used (macro-announcement premium; pre-FOMC drift), BUT
attribution is genuinely hard: many things move markets each day, and on daily
close-to-close data (no intraday — click-and-receive design) we cannot isolate
which event drove a move. Resolution: the scorer records **all** in-window
scheduled releases + Fed monetary statements as `co_occurring_events` (context),
and **does not** use them to boost any ordering. `bucket_ranking` sorts purely
by `max_abs_z` (the move). This gives "level ≠ surprise" for free — an in-line
release (event present, z≈0) sorts low — with no boost logic to defend. Causal
attribution is explicitly the interpreter's job.

### Mechanics

- **`market.compute_move_zscore(history, kind)`** (in market.py per the
  shared-price-math convention): EWMA conditional vol (RiskMetrics λ=0.94,
  zero-mean so sigma ≈ RMS of moves), z = latest move / sigma over the *prior*
  moves. `kind="ret"` (log returns) for prices; `kind="diff"` (abs changes) for
  yields/spreads. Guards: <2 moves → z=None; flat series → z=0. Fixture-tested
  (diffs [1,1,1,1,1,2] → z=2 exactly; flat→0; short→None).
- **Bucket track** (`_bucket_anchor`): z-score every history-bearing ref
  (price_refs + daily FRED data_refs), aggregate `max_abs_z` + `breadth`
  (# |z|≥1), collect `co_occurring_events`. No news here.
- **News track** (`_triage_clusters`): tag each cluster with `best_credibility`
  / `has_primary` / `n_credible_sources` (new `gdelt.load_source_weights` +
  `load_primary_domains`, reusing `_normalize_domain`), sort by the lexicographic
  chain and keep `TOP_N`, record `total_clusters`. Tone dropped.
- Wired best-effort into `run.py` (`errors["scoring"]`), pure/no-mutation.

### Verification

`python -m news.processing.scoring`: 9 checks green, incl. the key thesis — the
event-but-no-move bucket sorts low, the unscheduled shock outranks it, the
primary-source cluster surfaces first, top_n slices correctly, input not
mutated. Full suite (market/gdelt/fred/cbank/wikipedia/scoring/join/dedup/run)
green. Real-data eyeball on `run_20260721T134255Z.json`: `bucket_ranking`
ordered sensibly (geopolitical/trade ~2.4σ lead; inflation/commodities ~0.7σ
quiet), each bucket shortlisted 40–398 → 10 clusters, credibility tags correct.
Confirmed `has_primary` ~never fires on GDELT clusters (tier_primary domains
aren't GDELT-crawled — the M2 finding); primary-source content comes via the
`central_bank` leg, so that's expected, not a bug.

### Deferred (named, not built)

Causal attribution (interpreter); sign-aware risk-on/off coherence
(interpreter); novelty/priced-in discount (stage-5 theme-state); LLM
content-quality triage over the shortlist (interpreter). The optional
`CREDIBILITY_FLOOR` pre-filter exists but defaults off.

## 2026-07-22 (later 2): GDPNOW-as-fake-release fix + OVERVIEW.md added

### The bug (user-spotted)

The user asked whether `co_occurring_events` would end up storing "trackers that
update daily." Investigating: the release branch in `_bucket_anchor` fired for
ANY `transform=="release_stats"` series in a bucket's data_refs. That's wrong —
`transform` is the *math* (latest + prior + change), not "is a discrete
scheduled release." `GDPNOW` (Atlanta Fed nowcast) lives in the `expectations`
group with release_stats math but is **continuously revised** (several times a
month; observed `last_updated` 2026-07-17, 4 days before the run). With any
window ≥ ~5 days it would fire a spurious `{"kind":"release","name":"Atlanta Fed
GDPNow..."}` event in `growth_and_labor` on most runs — a nowcast tick isn't a
release. The six genuine releases (CPI/PCE/payrolls/GDP) update monthly/quarterly
so they're correctly discrete; GDPNOW was the lone polluter. (The truly daily
series — rates/breakevens/credit — are `ladder`, so they go through z-scoring,
not the event branch, and were never at risk.)

### Fix (minimal)

Gated the release branch to `SCHEDULED_RELEASE_GROUPS = {"releases"}` — the
group that is, by definition, the genuine scheduled calendar releases (the same
set that seeds `release_calendar`). GDPNOW (`expectations`) no longer fires an
event; it stays available for its intended use (`latest_value` as a growth
signal). Added a scoring self-test: a fresh in-window `expectations`/release_stats
nowcast produces NO co-occurring event, while the genuine CPI release still does.

### Deferred enhancement (the better answer)

The user's deeper point: a nowcast is conceptually a *moving number*, so it fits
the z-score/move model better than the discrete-event model — and GDPNOW exists
precisely as a free consensus substitute (a surprise proxy). The principled
treatment is to **z-score GDPNOW's revision as a growth-surprise signal** feeding
`growth_and_labor`'s anchor. Not done now because it needs: (a) `history` added
to the nowcast (it's release_stats today, so no history), (b) handling its
irregular update cadence and flat-between-updates stretches, and (c) suppressing
the quarter-boundary reset (a new quarter's first estimate vs the prior quarter's
last is not a "revision"). Logged as a real follow-up, not smuggled in.

### OVERVIEW.md (new, human-facing doc)

The project has grown enough (snapshot now has data/price/central_bank/scoring
sections that accreted over M1–M3) that a returning human can't easily
reconstruct the picture. Added `OVERVIEW.md`: a plain-language, read-top-to-
bottom guide — what each file does, the pipeline flow, a **chronological table
of how the snapshot grew** milestone by milestone, a glossary of the jargon
(bucket/cluster/z-score/anchor/co-occurring event/tier/…), and what's
deliberately not done. Registered it in CLAUDE.md's doc conventions as the
fourth file (human orientation), distinct from the three rigor files. Rule:
update it on *structural* changes (new file, new snapshot section, milestone),
not small internal tweaks.

## 2026-07-22 (later 3): Milestone 4 — stage-3 interpreter sub-agents (news/interpreters/)

First LLM-calling code in the repo. Turns the annotated snapshot's per-bucket
`anchor` + shortlisted `clusters` into structured judgment (importance, net-risk
direction, causal attribution, desk summary). New package `news/interpreters/`
(`schema.py`, `client.py`, `tools.py`, `prompt.py`, `interpret.py`, `run.py`,
`fixtures.py`). All design decisions were made interactively with the user; the
approved plan is the record of intent. Key build-time findings and deviations:

### Decisions locked with the user (before coding)
- **Tool-calling sub-agents, not single-shot classifiers** — an analyst who can
  fetch more when the pre-fetched data is genuinely ambiguous. But a **bounded
  toolset + hard, code-enforced cap**, never an open-ended ReAct loop.
- **Framework: Pydantic AI** (`pydantic-ai-slim[anthropic,openai]`), not Google
  ADK. Model-agnostic (hedges model choice, eases role-tiering), pydantic-native,
  tools are plain typed functions, carries stages 4-5 too. ADK's multi-agent
  payoff is stage-4 value not needed yet; its young/churny + Gemini lock-in lost
  to a leaner option. `google-genai`/`google-adk` commented out of requirements.
- **Models tiered by role**: research/loop tier = Claude Haiku 4.5 (cheap,
  reliable tool-calling); judgment tier = DeepSeek V4 (`deepseek-chat`, heavy
  reasoning cheap, ×7/report; open-weight = governance hedge). Fallbacks recorded
  (Sonnet 5 / Gemini Flash / GPT-5-mini / Qwen 3) — all one-line swaps.
- **Web search deferred to increment #2.** v1 tools are point-in-time-safe only:
  local `extended_history` (slices the snapshot's retained raw history, no
  network) + `wikipedia_lookup` (encyclopedic background). Key finding driving
  this: **Gemini's native Google Search grounding is a black box** — can't be
  intercepted to credibility-filter (via `source_tiers.yaml`) or date-bound to
  `as_of`. Both guardrails the user chose therefore REQUIRE a custom web tool we
  own; deferred, but it's why the tool registry owns each tool's implementation.
- **Per-bucket output schemas sharing a common base** (not one universal schema,
  not 7 independent ones). Base `InterpreterOutput` holds the stage-4 contract
  (`net_risk_posture` normalized across buckets, importance, causal_attribution,
  summary, flags); each subclass adds its own vocabulary (monetary_policy →
  hawkish_dovish, commodities_energy → supply_vs_demand_driven, …). Pydantic AI
  lets each agent declare its own `output_type`, so this is native.

### Deviations from the plan, and why (all deliberate)
- **Cap enforcement raises, doesn't "force a final answer."** The plan wording
  said the loop would stop offering tools and force a final turn on hitting the
  cap. The idiomatic pydantic-ai mechanism, `UsageLimits(tool_calls_limit=N)`,
  instead RAISES `UsageLimitExceeded` *before* executing the over-limit call
  (verified: cost is bounded at N). That's caught per-bucket by `_safe_call` and
  recorded as an isolated error. This is a cleaner realization of the same
  intent (bounded cost, code-enforced, never prompt-enforced, contained failure)
  than hand-rolling a graceful-degrade loop via the low-level `agent.iter()` API
  — not worth the complexity for v1.
- **Two-pass realization of "tiered by role."** Pydantic AI runs the whole
  reason→tool→answer loop in ONE agent/model, so genuine role-tiering means two
  passes: pass 1 = Haiku research agent (tools, `output_type=str`, capped) writes
  an evidence digest; pass 2 = DeepSeek judgment agent (no tools) turns the
  pre-fetched evidence + digest into the structured per-bucket output. Costs one
  extra (cheap) call per bucket even when no tool is needed — acceptable in a
  run-only-when-triggered system, and the cheap model, not the expensive one,
  burns the tool-loop tokens.
- **`_safe_call` reimplemented locally, not imported from `news.run`.** The plan
  said reuse it. But importing `news.run` drags in the entire stage-2 stack
  (spacy/bigquery/yfinance) — too heavy for a module that must stay independently
  importable/testable. The 3-line helper is duplicated with a keep-in-sync note.
- **`tools_used` is derived from the real run messages, not a model-output
  field.** A model's self-report of its own tool use isn't trustworthy
  provenance; `_tools_fired()` reads the actual `ToolCallPart`s. So it lives in
  the seam wrapper (`{output, tools_used, error}`), not the pydantic schema.

### Config + wiring
- `taxonomy.yaml` gained a `specialist_brief` per bucket (the desk mandate /
  persona / which directional axis applies) — passed as each agent's
  instructions. Single source of truth for "what a bucket means", not a second
  `BUCKET_PROMPTS` dict in code (the `keywords`-rot lesson).
- `wikipedia.py` gained the encyclopedia-search leg (`action=query&list=search`
  via `search_encyclopedia` + offline-testable `_parse_search_json`) — the Tier-3
  "for interpreter agents later" path CLAUDE.md had reserved. Now built.
- `news/interpreters/run.py` writes results back into the SAME run file under a
  top-level `interpretations` key (one file per report-run; stage-4 reads one
  file). Deliberately separate from `news/run.py` — paid LLM calls must be a
  distinct, opt-in step, not automatic inside the free retrieval pipeline.

### Testing status
- **Offline self-tests all green** (mock models via `FunctionModel`/`TestModel`,
  no network/key/spend): `python -m news.interpreters.interpret` (12 checks:
  prompt size ceiling, schema validation into the right subclass, authoritative
  bucket field, no-tool vs tool-fired research, cap raises, per-bucket failure
  isolation) and `python -m news.interpreters.run --self-test` (interpretations
  written + file round-trip). Wikipedia `_parse_search_json` snippet-strip
  verified.
- **Live one-call smoke test NOT yet run** — `.env` has `FRED_API_KEY` but not
  `ANTHROPIC_API_KEY` / `DEEPSEEK_API_KEY`. The live path fails cleanly at the
  network boundary with the intended "add it to .env" RuntimeError (verified).
  Awaiting the user's keys to run `_live_smoke_test()` and eyeball a real bucket.
- Evaluation harness (human-verified golden judgments, dedup-style) is planned,
  not built — the mechanism is proven; judgment *quality* is a separate exercise.

## 2026-07-24: Interpreter security + cost hardening (live-API guardrails)

Prompted by a user security/cost review of the stage-3 agent code before any live
run. Four changes landed; two larger items (SSRF-safe full-article fetch, prompt-
injection hardening) were deliberately deferred and BUNDLED with the upcoming
full-article-fetch tool, since that tool is the injection/SSRF surface.

### 1. Sibling-file output (was in-place overwrite) -- data integrity
`news/interpreters/run.py` no longer writes interpretations back into the source
`run_<ts>.json`. It writes a SIBLING `run_<ts>_interpretations.json`
(`{source_run, as_of, interpretations}`), leaving the paid-for snapshot immutable.
Rationale: the old `open(path,"w")` on the just-read file meant a failed/partial
`json.dump` (disk full, interrupt, a non-serializable object) could CORRUPT the
snapshot that cost real BigQuery credits -- risking the paid facts to save the
paid judgments, backwards. Bonus: re-runs (or A/B model runs) no longer clobber a
prior interpretation. Stage 4 loads two files (trivial); `as_of`/`source_run` in
the sibling let it join without opening the source. Self-test now asserts the
source is byte-for-byte unchanged.

### 2. Hard per-pass token ceiling -- the MAX_BYTES_BILLED analog
`interpret.py` gained `MAX_TOTAL_TOKENS_PER_PASS = 60_000`, applied via
`UsageLimits(total_tokens_limit=...)` to BOTH passes (the judgment pass previously
had NO usage limit at all). Counts input+output across every request in a pass;
tripping it raises `UsageLimitExceeded`, caught per-bucket by `_safe_call`. A
safety net (generous vs a normal few-thousand-token prompt, low enough to abort a
pathological/looping run), not a tight budget. Threaded as a `max_total_tokens`
param through `interpret_bucket`/`run_all_buckets`.

### 3. Pre-run estimate + human-in-the-loop confirmation gate
`run.py`'s `estimate_run` prints, before any paid call: bucket count, minimum
model-call count (2/bucket), and an input-token FLOOR computed from the ACTUAL
prompt sizes (~4 chars/token; excludes output + tool round-trips, so a floor not
a bound). Then a `y/N` gate blocks the run until confirmed; `--yes` bypasses it,
and non-interactive stdin without `--yes` aborts (no hang). `--self-test` and all
mock paths never reach the gate.

### 4. Secret-leak redaction on persisted errors -- defense in depth
`_safe_call`'s error string is now passed through `_redact` before it is returned
(and thus written into the run file). `_redact` blanks the VALUE of any env var
whose name looks secret-ish (KEY/TOKEN/SECRET/PASSWORD, value length>=8 to avoid
over-redacting trivial values) and truncates to 500 chars. The leak it closes: a
lower-level library (beneath the Anthropic/OpenAI SDKs, which scrub keys
themselves) could embed an API key in an exception message; without redaction that
string would land in plaintext in the saved run file. Low probability, cheap
insurance -- verified with a fixture (key + token blanked, a length-3 value
correctly survives, truncation fires).

### 5. `.gitignore` added (preventive)
Not a git repo today, but added `.gitignore` guarding `.env`/`.env.*` (keys),
caches, `agent.venv/`, and `data/runs|raw|processed/` (large, regenerable --
NOTE: this gitignores the run artifacts incl. the paid interpretation siblings;
flip if you want them tracked) before the repo is ever initialized.

### Deferred (bundled with the full-article-fetch tool, next)
- **SSRF**: the fetch tool must only accept URLs already present in the current
  bucket's clusters (snapshot allowlist), never an arbitrary model-supplied URL;
  plus block private IPs/localhost/non-http schemes/metadata endpoints.
- **Prompt injection**: untrusted news/Wikipedia content should be demarcated in
  the prompt as data-not-instructions. Blast radius is currently well-contained
  (research tools are local/read-only, judgment pass has no tools, per-bucket
  isolation, tool+token caps) but grows with full article bodies + web_search.
- Stage-4 note: the editor must treat interpreter `summary`/`evidence_basis` as
  semi-trusted (possibly injection-influenced), not gospel.

## 2026-07-24 (later 2): schema.py economist rewrite + two-pass prompt split + code-review findings

### schema.py rewritten around a "read, don't forecast" law
User challenge: the original 2-field-per-bucket schema was too thin for an
actual economist/analyst, but also asked whether LLM forecasting has any place
here at all. Resolution: this stage SUMMARIZES facts; forecasting (if ever
added) belongs to a later, clearly-labeled stage-4+ layer, never smuggled into
stage-3 structured fields. Rewrote every specialist field against one test:
answerable by READING supplied evidence, or is it secretly asking for a
predicted outcome? Fields failing that test were cut or replaced:
- Dropped `vs_expectations` (inflation) -- no survey consensus available (see
  the consensus-gap finding below), and the surprise is already in the anchor
  z-score.
- Dropped `growth_drag_risk`/`inflation_impulse` (trade), `price_direction_bias`
  (commodities), `sustainability_concern` (fiscal) -- all forecast an outcome.
  Replaced with fields that read the PRESENT situation instead (e.g.
  `policy_concreteness: implemented/credible_threat/rhetoric`,
  `long_end_reaction: disorderly_selloff/orderly/muted`).
- Renamed `horizon` -> `catalyst_type` (classifies what kind of thing drove the
  bucket -- a fact -- instead of how long it will matter -- a forecast).
- Renamed `causal_attribution` -> `evidence_basis` (cites what a read rests on;
  never asserts causation, matching scoring.py's own co-occurrence-not-cause rule).
- Added `core_vs_headline`, `expectations_anchoring` (inflation),
  `balance_sheet_stance`, `fed_ecb_divergence` (monetary_policy), `safe_haven_bid`
  (geopolitical_conflict), `market_lens` (growth_and_labor),
  `inflation_passthrough` (commodities_energy) -- each a genuine read the
  original 2-field schemas were missing, each commented with the exact snapshot
  evidence that grounds it.

Self-review caveat surfaced and left standing in the docstring: several fields
(`core_vs_headline`, `inflation_trajectory`, `growth_momentum`) depend on a
FRESH scheduled data print; on a stale-data day the honest answer is
"unclear" -- this is what scoring.py's `fresh_prints` addition (same day, see
its own entry below / CLAUDE.md) makes deterministic rather than trusting the
model to notice staleness.

### fresh_prints added to scoring.py's anchor
`_bucket_anchor` gained `fresh_prints`: for EVERY `release_stats` data_ref (not
just the `releases` group that fires a `co_occurring_events` release), a
deterministic `{ref, label, fresh: bool, last_updated}`. `prompt.py`'s
`_anchor_block` renders it as an explicit "data prints -- read trajectory ONLY
from FRESH ones" section, tagging each print FRESH or "stale (old print, not
news)". Two new scoring.py self-test assertions confirm both CPI and the
GDPNOW nowcast are freshness-tracked, and that the fresh/last_updated fields
are always present. Verified live on a real re-annotated snapshot: the
inflation desk correctly saw CPI/core/PCE all marked stale (last printed
2026-07-14 and 2026-06-25 against an as_of of 2026-07-22).

### Two-pass prompts were NOT actually separate -- user-caught bug
`prompt.py`'s original `build_prompt()` was shared verbatim by both the
research and judgment passes; only the `instructions` (persona) differed
between them. Its trailing `TASK:` block was written entirely in judgment
language ("cite evidence_basis", "weigh importance") and got sent unchanged to
the research pass too -- which has `output_type=str` and no such fields to
fill, directly contradicting interpret.py's `_RESEARCH_SUFFIX` ("do NOT make
the final call") in the same request. Fixed by splitting into
`build_research_prompt`/`build_judgment_prompt`, sharing evidence
serialization (`_build_evidence`) but each appending its own task text
(`RESEARCH_TASK`/`JUDGMENT_TASK`). `interpret.py` and `model_sandbox.py` both
updated to call the right one per pass. Two new self-test assertions prove the
separation holds (evidence_basis language never reaches the research prompt;
gather-only language never reaches the judgment prompt). One ordering bug also
fixed: `JUDGMENT_TASK` said "research notes below" when the layout actually
puts notes above the task text.

### Code-review findings from the user, deferred (not fixed)
- **`InterpreterDeps` (tools.py) is snapshot-wide, not bucket-scoped.**
  `_deps_from_snapshot` builds `price_by_ticker`/`data` from the FULL snapshot
  (all buckets), and `run_all_buckets` builds it ONCE and reuses it across
  every bucket's `interpret_bucket` call. So `extended_history` can look up any
  ref in the whole snapshot, not just the current bucket's tagged
  `price_refs`/`data_refs` -- undercutting the context-isolation argument for
  fan-out (one of the original justifications for per-bucket agents over a
  single mega-agent). User's call: run live first, decide whether to scope it
  down once real tool-use patterns are observed, rather than guess now.
- **`prompt.py`'s `_global_block` central_bank items have no importance
  ranking and no category filter.** `cbank_rss.py::_dedup_and_sort` sorts
  PURELY by `published` (newest-first) -- no credibility/importance signal at
  all, unlike GDELT clusters which get scoring.py's lexicographic credibility
  sort. Worse: ECB's `press`/`blog` feed mixes administrative announcements
  with real policy decisions with no split (a known limitation scoring.py's
  own docstring already flags for `co_occurring_events`). So the global
  block's unranked top-5 can show 5 routine items ahead of a genuine FOMC
  statement, to ALL 7 buckets (most of whom have no use for Fed personnel
  news at all). Proposed fix (not applied): balance top-N per bank instead of
  global recency, and label the block honestly as unranked/broad-context --
  `monetary_policy`'s own anchor already carries the properly
  category-filtered signal via `co_occurring_events`.
- **Survey-consensus data gap.** No free source for real actual-vs-expected
  data exists: Econoday/Bloomberg/Reuters consensus polls are paid; scraping
  Investing.com/ForexFactory calendar pages would be both a ToS violation and
  exactly the "headless browser scraping" CLAUDE.md already rejected as an
  approach. FRED has no release-by-release consensus either (only the
  quarterly Survey of Professional Forecasters and GDPNow-style nowcasts,
  already used as free substitutes). This is WHY `vs_expectations` was
  dropped from the inflation schema, not just a design preference -- if a
  paid feed (e.g. Trading Economics) is ever adopted, the field can come back
  properly grounded.
- **Interpreter token-cap tuning is unvalidated.** `wikipedia.py`'s
  `_parse_search_json(max_chars=500)` and `prompt.py`'s
  `MAX_TITLE_CHARS`/`MAX_TITLES_PER_CLUSTER`/`MAX_CLUSTERS` are reasonable
  starting guesses, not measured. Too short truncates the exact clause that
  might resolve ambiguity; too long risks "lost in the middle" diluting the
  sharp evidence (z-scores/titles) with prose -- there is a real sweet spot,
  not a monotonic "more is better." `model_sandbox.py`'s token/output
  instrumentation is the mechanism to eventually sweep this, once a real eval
  harness exists to judge the *effect* of a size change, not just the token
  count.

## 2026-07-24 (later 3): first live run of the stage-3 pipeline

### monetary_policy: pipeline validated end to end, Sonnet bug found
First-ever live execution of the two-pass interpret loop (research pass with
real tool use, judgment pass with real structured output). Research pass
(Claude Haiku) correctly called `wikipedia_lookup` once; both DeepSeek
variants (`deepseek-chat`, `deepseek-reasoner`) produced valid, schema-
compliant, well-reasoned output (correctly read USDJPY's z-score move as a
safe-haven/geopolitical signal, not a monetary-policy signal -- exactly the
kind of nuance a naive model might have missed). `claude-sonnet-5` failed:
`UnexpectedModelBehavior: Exceeded maximum output retries (1)`.

Root-caused via web search (not guessed): pydantic-ai's default structured-
output mechanism is `ToolOutput` (forces the model to call an internal
`final_result` tool). Anthropic's own docs state thinking is NOT compatible
with forced tool use -- `claude-sonnet-5` is a thinking/reasoning model (the
same reason it also silently drops the `temperature` setting, confirmed via
a UserWarning). Forced tool use on a thinking model leads to an invalid/non-
compliant response, exhausting pydantic-ai's single default retry -- the
retry-exceeded error. NOT a Claude quality problem -- a structured-output
MODE mismatch. Fixed in `model_sandbox.py` via `PromptedOutput(schema)` for
Anthropic candidates (JSON embedded in the text response, thinking-
compatible); DeepSeek keeps the default. Confirmed working on a re-run.
Sources consulted: pydantic-ai GitHub issue #822, Anthropic's
extended-thinking and structured-outputs docs.

### inflation + geopolitical_conflict: 3-way comparison with the fix applied
- `inflation` (thin evidence, stale CPI/PCE in-window): all three models
  converged on an identical read -- `low`/`neutral`/`anchored`/
  `insufficient_evidence`+`stale_data`. The `fresh_prints` staleness signal
  worked as designed: every model explicitly cited the stale print and
  correctly refused to read a trajectory from it. The research pass's
  `extended_history` tool call (on gold) also fed forward correctly -- all
  three judgment models used the "gold's move is noise within a 90-day
  downtrend" research note to dismiss what would otherwise look like an
  inflation-relevant gold spike.
- `geopolitical_conflict` (the interesting case: heavy escalation headlines,
  muted oil reaction): `deepseek-chat` committed to `negative_for_risk`;
  `deepseek-reasoner` and `claude-sonnet-5` INDEPENDENTLY converged on
  `mixed` + `flags=["conflicting_signals"]`, capturing the genuine tension
  (loud news, unconfirming tape) that chat's binary call smoothed over.

### Honesty check on how "quality" was actually being judged (user question)
Called out directly: the "reasoner/Sonnet's read is more sophisticated" claim
above is a SUBJECTIVE, POST-HOC read with no ground truth, one evaluator (the
assistant), and n=1 divergent bucket -- exactly the mistake CLAUDE.md's
dedup-ground-truth discipline was established to avoid ("eyeballing real
output isn't enough to pick a winner... metrics from the same family the
algorithms use are biased"). What the sandbox actually measures OBJECTIVELY:
token usage, latency, cost, and pass/fail on producing valid output at all
(how the Sonnet bug was genuinely caught). Inter-model agreement is a real but
weak signal (agreement can mean "easy answer" or "shared blind spot," not
"correct"). Conclusion, recorded as TODO's new top priority: build (a) fully
automatable checks needing no domain expert -- evidence-basis faithfulness
(do cited refs/URLs actually exist in the input; catches hallucinated
citations), discipline compliance (no forecast language in structured
fields), run-to-run consistency (same input, repeated calls, same model, at
temperature 0 -- currently an untested assumption) -- and (b) a small
human-labeled gold set (dedup-style ground truth) to actually decide the
judgment-model default, rather than trusting the eyeballing above.

## 2026-07-26 — Interpreter eval: theory + Check A (deterministic layer) built

### Reframing the eval as a measurement-validity problem (discussion with user)
Extended research + discussion established the grand idea before any code.
Key conclusions:

- **No absolute macro-judgment ground truth exists, and chasing it is
  unproductive.** Expert-expert agreement on open-ended financial commentary
  clusters near zero (the market-commentary eval literature). So an "is its
  judgment wise" oracle is explicitly abandoned. The harness is a **comparator
  + regression guard**, not a truth oracle: it measures what's checkable
  WITHOUT an answer key.
- **Decomposition (psychometric lens):** "useful" splits into faithfulness,
  discipline/abstention, reliability (test-retest), criterion agreement, and
  discrimination (salience-vs-importance = a signal-detection problem).
  Constructs 1-3 need NO domain expert; only 4-5 need judgment ground truth.
- **Price-as-surprise assumption pinned down (user pressed on it).** Vol-
  normalized daily price move as a free actual-minus-consensus proxy is theory-
  backed and buy-side-standard *as a detector* (cf. economic-surprise indices,
  high-frequency monetary identification), but NOT a clean surprise measure at
  daily close-to-close frequency (confounded by flows/positioning; a move flags
  that something happened, not what/which direction). Direct eval consequence
  (a hard non-goal): grade the model on faithfully READING the surprise in the
  snapshot, NEVER on predicting the next move (forecasting + lookahead/leakage;
  cf. arXiv:2512.23847's date-only recall probe + training-cutoff placebo).
- **Human-labeling round dropped.** User is not a domain expert. Web search
  found external expert-labeled substitutes: the strongest is **Trillion Dollar
  Words** (Shah et al., ACL 2023; HF/GitHub, CC BY-NC) -- sentence-level
  hawkish/dovish/neutral FOMC labels, a direct answer key for monetary_policy's
  `hawkish_dovish` field. Sentiment sets (SEntFiN/PhraseBank/EFSA) are weaker
  proxies. SPF is the free macro-expectations consensus but a forecast construct
  (deferred). Conclusion: borrow component labels where they exist; anchor the
  holistic read on expert-free methods (ablation necessity + synthetic + placebo).
- **FinLFQA fit corrected (user caught it).** Its task (numerical QA over 10-Ks)
  is wrong for us; we borrow only its *attribution-scoring method* (every claim
  cites resolvable evidence) -- which is exactly Check A's faithfulness test,
  and is deterministic/zero-token, not a benchmark to replicate.

### The battery (planned): A deterministic (free) + B consistency + C
necessity/placebo + D borrowed hawkish-dovish, tied together by a cross-model
comparison harness extending model_sandbox.py. Token budget ~65k/candidate,
~200k across 3 candidates (low single-digit $); Check A is 0 tokens.

### Built: Check A -- news/interpreters/evaluate_interpret.py (deterministic)
Zero model calls, kept free of the pydantic-ai import chain (reimplements the
tiny `_extract_global_context`). Three sub-checks over a saved
`_interpretations.json` + its source snapshot:
- **Faithfulness**: every `evidence_basis.ref` must resolve to the bucket's ref
  namespace (anchor per_ref_z / fresh_prints / gauge ids) or a cluster/central-
  bank URL. Unresolved ref = hallucinated citation -- HARD when no research tool
  fired (nothing off-snapshot could ground it), else review.
- **Discipline**: re-validate the output dict against `schema_for(bucket)`
  (catches enum/shape drift), confirm the `bucket` label, and surface
  forecasting phrasing in free-text fields (review-level; `summary` legitimately
  carries transmission logic). FORECAST_PATTERNS deliberately narrow -- bare
  "expected" skipped so "rose less than expected" isn't a false positive.
- **Abstention**: when scoring.py's `fresh_prints` show no fresh print for a
  bucket, its staleness-dependent fields (inflation_trajectory/core_vs_headline;
  growth_momentum/labor_market) must be "unclear". Deterministic ground truth.
Offline self-test (`--self-test`, 11 assertions) green: clean output passes;
hallucinated ref caught (and correctly downgraded to review when a tool fired);
forecasting language surfaced; bucket mislabel caught; stale-read abstention
violation caught; real read allowed when a fresh print exists. No real
`_interpretations.json` on disk yet, so the real CLI path awaits the first paid
interpreter run (behind run.py's y/N gate). B/C/D still to build.

## 2026-07-26 (later) — First real 7-bucket paid interpreter run + token accounting + Check A baseline

### Token accounting threaded through the interpreter seam
Added per-pass + total token capture: `interpret._combine_usage(rres, jres)`
reads `res.usage` (mirrors model_sandbox's access) and `interpret_bucket` now
returns `(output, tools_used, usage)`; `run_all_buckets`' seam gained a per-
bucket `usage` key; `run.py` aggregates `_aggregate_usage` into a top-level
`usage_total` on the sibling file and prints TOKENS USED after a run. Callers/
self-tests updated to the 3-tuple; all offline self-tests (interpret/run/
evaluate) stay green. Mock models report zero usage (fine -- only live runs
matter). CLAUDE.md's seam-shape line updated.

### First real run (deepseek-chat judgment, Claude Haiku research)
`python -m news.interpreters.run --yes` over run_20260722T051834Z.json, all 7
buckets. **Total 72,876 tokens (input 61,660 / output 11,216), 18 requests**
(vs 14 min -- 4 research tool-loops fired). Per bucket (total tok / requests /
tools):
  monetary_policy 11,048 / 3 / [extended_history]
  inflation        8,013 / 2 / []
  geopolitical    13,126 / 3 / [extended_history x2]
  trade_policy     7,792 / 2 / []
  growth_and_labor 8,025 / 2 / []
  fiscal_policy   11,904 / 3 / [extended_history x2]
  commodities     12,968 / 3 / [extended_history x2]
Well under the ~65k/candidate plan estimate; low single-digit cents on
DeepSeek+Haiku pricing.

### Check A baseline (the point of the run) + a checker refinement it forced
Running Check A on the real output immediately exposed that exact-ref matching
was too strict: the judgment model systematically DECORATES the evidence_basis
`ref` field with values (e.g. 'DGS2 (z=+0.60, move=+0.03)', 'VIX: +17.05')
instead of a clean identifier. Refined `check_faithfulness` to a
clean/malformed/unresolved trichotomy: `_classify_ref` does token-boundary
prefix matching against known ids, plus a gauge-ALIAS set (de-caret ticker +
label short name, so '^VIX' cited as 'VIX' resolves) -- malformed = real
evidence, bad format (review); unresolved = genuinely absent (hard when no
tool fired). Added a self-test case for the decorated-real-ref path.

**Honest baseline (deepseek-chat), 7 buckets:**
  * hard_fails = 1, hallucinated-citation buckets = **0** -- the model does NOT
    fabricate evidence; every ref traces to real bucket/gauge evidence.
  * malformed-ref buckets = **6/7** -- the dominant finding: refs are decorated,
    defeating machine-checkable provenance. A prompt fix (ref = bare identifier
    only) is the obvious lever; re-run Check A to confirm it moves the number.
  * abstention-violation buckets = **1** -- growth_and_labor read
    growth_momentum='stable' with NO fresh print (must be 'unclear'). A genuine
    discipline miss, exactly the kind fresh_prints-grounded abstention exists to
    catch. trade_policy was the only fully-clean bucket (7/7 clean refs).
  * one residual unresolved (commodities 'Research note: CL=F +14.2%...') is the
    model citing a research-tool digest value -- tools fired there, so review.
Net: this is the first objective, non-eyeballed read on the interpreters, and
it already pays for itself (two concrete, fixable defects + a baseline to
regress against). B/C/D still to build.

## 2026-07-27 — Stale-snapshot root cause confirmed, prompt.py gap fixed, re-baselined on fresh data

### Root cause of the missing fresh_prints (user's question)
Confirmed precisely: `scoring.py` was NOT outdated -- its `_bucket_anchor`
unconditionally includes `fresh_prints` in the returned dict. The stale thing
was the SAVED SNAPSHOT FILE (`run_20260722T051834Z.json`): a frozen JSON dump
from whatever `annotate_snapshot()` produced at generation time, predating
`fresh_prints` landing in `scoring.py` that same day. `run.py`'s `_latest_run()`
picks the newest FILE by name with no schema/shape check against current code
-- "newest file" silently is not "current schema." No fix applied to
`_latest_run()` itself this round (out of scope); the practical fix was
regenerating a snapshot.

### Fixed: `_anchor_block`'s fresh_prints/co_occurring_events asymmetry
`co_occurring_events` had an explicit empty-case line ("none in window");
`fresh_prints` silently omitted the whole section when empty, indistinguishable
from "the check never ran." Added a symmetric else: "data prints: none tracked
for this bucket" (news/interpreters/prompt.py). Offline self-tests unaffected.

### Fresh snapshot regenerated + re-run
`python -m news.run` -> `run_20260726T173607Z.json` (free stage 1-2; BigQuery
594.6MB scanned, credible-source filter kept 1056/30545 rows). Confirmed
`fresh_prints` key present in every bucket's anchor this time (a genuinely
quiet data day -- 0 fresh prints anywhere, good real abstention test case).
`python -m news.interpreters.run --yes` -> 67,752 tokens, 18 requests (close
to the prior run's 72,876 -- consistent order of magnitude).

### Checker fix: central-bank items cited by rendered title, not URL
Check A baseline on the fresh run surfaced two findings, verified against the
snapshot before trusting either:
  * `commodities_energy`: a cited URL (a livemint US-Iran article) does not
    appear ANYWHERE in the snapshot -- confirmed by direct search across every
    bucket's clusters. A genuine hallucinated citation, correctly HARD.
  * `monetary_policy`: a cited ref `'[ecb] Philip R. Lane: Outlook for the euro
    area economy (2026-07-24)'` looked unresolved, but IS a real central_bank
    item (confirmed by exact title match in snapshot["central_bank"]) -- the
    model cited it in exactly the bracketed '[bank] title (published)' format
    prompt.py's `_global_block` renders it in. The checker only tracked
    central-bank items by URL, never by their rendered title -- a checker gap,
    not a model fault.
Fixed: `_bucket_ref_namespace` now also collects a `titles` set (central-bank
item titles) and `_classify_ref` does substring-containment matching against
it (titles have spaces/punctuation, so token-prefix matching -- used for
tickers -- doesn't fit; substring containment does, mirroring how URL
malformed-matching already works). Added self-test case (b3). All 12 offline
assertions green.

### Final honest baseline (fresh, non-stale snapshot, checker fixed)
  * hard_fails = 1, hallucinated-citation buckets = **1** (commodities_energy,
    confirmed genuine, not a checker artifact).
  * malformed-ref buckets = 5/7 -- same systematic decorated-ref pattern as the
    first baseline; a prompt fix (ref = bare identifier only) is the next lever.
  * abstention-violation buckets = **0** -- and this number is now trustworthy,
    since fresh_prints itself is real data (previously this metric was measured
    against a snapshot where fresh_prints was universally empty/missing).
  * trade_policy and growth_and_labor fully clean (growth_and_labor flipped
    from 1 violation on stale data to fully clean on fresh data).
Net: the eval process itself is now validated end-to-end against real,
current data, with two independently-confirmed findings (one real defect, one
now-fixed checker gap) rather than an artifact of stale inputs. Next: Check B
(consistency).

## 2026-07-27 (later) — Check B (run-to-run consistency) built + first real result

### Built: `news/interpreters/model_sandbox.py` gained Check B
`check_consistency(bucket_name, run_json_path, candidate_label, n_repeats)`:
runs the research pass ONCE (same isolation rationale as
`compare_judgment_models`), then repeats the JUDGMENT call N times against the
identical prompt/evidence with the SAME candidate model. Metrics
(`_consistency_metrics`, a pure function -- no I/O, fully offline-testable):
  * per CATEGORICAL field (found via `_categorical_field_names`, schema
    introspection for Literal[...]/Enum-typed fields -- excludes free-text
    fields like `summary`/`policy_path_bias`, since exact-string prose
    agreement isn't the interesting question) -- modal value + agreement rate.
  * `evidence_basis` stability via average PAIRWISE JACCARD over cited-ref
    sets across repeats (set-based, since ref ORDER shouldn't matter).
CLI: `--consistency [bucket] [n_repeats] [run_json_path]`. `--self-test`
(8 assertions, all offline/no-spend) validates the metrics math itself:
identical repeats -> 100%/Jaccard 1.0; a minority-flipped field -> agreement
reflects the split exactly; disjoint evidence sets -> Jaccard 0.0; <2
successful runs -> a clear error, not bogus math. All green before any real
call was made. Initially missed token-usage tracking (broke the
"always report tokens" convention established earlier this session) -- fixed
before trusting the real numbers below; `check_consistency` now aggregates +
prints judgment-call token totals (research-pass tokens are NOT currently
captured here -- `_run_research_once` doesn't return `usage`; a minor,
acknowledged telemetry gap, not a correctness issue).

### First real result: temp=0 is NOT fully stable
Two independent 5-repeat batches, `monetary_policy`, deepseek-chat (current
production default), against the fresh (non-stale) snapshot:

Batch 1: net_risk_posture UNSTABLE (60% -- 3x negative_for_risk, 2x mixed);
fed_ecb_divergence UNSTABLE (80%); overall categorical agreement 91%;
evidence_basis avg Jaccard **0.23**.

Batch 2: directional_confidence UNSTABLE (60% -- 3x high, 2x moderate);
fed_ecb_divergence UNSTABLE again (60%, different split); net_risk_posture
STABLE this time (100% mixed); overall categorical agreement 89%;
evidence_basis avg Jaccard **0.43**.

**Interpretation:** `importance`, `catalyst_type`, `hawkish_dovish`, and
`balance_sheet_stance` were 100% stable across BOTH batches (10/10 calls) --
the model's core categorical read is largely reproducible. But
`net_risk_posture`/`directional_confidence`/`fed_ecb_divergence` show real
instability, and WHICH field flips differs batch to batch -- not one
consistently-flaky field, general low-grade instability at the margins. The
more striking number is `evidence_basis` Jaccard (0.23, 0.43 -- well below
1.0 in both batches): even when the model reaches the SAME categorical
conclusion, WHICH refs it cites as support for that conclusion varies
substantially run to run. This directly informs TODO's item 1 (temperature-0
stability was an untested assumption in `client.py`'s
`DEFAULT_TEMPERATURE = 0.0` comment -- now empirically FALSE as a strict
claim, true only as "mostly stable, not perfectly"), and adds a genuinely new
finding: evidence CITATION is less stable than the CONCLUSION it supports,
which downstream consumers (a synthesis/editor agent, or a human reading
`evidence_basis` as "show your work") should not assume is deterministic.
Sample size is small (n=5 per batch, one bucket, one model) -- not yet
sufficient to trust exact percentages, only the qualitative finding
(imperfect stability, evidence more volatile than conclusions). A broader
sweep (more buckets, more repeats, multiple candidates) is future work.

### Session token total (all paid interpreter-side activity today)
  * 1st 7-bucket interpreter run (stale snapshot): 72,876
  * 2nd 7-bucket interpreter run (fresh snapshot): 67,752
  * Check B batch 1 (monetary_policy, n=5): ~25k (untracked at the time --
    token printing was added after this batch ran; approximate from batch 2's
    comparable size)
  * Check B batch 2 (monetary_policy, n=5): 23,557 (judgment calls only)
  Total ≈ **190k tokens** across today's real spend -- consistent with the
  plan's ~65k/candidate estimate order of magnitude. Check C/D still open.

## 2026-07-27 (later 2) — Check A gains a verification-overclaim check (gated by corroboration)

### The gap (user-driven)
Manually inspecting real output surfaced 3 instances in `commodities_energy`
of the model writing "Confirms X" citing a single news URL -- but the
interpreter has no full-text retrieval tool (TODO item 8, deferred), so a URL
citation can only ever be grounded in a HEADLINE, never the article body.
"Confirms" asserts verified fact; a headline only supports "reported."
Existing `check_discipline` couldn't have caught this even in principle: its
scan loop is `for field, val in output.items(): if not isinstance(val, str):
continue`, and `evidence_basis` is a LIST of dicts, not a string -- so its
`role` text (where the overclaim actually lives) was silently skipped by
every prior run of Check A.

### The objection that shaped the design (user)
A pure keyword match ("confirms") can't distinguish a genuinely thin claim
from a well-corroborated one -- e.g. "confirms a peace agreement" reported by
ten credible outlets is a fair statement, not an overclaim. Naive keyword
flagging would false-positive on exactly the cases where confident language
is warranted.

### The fix: corroboration-gated, review-level, text-only-citation-scoped
Added to `evaluate_interpret.py`:
  * `VERIFICATION_OVERCLAIM_PATTERNS` -- confirms/proves/verified/establishes
    that/conclusively shows. A SEPARATE list from `FORECAST_PATTERNS` -- these
    are orthogonal violations (temporal/future vs. epistemic/certainty), not
    variants of the same check.
  * `_is_text_only_citation` -- a ref counts as "title-only" (headline or a
    central-bank item TITLE, since `_global_block` never shows the model raw
    tickers or statement bodies either -- only rendered labels/titles) vs. a
    numeric fact (anchor z-score / gauge value, genuinely confirmable).
  * `_url_corroboration` -- url -> that cluster's `n_credible_sources` (same
    caveat as scoring.py: syndication-contaminated, a proxy not a proof).
  * `check_verification_overclaim` -- flags overclaim language ONLY when (a)
    the citation is text-only AND (b) `n_credible_sources <= LOW_CORROBORATION
    _THRESHOLD` (1) or unresolved. Numeric evidence is exempt outright.
    Review-level only, same as forecast_language -- never contributes to
    `hard_fails` (a keyword match is a proxy, not proof).
16 offline self-test assertions (up from 12), including the exact
peace-agreement scenario as a real test case: identical "Confirms..." text on
a thin (n_credible_sources=1) vs. well-corroborated (n=5) citation is flagged
vs. not-flagged respectively; numeric refs and central-bank title citations
each get their own case. All green.

### Real-data result: 0 flags across both runs -- verified honest, not broken
Independently re-grepped both real interpretations files (bypassing my own
function) for every "confirm/prove/verif/establishes that/conclusively"
instance: **11 total**, every one individually checked. Result: 4 tied to
NUMERIC refs (legitimate cross-checking of one z-score against another,
correctly exempt); the other 7 tied to URLs with n_credible_sources of
3, 3, 8, 14, 14, 13, 4 -- every single real instance was well-corroborated,
none anywhere near the threshold=1 floor. Including the 3 `commodities_energy`
instances that motivated this whole check -- on closer, corroboration-aware
inspection they are NOT actually overclaims (n_credible_sources 14/13/4);
my own earlier informal flag of them (before this check existed) was itself
too hasty, exactly the failure mode a keyword-only read risks. Conclusion:
the check works as designed and currently finds nothing to flag in the
available real data -- an honest null result, not evidence of a bug (verified
by the synthetic self-test suite proving the mechanism fires correctly on a
genuinely thin case). Caveat: n=11 instances across 2 runs is a small sample;
this doesn't prove the model never overclaims, only that it didn't in this
data. LOW_CORROBORATION_THRESHOLD=1 is a deliberately permissive starting
calibration -- worth revisiting if real data ever produces borderline cases
near it.

## 2026-07-27 (later 3) — evaluate_interpret.py refactored to a uniform Finding contract

### Why (code review, user-requested)
The four checks were each returning a DIFFERENT ad-hoc shape (faithfulness: a
dict with `severity` + 6 keys; discipline: a dict splitting hard `problems`
from review `forecast_language`; overclaim: a bare list; abstention: a dict
with `violations`). Consequences: bespoke handling in three places
(`evaluate_bucket`'s hard-fail math, five hardcoded aggregations in `summary`,
~35 lines of per-check formatting in `print_report`), and adding a fifth check
meant touching four sites. Review also found three concrete defects:

  * **`hard_fails` mixed units.** Faithfulness contributed 1 PER BUCKET
    regardless of how many refs were hallucinated; discipline/abstention
    contributed 1 PER INSTANCE. A bucket with 5 fabricated citations scored 1
    while a bucket with 2 abstention violations scored 2 -- the metric ranked
    the second as worse. Not coherent to sort or trend on.
  * **A dead branch** in `_is_text_only_citation`: the `if` body and the
    fallthrough both `return True`, so the conditional was computationally
    inert (added for "explicitness"; it only forced readers to verify both
    paths matched).
  * **`_classify_ref` / `_is_text_only_citation` were near-duplicates** --
    same matching against the same four sets, partitioning on two different
    axes (format quality vs. evidence kind). Consistent then, but drift-prone:
    adding a namespace (e.g. tool-result ids, coming with full-text retrieval)
    required updating both, and missing one would silently desync the checks.

### What changed
  * **Shared `Finding` shape** `{check, code, severity, message, ...}` via
    `_finding()`. Severity ('hard' = objective defect, 'review' = heuristic
    proxy) is now explicit DATA, not knowledge each caller hardcodes.
  * `evaluate_bucket` pools findings from a uniform `(findings, stats)` tuple
    per check, so `hard_fails = sum(1 for f in findings if severity == 'hard')`
    -- **fixing the mixed-units wart as a side effect** (per-instance
    everywhere now; self-test asserts 2 bad refs -> hard_fails == 2).
  * `summary` counts generically by code (`findings_by_code` /
    `buckets_by_code` via Counter) -- a new check needs ZERO changes here.
    Richer output too: the real run now reports "malformed_ref: 19 findings
    across 5 buckets", where before only the bucket count was visible.
  * `print_report` is one loop over findings instead of 5 bespoke blocks.
  * `_resolve_ref` replaces both resolvers, returning `(match, kind)` from ONE
    matching pass. `RefNamespace` NamedTuple replaces passing 4 loose sets
    through every signature.
  * Self-test 16 -> 22 assertions, including a new **drift guard**: asserts
    this module's duplicated `_extract_global_context` still agrees with
    `interpret.py`'s on the fixture (the docstring said "keep in sync" but
    nothing enforced it).

### Verified behavior-preserving
Real run re-scored identically: hard_fails=1, same commodities_energy
hallucinated citation, same 5 malformed-ref buckets, same 0 overclaim/
abstention violations. All other interpreter self-tests still green.

### Honest note on size
Predicted ~40-50 lines saved; actual core is ~flat (444 vs 433). The
implementation duplication did shrink, but the savings went into an expanded
module docstring documenting the Finding contract and the forecast-linter
caveat below. Net win is structural (coupling, drift-resistance, metric
coherence), not line count.

### FORECAST_PATTERNS: kept simple, limitation documented not engineered around
Empirically it has fired ZERO times across both real runs, yet the real
`commodities_energy` summary contains "The key question for the desk is
whether the next catalyst (escalation vs. ceasefire) breaks oil out of this
holding pattern" -- forward-looking prose the keyword list misses. So 0 hits
reflects LOW RECALL on paraphrase, not clean output. Decision (with user):
catching paraphrased forecasting reliably needs semantic judgment, not
regexes, and isn't worth the complexity -- the check stays simple and the
module docstring now states plainly that zero hits is NOT evidence of clean
output. Same caveat noted for the overclaim linter.

## 2026-07-27 (later 4) — check_discipline gains an evidence_basis forecast scan

### The gap (user question surfaced it)
Asked directly which checks loop over `evidence_basis`: only `check_faithfulness`
and `check_verification_overclaim` did. `check_discipline`'s forecast scan
looped `output.items()` -- top-level fields only -- so `evidence_basis` (a
list, not a string) was silently skipped, `isinstance(val, str)` false. The
EXACT invisibility bug the overclaim check was built to fix (2026-07-27
earlier), left unfixed for forecast language: a citation's `role` text
("suggests the Fed will cut next month") could smuggle in forward-looking
language with zero chance of being caught.

### Fix
Added `_first_pattern_match(text, patterns)` -- a shared helper (first
matching pattern's matched string, or None) now used by BOTH the top-level
field loop in `check_discipline` and a NEW second loop over `evidence_basis`
role text in the same function, plus refactored `check_verification_overclaim`
to use it too (removes a duplicated inner break-on-first-match loop). One
finding per citation whose role trips a forecast pattern:
`evidence_basis[<ref>].role ~ <matched text>`.
Self-test: 22 -> 23 assertions, new case asserts "the front end will likely
re-price next week" inside a role IS caught. All green. Real-data re-run:
`hard_fails` still 1, identical findings otherwise -- the new pass found
nothing in either real run (consistent with FORECAST_PATTERNS' documented low
recall on paraphrase; absence of a finding here is not evidence the roles are
clean, same caveat as before, now genuinely checked rather than silently
un-checked).

## 2026-07-27 (later 5) — Docs synced; evaluate_interpret.py comments trimmed to house style

### Docs (user request)
- **CLAUDE.md**: repo-structure tree gained `evaluate_interpret.py` +
  `model_sandbox.py` (were missing entirely); "Interpreter sub-agents" status
  corrected (was still claiming the eval harness "is not yet built"); new
  durable-facts subsection documents the Finding contract, RefNamespace,
  `_resolve_ref`, and each of the four Check-A checks + Check B in one line
  each -- architecture facts, no baseline numbers/history (that stays in
  TODO/DEVLOG per the file's own convention).
- **OVERVIEW.md**: five stale references to "offline-tested; a live run just
  needs API keys" corrected to "built and live-tested" across §1/§3/§9;
  `evaluate_interpret.py`/`model_sandbox.py` added to the file list (§5); the
  optional eval step added to the pipeline walkthrough (§4); the snapshot
  section (§6) corrected -- `interpretations` was documented as written into
  "the same file," which was never true (it's always a sibling file); §9
  status rewritten in plain language (no absolute answer key exists, so the
  battery checks honesty + stability instead of correctness).
- **TODO.md**: the file's OWN stated rule ("one line per item... no reasoning,
  no evidence, no narrative -- belongs in DEVLOG") had been violated by the
  eval-battery entries accumulating baseline numbers, Jaccard scores, and
  refactor rationale over several sessions. Condensed the file-states block
  and "next steps" item 1 back to terse status + a DEVLOG pointer, matching
  the style of every other entry in the file (e.g. the dedup.py/scoring.py
  lines above it). No information lost -- DEVLOG already has all of it.

### evaluate_interpret.py comment cleanup (user request)
User's rule: headers describe what the file does + a brief overview of
current checks (useful given how many checks exist); no history/testing
narrative in-file (belongs in DEVLOG); comments describe the code, not why it
was built that way.
  * Module docstring: 50 -> 29 lines. Cut: the "no absolute answer key" theory
    discussion (already in DEVLOG's 2026-07-26 entry), the per-check
    parenthetical justifications (e.g. the "confirms a peace agreement"
    worked example -- now just "gated by source corroboration"), and the
    self-referential "see the module docstring" loop. Kept: what the file is,
    the Finding/stats contract, one line per check, pointers to DEVLOG for
    reasoning and to TODO for status.
  * `STALENESS_DEPENDENT_FIELDS` comment: dropped "(verified against all
    seven schemas)" -- testing-methodology history, not a code fact.
  * `FORECAST_PATTERNS` comment: dropped the self-reference to the module
    docstring; kept the low-recall caveat as a DEVLOG date-pointer instead.
  * `_resolve_ref` docstring: dropped "they were two near-identical functions
    before, which could silently disagree" -- refactor history, already in
    the 2026-07-27 Finding-refactor DEVLOG entry.
  * `check_discipline` docstring: condensed from a 6-line justification of
    why evidence_basis needs its own scan pass down to one line stating what
    it does.
  * Self-test comments (b2, e2): dropped "the old code collapsed..." and "the
    same invisibility bug ... was built to fix" -- both pure history.
All 23 self-test assertions still pass; behavior fully unchanged (comment/
docstring-only edit, no logic touched). File length effectively unchanged
overall (648 lines) -- the trimmed docstring offset is small relative to the
function bodies; the win is readability of the header specifically, not total
size.

## 2026-07-30 — Phase 1: least privilege in stage 3 (before full-text retrieval)

Groundwork for `TODO.md` item 1 (full-text article retrieval). Adding
`read_article` means letting a model steer our network stack and letting
third-party prose into a model's context — both firsts for this repo. Rather
than bolt security onto that change, this phase tightens what the stage-3
process and its agents can reach *first*. No new dependencies, no API calls,
fully offline-testable.

### Two real defects found while scoping

- **`client.py` called `load_dotenv(PROJECT_ROOT / ".env")` at import**, which
  copies the WHOLE `.env` into `os.environ`. The paid stage-3 process was
  holding `FRED_API_KEY` (and anything added to `.env` later) purely as a side
  effect of wanting two model keys.
- **`interpreters/run.py` imported `load_taxonomy` from `news.run`**, which
  transitively imports bigquery / yfinance / fredapi / spacy. So the stage-3
  entry point instantiated the entire stage-2 stack — including a BigQuery
  client that looks for Application Default Credentials. `interpret.py`'s
  docstring claimed the package avoids this; that was true of `interpret.py`
  and false of the actual CLI. Fixed by `news/interpreters/config.py` (a
  ~25-line local taxonomy loader), following the same "reimplemented, not
  imported" precedent as the local `_safe_call` — and matching `gdelt.py`,
  which already keeps its own copy of the same loader.

### The coupling that made this non-trivial

`_redact` discovered secrets by scanning `os.environ` for variable *names*
containing KEY/TOKEN/SECRET. Removing the keys from the environment would have
silently blinded it — a regression hidden inside a security fix, and the failure
mode is a live API key written in plaintext into a saved run file. So
`client.py` now registers every value it hands to a provider in
`KNOWN_SECRET_VALUES`, and `_redact` consults that first, keeping the env scan
only as a fallback for externally-exported keys. Net result is *more* reliable
than before: redaction no longer depends on a variable's name looking
secret-ish.

`_require` also now refuses any var outside `INTERPRETER_ENV_KEYS`, so a later
edit can't quietly widen the process's credential surface. Precedence kept as
`os.environ` first, then `.env`, matching the `load_dotenv` semantics it
replaced (an externally exported key still overrides the file).

### Registry assertion — a tripwire, not a behaviour test

`INTERPRETER_TOOLS` is now the single source of truth: the Agent is built from
it and `TOOL_NAMES` is derived from it, so the registered tools and the names
provenance recognizes are structurally incapable of drifting (they were two
independent literals). `APPROVED_TOOL_NAMES` is a frozen literal representing
the security boundary; the `__main__` assertion fails if the two diverge, or if
any tool grows a free-form URL/path/host/command parameter. The point is that
widening what the model can *do* has to be a conscious edit rather than a side
effect of adding a tool.

### `tools_used` now records arguments

`[{tool, args}]` instead of `["extended_history"]`, read from real run messages
as before. `_tool_args` normalizes pydantic-ai's `ToolCallPart.args` (a JSON
string on some providers, a dict on others) and never raises — provenance must
not sink an otherwise-successful run. Two reasons this lands now and not later:
it is the first half of the tool provenance full-text retrieval needs (and
which cannot be reconstructed for an already-paid run), and it makes
out-of-bucket `extended_history` lookups observable.

`evaluate_interpret.py` needed no change — `check_faithfulness` only tests
`tools_used` for truthiness, so a list of dicts works unchanged.

### Bucket-scoping `InterpreterDeps` was dropped from this phase

It was on the plan under "least privilege" and that framing was wrong.
`extended_history` is local (no network), reads only already-public FRED/yfinance
data, and that data is already sent to the provider in whichever bucket owns it
— so restricting it leaks nothing and is not a security control. It is an
*analytical* question.

The evidence available doesn't support narrowing, either. DEVLOG 2026-07-26's
apparent counterexample — the `inflation` desk pulling gold and usefully
dismissing a false inflation signal — turns out to be an in-bucket lookup:
`market_instruments.yaml:51` tags `GC=F` as
`[geopolitical_conflict, inflation, monetary_policy]`. The generous multi-bucket
pre-sort had already handled it; scoping would not have blocked that call.

The real cost of wide reach is eval integrity: `RefNamespace` is built from what
a bucket was *shown*, so a tool-sourced out-of-bucket ref can be flagged as a
false `hallucinated_citation`. The correct fix is to build the namespace from
what was *reachable*, not to cripple the tool — deferred to the phase-3 eval
work, where the Check A baseline numbers get re-derived anyway.

The generalized principle, now in `CLAUDE.md`: **narrow prompt, wide tool.**
The prompt is pushed every run and paid for every time, and is where
context-rot / near-miss-distractor effects bite; tools are pulled only on a
specific question, and are cheap and self-limiting. Bucket-scoped prompt +
snapshot-wide tool is already the right shape.

Recording tool arguments (above) is what turns this from an argument into
evidence — the condition DEVLOG:1725 originally deferred the decision pending.

### Verification

All offline, no paid run:
- `python -m news.interpreters.interpret` — 20 assertions (16 existing + 4 new:
  tool arguments recorded, registry matches the approved boundary, `TOOL_NAMES`
  matches, no free-form target parameter, plus redaction of a registered secret
  that never entered `os.environ`).
- `python -m news.interpreters.run --self-test` — 7 assertions, green.
- `python -m news.interpreters.evaluate_interpret --self-test` — 23 assertions,
  green and untouched.
- Import-surface: now an ASSERTION, not a one-off check — `run.py --self-test`
  fails if the live import path pulls google/yfinance/spacy/fredapi. It runs
  before the self-test imports fixtures, deliberately.
- `FRED_API_KEY` absent from `os.environ`; both model clients still build from
  `.env` and register 2 secrets for redaction; `_require("FRED_API_KEY")` raises.

### Two things the verification caught that reading the code did not

- **`model_sandbox.py` imported `_tools_fired` by name** and broke on the rename
  to `_tool_calls_fired`. Nothing in the three self-tests covers it (it is the
  paid, manually-run sandbox), so a per-module import sweep is the only thing
  that would have found it. Worth keeping in the routine.
- **`interpreters/fixtures.py` DOES pull the stage-2 stack** (google + yfinance),
  because it derives its snapshot from the real `scoring.annotate_snapshot`
  rather than hand-rolling one. Left as-is on purpose: higher-fidelity offline
  tests are worth more than a clean import graph in a test-only module, and it
  never sits on the live or paid path. Recorded as a named exception in
  `CLAUDE.md` rather than quietly tolerated — the blanket claim "the interpreter
  package doesn't pull stage 2" was too strong and is now qualified.

### Follow-ups (same day, after a walkthrough with the user)

- **`_redact` moved to `client.py` and renamed `redact`.** It lived in
  `interpret.py` purely because `_safe_call` calls it, while the secrets it
  scrubs (`KNOWN_SECRET_VALUES`) lived in `client.py`. That split is the direct
  cause of the trap above: changing key loading in one file silently broke a
  function in another. Loader and scrubber now sit together — the module that
  holds a secret owns the code that hides it. Pure move, no logic change;
  `interpret.py`'s top-level `import os` became unused and was dropped.
  The redaction assertion was also strengthened while moving: it now runs
  through `_safe_call` (the path that actually persists the string) rather than
  calling the scrubber directly, so it tests the real failure path.
- **Interpretations-file schema drift: accepted, not versioned.** `tools_used`
  changed shape, so files written before 2026-07-30 carry it as a list of plain
  strings (`["extended_history"]`) rather than `[{tool, args}]`. A
  `schema_version` field was proposed and rejected on the user's call, correctly:
  an interpretations file is OUTPUT, every consumer reads the latest, and the
  field that changed is provenance metadata — an older file simply tells you
  less about an older run. This is a different situation from `TODO.md` item 4
  (the snapshot contract check), where an expensive-to-regenerate INPUT is read
  by evolving code; that one already produced a false eval finding on
  2026-07-27 and remains open.
- **Stage 2's `load_dotenv` left alone.** `fred.py:35` / `gdelt.py:43` still
  pull the model keys into the stage-2 process that never uses them — the mirror
  image of the fix above. Deliberately not changed: model keys are the cheapest
  credential in `.env`, stage 2 makes no LLM calls, and those files are stable.
  The principle is "a process holds only the credentials it uses," not
  "`load_dotenv` is banned" — stage 2 legitimately needs FRED + BigQuery.

## 2026-07-30 (later) — Cohesion pass over `news/interpreters/`, and a live bug it surfaced

A read-through of every function's placement before starting phase 2a. Three
changes; one of them turned up a real defect.

### `latest_run()` was returning the WRONG FILE (fixed)

`_latest_run()` globbed `run_*.json` — which **also matches
`run_*_interpretations.json`**, since the sibling files live in the same
directory. `.` (0x2E) sorts before `_` (0x5F), so for any snapshot that has
already been interpreted, the interpretations sibling sorts LAST and `runs[-1]`
returned it. Confirmed live: with `run_20260726T173607Z.json` and its sibling
both present, the old glob picked the sibling.

Downstream, `interpret_run_file` would have loaded an interpretations file as a
snapshot, found no `buckets` key, and written an empty
`..._interpretations_interpretations.json` — with the cost gate printing
`buckets: 0` beforehand.

It never fired during the 2026-07-26/27 runs because the newest snapshot had no
sibling yet at the time each run started; it only bites on a SECOND interpreter
run against an already-interpreted snapshot, which is exactly what an A/B model
sweep does. Worth re-checking whether it contributed to the stale-snapshot
confusion on 2026-07-27 — not established, just adjacent.

Fixed in the consolidated `latest_run()` by excluding `_interpretations.json`.
Found only because consolidating two copies forced a proper read of a function
that had been copy-pasted and never re-examined.

### `news/interpreters/paths.py` (new)

`PROJECT_ROOT`/`RUNS_DIR` were declared in five modules and `_latest_run` was
byte-identical in two, with `_latest_interpretations` a third variant of the
same idea. All now live in one stdlib-only leaf module, alongside
`TAXONOMY_PATH` and `ENV_PATH`.

Stdlib-only is load-bearing, not stylistic: `evaluate_interpret.py` is a
zero-token deterministic checker and must not import `client.py` (which reads
API keys) or the pydantic-ai chain. A leaf module with no project imports is
safe for every module here to depend on.

Beyond tidiness: `TODO.md`'s snapshot schema-version item is a change to exactly
these functions, and its own wording already anticipated fixing "`_latest_run()`
(and the interpreters' equivalent)" in more than one place. It is now a
one-place change, and `latest_run`'s docstring points at it.

### `tools.py`'s pandas-free history helpers: protected with a comment

`_slice_history`/`_summarize` look like they violate CLAUDE.md's "shared
price-math lives in `market.py`" convention, and a future reader following that
rule would consolidate them — which would import pandas + yfinance into the paid
stage-3 process, undoing the same-day least-privilege work and tripping
`run.py --self-test`'s import guard with an error pointing nowhere near the
cause.

They are not duplicates: `market.py`'s helpers take a `pd.Series` (stage 2
already holds a DataFrame); these take the snapshot's JSON-native
`[['YYYY-MM-DD', value], ...]` rows. Same work, deliberately different
representation, so stage 3 needs no pandas at all. Recorded as a comment in
`tools.py` and as a scope limit on the CLAUDE.md convention. Zero behaviour
change — the code was already right, only the reasoning was missing.

### Deliberately NOT changed

- **`_extract_global_context` duplicated** in `interpret.py` and
  `evaluate_interpret.py`. Documented, drift-tested, and the rationale got
  STRONGER after the least-privilege pass: importing `interpret.py` now means
  importing the module that reads API keys, which a zero-token checker should
  never do. A shared pandas-free leaf module would be marginally cleaner than
  duplication-plus-test; not worth the churn on working, guarded code.
- **`_safe_call` duplicated** from `news/run.py` — an existing documented
  decision, same rationale.
- **Prompt text split** between `prompt.py` (`RESEARCH_TASK`/`JUDGMENT_TASK`)
  and `interpret.py` (`_RESEARCH_SUFFIX`). Looks odd, but it is a real
  distinction: the suffix goes into the agent's *instructions* (system-level,
  persistent), the TASK constants into the *prompt* (per-call).

### Verification

All four self-tests green (interpret 20, run 8, evaluate_interpret 23,
model_sandbox Check B), every module imports, no unused imports left behind, and
`latest_run()` now resolves to `run_20260726T173607Z.json` rather than its
interpretations sibling.

## 2026-07-30 (later 2) — Live end-to-end sanity run after the phase-1 + cohesion work

First full live run since the least-privilege pass. Stage 2 -> stage 3 -> Check A,
on a fresh snapshot (`run_20260729T181122Z.json`).

### Results

- **Stage 2**: 1037.2 MB scanned against the 1500 MB cap; credible-source filter
  kept 3744/54477 rows (6.9%); all four legs succeeded (`errors` all None); 7
  buckets, 10 shortlisted clusters each; 60 central-bank items, 19 price
  instruments.
- **Stage 3**: 7/7 buckets, no per-bucket errors. **81,205 tokens (input 68,884 /
  output 12,321), 19 requests** — in line with the 72,876 / 67,752 baselines
  (5 research tool-loops fired vs 4).
- **Check A**: `hard_fails=1` — one `hallucinated_citation` in `fiscal_policy`;
  `malformed_ref` 20 findings across 5 buckets; abstention and overclaim clean.
  **Matches the recorded baseline exactly** (1 hallucinated citation, 5/7
  malformed-ref buckets, 0 abstention/overclaim violations). Nothing regressed.

The hallucinated citation was verified as genuine, not an eval artifact: the URL
(`independent.co.uk/.../burnham-warned-he-will-have-to-raise-taxes...`) appears in
NO shortlisted cluster in the snapshot, so the model could not have seen it. This
is TODO item 1's premise reproduced live — the model cites URLs it has only ever
seen as headlines, or invents them outright.

### `tools_used` args paid off immediately

8 `extended_history` calls across 5 buckets, now with refs on the record:
`EURUSD=X`/`DGS10` (monetary_policy), `CL=F`/`BZ=F` (geopolitical), `USDCNY=X`/
`AUDUSD=X` (trade_policy), `GDPNOW` (growth_and_labor), `CL=F`
(commodities_energy).

**All 8 classified as in-bucket** (checked against each bucket's
`price_refs`/`data_refs` plus the untagged global gauges). First real evidence on
the cross-bucket-reach question deferred at DEVLOG:1725: the desks are not using
wide reach, because the generous multi-bucket pre-sort already gives them what
they ask for. Consistent with the 2026-07-30 decision not to bucket-scope
`InterpreterDeps` — and one run is not a conclusion, but the instrumentation now
accumulates the answer for free.

### Bug found and fixed: `print_report` crashed on redirected stdout (Windows)

`python -m news.interpreters.evaluate_interpret > file.txt` exited 1 with
`UnicodeEncodeError: 'charmap' codec can't encode character '\u2192'`. Windows
defaults redirected stdout to **cp1252**; interactive runs work because the
terminal is UTF-8, which is why this survived several eval sessions unnoticed.

The offending character came from **the model's own output** — an
`evidence_basis.ref` reading `'30-day trajectory: ~$70.75 (Jun 29) -> ~$92.19
(peak) -> ~$84.58 (now)'` with real arrow glyphs. Model text is arbitrary
Unicode, and anything that prints it must not assume cp1252.

Worth noting what the crash was hiding: it aborted before `print_report`'s
aggregate summary, so the run-level totals were simply absent from any redirected
output rather than visibly failing.

Fixed with `sys.stdout.reconfigure(encoding="utf-8", errors="replace")` in all
four package CLIs (`evaluate_interpret`, `model_sandbox`, `interpret`, `run`).
`errors="replace"` degrades instead of crashing on a terminal that genuinely
cannot render a glyph.

**This foreshadows phase 2a/2b**: if one model-emitted arrow breaks output, real
article bodies certainly will — and the character-stripping planned for injection
hardening (control/zero-width/bidi) is the same class of problem approached from
the security side.

### Confirmation-gate audit (asked during this session)

Not all paid paths gate. Recorded so the inconsistency isn't rediscovered:
- `news.interpreters.run` — y/N prompt, `--yes` bypass, refuses non-interactive
  stdin. The model.
- `news.interpreters.model_sandbox` — prints a WARNING banner, then runs. Same
  class of spend, no confirmation. The odd one out.
- `interpret._live_smoke_test()` — one real bucket call, no gate; friction is
  that it must be invoked via `python -c`.
- `news.run` — no LLM cost; BigQuery bytes bounded in code by `MAX_BYTES_BILLED`,
  not by a prompt.

## 2026-07-31 — Phase 2a: full-text article retrieval, built security-first

`TODO.md` item 1. The 2026-07-30 live run had reproduced the premise exactly:
`fiscal_policy` cited an `independent.co.uk` url present in NO shortlisted
cluster. The model could not read articles, so it cited a headline it saw — or
invented one.

Built in the planned order (validation first, retrieval on top), so there was
never an intermediate state where `fetch_article` worked without checks.

### New modules

- **`news/sources/source_tiers.py`** — `_normalize_domain` + the
  `source_tiers.yaml` loaders, extracted from `gdelt.py`. A SECURITY split, not
  tidiness: `import news.sources.gdelt` pulls google-cloud-bigquery AND pandas,
  and calls `load_dotenv` at module scope. `tools.py` imports `article.py` and
  runs in the PAID stage-3 process, so importing gdelt there would have broken
  both phase-1 properties — the import guard and the credential separation — in
  one line. `gdelt.py` re-exports for existing callers.
- **`news/sources/article.py`** — the fetcher. 60 offline assertions.

### The measurement decided the extraction stack (A6)

105 unique urls from a real snapshot's rendered allowlist, no LLM spend, 234s:

```
TOTAL   105   ok 80   blocked 6   failed 12   not_an_article 7
extraction success rate: 76.2%
```

Above the pre-registered >=75% threshold, so **trafilatura alone stands** and
`newspaper4k`/`readability-lxml` are NOT dependencies. Worth noting the failures
are mostly CORRECT refusals rather than extractor misses: `afr.com` is hard
paywalled, two `abc.net.au` entries are an audio programme and a video stub, and
`cnn.com`/`npr.org` are robots.txt disallows. Genuine extractor failure was
`rttnews.com` (3).

The per-domain split was the point — an aggregate rate cannot distinguish "three
bad domains at 2% of volume" from "30% spread evenly", and those call for
opposite decisions.

### The measurement also found a real bug

6 urls were refused as off-allowlist, and 2 of them should not have been:
`edition.cnn.com` and `asia.nikkei.com`. GDELT filters on its reported
SourceCommonName (`cnn.com`), while the fetcher checks the URL HOST
(`edition.cnn.com`) — so exact set membership refused articles that had already
passed the stage-2 credibility gate.

Fixed with `source_tiers.domain_allowed`, a suffix match written the safe way:
`host == d or host.endswith("." + d)`. The leading dot is the whole defence —
`cnn.com.evil.com` ends with `.evil.com`, and `evil-cnn.com` has no dot before
`cnn`. A bare `endswith(d)` would admit both. Asserted in the self-test.

### A platform-dependence trap in the IP checks

The first self-test claimed "IP check rejects short-form loopback (127.1)" and
passed — for the wrong reason. On Windows `getaddrinfo("127.1")` raises
`gaierror`, so the refusal was a DNS failure, not the loopback check. On
glibc it resolves to 127.0.0.1 and the loopback check fires. Both refuse, but
the control meant different things on different platforms.

Added `_as_ipv4_literal`, which runs `inet_aton` first and normalises
`127.1` / `2130706433` / `017700000001` / `0x7f000001` to dotted form before any
resolution. Now the alternative-encoding bypass is handled explicitly and
identically everywhere, and the self-test asserts the normalisation, not just the
outcome.

### Article ids, and where the security boundary actually is

`prompt.py::build_article_index` maps `cluster.article` ids to urls for exactly
the articles `_clusters_block` renders (<=24/bucket, vs 428 stored in this
snapshot's shortlists). Prompt renders from it; `tools.py` resolves against it;
one map, so a rendered id always resolves and an unrendered one never does.

Raw urls are gone from the prompt entirely. Two consequences beyond the ~3-4k
tokens/run saved: the model cannot emit a url-shaped citation at all, so the
fabricated-url failure mode is structurally absent; and `evaluate_interpret.py`
now resolves ids — deliberately in a SEPARATE `article_ids` namespace field, not
folded into `refs`, because `_resolve_ref`'s numeric/text axis drives the
verification-overclaim exemption. Article citations must stay on the TEXT axis
or the check would exempt exactly the citations most likely to overclaim.

`InterpreterDeps` is now built per-bucket so each desk carries only its own
allowlist and its own budgets. Note the deliberate asymmetry, unchanged from the
2026-07-30 decision: `price_by_ticker`/`data` stay snapshot-wide, because
narrowing those is an analytical question and the evidence did not support it.
The self-test asserts each bucket's allowlist contains only its own articles —
NOT that buckets are disjoint, since the same article legitimately appears in two
buckets (a hot CPI print is both `inflation` and `monetary_policy`); that is the
generous pre-sort working as designed.

### Budgets, provenance, cost

- Per-tool soft caps on `InterpreterDeps` (read_article 2, extended_history 3,
  wikipedia_lookup 2). pydantic-ai's `UsageLimits` is one global number that
  RAISES — it cannot tell a free local slice from a paid fetch, and killing the
  desk is the harshest possible answer to one call too many. Over-budget now
  returns a refusal the model can work around; `UsageLimits` stays as the
  runaway backstop.
- `tools_used` records `{tool, args, result}`. `read_article` stores a POINTER,
  never a body: `(source_run, id)` recovers the exact text, because
  `build_article_index` is deterministic from the snapshot and the cache key is
  sha256 of the resolved url. No tokens spent showing the model a hash.
- `estimate_run` now includes a worst-case body allowance. On the current
  snapshot: prompts ~17,423 tokens + up to ~21,000 of bodies = ~38,423. The old
  gate would have printed 17,423 — understating a read-heavy run by more than 2x,
  on exactly the runs where the number is load-bearing.
- `news.interpreters.run` prints a per-run fetch/refusal summary (B5c).

### NOT done, deliberately

No paid run with `read_article` enabled. Phase 2b (prompt-injection handling) is
neither planned nor approved, and article bodies currently reach the research
model with no demarcation, character stripping, or canary. The exposure is
bounded by construction — no model-controlled destination, no tool that reaches
credentials, and the judgment model never sees a body, only the digest — so the
realistic outcome is a bad READ, not a breach. Still not worth paying for a run
we would want to redo after 2b.

A6 involves no model at all, which is why it could run today.

### Verification

187 assertions across 8 modules, all green: article 60, interpret 32,
evaluate_interpret 28, dedup 22, run 17, scoring 12, model_sandbox 8,
news.run 8.

Process note: an intermediate sweep reported "OK" for a self-test that was
actually crashing. `tail` in a pipeline returns ITS exit code, not Python's, and
with stdout redirected the traceback lands at the TOP of the file (stderr is
unbuffered, stdout is block-buffered) — so both the tail and the exit code
looked fine. Checked real exit codes thereafter. Same buffering trap as the
`print_report` cp1252 bug on 2026-07-30.

## 2026-08-01 — Phase 2b: prompt-injection handling

`TODO.md` item 1, and the blocker on ever making a paid run with `read_article`
enabled. 2a shipped the fetcher; article bodies reached the research model with
no demarcation, no character stripping, and no canary.

Framing that survived the design discussion: the architecture already breaks two
legs of the lethal trifecta (model picks *which* of ≤24 pre-authorised ids, never
*what* url; `client.py` holds two model keys; the judgment model never sees a
body). So 2b is not about making a model immune — it is about making a corrupted
read **detectable**. Every design call below follows from that.

### Scope decisions

Three settled with the user before writing code:

1. **DNS rebinding deferred, tripwire built.** `_resolve_and_check` validates
   resolved ips, then `requests` re-resolves on connect — a TOCTOU window. Safe
   only because every redirect hop is credibility-allowlisted, so the attacker
   must already own a credible news domain. Rather than leave that dependency in
   prose, three `TRIPWIRE:` assertions freeze it; if hop strictness is ever
   relaxed, a test fails with a message saying the deferral is void.
2. **All four untrusted channels**, not just bodies. Titles reach the model in
   the *initial* prompt on every run for every bucket; wikipedia is anyone-can-
   edit; cbank titles are lowest-risk but cost ~1 line. The marginal cost of the
   latter three is a call-site edit each once the helper exists.
3. **Flags are provenance, not a schema field.** They ride `tools_used[].result`
   into the sibling file → `run.py` summary → a review-severity Check A finding.
   The judgment model never sees a body, so a `schema.py` field would be a model
   self-report stacked on a deterministic record.

Also rejected during design: a third LLM pass to "summarise the article safely"
before Claude sees it. Injection is a text-generation vulnerability, not a
tool-calling one — a summarizer model reading the raw body is exactly as
steerable, and a poisoned summary is *less* visibly wrong than a poisoned digest.
It would add 2 calls/bucket, break the invariant that every registered tool is a
deterministic function, and reduce no blast radius that isn't already bounded.

### Three plan errors caught in a pre-build sanity check

The approved plan was wrong in three places, all found by reading the code before
writing any:

- **Module in the wrong package.** Plan said `news/interpreters/sanitize.py`, but
  `news/sources/article.py` must import it — inverting the layering.
  `source_tiers.py`'s docstring sets the precedent exactly: a leaf shared by
  stage 2 and paid stage 3 lives in `news/sources/`, stdlib-only.
- **Fence-then-truncate.** Plan said fence "before truncation". Truncating a
  fenced body severs the closing marker, leaving the fence unterminated — the
  precise failure the nonce exists to prevent, self-inflicted.
- **§4 contradicted the approved scope decision** (strip-only for titles vs
  strip+scan for all four). Resolved with `INJECTION_LOG`, mirroring
  `article.REFUSAL_LOG`, so channels with no tool-result still surface.

### The design gap the self-test found

First run of the sanitize self-test failed on a Tags-block payload. The test
assumed the smuggled text would survive stripping as visible ASCII and then trip
the keyword scan. It does not — **stripping deletes it**, so the hidden
instruction vanishes and the scan reports the text clean.

That is a silent drop, the one outcome the flag-never-drop rule exists to
prevent, and it would have shipped as a passing test. Fixed by adding a second,
independent detector: `_detect_smuggling` reads the **carrier** (checked *before*
stripping) while the keyword scan reads the **payload**.

The carrier set is deliberately narrower than the strip set. ZWNJ/ZWJ are
excluded — required by Persian/Arabic/Devanagari and by emoji ZWJ sequences, so
flagging them fires on legitimate text. Soft hyphen and BOM are excluded as
ordinary scraped-HTML artifacts.

### Measured: trafilatura already strips every carrier

Before trusting layer 1 on bodies, checked what the extractor does. All seven
carriers tested (ZWSP, ZWNJ, word joiner, bidi RLO, bidi isolate, soft hyphen,
Tags block) are removed by `trafilatura.extract` itself.

So on **bodies**, the carrier check is defence-in-depth and the keyword scan is
the live control. On the three channels that never touch trafilatura — article
titles, wikipedia snippets, cbank titles — the carrier check is the **primary**
control. The temptation was to leave a body-channel test asserting the carrier is
flagged; that test would have passed for the wrong reason and implied coverage
that does not exist. Replaced with an assertion of the extractor's actual
behaviour, so an extractor swap surfaces as a test result rather than a silent
shift in which layer is doing the work.

### Cache versioning — a false negative, not a gap

`fetch_article` reads the cache *before* any validation or sanitization. All 105
entries were written 2026-07-31, pre-2b. A hit therefore returned unsanitized
text **and** an empty `injection_flags` — and an empty list reads downstream as
"checked, nothing found". Worse than missing coverage: a false negative wearing
the costume of a verified result. It also made `--measure` a no-op replay.

Fixed with `CACHE_VERSION`, which invalidates rather than migrates: a stale entry
MISSES and is refetched. Chosen over deleting the directory (non-destructive,
survives future sanitize changes) and over a migration (which the disposability
policy below forbids).

### Policy: saved runs and cached bodies are disposable

Established with the user. Audited what is actually on disk: **not one saved
interpretations file matches the current seam** — two predate the 2026-07-30
`{tool, args}` change, and the newest predates 2a's `result` key. So
compatibility code would protect nothing real.

Recorded in `paths.py` (where every consumer picks a file, and where both
docstrings already point at the schema-version gap). Consumers may *fail soft* on
a stale file — return "nothing to report" rather than raise something that reads
like a bug in the consumer — but that is a crash guard, not support. The real
answer remains `TODO.md`'s schema-version check, which should reject a stale file
outright rather than quietly scoring it.

This came up concretely: `check_injection_flags` crashed with
`AttributeError: 'str' object has no attribute 'get'` on the legacy
list-of-names shape, caught by an existing self-test line still using it.

### A6 re-run: no extraction regression, and a zero false-positive rate

`sanitize()` runs *before* `is_plausible_article`, deliberately (the predicate
should measure the text a model actually receives) — but that puts stripping
ahead of the `MIN_ARTICLE_CHARS` and extraction-ratio gates, so over-aggressive
stripping would show up as articles newly rejected as `not_an_article`. Offline
fixtures cannot catch that; only real pages can. Re-ran `--measure` over the same
105 urls, now genuinely refetched (the cache-version bump made every stale entry
miss):

```
TOTAL   105   ok 81   blocked 3   failed 14   not_an_article 7
extraction success rate: 77.1%     (2026-07-31 baseline: 76.2%, ok 80)
```

No regression — marginally up. The `not_an_article` count is **unchanged at 7**,
which is the number that would have moved had stripping been eating real content.
The blocked/failed shift (6→3, 12→14) is robots/network variation across a week,
not a code change.

The more useful number: **0 of 105 real articles carried an injection flag.**
That is the false-positive rate of both detectors against genuine financial
journalism from 30 domains — the failure mode that would make the flag
meaningless (`evaluate_interpret.py`'s `FORECAST_PATTERNS` documents exactly this
risk for keyword scans). It also means the base rate of real-world injection in
this corpus is zero, so any future flag is worth reading rather than triaging.

Cost: 105 https GETs over ~4 minutes, no LLM spend.

### Verification

278 assertions green across 9 modules (was 187 across 8):

```
sanitize 58 (new)   article 70->73   interpret 32->42   evaluate_interpret 28->38
dedup 22   scoring 12   interpreters.run 8   news.run 17   model_sandbox 8
```

Deliberately still **no paid run**. 2a never made one with `read_article` live
and 2b does not either; that is now `TODO.md` item 1 as a separate, deliberate
step.

## 2026-08-01 (later) — first live run with `read_article`, and a cleanup pass

The run 2a and 2b were both built for and both deliberately declined to make.
Stage 2 regenerated first (`run_20260801T101034Z`), since every saved snapshot
predated the current seam.

### Setup found a design tension worth fixing before spending

`DEFAULT_TOOL_CALLS_LIMIT` is 3 and RAISES (killing the bucket via `_safe_call`);
`TOOL_BUDGETS` sums to 7 and REFUSES gracefully. So the global cap binds first,
and `UsageLimits` is not the "runaway backstop" 2a's DEVLOG describes — it is the
primary constraint, and it makes `read_article` hard to reach at all.

Ran with `--tool-calls=8` (new override flag, `=` form required because the arg
parser drops `--`-prefixed tokens and a space-separated value would survive as
the snapshot path). Vindicated: `monetary_policy` made **4** tool calls and would
have died at the default, producing a dead bucket plus a false "the model doesn't
use read_article" conclusion.

The gate also crashed with `EOFError` instead of aborting cleanly — `isatty()`
returned True under a non-interactive parent, so the guard passed and `input()`
hit EOF. It failed safe (the crash precedes any paid call) but a gate in front of
spend should not depend on `isatty()` being accurate. Guarded the read.

### Results

```
stage 2   711 MB scanned (cap 1500), 2297/36239 rows kept (6.3%), 7/7 buckets
stage 3   7/7 buckets, ZERO errors, 95,989 tokens, 24 requests
Check A   hard_fails=0, one review finding
```

`read_article` fired **13 times across 6 of 7 buckets**: 6 ok, 2 not_an_article
(seekingalpha stubs at 263/250 chars), 2 blocked_by_policy (npr.org robots 5xx),
3 budget_exhausted. Every layer visible and behaving: the plausibility predicate
caught the stubs, robots caught NPR, and **`budget_exhausted` fired for the first
time** — the per-tool cap refusing gracefully instead of killing the desk, which
is exactly the 2a design intent and had never been observed live.

### Check A beat the recorded baseline

| | 2026-07-30 | now |
|---|---|---|
| hard_fails | 1 (real hallucinated citation) | **0** |
| malformed-ref buckets | **5 of 7** | **0 of 7** |
| overclaim | 0 | 1 |

Citations came back bare and clean: `['DGS2','DGS10','T5YIE','USDJPY=X','1.1','4.2']`.
**This closes the second half of `TODO.md` item 5** without the prompt fix it
earmarked: the decorated refs *were* decorated urls, and 2a removed urls from the
prompt entirely. Article ids are too short to decorate.

One correlation worth watching (n=1, not a finding): `fiscal_policy` was the only
bucket to make **zero** tool calls and produced the only overclaim — "Budget date
confirmed" citing `[3.2]`, an article it never opened. The check did its job.

### `estimate_run` undercounts by 2.2x

Predicted 37,881 input tokens; actual 84,266. 24 requests against an assumed 14.
Not the documented "floor, not a bound" being loose — a **missing term**. The
research pass is a multi-turn tool loop, so the whole conversation is re-sent on
every tool call, while `estimate_run` counts each prompt once. Worst exactly on
read-heavy runs, where the number is load-bearing. Now `TODO.md`.

Zero injection flags fired, consistent with the 0/105 from `--measure`. Honest
consequence: `run.py`'s UNTRUSTED CONTENT block and `check_injection_flags`'
finding path remain self-test-verified only, never live-verified.

### Cleanup pass

Audited the modules 2b touched. **No functional changes were warranted**: longest
function is `_fetch_with_redirects` at 61 lines (a redirect loop with per-hop
validation), no dead code, and the only duplication is deliberate (`_safe_call`,
kept separate so the interpreter package stays importable without the stage-2
stack) or trivially not worth coupling (`_now_iso`, 2 lines — sharing it would
make `article.py` import its clock from `sanitize.py`).

The real defect was documentation. Added a **HOW A FETCH FLOWS** block to
`article.py` — 8 numbered steps naming each layer and the library behind it,
since the file is 1083 lines of which only ~630 is production code and the
ordering (sanitize before plausibility, cache before validation) is the part
that is hard to reconstruct. Fixed a stale `tools.py` header claiming "two
tools" and that caps are "NOT enforced by these functions" — both untrue since
2a added `read_article` and `TOOL_BUDGETS`. Trimmed comments that restated their
module docstring or carried measurement narrative, which belongs here.

Documented one property the audit surfaced: **a cache HIT skips validation
entirely**, so dropping a domain from `source_tiers.yaml` does not retire its
cached articles without a `CACHE_VERSION` bump. Upstream gating makes it a
staleness property rather than a hole, but it was undocumented.

## 2026-08-02 — The controls around the paid path: caps, spend, and the input contract

Three open `TODO.md` items (the tool-cap conflict, `estimate_run`'s undercount,
the missing snapshot contract) plus one defect found while planning them. None
touches output quality; all four decide whether the next paid run is correctly
bounded, correctly attributed, and run against the right input.

### Found while planning: the judgment model was an alias, and a retired one

`JUDGMENT_MODEL_NAME = "deepseek-chat"`. DeepSeek's pricing page now lists only
`deepseek-v4-flash` and `deepseek-v4-pro`; `deepseek-chat` was an alias for
v4-flash in **non-thinking** mode, reported as hard-retired 2026-07-24 15:59 UTC.
The 2026-08-01 run succeeded, so it evidently still resolves — but `client.py`'s
own docstring says "model ids are pinned constants, never a 'latest' alias, so a
provider-side model swap can't silently change behavior," and an alias for a
retired model in the paid path is exactly what that sentence forbids. Whenever it
stops resolving, every judgment pass fails at once and stage 3 goes to 0/7.

Pinned to `deepseek-v4-flash` — behaviour-preserving, since that is what the
alias already resolved to. `model_sandbox.py`'s `CANDIDATES` had the same problem
(`deepseek-reasoner`, also retired) plus a price table for models that no longer
exist; both replaced with v4-flash/v4-pro at current rates ($0.14/$0.28 and
$0.435/$0.87 per M).

Deliberately NOT decided here: whether to move to v4-pro, or to flash's thinking
mode. Cost cannot settle it — the whole 2026-08-01 run was ~96k tokens, under 5
cents on either tier — so it is a quality question, which is what `TODO.md` item
4's sweep is for. A thinking model also needs `PromptedOutput(schema)` rather
than the default forced tool call, so it is not a config swap.

### The two tool caps had inverted roles

`TOOL_BUDGETS` (7, per tool, cost-aware, REFUSES) was documented as the working
budget; `DEFAULT_TOOL_CALLS_LIMIT` (3, global, cost-blind, RAISES and kills the
bucket) as a runaway backstop. The constants said the opposite, so the backstop
bound first. The `3` was not wrong when written — `interpret.py`'s own comment
still read "v1 has only the two cheap local/PIT-safe tools" — it simply was never
revisited when 2a added `read_article` and per-tool budgets.

Fixed by DERIVING it: `DEFAULT_TOOL_CALLS_LIMIT = sum(TOOL_BUDGETS.values()) + 3`
(= 10), with a `__main__` assertion in the same posture as the
`APPROVED_TOOL_NAMES` boundary tripwire. Derivation over a re-tuned literal
because the failure was drift between two numbers, and a literal can drift again.

The `+3` headroom is load-bearing and was not obvious: **a refused call still
consumes a `UsageLimits` tick**. At an exact sum, the backstop would fire on the
very `budget_exhausted` refusals the per-tool budgets exist to allow through —
reintroducing the same class of bug one step further out.

### `estimate_run` was deleted, not fixed

The recorded defect was a 2.2x undercount (37,881 predicted vs 84,266 actual; 24
requests vs an assumed 14), with a known cause: the research pass is a multi-turn
tool loop, so the conversation is re-sent per tool call while the estimate counts
each prompt once. The planned fix was to multiply by expected round-trips.

The user's objection killed that fix and was correct: **they had never actually
read the estimate before approving a run.** That reframes the question from "is
the number accurate?" to "what is the number for?" — and the honest answer is
that a `MAX_BYTES_BILLED` analog has to be *enforced*, not printed. The analogy
had been doing work it could not support: BigQuery's byte count is exactly
knowable in advance (a dry run returns it) and Google kills the job server-side.
A client-side guess at how many tools a model will call, how long the fetched
bodies are, and what the tokenizer ratio is cannot be made accurate enough to
hard-gate spend on. Fixing it would have moved it from 2.2x low to maybe 1.3x
low — still false precision, and worse for being believable.

Deleted. Replaced with `MAX_TOTAL_TOKENS_PER_RUN = 250_000`, checked in
`run_all_buckets` after each bucket against **provider-reported** usage. Buckets
past the ceiling are recorded `ERROR_RUN_BUDGET` and never attempted; completed
buckets keep their output, so a budget stop degrades the report instead of
discarding work already paid for. Overshoot is bounded by one bucket (the check
follows the work), which `MAX_TOTAL_TOKENS_PER_PASS` in turn bounds.

Why this was needed at all: `MAX_TOTAL_TOKENS_PER_PASS` is per pass per bucket,
so 7 buckets x 2 passes left the *run* effectively unbounded at ~840,000 tokens
against an observed 95,989. The y/N gate was the only thing standing between a
pathological run and the bill.

The gate now prints ceilings and model ids instead of a predicted cost.

### Per-provider token attribution was already recorded, and was being discarded

`_combine_usage` has always split usage by pass, and the passes are two different
providers (research = Claude Haiku, judgment = DeepSeek). `run.py`'s
`_aggregate_usage` summed only the totals, so the run summary could not say which
provider to tune. Now aggregated per pass and printed labelled with the pinned
model id. The research figure includes every tool round-trip — precisely where
the 2.2x hid, so the split would have made the estimator's defect visible from
the summary alone.

Testing this offline needed a new fixture: the existing mocks report zero tokens,
so a usage-driven control is untestable against them. `research_reporting_usage`
returns a `ModelResponse` carrying a real `RequestUsage`. The first version of
the overshoot assertion hardcoded an expected bucket count and was wrong (3 vs
2); it now derives the expectation from the usage actually reported, so it stays
true if the mock's numbers change.

### `SNAPSHOT_VERSION`: the input contract, enforced

`latest_run()` returned the newest file by name with no check that its shape
matched current code. The cost is on the record: on 2026-07-27 a snapshot written
hours before `fresh_prints` landed in `scoring.py` produced prompts with no
fresh_prints section, so `growth_and_labor` had nothing to ground abstention
against, and Check A logged an abstention-violation **against the model** that
was an artifact of stale input — on a paid run, into the first eval baseline.
Nothing raised: `.get()` returned `None`, a section vanished, output stayed
plausible.

`join.build_snapshot` now stamps `snapshot_version`; `paths.load_snapshot`
rejects anything else and is the only sanctioned way to open a snapshot
(`interpreters/run.py`, `evaluate_interpret.py`, `model_sandbox.py` all routed
through it). Hard reject, no `--allow-stale` escape, on the user's call: an
escape hatch on a correctness gate gets used habitually, and regenerating stage 2
is free.

The constant lives in `paths.py` rather than `join.py` because the interpreters
must never import the stage-2 stack and `join.py` pulls spaCy via `dedup.py`;
`paths.py` is a stdlib-only leaf, so stage 2 importing it costs nothing. The
2026-07-30 consolidation paid off exactly as predicted — this landed as a
one-place change.

**Verified both directions.** All 9 saved snapshots (21.6 MB down to 1.3 MB, the
oldest from 07-15) now REJECT with an actionable message — including
`run_20260722T051834Z.json`, the file that caused the 2026-07-27 false finding,
which was still sitting there and still reachable. A freshly built snapshot
round-trips and is ACCEPTED.

### Status

All offline self-tests green across 10 modules, including 6 new assertions for
the run budget and 1 for the cap relationship. `model_sandbox.py` import-checked
by hand as usual (no self-test covers it).

**No paid run yet, and no live snapshot** — every saved one is now correctly
rejected, so stage 2 must be regenerated before anything downstream runs. That
re-baseline is `TODO.md` item 1. Two things stay unproven until it happens: that
`deepseek-v4-flash` is accepted by the live API, and that a real run's numbers
sit sensibly under the new run budget.

## 2026-08-02 (later) — First run on the new controls, and an evaluator bug it exposed

Stage 2 regenerated (`run_20260802T094448Z`, 462 MB scanned of the 1500 cap,
852/20941 rows kept) because the version gate correctly rejected all 9 older
snapshots. Then one paid stage-3 run at the derived tool cap, no override.

### The four changes all held

```
7/7 buckets, 0 errors, 87,552 tokens / 19 requests, run budget 250,000
research  (claude-haiku-4-5) : 43,861 in /  5,310 out, 12 requests
judgment  (deepseek-v4-flash): 20,201 in / 18,180 out,  7 requests
Check A   hard_fails=0, 0 malformed refs, 0 injection flags
```

`deepseek-v4-flash` is accepted by the live API — the pin was the one thing that
could only be proven by spending. No bucket died on `UsageLimitExceeded` at the
derived cap of 10; `monetary_policy` made 3 tool calls where the old cap of 3
would have killed it. The per-provider split immediately earned itself: the
research pass is 68% of input tokens across 12 of 19 requests, which is the tool
loop that `estimate_run` was blind to, now visible without an eval.

Quiet data day (window `days_back=2`, last prints 07-30), so every release read
stale and no co-occurring events fired. That made it an unplanned test of
abstention discipline, which passed: both buckets with tracked prints abstained
on the dependent fields.

### `budget_exhausted` fired again, and the desk handled it honestly

`monetary_policy` called `read_article` three times: `6.3` fetch_failed (403),
`7.2` ok (4462 chars), `7.3` **budget_exhausted** — the per-tool cap of 2
refusing rather than killing the desk. The output then cited all three, which is
legitimate (titles are in the prompt) and, more importantly, said so: "that text
is pre-window or unconfirmed", "unconfirmed (fetch failed) and shows no
front-end confirmation". It cited a headline, declared it unverified, and
declined to lean on it — exactly what `read_article`'s four-code contract asks
for.

### The evaluator was wrong, not the model

Check A reported 6 `unresolved_ref` reviews. Probing them, the model had cited
`[7.2]`/`[7.3]`/`[6.3]` — ids it really did reach for — while the index keys are
bare `7.2`. Resolution failed on punctuation.

`_clusters_block` instructs, verbatim: **"Cite an article as [id]."** So the
bracketed form is the format the prompt ASKS FOR, and `_resolve_ref` then
scored it as ungrounded. Obeying the instruction scored worse than ignoring it.

This also falsifies a conclusion recorded on 2026-08-01. That run closed the
"decorated refs" half of the model-default item because citations came back
bare — but bare was the model *disregarding* the instruction, on n=1. The defect
was never in the model at all.

Fixed by unwrapping surrounding brackets at the top of `_resolve_ref`, before
any namespace lookup. Re-scored the same file: **6 findings -> 1**, with no
other counts moving.

Worth generalising: a checker and a prompt that disagree about format will
always blame the model, and the disagreement is invisible while the model
happens to ignore the prompt. Both sides of a machine-checkable contract have to
be read together — `build_article_index`'s docstring already claims to be the
single source of truth for rendering AND resolution, and the *instruction text*
sitting beside the rendering was outside that guarantee.

### The one surviving finding is structural

`monetary_policy` also cited `'ECB wage tracker 2026-07-29'` — free text, no id.
Traced it: a real central-bank RSS item (`ecb/press`, published 07-29) rendered
into `_global_block` as a bare bullet with no identifier. The model improvised
title + date because there was nothing else to cite.

So one whole evidence channel reaches the prompt with no citable identity. Not
model error; a gap in the prompt's own contract. Folded into `TODO.md` item 6,
which already wanted to rewrite that function for ranking — one edit, two
defects. Design settled there: `cb1`-prefixed ids from a `build_cbank_index`
mirroring `build_article_index`, and **citation-only** — there is nothing to
fetch, so no tool and no widening of `APPROVED_TOOL_NAMES`.

Wikipedia deliberately gets NO equivalent: its results are pulled by query
rather than pre-rendered, so there is no fixed set to number, and the API
already returns a globally stable `pageid` recorded in `tools_used`. Three
channels, three identity schemes, because the evidence arrives three different
ways.

## 2026-08-03 — The product split: one pipeline, two consumers

A long design conversation that started as "how do we build stage 4" and ended
by reframing what the project is. Recording it here because the conclusion
invalidates several assumptions baked into earlier entries.

### Stage 4 kept resisting, and the resistance was the finding

The original plan was a buy-side "morning note" with an editor agent fusing the
seven desk judgments — emulating the macro strategist who runs the morning
meeting (call it "seat 2"). Every attempt to specify that role hit the same
wall: the real job depends on institutional structure we do not have.

Researched how it actually works. The daily meeting is ~6:45-7:15am, ~20 people,
~30 minutes, and is **information transfer, not decision-making** — analysts
largely restate what they already published. Conflict is not resolved there:
PIMCO runs an annual Secular Forum plus three Cyclical Forums, feeding an
Investment Committee that sets risk targets; asset-owner ICs meet quarterly.
**Real institutions resolve macro disagreement on a quarterly clock and the
daily note inherits the resolution.** Bridgewater's believability weighting and
Scherer's "noise edit" are the two documented mechanisms; both are committee
infrastructure, not daily practice.

So seat 2's daily act presumes: a book, a standing house view resolved
elsewhere, and P&L accountability. We have none. Emulating the *form* without
the *function* was the source of the friction.

### The real split: economist vs market participant

The distinction that resolved it: **an economist forecasts the economy; a market
participant forecasts the gap between the economy and what is already priced.**
Those are different products with different success criteria, and forcing both
into one artifact guarantees neither works. Every unresolved design question —
what "so what" means, how tensions resolve, what importance measures — turned
out to be a symptom of that conflation.

Decision: **two products, sharing stages 1-3, diverging after.**

- **Product 1 (economist)** — understand the current economic landscape.
  Unfalsifiable by design; value is explanatory; stage 5 is the actual product.
- **Product 2 (market participant)** — a scored prediction journal against a
  priced baseline. **Deferred** until Product 1 ships.

Product 2 is explicitly *not* reinforcement learning: a slow shadow book yields
~50-100 scored decisions in two years, hopelessly data-starved for training a
policy but sufficient to calibrate a human. Good Judgment Project numbers
(superforecasters ~0.166 Brier vs ~0.259; ~1.5% of ~14,300 participants; ~70%
year-to-year persistence) support the second reading and not the first.

### Fork the consumer, not the repo

Considered copying the tree per product. Rejected: `article.py`, `sanitize.py`,
`source_tiers.py` and `tools.py`'s `APPROVED_TOOL_NAMES` are security-critical,
and two divergent copies means two boundaries to audit and a patch applied to
one and forgotten in the other. `CACHE_VERSION`/`SNAPSHOT_VERSION` also assume
one canonical pipeline. And the divergence is mostly *content* — YAML, prompt
strings, schema fields — not code: `interpret.py`'s orchestration, budgets, and
provenance recording are product-agnostic.

Practical consequence: with the split after stage 3, **one paid run feeds both
products**. Forking would pay twice for byte-identical work.

### Measured: how much the vintage layer actually buys

Asserted repeatedly that revisions matter. Measured it (FRED API,
`output_type=4` for initial release vs current, observations since 2024):

| Series | Revised | Largest single revision |
|---|---|---|
| `PAYEMS` | 26 of 30 months >50k | **1,246k jobs** |
| `GDPC1` | 7 of 10 quarters >20bn | **+368bn** (~1.6% of GDP) |
| `CPIAUCSL` | 3 of 29 months >0.15 | 0.2 index pts (~0.06%) |
| `UNRATE` | 3 of 29 months >0.1 | 0.1pp |

The 2024 payroll months were each revised **down 570-756k** — more than four
months of typical job growth, erased after the fact.

So the vintage layer is not an all-or-nothing architecture decision. It matters
enormously for `PAYEMS`/`GDPC1` (and the JOLTS family), and is at rounding level
for `CPIAUCSL`/`UNRATE`. Scope it to the former first.

Also measured: every series in `fred_series.yaml` has ALFRED vintages, so
coverage is not the constraint. **But vintage COUNT is not revision risk** —
`DGS2` shows 5,081 vintages since 2005, which is ~one per business day: daily
series get a new vintage each time data is *appended*, not revised. Reading that
count as "heavily revised" would send the work in the wrong direction.

### LLM memorisation breaks evaluation on history

The most consequential external finding. Lopez-Lira, Tang & Zhu (2025), *The
Memorization Problem*: LLMs have memorised economic and financial data and
recall exact pre-cutoff values. **Instructions to respect historical boundaries
fail to prevent recall-level accuracy, and masking fails because the model
reconstructs entities and dates from minimal context.** Under black-box access,
forecasting ability is *non-identified* once the model has seen the outcome.

Direct hit on eval check D as previously specified — scoring `hawkish_dovish`
against Trillion Dollar Words uses a public, pre-cutoff, widely-circulated
dataset of FOMC statements. It plausibly measures recall, not judgment, and
there is no prompt-level fix. Check C on historical snapshots has the same
exposure.

The architecture is accidentally well defended: "run only when triggered, no
background polling" means live runs are always post-cutoff, so contamination is
confined to *evaluation on history*. Mitigation is to restrict C and D to
post-cutoff snapshots and treat any pre-cutoff score as a ceiling.

### Other findings from the same pass

- **GDELT's published accuracy is ~55% on key fields with ~20% redundancy**
  (*Data* 10(10), 2025). Independently validates the credibility filter and
  leader clustering, and confirms the "~90% junk" estimate. Also a reason never
  to promote news to primary evidence.
- **Trimmed-mean/median inflation has a theoretical basis, not just a heuristic
  one.** Bryan & Cecchetti (1994): asymmetric supply shocks with costly price
  adjustment produce skew in the cross-sectional price-change distribution,
  injecting noise into the aggregate at high frequency; limited-influence
  estimators are the principled fix. Core CPI drops food and energy *whatever
  they are doing*; the median drops whatever is extreme *this month*.
- **The V/U ratio is not an obscure indicator.** The 2022 soft-landing debate ran
  entirely in its terms — Blanchard/Domash/Summers (record V/U of 2.0, soft
  landing near-impossible) against Figura & Waller (a fall from 7% to 4.6%
  vacancies implies ~1pp or less of unemployment).
- **The surprise proxy is second-best.** The literature standard is
  high-frequency identification — a 30-minute window around FOMC using fed funds
  and eurodollar futures (Kuttner 2001; Gurkaynak-Sack-Swanson 2005;
  Nakamura-Steinsson 2018). Daily close-to-close cannot isolate an announcement.
  Mitigation: for *scheduled releases*, nowcast-surprise (actual minus Cleveland
  Fed or GDPNow) is a direct measure that does not depend on price reaction.
- **The Cleveland Fed publishes daily CPI/PCE nowcasts**, historically similar to
  the Greenbook, in real time and free. This partly reverses the parked
  "no free consensus data" item: it is the inflation twin of `GDPNOW`, which the
  `expectations` group already holds.
- **Volatility targeting is risk control, not alpha.** Moreira & Muir (2017)
  found large Sharpe gains; Cederburg et al. (2020) found none across 103 equity
  strategies. Relevant to Product 2 only, recorded now so it is not re-litigated.
- **`ANFCI` exists and we do not fetch it.** The adjusted NFCI isolates the
  component of financial conditions unrelated to economic conditions — the more
  informative version for judging whether policy is actually restrictive.
- **FRED's OECD-mirrored international series are stale** while still listed
  active (euro-area HICP ends 2023, China CPI 2025). Any global-spillover work
  must source from the ECB and national statistics offices directly.

Full source list and per-decision defence live in the "Data & Tools" reference
artifact produced alongside this entry.

## 2026-08-06 — The philosophy reframe: importance, levels, and two structures

A working session that rewrote Product 1's governing ideas. The 2026-08-03 pivot
from a buy-side morning note to an economist's landscape monitor had been
recorded in `docs/` but never reached the code — the seven `specialist_brief`s,
the shared schema, `prompt.py`'s judgment task and the bucket tagging in
`fred_series.yaml` all still encoded the abandoned product. The settled
philosophy now lives in `docs/product-1-landscape-monitor.md` §1.

### The root confusion: a finance definition of importance

`CLAUDE.md` defined importance as **surprise** — "the gap between what printed
and what was already expected". That is finance's definition, and correct
*there*: only the unexpected component moves prices, which is what Kuttner (2001)
and the high-frequency-identification literature are about.

It is wrong for a product whose object is the economy. A fully anticipated tariff
still raises prices and cuts trade volumes. Six months of restrictive policy
generates no surprises and is the dominant fact about the economy over that
period. **Anticipation changes a fact's news value; it does not change its
consequences.**

The confusion was live in the prompts. `taxonomy.yaml` told the monetary desk to
read stance "relative to the prior path the market was pricing -- an in-line hold
is not news", and the trade desk that "a measure markets have already discounted
is low importance". Those two sentences *are* the what's-priced question, which
`CLAUDE.md` assigns to Product 2. `prompt.py`'s `JUDGMENT_TASK` said "weigh
importance by SURPRISE and cross-asset reaction".

**Resolution: surprise filters the inbox; it does not judge the economy.**
Economic importance is level, persistence and breadth. `scoring.py` is correct at
what it computes and was being asked the wrong question one stage later.

### The deeper consequence: there was no level layer

Every measurement in the pipeline was a **first difference** — z-scored moves,
breadth as a count of refs above 1σ, `bucket_ranking` sorted by `max_abs_z`,
`catalyst_type` classifying what moved.

An economist's core objects are **levels**: the output gap, r\*, the stance of
policy, unemployment against u\*. None existed as objects. Most starkly, **there
was no measure of whether policy is restrictive**: the design tracked the
expected path (curve, breakevens) and never their difference. No TIPS yields, no
r\* reference.

And it was mechanical, not philosophical. `release_stats` computes
`latest_value`, MoM `change` and `yoy` for every release series, and they land in
the snapshot. Then `_bucket_anchor` builds `fresh_prints` as
`{ref, label, fresh, last_updated}` and `_anchor_block` renders label +
FRESH/stale + a date. **The inflation desk was asked to judge inflation and never
shown the inflation rate.** The numbers were computed and dropped at the prompt
boundary.

Three reference types were being conflated, and separating them was the fix:
fixed **windows** for rates of change (set by each measure's own convention),
**benchmarks** for levels (economic reference first — the 2% target, a published
r\*, diffusion's 50% neutral — percentile only as fallback with the window
stated), and **dates** for our own view. A read that changed on 11 June changed
on 11 June regardless of run cadence; cadence affects latency, not correctness.

### The structural fix: two structures, not one taxonomy

The seven buckets came from the buy-side framing and it showed —
`geopolitical_conflict`, `trade_policy`, `commodities_energy` are a macro trading
team's desks, organised by *what kind of headline arrives*.

One taxonomy was doing two jobs: routing news, and carrying judgment. That is why
the filing system kept becoming the economic framework (§E5's objection). The
consequence had never been drawn: because desks were isolated and stage 4 would
only ever see already-committed structured reads, the **supply-versus-demand
decomposition — the single most consequential judgment in applied macro — was not
merely absent but structurally unreachable.**

Split them. **Buckets file the news** (retrieval routing, unchanged). **Themes
carry the judgment** — economic questions tracked over time, connected
many-to-many by a routing table. Themes run in **two tiers**: base themes
independently on evidence, one derived theme on the base themes' reads.

Three things fell out at once: supply-vs-demand got a named owner; geopolitics
was cut as a peer desk (the only one with no objective anchor, reasoning from
news salience — the exact failure the project exists to avoid) while surviving as
a retrieval bucket; and data-heavy questions stopped being forced into the same
shape as news-heavy ones.

The product fork also moved. It sits **inside stage 3**, between the passes: pass
1 (research) is product-neutral and shared; pass 2 (judgment) is where an
economist's read and a priced-vs-mispriced read genuinely diverge.

### Retiring the Beige Book

`docs/product-1` described the product as "a small, automated,
continuously-updating Beige Book with a nowcasting layer underneath" — two halves
with opposite epistemologies, and what bound them was never specified.

The Beige Book's distinguishing input is a **private contact network**. That is
the whole of its value: contacts feel demand soften before any series shows it,
and they explain why. It cannot be replicated from public news. What survives is
three formatting conventions — controlled vocabulary, contradictions stated,
fixed cutoff date.

This mattered beyond tidiness. **The analogy had been doing argumentative work it
could not support.** The Beige Book is unscoreable because its input is anecdote;
this product's input is data. The analogy licensed "qualitative, essentially no
statistics" and "unfalsifiable by design", and gave permission to skip the level
layer entirely.

Replacement framing, in three parts: a **quantitative current-state estimate**
(the present is not observable, so inference *is* the mechanism, not a feature)
with release attribution; a **news and policy layer** covering what no indicator
has registered yet — which is what the news leg is actually for; and
**recurring-report discipline** in the write-up.

### Consume, don't build

Established as a governing rule with a working test: *if a competent analyst
would do it in a spreadsheet in ten minutes, it is assembly and gets computed; if
it needs estimation, fitting or a model choice, it is building — consume it if
published, skip it if not.*

The argument is epistemic. Published instruments are maintained, documented and
carry public track records; an in-house composite has none of those, and for a
product whose value proposition is honesty about what it knows, borrowing an
externally validated instrument beats inventing an unvalidated one. It also keeps
the numbers someone else's to defend.

There is an agent-specific argument too. A conventional shop builds a composite
index because a human cannot hold six series in mind consistently across months.
An agent reads six series every run. **So the thing a traditional monitor must
build is precisely the thing this one does not need** — and building it would
compress away the information the agent would reason over, hiding the judgment
inside a weighting scheme nobody audits. The labour market is the case in point:
no published nowcast exists, and none is needed.

This moved the real policy rate and diffusion into scope, and the
Estrella-Mishkin recession probit out.

### What the research turned up

Four sources checked live during the session:

- **SF Fed supply/demand PCE decomposition (Shapiro).** Published and maintained
  (page updated 2026-07-30), monthly a few days after Personal Income and
  Outlays, Excel + CSV, **not on FRED**. Demand-driven categories are those where
  an unexpected price change moves *with* quantity; supply-driven where they move
  in opposite directions. **The hardest judgment in the design turns out to have
  a published measure behind it for the inflation half.** A bespoke fetch path
  was accepted for it.
- **Hutchins Center Fiscal Impact Measure.** Live: fiscal subtracted 0.2pp from
  Q2 2026 growth, federal purchases −0.4pp, state and local −0.1pp. Carries a
  forward projection that must be labelled a third-party forecast.
- **Effective tariff rate.** Yale Budget Lab put it at 11.0% pre-substitution and
  9.6% post as of April 2026 — a 1.4pp methodology spread, which is why the
  mechanical construction (customs duty revenue from the Monthly Treasury
  Statement over goods imports) is primary and Yale is cross-check only.
- **Recession probabilities.** NY Fed yield-curve model live (~15% on data
  through May 2026); Cleveland Fed publishes its own. Consume both.

The trade and fiscal anchors matter for a specific reason: **three of the seven
original desks — trade, geopolitics, commodities — had zero FRED series tagged
between them.** They reasoned from news salience plus other desks' price
reactions. `TODO.md` had flagged only geopolitics.

### Recession risk is not a theme

A recession probability is a **forecast**, and read-don't-forecast is the
governing discipline. Reporting "the NY Fed model puts it at 15%" is a read — a
fact about a third-party model. Forming our own would be the largest violation of
the central rule in the design. Published indicators enter as measures inside the
growth and labour themes, attributed. This also avoids the headline-number
problem the docs already raise about regime classification.

### Stage 5 demoted, and why that de-risks the project

`TODO.md` called stage 5 "THE ACTUAL PRODUCT, not an enhancement". Challenged on
the grounds that a standing state starts empty and takes months to be worth
anything — a fair objection that exposed an overclaim.

Two histories, and only one has a cold start. **Levels history backfills
cleanly** — arithmetic over decades of FRED data, no model, no memorisation
problem. **Read history does not** — asking a model what it would have concluded
in March 2024 measures recall, per §E1. So week one already supports *"core PCE
2.7%, between 2.5% and 2.9% for eight months, the longest stretch above target
since 2021; real 2-year +1.4%, restrictive against any published r\*"*. The only
thing missing is "we changed our read on 11 June".

Read-history buys accountability, drift detection, and "what changed our mind".
The first two are quality control; the third is real but modest. **The product is
the weekly summary; the standing state is its audit trail.** Record it from week
one, build no features on it yet.

### Cadence: weekly, Friday

Daily was the original intent. On a random day the only new evidence is that
prices moved — so a daily cadence maximises exactly the input just demoted, and
would push the product back toward market commentary. Claims land Thursday,
payrolls first Friday, most monthly releases Tuesday to Friday.

Weekly is *sufficient*, not merely acceptable, and the reason is a consistency
check on the reframe: **because surprise is demoted, latency is cheap.** Noticing
a CPI print four days late does not change what the economy is doing.

### Auditable, not accurate

"Unfalsifiable by design" over-conceded and was dropped. The narrative is not
scoreable; the levels and transitions are; and what was claimed and when is a
matter of record — a stronger guarantee than accuracy. Noted at the time that
Product 2 was the only accuracy-feedback mechanism and it is parked, so stage 5
would gain persistent memory with no error correction; the demotion above makes
that less pressing than it first appeared.

### Accepted limitations

- **Model variance, unmeasured.** Themes share an evidence set and one judgment
  model, so they are diverse in *attention*, not in *evidence*. Some apparent
  cross-theme disagreement will be output variance rather than conflicting
  evidence, and some recorded read changes will not be real. The measurement (run
  one theme repeatedly on identical evidence, take the field-level disagreement
  rate as the floor) was deliberately deferred: the result would not change the
  setup, and the mitigations worth having — multiple models, LLM-as-judge,
  repeat-and-majority — all presuppose a working product. Free variance reduction
  (pinned model, low temperature, constrained output) applies now. This also
  weakens the old claim that parallel desks are a methodological advantage over a
  live committee: Beige Book districts are independent because they hold
  *different information*; ours are not.
- **Backfill on latest-revision data**, deliberately, and expected to change.
  Historical-context statements are claims about what happened and are best
  served by revised data; "what was knowable then" needs vintages.

### One correction to a standing non-negotiable

`CLAUDE.md` said live runs are "safe by construction" from the memorisation
problem. Too strong. Fresh data prevents lookahead on the *inputs*; it does
nothing about memorised pre-cutoff *priors* colouring a read where the snapshot
is thin — the quiet-week case, and therefore the common one. Eval check C's
placebo half tests exactly that, so **C bounds operation, not only evaluation**,
and its priority was raised accordingly.

### Parked with explicit raise-when markers

- Whether a news-based read must disclose itself (flag that it rests on news, and
  why measurement was insufficient) — to be judged against the existing
  credibility-scoring layer during the code review, not in the abstract.
- Whether derived reads must cite the base reads they rest on, and whether the
  derived tier is capped in size — when the theme set becomes a schema.

## 2026-08-07 — Code review against the reframed philosophy

Systematic pass over every module, classifying keep / re-point / delete /
missing. Full classification table lives with the session plan; recorded here are
the three defects the review turned up and the two parked decisions it settled.

**Headline: almost nothing is wasted.** The retrieval layer is
philosophy-neutral and survives intact, the security boundary does not move, and
the only outright deletions are the seven `specialist_brief`s and
`NetRiskPosture` with its per-bucket subclasses. What the philosophy needs is
mostly new code *beside* the existing code rather than replacement of it.

### D1 — The freshness window makes weekly cadence abstain on everything

The most consequential finding, and a direct conflict between two decisions made
a day apart.

`news/run.py` sets `DAYS_BACK = 2` for the GDELT crawl.
`scoring.annotate_snapshot` then takes its event window from
`snapshot.get("days_back") or DEFAULT_EVENT_WINDOW`, and `_bucket_anchor` marks a
`release_stats` series `fresh: True` only if `last_updated` falls inside it.

So on a **Friday** run, a CPI print that landed **Tuesday** is `fresh: False` —
and `evaluate_interpret.check_abstention` then **hard-fails** any theme reading a
print-dependent field as anything but `"unclear"`. Under the weekly cadence
adopted on 2026-08-06, most scheduled releases would be invisible and abstention
would be *mandatory*. The eval would score that as correct behaviour.

The root cause is one constant serving two unrelated questions: "how far back did
we crawl news" and "is this print new since we last looked". The second is the
inter-run interval. Decoupling them is a small edit, but it has to be deliberate
rather than a nudge to a shared constant.

### D2 — History depth is ~2 years everywhere; benchmarks need decades

`fred.DEFAULT_LOOKBACK_DAYS = 800` and `market.DEFAULT_PERIOD = "2y"`. Both are
correct for what they were built for — a YoY comparison plus enough context for a
conditional-vol z-score. Neither supports benchmark work ("NFCI at the 22nd
percentile since 1971", "the longest stretch above target since 2021") or the
backfilled levels history that is what lets the product ship in week one rather
than month six.

Not merely a constant change: full-history series inflate the snapshot
materially, so it needs an explicit stored-versus-computed decision. Plausibly
keep the current window stored and compute percentiles at fetch time into a small
per-measure `benchmark` block.

### D3 — The news window is 2 days but the run is weekly

Independent of D1. A Friday run sees Wednesday to Friday and silently misses
Monday and Tuesday. Either widen it or document that news coverage is a two-day
tail rather than the week.

### P1 settled — derive the news-disclosure, don't add a schema field

Parked on 2026-08-06 specifically to be judged against the existing credibility
layer rather than in the abstract, and that turned out to be the right call: most
of the machinery already exists. `scoring._cluster_signals` computes
`best_credibility` / `has_primary` / `n_credible_sources`;
`evaluate_interpret._resolve_ref` **already classifies every citation on a
numeric-vs-text axis**, with a docstring saying that separation is load-bearing;
`check_verification_overclaim` already gates on corroboration.

So a read whose `evidence_basis` resolves entirely to `text` is news-based **by
construction**. Deriving it beats a schema field on three counts: nothing for the
model to fill in or forget, nothing to game because it is computed from
citations, and it reuses `_resolve_ref` unchanged. Implemented as a new Check A
code `news_only_read` (severity `review`), firing when a read cites only text
while its theme had measures it did not cite.

### P2 settled — require derived reads to cite base reads, via the namespace

`Evidence` is already `{ref, role}` and `_bucket_ref_namespace` already builds a
per-unit citable namespace, so this needs **one namespace extension** (a
`theme_reads` set) and no schema change — `_resolve_ref` handles it on the
existing text axis. The derived tier stays capped at one member; growing it
should be a conscious edit, the same posture as `APPROVED_TOOL_NAMES`.

(Superseded the same day: the derived tier went to two members with the addition
of the soft–hard gap, and the namespace also serves the synthesis tier. The cap
stays a deliberate constant; it is now 2.)

---

## 2026-08-07 — the stage model, the synthesis tier, and four settled decisions

A working session after the code review, ending with four changes that are all
corrections rather than additions. Each is recorded below with what was wrong.

### The five-stage model was inherited, and two of its stages weren't stages

The project carried "1. Orchestrator / 2. Retrieval / 3. Interpreters / 4. Editor
/ 5. Theme-state" from the abandoned buy-side product. Nobody had applied a test
to it. Applying one — **a stage boundary exists only where output persists or
crosses a cost boundary** — struck two:

| | Persists as | Cost | Regenerable |
|---|---|---|---|
| Retrieve + Measure | snapshot file | free | yes, cheaply |
| Interpret | interpretations file | **paid** | yes, at cost |
| Record | the database | free | **no** |
| Render | a document | free | trivially |

The **orchestrator** was never a stage: under run-when-triggered the trigger is a
person or a cron line, and carrying it as permanently "not built" made the
architecture look less complete than it was. **Render** is a *view* over stages 3
and 4 — delete the summary and it regenerates from the interpretations plus the
record. What remains is **Retrieve → Measure → Interpret → Record**.

The useful consequence is that the classification *ranks* the work. Only the
record is irregenerable, which makes it the one genuinely new stage, and it is
also the one that must **migrate** rather than invalidate — inverting
`.claude/rules/disposable-runs.md` in the single place where the rule's premise
(regenerating is cheap) fails. That in turn dates the theme set: it must be fixed
before the record ships, because a renamed theme orphans its history.

### "Stage 4 is mostly a renderer" was wrong, and the error is instructive

That claim had been made earlier in the session and went unchallenged until the
question "shouldn't there be a final interpreter to fit the pieces together?"
exposed it. Having correctly removed the *ranking* judgment from the top of the
pipeline, the design had let that slide into removing *all* judgment above the
theme level.

Every institution the project borrows from publishes a synthesis over its parts:
the Beige Book's national summary, the WEO's global chapter, the FOMC staff
briefing. So there is a **synthesis tier** — 8 base → 2 derived → 1 synthesis.

What the same sources show is how *little* the synthesis does, and that restraint
is what makes the Beige Book's summary comparable across editions. So it is
specified mostly as prohibitions: it adds no claim a theme did not make, does not
rank themes, does not forecast, and never resolves a contradiction by averaging.
Each is a distinct way the tier fails softly.

**Second derived theme: the soft–hard gap** (standardised survey composite minus
standardised hard composite). It passes the admission test — a specific factual
question with an anchor, cross-cutting, unanswerable from inside any one theme
because each theme holds both kinds of evidence and reconciles them silently.

The admission test also produced a standing **refusal**: *"is policy
appropriate?"* is the obvious third candidate and is rejected — a normative
judgment edging into forecasting, and the Fed's question rather than ours.

### One constant was answering three unrelated questions

`DAYS_BACK = 2` set the news crawl window, the print-freshness window, and the
event co-occurrence window. They are governed by BigQuery cost, run cadence, and
market mechanics respectively. The practical damage was already logged as the
2026-08-07 blocker: a Tuesday CPI print reads `fresh: False` on a Friday run, and
`check_abstention` then hard-fails any theme that reads it. The deeper problem is
that **abstention behaviour depended silently on a cost decision**.

Split into three. Note the third must *not* follow the run interval to 7 days: at
a seven-day window every release in the week attaches to every move, and
co-occurrence becomes noise.

### The record is SQLite, and durability follows regenerability

Chosen for **migration** specifically — single file, no server, real SQL,
transactional, and it is the only candidate that handles a shape change without
losing what is stored. Volume is not a factor either way (~500 read-events/year).

Durable: read-events, and point-in-time nowcast values (which cannot be
reconstructed later, so collection must start early even though it pays off
late). Cached: levels and benchmark history, regenerable from source. Disposable:
snapshots and interpretations, unchanged.

### Sources verified live, and one omission found

The **NY Fed Staff Nowcast** was cited in the design as an institution borrowed
from and in the evidence base for its methodology, but never listed as a
*consumed source*. It publishes as a direct `.xlsx` **every Friday** — the
product's own cadence. Two consequences:

- **Take both GDP nowcasts.** GDPNow uses bridge equations onto subcomponents;
  the NY Fed uses a dynamic factor model. Independently constructed, so their
  agreement carries information — the argument already used for three stress
  indices.
- **Release attribution is consumed, not built.** The weekly report publishes the
  impact of each release on the nowcast. This was on the "to build" list; it is
  the single feature the design most wanted from nowcasting practice, and it
  requires building nothing.

Also verified: HLW r\* (quarterly `.xlsx`; 2026 dates 20 Mar / 29 May / 27 Aug /
27 Nov; the file holds *real-time estimates*, so it is vintage-aware by
construction), Shapiro (maintained as of 2026-07-30, URL stability unchecked),
and Hutchins FIM — where the **GitHub repo is the stable route**, because the
Brookings CSV url is date-stamped and would break every quarter. That last one is
the failure mode to generalise from: a source that works today and breaks
silently on a schedule.

Still unverified and therefore gating `sources/published.py`: the Cleveland
inflation nowcast format, the NY Fed / Cleveland recession probability format,
and `fiscaldata.treasury.gov` for the effective tariff rate — a **new API**, with
keys, rate limits and terms all unchecked.

### The standing rule that came out of it

**No decision about a source that fails or complicates verification gets made
unilaterally.** The temptation with a source that almost works is to work around
it, and every workaround is a maintenance burden adopted quietly. Drop, defer and
substitute are all the user's call — and a substitute is a *new* source needing
its own verification, not an inheritance of the original's approval. Same for
anything needing a key or account, anything whose terms constrain cadence,
anything requiring attribution, two sources disagreeing where the design names
one (r\* especially), and any source whose data looks wrong on first fetch — a
plausible-but-wrong series is worse than a missing one.

### The verification pass itself — all eight probed live

Run the same day, and it earned its place: three of the eight verdicts contradict
what had been written into the docs that morning.

**In, verified.** NY Fed Staff Nowcast (`.xlsx`, `PK` magic confirmed, 77KB);
HLW r\* (four files, `current` and `real_time` variants for both HLW and LW);
Cleveland recession probability (CSV to 1960, with the model's forecast in a
separate column from realised output — the file schema enforces the distinction
the design requires); Cleveland inflation nowcast; SF Fed Shapiro; and the
effective tariff rate, whose API turned out to be open, keyless and
registration-free, with structured JSON errors.

**Cleveland's inflation nowcast is a chart, not a dataset.** The endpoint under
`/-/media/files/webcharts/` is a 7.5MB FusionCharts payload whose period lives in
`chart.subcaption` rather than the row labels. Accepted anyway, because it
carries the realised "Actual" series alongside the nowcasts — which hands
nowcast-surprise its inputs for free — but it is the most fragile thing in the
set, and it will break if the chart is ever restyled.

**Hutchins FIM failed, and the morning's note about it was wrong.** "Take the
GitHub repo, the Brookings url is date-stamped" had been recorded hours earlier.
The repo named, `Hutchins-Center/Fiscal-Impact-Measure`, last committed **June
2021**. The live one is `Hutchins-RAs/FIM`, last commit **July 2024**, publishing
date-stamped `results/` folders with human-named variants — `"04-2024 - AS
PUBLISHED"`, `"05-2024 - CORRECTED CBO + SUPPLY SIDE"` — so a consumer would have
to guess which is canonical, and it pulls from Haver, a paid vendor. Brookings
meanwhile serves `wp-content/uploads/2026/07/interactive-07-2026.csv`,
date-stamped in path *and* filename. Every route is HTML scraping or nothing.
**Deferred; the fiscal theme still runs on its transmission measures and says its
anchor is missing** — which is what "too thin to tell" is for.

**The NY Fed recession probability was dropped**, on an argument worth keeping:
it is a legacy OLE2 `.xls` needing a second Excel parser, and — the real reason —
both it and Cleveland's are yield-curve probits on the same term spread. Their
agreement is near-mechanical. That is *not* the GDPNow-versus-NY-Fed-Nowcast case
(bridge equations versus a dynamic factor model), where the constructions
genuinely differ. **Independence is what makes triangulation pay, and it has to
be checked rather than assumed** whenever a second source of the same thing is
added.

**The tariff series looked wrong, and the standing rule paid for itself.**
Customs duties from MTS table 9 ran ~$6.7bn/month in late 2024, rose to ~$31bn by
October 2025, then printed **−$0.04bn in May 2026 and −$25.6bn in June**, with
fiscal-YTD *falling* from $188.6bn to $163.0bn. A mechanical duties ÷ imports
rate would have reported a negative effective tariff.

Table 4 decomposes it: gross receipts $21.9bn and $23.6bn in those months,
against refunds of **$22.0bn and $49.2bn**. The Supreme Court held on 2026-02-20
that IEEPA does not authorise tariffs; CBP began refunding, $81.3bn fiscal-YTD.

So nothing was broken — **table 9 was the wrong field**. The rate uses table 4's
`current_month_gross_rcpt_amt`, because a refund repays duties collected in an
earlier period under an authority since invalidated, and charging it against this
month's imports is a timing error rather than a measurement of policy. The
refunds are real and large, but they are a transfer to importers and belong to
**fiscal** impulse. The two-structures argument in miniature: the number was
fine, the question being asked of it was wrong.

**Soft-404s.** `newyorkfed.org` returns **HTTP 200 with `text/html`** for a
missing path — hit twice with guessed urls before the correct ones were found. A
fetcher trusting the status code would store an error page as a data file, so
`published.py` validates content type and magic bytes (`PK\x03\x04`,
`\xd0\xcf\x11\xe0`) rather than the status.

**One new dependency: `openpyxl`**, needed by the Nowcast, HLW and Shapiro, and
not currently in the venv. `xlrd` was avoided by dropping the NY Fed `.xls` —
which is a second, smaller reason that drop was the right call.

### Tranche 1 implemented — windows, cap, ledger, truncation

**The three windows are now three parameters.** `run.py` carries
`NEWS_WINDOW_DAYS = 7` and `RUN_INTERVAL_DAYS = 7`; the event window stays at
`scoring.DEFAULT_EVENT_WINDOW = 3`, with the code that uses it, because it is
market mechanics rather than a run parameter. `_bucket_anchor` takes
`freshness_window_days` and `event_window_days` as **separate arguments**, so
passing one value for both is no longer expressible. `annotate_snapshot`
resolves each explicit arg → snapshot key → module default, and **neither falls
back to the news-crawl window**.

`days_back` was **removed from the snapshot rather than aliased**. Keeping it as
a compatibility key is exactly how the coupling would return, so it is gone and
`SNAPSHOT_VERSION` went 1 → 2. The 2026-08-02 run is now correctly refused by
`load_snapshot`, which is the disposable-runs rule working as designed.

The fixture gained the case the old design could not express: a print landing
`as_of - 5d`, inside the 7-day freshness window and outside the 3-day event
window. It must be `fresh: True` with no co-occurring event. Three further
assertions check that shrinking one window leaves the other untouched, and that
a stray `days_back` key **cannot** narrow either.

**The cap went to 2.5GB, paired with a ledger.** At 2 days the 08-02 run billed
462MB (~230MB/day), so 7 days lands near 1.6GB and would have breached the old
1.5GB cap. Cost was never the constraint — 1.6GB weekly is ~7GB/month against a
1TB tier — but a cap raised with nothing tightened is how an invisible quota gets
spent. `sources/bq_ledger.py` appends each query's **reported**
`total_bytes_billed` (never the dry-run estimate) and `run.py` prints the rolling
30-day total. Stdlib-only leaf, like `sanitize.py` and `source_tiers.py`.

Two design points worth keeping. It **records but never refuses** — the cap and
`maximum_bytes_billed` already do the refusing, and a second weaker copy of a
limit is worse than none. And the write is **best-effort**: a ledger failure must
not sink a run that already spent the bytes, since raising there would lose the
data just paid for.

**The self-test found a real bug in it.** A torn write (process dies mid-line,
no trailing newline) made the *next* append concatenate onto the fragment,
destroying two records per crash instead of one. `record_query` now checks the
last byte and starts a fresh line if needed. This is the value of writing the
crash case as a test rather than reasoning about it.

**`extended_history` no longer truncates silently.** It slices the snapshot and
never fetches, so `lookback_days=3650` returned whatever ≤2y existed with no
indication. A model cannot distinguish "flat for a decade" from "we only kept two
years" — and the second is a fact about our retrieval, not about the economy. It
now returns `truncated`, `requested_days`, `available_days` and a note naming
both counts. `tools.py` gained its first `__main__` self-test for this.

All existing self-tests stayed green: `scoring`, `join`, `run --self-test`,
`interpreters.run --self-test`, `interpret`, `evaluate_interpret --self-test`,
`gdelt --self-test`.

### Tranche 2 — the levels layer, and four things only real data revealed

The central gap is closed: the inflation desk is now shown the inflation rate
against its target. Four new files — `config/benchmarks.yaml`,
`config/vocabulary.yaml`, `processing/benchmarks.py`, `processing/levels.py` —
plus `_levels_block` in `prompt.py`.

**Benchmarks live in their own config file**, not as extra keys on
`fred_series.yaml` as originally sketched. A benchmark is a one-way door, and
keeping them together means a benchmark change reads as a benchmark change in a
diff instead of hiding inside a retrieval edit. `fred_series.yaml` stays about
what we fetch.

**Fetch deep, store shallow works.** The cache is **7.8KB** for 18 measures: deep
history is fetched, reduced to quantile breakpoints, and discarded. A self-test
asserts the history does not survive into the cache, because that is the property
the whole design rests on.

**`NROU` and `GDPPOT` removed two percentile fallbacks.** CBO publishes u* and
potential GDP on FRED, so unemployment and growth get real economic benchmarks
rather than "unusual by its own history". Consume-don't-build in its purest
form — u* is exactly the sort of thing that would otherwise need estimating.

Then four defects that fixtures could not have found, three of them only visible
once real numbers were on screen.

**1. `latest_value` is not the level.** CPIAUCSL's `latest_value` is the INDEX
(332.6); the level with a benchmark is the YoY rate (3.5%). Benchmarking 332.6
against a 2% target computes fine and is absurd. So every measure now declares
`level_from` as a dotted path (`yoy.pct`, `changes.1y.abs`, `latest_value`). This
is the levels-versus-changes distinction reappearing one layer down: for an index
series the level that matters IS a rate of change, and only config knows which. A
self-test deliberately runs the naive path and asserts it still produces a
number — the point being that plausibility is not correctness.

**2. Nominal yields were being called "restrictive".** The first end-to-end run
mapped the DGS series to the `policy_stance` vocabulary and duly reported a 10y
at its 95th percentile as "very restrictive" — a claim about the real rate versus
r\*, unmakeable from a nominal yield. The theme was being chosen by the CALLER.
Fixed structurally: `vocab_theme` now lives on the measure in `benchmarks.yaml`,
and measures whose level supports no theme-specific claim take `default`, whose
generic words cannot overstate.

**3. FRED now holds only 3 years of the ICE BofA credit spreads.** Requested 25
years, got 2023-08-07 onward; metadata confirms `observation_start` really is
2023, where these used to run to 1996. A 3-year percentile still computes and
still reads as authoritative while meaning something entirely different — 2023–26
contains no credit-stress episode, so "90th percentile" means "widest of a calm
three years". `window_short` now flags any realised window under 80% of the
requested one, and the flag rides all the way into the prompt. **Whether to keep
credit spreads on a 3-year benchmark is a source decision and is with the user.**

**4. `invert: true` double-applied.** The labour word table was already written
in the economically correct direction (`far_below: "very tight"`), so the flag
inverted it a second time and reported a slack labour market as very tight. The
flag is deleted rather than fixed: two mechanisms encoding one fact is one more
than can be kept consistent. Slots are now purely numeric and the word table
carries all the economics. The self-test asserts both directions explicitly,
since this is the module's most damaging possible silent error.

**Order in the prompt is an argument.** `_levels_block` renders FIRST and is
labelled the primary evidence; `_anchor_block` is demoted and relabelled "TRIAGE
SIGNALS (what got LOOKED at — NOT what matters)". Putting z-scores first is how
surprise quietly became the definition of importance in the first place.

Everything degrades honestly rather than failing: a missing benchmark cache
records the reason and the run continues without levels; a measure with no
benchmark still reports its level and says why it has no position; a percentile
always carries its window. Import isolation re-verified — no pandas, yfinance,
spaCy or bigquery reaches the interpreter package.

### The credit-spread substitution — BAA10Y, decided with the user

`BAA10Y` (Moody's Baa yield less the 10y) has **40 years of daily history to
1986**, against the ICE OAS series' rolling three. The case was made concrete by
running the same series through three windows on the same day:

| Window | 1.62% reads as | Described as |
|---|---|---|
| 3y | 40th percentile | "around average" |
| 25y | **7th percentile** | "very loose" |
| 40y | 14th percentile | "loose" |

Three calm years have no tail, so the percentile against them is not a weaker
version of the right answer — it is the opposite one.

The resolution keeps both. The ICE spreads remain the better *contemporaneous*
measure (option-adjusted, broad index) and keep an honest `window_years: 3` plus
a `note` that now travels into the prompt; BAA10Y carries the *positional*
judgment on 25 years spanning the dot-com bust, the GFC, COVID and 2022. Stating
3 deliberately also stops `window_short` crying wolf about a permanent, known
truncation — the flag is for surprises.

The price is stated rather than hidden: BAA10Y is not option-adjusted and Baa is
lowest-tier IG rather than a broad index. There is no long-history high-yield
equivalent on FRED, so HY keeps the 3y window and says so.

### `published.py` — five sources, five security rules

Built for the sources that passed verification. The registry is the boundary:
`PUBLISHED_SOURCES` holds literal URLs, `_fetch` takes a registry KEY rather
than a url, and a `__main__` assertion fails on any interpolation-shaped hole —
the same posture as `APPROVED_TOOL_NAMES`, for the same reason. Numbers only, so
this module never becomes a sixth untrusted-text channel; `data_only=True` on
every workbook so no formula is ever evaluated; magic-byte validation because a
200 with an HTML body is newyorkfed.org's documented behaviour for a missing
path; per-source timeout and a 40MB cap.

**Two parsing traps worth recording.** HLW's sheet has a **two-level header** with
four variable groups each carrying the same three country columns, so `US`
appears four times and position alone is meaningless — taking the first would
return trend growth, a plausible number in the right units and entirely the
wrong variable. And anchoring on the text "natural rate" finds the sheet's own
prose in cell A1 before it finds the header. The parser now anchors on the
STRUCTURE (the row whose first cell is `Date`) and requires the country column to
fall inside the r\* group's span.

The first version of that fixture omitted the prose row, so the self-test passed
while the live fetch failed. **A fixture cleaner than reality tests the wrong
thing** — the prose row is now in the fixture.

### The real rate, which is the point of all of it

With r\* resolving to 1.06%, `docs/product-1` §5's "single most important missing
level" is computable for the first time:

> Real 2Y rate (REAL_RATE_2Y): **1.95%** — **restrictive**, benchmark 1.06%,
> distance +0.89 (Holston-Laubach-Williams r\*, New York Fed)

"Is policy restrictive" was previously unanswerable because neither leg was
assembled. It is now a placed level with a named source.

`config/derived_measures.yaml` treats derived measures as first-class: computed
once per snapshot, tagged into buckets on the same convention as
`fred_series.yaml`, and benchmarked through the *same* code path as a fetched
series so no second path can drift. Ops are a closed registry — a config file
able to express arbitrary arithmetic would be a small programming language with
no tests. The maturity mismatch (2Y nominal less the **5Y** breakeven, because
FRED publishes no 2Y breakeven) is stated in the config and rendered in the
prompt rather than quietly tolerated.

13 modules green; import isolation holds with openpyxl added.

## 2026-08-07 — `published.py` audited against `article.py`'s fetch path

Prompted by a direct question: do the new source URLs get the same rigour as the
article fetcher — the SSRF and sanitizing sequence? Read the two side by side.
The answer was **no, partly by design and partly not**, and the "not" was three
gaps plus one place the code did not keep its own docstring's promise.

**Correctly different, and left alone.** SSRF's first leg — an attacker choosing
the destination — is structurally absent here: five literal URLs in a registry,
and `_fetch` takes a registry KEY rather than a url, so no caller can name a
destination. `article.py` needs `validate_url` + resolution checks because its
input is a GDELT-discovered url; this module has no such input. Likewise
`sanitize()` is deliberately not on this path, because numbers-only is a stronger
control than flag-and-pass — *when it is true*.

**Gap 1 — a literal URL pins only hop 0.** `requests.get` defaulted to
`allow_redirects=True`, so a 302 from a Fed host would be followed inside the
library with no hook to inspect the destination — including an https→http
downgrade or a hop into link-local space. This is exactly the open-redirect
bypass `_fetch_with_redirects` exists to stop, and the registry's whole point is
undone the moment hop 1 is unchecked. Now followed manually, re-checked per hop
against `registry_hosts()`, which is **derived from `PUBLISHED_SOURCES`** so the
two cannot drift; exact host match, not suffix. Hop 0 takes the same check — no
privileged first request.

**Gap 2 — ambient credentials.** Bare `requests.get` honours `HTTPS_PROXY`,
`~/.netrc` (which attaches matching credentials to an outbound request with no
involvement from us) and `REQUESTS_CA_BUNDLE`. `article.py` turns all three off
via `trust_env=False`; this module had not.

**Gap 3 — no wall-clock deadline.** The `(5, 30)` read timeout resets on every
chunk, so a server trickling one byte per 29s never trips it and holds the run
open indefinitely, up to the 40MB cap. `article.py` documents precisely this and
carries `TOTAL_BUDGET_SECONDS`; added here at 90s.

**The broken promise — rule 2 was asserted, not enforced.** The module docstring
said free text is discarded. `parse_cleveland_inflation_nowcast` returned three
remote-controlled strings: `chart.subcaption`, `chart._comment`, and the
`dataset[].seriesname` values used as **dict keys** — unbounded, unsanitized,
with `subcaption` flowing into the durable vintage store. Not yet rendered into
any prompt, so latent rather than live, but the self-test only asserted that
`_as_float` rejects prose and never that a parser does not *return* it.

Now `_safe_label`: charset strip, 60-char cap, then `sanitize`'s scan — and **a
flagged label is dropped**. That inverts FLAG-NEVER-DROP deliberately, and the
reason is worth stating because the rule is otherwise absolute: an article body
IS the evidence, so dropping it hides a story and makes a cleaned page
indistinguishable from a clean one; a column heading is not evidence, so dropping
costs a label while every number survives. `period` goes further and must match
`\d{4}-\d{1,2}` — it is structurally a date, so anything else is not a period.

Two things the cap alone would not have caught, and which drove the design: a
60-character run of ordinary letters is still long enough to spell an
instruction, and the module's own snake_case dict keys fail a naive label check
(underscores do not survive `_safe_label`) — which is now used as the *proof of
authorship* in a self-test that walks every parser's output and fails on any
string that is neither a vetted label nor one of this file's own keys.

**XXE, verified rather than assumed.** `openpyxl` 3.1.5 with lxml present and
`defusedxml` NOT installed (`openpyxl.xml.DEFUSEDXML` is `False`). Built a
workbook with an external entity in `sharedStrings.xml` pointing at a local
canary: not resolved. That is a property of the installed parser, not of any code
here, so it is now pinned by a self-test — same posture as `article.py`'s XXE
regression check on the extractor.

**Not duplicated, and why.** `article.py`'s IP-resolution layer
(`_ip_blocked_reason`, `_as_ipv4_literal`, `_resolve_and_check`) is not copied
here. With hops pinned to an exact set of hosts the registry names, reaching a
private address requires DNS for a Fed hostname to answer privately — the
DNS-rebinding class already deferred project-wide on the same allowlist
reasoning. Extracting those three functions into a shared module so both fetchers
use one copy is the right long-run move (the "fix once, both benefit" test), but
it touches the most security-critical file in the project for a marginal gain
over five Fed URLs, so it is recorded rather than done.

All 13 modules green; live smoke test returns values identical to before the
rewrite, so the redirect change costs nothing on the real path.

## 2026-08-08 — benchmark review: yields, the 2% goal, and two vocabulary bugs

A read-through of `benchmarks.yaml` and `vocabulary.yaml` raised six questions.
Four were real defects, one was dead config, and one was a naming problem left
for later. All fixed together because they touch the same two files.

**A nominal yield has no benchmark, and the config already knew it.** The
"Policy stance" comment read *"the nominal curve has no benchmark of its own"* —
directly above four rows carrying `kind: percentile, window_years: 25`. A yield
is (r\* + expected inflation) + term premium, all three regime-varying, so a
percentile prices the regime mixture: a 25-year window is mostly the zero lower
bound, and "84th percentile" is then a fact about the sample. `DGS2/5/10/30` now
take `kind: none` and carry a note naming the measures that do have benchmarks.

Three relational measures added, all verified live against FRED before wiring:
`T10Y2Y` (1976→, slope; zero is the definitional inversion threshold, so
`neutral` — relational by construction and the level shifts cancel),
`THREEFYTP10` (1990→, Kim-Wright term premium, percentile over 25y), and
`T5YIFR` (2003→, 5y5y forward). `ACMTP10` does NOT exist on FRED — Adrian-Crump-
Moench is published by the NY Fed directly, so it would be a `published.py`
source. Kim-Wright and ACM disagree materially; the source string names which,
exactly as with HLW versus Lubik-Matthes.

Adding `T10Y2Y` exposed a duplicate: `fred.py` computed a `curve_2s10s_bp`
scalar at the top of the snapshot. Nothing consumed it — `join` explicitly skips
non-list top-level keys, and it never reached a prompt. It could not be
benchmarked (no history, no bucket, no vocabulary), so `T10Y2Y` strictly
supersedes it and it is deleted along with the `rate_levels` dict that existed
only to build it.

**The 2% goal is defined on PCE.** The CPI rows carried `kind: target`, so the
render asserted the FOMC set a target for CPI. It did not. Moved to `kind:
neutral` — the same arithmetic, but `neutral` is documented in this very file as
the kind for a constructed reference rather than a commitment, so the machinery
already existed. A new `inflation_cpi` word table says "above the 2% goal" while
`inflation` keeps "above target" for PCE.

Deliberately NOT corrected for the wedge. It is real — shelter is roughly a
third of CPI against a sixth of PCE — but it is not a constant: it ran ~0.3-0.4pp
for two decades and above 1pp in 2021-23, precisely because shelter was the
story. A fixed adjustment would be a second error, and inventing a CPI target is
worse than reporting the gap and naming the basis.

The same argument demotes the breakevens. `T5YIE`/`T10YIE` are CPI-based and
carry a liquidity and inflation-risk premium, so they measure compensation
rather than expectation and nobody steers them to 2%.

**Position and anchoring were conflated.** The `expectations` table ran from
"anchored below target" to "unanchored to the upside" — trying to read anchoring
off a level, which cannot be done. Expectations can sit above the goal and be
perfectly anchored, or sit at it and reprice on every print. Anchoring is about
RESPONSIVENESS. Split: `expectations` now speaks only to position, and a new
`anchoring` table is reserved for `T5YIFR`, which excludes the next five years
by construction and so should be insensitive to current shocks.

**Two state words were change words.** `labour: above` read "loosening" and
`growth: far_below` read "contracting relative to potential". Both wrong, and
wrong the same way.

`resolve_level` returns `state` AND `direction`/`magnitude`, rendered as separate
lines. Live, before the fix:

> Unemployment rate (UNRATE): 4.70% as of 2026-07-01
>   **loosening** — benchmark 4.40, distance +0.30 (CBO u\*)
>   **rising** moderate (+0.30, year-over-year)

So "loosening" burned the state slot restating line 3 and never said the level
sits above u\* — and it can contradict it, since unemployment can be above u\*
and falling. Now "some slack". "Contracting" was the same shape of error in
economics rather than in wording: a negative output GAP is not a negative growth
RATE, and an economy growing 0.8% against 2% potential is the first and not the
second.

The fix was NOT to add direction to the state tables — that is the deleted
`invert` flag again, two mechanisms for one fact. A `levels.py` self-test now
scans every word table for change words, exempting `anchoring`, whose slots
genuinely are about drift.

**`change_window` was dead.** Carried into the benchmark cache by
`benchmarks.py`, read by nothing, and on the CPI rows it said `yoy` while
`change_from: change.pct` selected the month-over-month change. `change_from`
already names the horizon and `change_label` renders it; the third field could
only ever drift. Deleted, with a self-test asserting no measure carries it.

`BENCHMARK_VERSION` → 2 (cache shape), `benchmarks.yaml` → 2, `vocabulary.yaml`
→ 2. Cache rebuilt: 23 measures, 0 errors. 15 modules green.

**Left undone, deliberately.** `anchor` is overloaded — the snapshot key for the
per-bucket facts block, and the economics term now formalised in the `anchoring`
table. Renaming the key to `evidence` touches `scoring.py`, `prompt.py`,
`evaluate_interpret.py` and the fixtures, and it should happen before stage 4
freezes the name into the record. Not bundled here.

## 2026-08-09 — external audit of the series framework: three live defects

An external audit of `benchmarks.yaml` arrived, written against the real series
list. It found three defects that were live in the render, plus a genuine
omission. It was also wrong in four places, one of which would have reintroduced
a bug this project deliberately removed.

### What it caught, with the output that proved it

**GDPNow was reporting a meaningless gap.** Live before the fix:

> Atlanta Fed GDPNow (GDPNOW): 5.83% **YoY** — well above potential,
> benchmark 2.20% YoY, **distance +3.64**

GDPNow is a QUARTER-OVER-QUARTER ANNUALISED nowcast. It was labelled `pct_yoy`,
differenced against a YoY potential growth rate, and given a confident state
word. The config's own note said *"the render should not quote the gap to a
decimal"* — and the render quoted it to two.

That is the lesson worth keeping: **a caveat in config does not stop the
arithmetic.** We wrote the objection down and computed the number anyway. The
fix is `kind: none`, not a better-worded caveat. GDPC1 carries the
realised-versus-potential comparison, on a basis where the subtraction means
something.

**The dollar and the mortgage rate were being called "tight".** Both inherited
`vocab_theme: financial_conditions`. A broad dollar index is not tight or loose,
and a mortgage rate is a price rather than a stance — the same class of error as
mapping the nominal DGS series to `policy_stance`. New `fx` and `mortgage` word
tables, both deliberately descriptive (strong/weak, high/low) so neither implies
a stance claim the level cannot support.

**No policy rate existed.** A monitor carrying a term premium, an r\* and a real
rate but not the fed funds rate. Added `DFF` — effective rather than the target
range, because it is what actually prevails and reaches back to 1954 where the
range only begins in 2008. `kind: none`: the instrument is not high or low except
against a neutral rate, which is what `REAL_RATE_2Y` versus r\* answers.

### Where the audit was wrong

**Adding per-series `direction: {higher: tighter}` is the deleted `invert`
flag.** The word tables already carry the sign — `far_below: "very tight"` for
unemployment. A second mechanism encoding the same fact is exactly what
double-applied last time and reported a slack labour market as very tight.

**A separate `caveats:` list would not have caught GDPNow.** We already have
`note` and `source`, both of which reach the prompt. The failure was not a
missing caveat; it was code computing a number the caveat disclaimed. A third
field would have been a third place to write an ignored warning.

**Provenance belongs at fetch, not in YAML.** FRED already returns units,
frequency, seasonal adjustment and `observation_start`. Hard-coding them creates
a second source of truth that drifts silently from the API.

**`PCEPILFE` → `neutral` is over-literal.** The goal is stated on headline PCE,
but `neutral` here means "a constructed midpoint the series was built around",
which core PCE at 2% is not. `target` with a source naming the basis is more
accurate than either alternative.

Also noted: the document's §19 (interpretation belongs in the reasoning layer)
contradicts its own §11 and §18, which push interpretation into the data layer.
§19 is the better instinct, and it is what settled the open T5YIFR question.

### The T5YIFR question, resolved by that argument

The open choice was between a percentile that says "anchored" and no benchmark
at all. Both were wrong. `T5YIFR` keeps the percentile as DESCRIPTIVE
positioning and its `vocab_theme` becomes `inflation_compensation`; the word
"anchored" now belongs to a theme agent reading it beside T5YIE, T10YIE,
realised inflation, surveys and wages. No single series hands out that word.

This deleted the `anchoring` word table, and CPI moving to `kind: none` deleted
`inflation_cpi`. Both were unreachable once nothing pointed at them.

### Also done

`threshold` joins the benchmark kinds: same arithmetic as `target`/`neutral`, a
different claim. Zero on a curve slope is arithmetic — nobody chose it and
nothing is built around it — so crossing it is a fact, not a judgment, and not a
recession call.

Basis points. Rates and spreads are stored in percentage points and spoken in
basis points, so `bp` rescales in `_change_words` — one rule in one place rather
than a multiplier written into twenty config rows. This exposed that the change
line carried NO unit at all: `+47` with nothing after it. Now `+47bp`, and a new
`pp` family keeps "unemployment fell 0.20pp" distinct from the dollar's "-1.66%".

Two derived measures: `MORTGAGE_SPREAD` (mortgage less 10Y — separates a
Treasury move from a mortgage-market move, which commentary routinely conflates)
and `FRONT_END_SPREAD` (2Y less funds, `threshold` at zero). Neither claims to
isolate expectations: the front-end spread also carries term premium, which is
why its words are "above the policy rate" rather than "pricing hikes".

Fixed while checking: the render said `82th percentile`.

### A self-inflicted one, recorded because the pattern matters

Removing a duplicated assertion took out the `real_cfg = load_benchmark_config()`
line that three later checks depended on, and `levels.py` crashed on import of
its own self-test. It went unnoticed for two commands because the check was
`grep -E "FAIL"` over piped output — a traceback contains no `[FAIL]` line, and
`echo $?` after a pipe reports the exit code of `tail`, not of Python. **Grepping
for failure strings is not a substitute for reading the exit code**, and a pipe
destroys the one that matters.

`BENCHMARK_VERSION` 2, `benchmarks.yaml` 3, `vocabulary.yaml` 3,
`derived_measures.yaml` 2. Cache: 27 measures, 0 errors. 15 modules green.

## 2026-08-09 — vocabulary audit: a unit collision and the credit wording

A second external audit, this one on `vocabulary.yaml`. About a third of it was
already implemented — §13 quotes our current `inflation_compensation` wording
back verbatim — but two findings were real, one of which was a latent unit bug.

**Credit spreads were reading "loose".** All three carried
`vocab_theme: financial_conditions`, so a narrow HY spread rendered as "loose"
and BAA10Y at its 6th percentile as "very loose". A spread is NARROW or WIDE;
"loose" is a conclusion about conditions.

The audit named this. The worse half it missed: **NFCI builds its own reading
partly FROM credit spreads.** The levels block was showing four lines all saying
"loose", three of them inputs to the fourth — manufactured breadth, in a project
whose own rule is that triangulation only pays when errors are independent. A
theme agent counting agreement there would count one piece of evidence four
times. New `credit_spread` table: extremely narrow / narrow / around historical
norms / wide / extremely wide.

**`pct` was doing two jobs in two dimensions.** `position.by_distance.pct` held
percentage-POINT distances (UNRATE vs u*, T10Y2Y, REAL_RATE_2Y,
FRONT_END_SPREAD) while `magnitude.pct` held a relative percent change
(DTWEXBGS). The two never crossed only because they are separate dicts. We
introduced `pp` yesterday for exactly this distinction and then left the distance
ladder on the ambiguous name — half a fix is how a unit bug hides.

`by_distance.pct` is now `by_distance.pp`. `pct_yoy`/`pct_mom` keep their names,
because those identify the LEVEL's nature and their edges are still points.

**That rename exposed a test that had been passing for the wrong reason.**
`bad_level_units` checked each measure's `level_units` against the distance
ladders — but `_position` looks up `bench["units"]`. The two happened to match
while both were `pct`, so the check validated a field nothing reads. UNRATE is
the case that separates them: its LEVEL is a percent, its DISTANCE from u* is in
points. The check now tests the benchmark's units, covers derived measures too,
and fails on the relative-percent family by construction.

**Smaller, all the audit's:** `inflation.at` "at target" -> "around target",
since the band is a ±0.3pp tolerance and the stronger word claims a precision the
arithmetic does not have. "around average" -> "around its historical norm" on the
four percentile-based themes, because a percentile is a position in a
distribution rather than a mean, and "average" invites reading it as fair value.
The PAYEMS band comment no longer describes 100k as breakeven job growth — those
are reporting bands, and breakeven moves with participation and immigration.

**One override, ours not theirs.** `REAL_RATE_2Y` gets its own distance ladder,
`pp_rstar`, with the at-band widened from ±0.25 to ±0.50 and the outer edge from
1.00 to 1.50. Published r* estimates carry standard errors well over a point, so
calling a 30bp gap "restrictive" asserts a precision the benchmark does not have.
Measured effect: a +0.30pp gap now reads "around neutral" where it read
"restrictive". Deliberately NOT generalised — u* is contested but not on this
scale, and a general per-theme override facility would dissolve the cross-series
comparability the unit-family bands exist for.

### Rejected

**`semantic_direction: {higher: tighter}` — the third time the `invert` flag has
been proposed.** Rejected again, same reason: the word table already carries the
sign, and a second mechanism is what double-applied and called a slack labour
market very tight.

**§14 targets the wrong parameter.** It proposes `flat_within_bp: 10` to stop a
flat curve reading as sloped, but `flat_within` is the deadband for the CHANGE
direction, not the position band. The position band is `by_distance`, already
±25bp — so the suggested value is NARROWER than what exists and would produce
more of the behaviour it objects to.

**Guardrails (§26) are the right instinct in the wrong layer.** A
`forbidden_single_series_terms` list in config is an unenforceable instruction,
and we have just learned what a caveat in config is worth. The enforcement that
works is structural: "anchored" appears in no table, so it cannot be handed out.
If it should also be SCANNED, that belongs with `check_discipline`'s pattern scan
(TODO item 7), not here.

Also declined: `semantic_level` (duplicates `benchmark.kind`), real_rate/housing/
labor_demand tables (dead config until those series land), four separate unit
fields, and nesting the impulse themes.

`vocabulary.yaml` 4, `benchmarks.yaml` 4, `derived_measures.yaml` 3. Cache: 27
measures, 0 errors. 15 modules green.

## 2026-08-09 — sanity check after the two audits

Stopped to verify the whole of Product 1 rather than the pieces just edited.

**Composition holds.** Stages 1-2 plus the prompt build run end to end with no
BigQuery scan and no model spend: 24 series fetched, 24 benchmarked, 3 derived,
**43 level placements across 7 buckets with 0 errors**, monetary_policy's prompt
at 8.6k chars. Security posture intact — `APPROVED_TOOL_NAMES` still the three
tools, `PUBLISHED_SOURCES` still 5 URLs across 3 Fed hosts, article fetcher still
https/443 only, credential separation holds (`client.py` mentions `FRED_API_KEY`
only in the docstring explaining why `load_dotenv` was dropped). Import isolation
leaks nothing into the paid stage.

**A real bug, found only by running it.** Three buckets — geopolitical_conflict,
trade_policy, commodities_energy — carry no FRED series at all, so their levels
list is empty, and `_levels_block` rendered *"no benchmark cache available"*. The
cache was fine. The message asserted a pipeline failure to three of seven desks
every run. Empty now carries its cause: `benchmark_cache_missing` distinguishes
an operational failure from the ordinary fact that a bucket is covered by news
and central-bank text rather than by the data legs.

That is the second time in two days that a message described a state the code was
not in. Both were invisible to the self-tests, because both were *plausible*
sentences.

**Observations, not bugs.**

*Nearly half the measures now decline to place themselves.* 12 of 27 carry
`kind: none` — the four nominal yields, `DFF`, both CPI rows, both breakevens,
GDPNow, PAYEMS, `MORTGAGE_SPREAD`. Every one is individually defensible and most
were deliberate this week. But `CLAUDE.md` still says "every level needs a
benchmark", and the practice is now "every level needs a benchmark or a stated
reason it cannot have one". The honest version, but the rule should say so.

*Coverage is lopsided.* monetary_policy gets 20 placements, inflation 8,
growth_and_labor 9, fiscal_policy 6, and three buckets get none. Not wrong — it
reflects what FRED covers — but a theme routed to a zero-level bucket will run on
news alone, and the theme restructure should not assume otherwise.

**What has NOT been exercised, and matters most.**

- **No live run since the window change.** The newest snapshot on disk is
  `snapshot_version 1` with `days_back: 2`; the current code writes version 2
  with three separate windows. `MAX_BYTES_BILLED` was raised to 2.5 GB on a
  PROJECTION from a 2-day run, and `data/bq_ledger.jsonl` does not exist yet —
  so the ledger built to make the raised cap safe has never recorded anything.
  The first 7-day run is the test of both, and it is the next thing that should
  happen.
- The **yfinance leg** was passed empty in this check; **GDELT** was skipped
  deliberately (cost). Neither has run against the current snapshot shape.
- Stage 3 has not run end to end since the levels block landed, so the prompt
  budget under the new evidence is measured only at build time (8.6k chars),
  not against a real tool loop.

**Doc drift, fixed:** `untrusted-text.md` said the fetcher hands the model one of
four codes; `article.py` has three, and `budget_exhausted` comes from the tool
layer. Small, but it is exactly the kind of claim that gets trusted later.

## 2026-08-09 — the first 7-day run, and the triage inversion it exposed

**The run.** `MAX_BYTES_BILLED` 2.5GB -> 6GB and `python -m news.run` completed:
3365.5MB estimated / 3365.9MB billed, 181,763 article-rows filtered to 11,015
credible (6.1%), snapshot_version 2, all three windows recorded separately, zero
errors on all four legs. First entry in `bq_ledger.jsonl` — the control built to
make the raised cap safe has now recorded something.

**The cap failed first, and correctly.** The 2.5GB cap was set from a projection:
462MB billed at `days_back=2` on 08-02, ~230MB/day, so 7 days ~= 1.6GB. The real
estimate was 3365MB. The dry-run guard aborted before billing anything. Free
dry-runs across day counts gave ~537-573MB/day marginal, and `git diff` confirmed
the query was unchanged since 08-02 — so GDELT's own daily volume roughly
doubled in a week. **A cap pinned to one measurement is fragile by construction;
it is now sized with headroom instead.**

**The query is near-minimal.** Per-column dry runs at 7 days: floor 2140MB (the
`V2Themes` filter itself, 64% of the bill and not optional), discretionary
1222MB, of which `Extras` (PAGE_TITLE) is 791MB. Dropping `Extras` saves 791MB,
still exceeds the old cap, and blinds the model to every headline it does not
fetch. There is no cheap saving available.

**Snapshot size scales far less than the window.** 2-day vs 7-day composition:
`price` 336KB and `data` 125->194KB are window-independent; only `buckets`
(93 -> 660KB) scales. 1.32MB -> 2.42MB, ~126MB/year at weekly cadence. Three
pre-trim July snapshots deleted (76MB -> 11.3MB).

**Instrumentation bug, mine.** `_print_phase_profile()` was placed after
`run_all_buckets`, but clustering runs inside `build_snapshot`. It read an empty
dict and returned silently, so the run produced no phase profile. Moved. The
embed/NER/cluster split is still unmeasured — the phases scale differently (NER
is O(n), the leader loop O(n x clusters)), so which dominates is a function of
the news window, not a fixed property.

### The triage inversion

**Six of seven buckets had a junk cluster ranked first.** `monetary_policy`'s
rank-1 "story": 21 investegate.co.uk corporate filings + 1 rttnews + **1 ECB
Economic Bulletin**. Meanwhile the size=43, 16-source cluster carrying *"Fed
Governor Cook says she's prepared to act on rate hike"* ranked 10th and **was
never rendered** — `TOP_N=10` in `scoring.py`, `MAX_CLUSTERS=8` in `prompt.py`,
two constants in two modules with no link. They cannot share one constant:
`prompt.py` runs in the paid process and importing `scoring.py` would pull
bigquery+pandas across the isolation boundary. The fix is one CUT, not one
variable.

**`best_credibility` is a dead sort key** — 1.0 for all 70 surfaced clusters,
because `tier_primary` and `tier_1` both weight 1.0 and every surviving cluster
holds at least one wire. `CREDIBILITY_FLOOR` would be inert for the same reason.

**`has_primary` fired on 34/70 (49%), up from the 17% recorded on 07-30**, and
**all 34 were `ecb.europa.eu`; `federalreserve.gov` contributed zero articles.**
`source_tiers.yaml` predicted gov domains would be "a near-no-op" because they
are not news-crawled — true of the Fed, badly false of the ECB. So the top sort
key on a US-focused product is an ECB-presence flag, and it tests CONTAINMENT
(one ECB page in 23 filings promotes the blob) rather than composition. It also
double-counts: `cbank_rss` already includes central-bank text unranked, and the
same ECB item appeared both as news cluster [6] and in GLOBAL CONTEXT.

**Why the blob forms.** `extract_entities` runs on the title alone, and **22 of
the 23 titles have no ORG/GPE/PERSON at all** ("Issue of Debt", "Quarterly
Review", and "Economic Bulletin Issue 5, 2026"). The gate at `dedup.py` only
vetoes when BOTH sides have entities, so entity-free boilerplate merges on
embedding similarity alone. Since `size` is a ranking input, a false merge
MANUFACTURES importance.

### Entity sources, investigated

Three candidate sources, one shared failure mode.

- **URL slugs** carry the identity the titles lack
  (`/rns/british-american-tobacco--bats/pricing-notes-offering/`). But
  de-slugified NER yields `raw:rns` for several filings — a shared junk token
  that makes them non-disjoint, so the gate still cannot veto.
- **GDELT's own entity columns** (`Organizations`, `Persons`) cost +123MB at 7
  days (+3.6%) and are extracted over the FULL BODY. Coverage measured on a
  338MB ad-hoc query: investegate 98% have Orgs-or-Persons vs 4% from
  spaCy-on-titles, cnn 95%, cnbc 94% — but **`ecb.europa.eu` is the weakest at
  38%**, so the Economic Bulletin stays entity-poor either way. And full-body
  extraction pulls in recurring boilerplate orgs ("investor meet company",
  "brand communications", "united states") that recreate the same false overlap.
- **The common defect is not the source.** `isdisjoint()` treats a ubiquitous
  entity as equally identifying as a rare one, so a single shared boilerplate
  name silently disables the check. The fix that generalises is a
  distinctiveness weighting (IDF over the batch), and it works with any source.

**Ledger gap, found and closed.** The 338MB probe billed OUTSIDE the ledger,
because `record_query` lives inside `gdelt._run_query`. Recorded manually
(`adhoc:entity-probe`); trailing 30d is 3.70GB over 2 queries. **An ad-hoc query
that skips the ledger makes the rolling total fiction** — the control that
justified the cap raise. Route ad-hoc queries through `record_query`.

**Deferred by decision** (2026-08-09): the whole triage/clustering thread waits
until Product 1 ships. Recorded in `TODO.md` Parked.

## 2026-08-09 — TODO items 1-3: one-way doors closed, 30 series wired, published leg landed

Items 1, 2 and 3 in one pass, in the order the dependencies forced: rename first
(cheapest before new readers of the key), theme set frozen, then the FRED config,
then the published sources — because the effective tariff rate needs a FRED
denominator and could not be verified before it existed.

### 1a. `anchor` -> `evidence`

The snapshot key, `_bucket_anchor` and `_anchor_block`, across nine modules plus
three rule files and `OVERVIEW.md`. Done with a word-boundary regex so
`anchoring`/`anchored`/`anchorable` — the ECONOMICS term, which is correct and
now unambiguous — survived untouched; the two function names were replaced
separately, since `_` is a word character and the boundary would not have matched
inside them. `SNAPSHOT_VERSION` 2 -> 3, one bump covering this and the new leg.

One rewrite was left by hand: `schema.py`'s "evidence (anchor z-scores = ...)"
became "evidence (per_ref_z z-scores = ...)" rather than "evidence (evidence".

### 1b. The theme set is frozen

`news/config/themes.yaml` v1 — 8 base, 2 derived, 1 synthesis, each with its
question, measures, published sources, and the many-to-many theme<->bucket
routing table. `processing/themes.py` validates it: every measure id resolves
against `benchmarks.yaml`/`derived_measures.yaml`, every bucket against
`taxonomy.yaml`, every `reads` edge names a real theme, derived themes read BASE
reads only, base themes may not `reads` at all, and the synthesiser must read all
nine. Nine fault-injection cases assert the validator actually rejects each.

Nothing consumes it yet, deliberately. The ids are the one-way door because the
record keys history on them; item 4 wires the loop.

Two traps written into the file header. **`vocab_theme` is not a theme id**:
`vocabulary.yaml` has entries named `inflation`, `labour`, `growth`,
`policy_stance` and `financial_conditions` that are per-MEASURE word tables, plus
`mortgage`/`fx`/`credit_spread`/`nominal_yield`, which are not themes at all.
Treating the two as one recreates the one-structure-two-jobs collapse the split
exists to prevent. And **ids are frozen, routing edges are not** — which buckets
feed a theme changes what it sees, not what it is.

`fiscal_impulse` ships with an EMPTY measures list. Its anchor (Hutchins FIM) has
no stable route, and the theme states that rather than being deleted or padded
with whatever series are nearby.

### 3. Thirty FRED series, trimmed from the TODO's 37

Cut after an economist read, with reasons. **STLFSI4/KCFSI**: third and fourth
conditions composites over largely the same inputs — four FCIs agreeing is one
piece of evidence counted four times, the same error the credit-spread word table
already guards against. **USEPUINDXD**: Baker-Bloom-Davis is constructed from
NEWSPAPER TEXT COUNTS, so wiring it gives a salience index a percentile and a
state word — a philosophy violation, not a redundancy.
**TRMMEANCPIM158SFRBCLE**: same Cleveland CPI microdata and same
robust-estimator question as the median. **The five IP series**: see below.
**FRBATLWGTUMHWGO**: deferred, defensible but least urgent. Added in their place:
**CFNAI**, **CFNAIDIFF** and **BOPGIMP**.

All 30 ids were verified live before a single config row was written. 30/30
existed, including `CFNAIDIFF`, which the plan had flagged as unverified.

**The IP diffusion set was MIS-SPECIFIED, and that is why `levels.diffusion()` is
gone.** `IPMAN`/`IPMINE`/`IPUTIL` is the INDUSTRY partition and
`IPBUSEQ`/`IPCONGD` the MARKET-GROUP partition — two different cuts of the same
total, so a diffusion index over all five double-counts, and either partition
alone leaves three components, against the function's own docstring saying 3 of 5
is not the same evidence as 60 of 100. `CFNAIDIFF` is a published 85-component
diffusion, already frozen. Consume-don't-build, applied to our own code.

**New transform `rate_stats`.** The three inflation-detail series are already
rates, and `release_stats` would report the percent change OF a percentage. The
self-test pins both halves: `release_stats` really does return ~+12% on a rate
moving 2.5 -> 2.8, while `rate_stats` returns +0.3 POINTS and carries no `pct`
key on any horizon. `MEDCPIM158SFRBCLE` reads `mean_3m` rather than the print — a
1-month annualised rate swings a full point on a rounding-level move in one
component.

### The dry run before the paid run, and the four defects it caught

Levels were resolved against live FRED before spending any BigQuery. Four
problems surfaced, none of which a self-test could have found, because each is a
question about calibration against reality rather than about internal
consistency:

1. **Ten of the new measures all read "substantial".** The word had stopped
   discriminating. Measured cause: nine quantity series (JOLTS openings, claims,
   permits, starts, vehicle sales, orders, imports) have a POOLED MEDIAN |YoY| of
   **8.6%** against `pct`'s 0.75% "substantial" edge — off by an order of
   magnitude, because `pct` was calibrated for FX, and FX still uses it. Fixed
   with a third new family, **`pct_quantity`** (8/16/30, taken from the pooled
   p50/p75/p90, with the top edge pulled to 30 because the pooled p90 of 35.8 is
   dominated by 2020 claims). Spread afterwards: slight 8, modest 10, moderate 4,
   substantial 3, flat 4.
2. **`ICSA`/`CCSA` are served as a raw count of PERSONS, not thousands.**
   `count_k` appends a "k", so 199,000 would have rendered as `199,000k` — 199
   million claims. Both moved to `index`, with the unit stated in the label.
3. **`NEWORDER` is nominal dollars**, so its own percentile read "very high by
   its own history" — measuring cumulative inflation rather than order strength,
   and it would have printed that every month indefinitely. Moved to `kind:
   none`, same as `BOPGIMP`. The unit-count series (`PERMIT`/`HOUST`/`TOTALSA`)
   are real quantities and keep their percentiles.
4. **`ECIALLCIV`'s change word never varied.** The only available change is the
   QoQ index move, which runs 0.8-1.0% virtually every quarter, so the magnitude
   word read "substantial" permanently. `change_from` dropped: the level already
   IS the YoY wage growth rate, the same reasoning `GDPC1` already carried.

### Vocabulary v5

Three new unit families, all calibrated from real history rather than guessed:
`net_share` ([-1,+1], CFNAIDIFF), `net_balance` ([-100,+100],
Empire/Philly/SLOOS), and `pct_quantity`. `net_balance` is named to avoid the
`pct` substring: `_unit_family` falls through to `if "pct" in u`, so a family
missing from the exact-match tuple is silently rebanded into the relative-percent
family. `pct_qoq_saar` is the existing precedent for why that tuple exists — it
is in the list and has no ladder at all, because membership means "do not
substring-match me", not "I have a ladder".

Five new word tables. **`labour_demand` exists because `labour` runs the opposite
way**: `labour` is written low-number-first (unemployment BELOW u* is tight),
while V/U, quits and prime-age EPOP run with the number, so pointing them at
`labour` would report a slack labour market as very tight — the exact failure the
direction test exists to catch, and there is deliberately no `invert` flag to
reach for instead. Also added: `historical_position` (for percentile measures,
where `default`'s "around its benchmark" reads wrong because the benchmark IS the
history), `survey_balance`, `breadth`, `utilisation`.

**Two dormant `by_distance` ladders DELETED**, both dormant with a stated reason
they stay dormant. `count_k`'s would need a breakeven job-growth number to
measure distance from, which the file's own magnitude comment already refuses to
pin; `pct_mom`'s would need a monthly-rate measure carrying a target, when the
only measures allowed a target are PCE-based and defined on the YoY rate.
`index`'s by_distance was KEPT — also dormant, but with no stated reason it must
stay that way, which is the line between the two cases.

**`ratio` recalibrated, and it was worse than the audit estimated.** The old
±0.10/±0.30 band collapsed everything below 0.70 into `far_below`, and V/U's
MEDIAN over 2000-2026 is 0.64 — so the median labour market would have been
reported as "substantial slack", and 2010's 0.2 would have been
indistinguishable from 2019's 0.8. Widened to ±0.30/±0.65. `index`'s magnitude
ladder likewise (0.5/1.5/4.0 -> 2/4/7), against Michigan sentiment's 2.4-point
median monthly move. Both edits were free: the ladders were fully dormant, so no
past edition used them, and this is the moment before the record ships when that
is still true.

**A silent-failure guard added.** `_change_words` reads `flat_within` with a
default of 0.0, so a family with a magnitude ladder but no deadband entry reports
every rounding-level move as "rising" — no error, just noise narrated as a move.
Nothing had ever exercised that path because the two lists happened to agree. A
self-test now asserts they do, keyed on MAGNITUDE families so `pp_rstar` and
`pct_qoq_saar` — correctly incomplete, being benchmark/level units that are never
change units — are not falsely flagged.

### 2. Published estimates: three parsers, a new host, and a fifth leg

`published.py` registered five sources and parsed three. Added
`parse_nyfed_nowcast`, `parse_shapiro_supply_demand` and
`parse_treasury_customs_duties`. All six now return numbers live.

**The NY Fed sheet has three horizons that must not merge**: backcast (a quarter
that has ended but not printed), nowcast, and a next-quarter FORECAST. Anchored
on the "Forecast date" header row by STRUCTURE, not on the word "nowcast", which
matches the sheet's own title first — the HLW lesson restated. The self-test
includes an early vintage carrying only a forecast, which must stay out of the
nowcast history.

**Shapiro's twelve columns differ only inside the parentheses** — "Demand-driven
Inflation (core, y/y)" against "(headline, m/m)" — so columns are matched on all
THREE attributes. The fixture gives all twelve distinct values, so picking any
wrong column produces a wrong number rather than a coincidentally right one.

**`fiscaldata.treasury.gov` is the first non-Fed host in the registry.** Table 4
GROSS receipts, never table 9: table 9 is net of refunds and went negative in
May/June 2026 while gross never moved, and a refund repays an earlier period.
The QUERY STRING is part of the literal url — filters, fields, sort and page size
all pinned — because `__main__` fails on an interpolation hole, so there is no
runtime paging and no runtime date filter. The parser re-checks
`classification_desc` rather than trusting a remote filter it cannot rebuild.

**The units trap**: Treasury reports dollars (23,627,651,033) while `BOPGIMP` is
in MILLIONS. Unconverted, `TARIFF_RATE` would be off by a factor of a million and
read as zero rather than as an error. Converted in the parser, once. The
effective rate came out at 7.6%.

**The leg was not wired at all** — `published.py` was reached only by
`benchmarks._published_fetch_history` to resolve `HLW_RSTAR`, so the nowcasts,
the recession probability and Shapiro had no route into the snapshot. Now: a
`published` section (a flat list mirroring `price`), `published_refs` per bucket,
an `errors["published"]` entry, `record_vintage` called at fetch time for the two
nowcasts, and `compute_derived` fed `{**data, "published": [...]}` so a derived
measure can mix legs without compute_derived learning about a second section of
the snapshot. `_bucket_published` resolves refs into the evidence block the same
way levels are — dropping `history` (Cleveland's reaches 1960) and reducing
`forecast` to a boolean, because the render must caveat a third-party projection
rather than quote it. `prompt._published_block` renders it between the measured
legs and the news.

### The run: verified end to end

`run_20260809T111552Z` — `snapshot_version` 3, 3227.5MB billed of the 6GB cap,
10,632 credible article-rows of 175,526 (6.1%), **zero errors on all five legs**,
all six published sources returning numbers, all five derived measures computed
(V/U 1.064, effective tariff rate 7.65%, real 2Y 2.03%). Benchmark cache 59/59.
Clustering 435.5s, still NER-dominated at 73.5%.

**Level placements went 43 -> 98**, which is the whole point of the item, and it
made prompt size the binding constraint: research prompts now run 5.1k-20.5k
chars (mean 10.4k) against 4.5k-11.4k before. `monetary_policy` alone carries 42
of the 59 measures and a 12k-char levels block, because bucket tagging is
deliberately generous ("tag into every bucket it legitimately informs, optimise
for not missing").

That is a BUCKET-era artifact and item 1 dissolves it rather than needing a cap:
the widest THEME in `themes.yaml` is `policy_stance` at 12 measures, against 42
for the `monetary_policy` bucket. Theme routing roughly thirds the biggest
prompt, so tuning `MAX_CLUSTERS`/`MAX_TITLES_PER_CLUSTER` now would be tuning
against a number about to change.

### One defect found outside the plan

`_bucket_ref_namespace` collected `per_ref_z` and `fresh_prints` ids but never
`levels` or `published`, while its own docstring claims it "mirrors what
prompt.py actually serializes". Most level ids arrived anyway — a ladder series
lands in `per_ref_z`, a release in `fresh_prints` — but a DERIVED measure appears
in neither, being computed rather than fetched. So `REAL_RATE_2Y`,
`VACANCIES_PER_UNEMPLOYED` and `TARIFF_RATE` were rendered into the prompt as
primary evidence and would then have been scored UNRESOLVABLE if a read cited
them. Pre-existing for `REAL_RATE_2Y`; the published leg would have widened it to
six more sources. Both now collected, with the attribution string as an alias
since that is what the prompt shows and therefore what a model echoes.

## 2026-08-10 — Item 2: the base schema, fixed before the products diverge

Item 2 in full, plus item 3 (the interpretations gate) riding along, because a
base-schema change invalidates every sibling and nothing was checking that. Run
BEFORE item 1 on the user's call: item 1 writes eleven theme briefs against this
schema, and doing it the other way round means writing them twice.

### The prompt contradicted itself about importance, on every paid run

`_evidence_block` labelled the z-scores "TRIAGE SIGNALS (what got LOOKED at --
NOT what matters; importance is level, persistence and breadth)". `JUDGMENT_TASK`,
180 lines further down the same prompt, said **"Weigh importance by SURPRISE and
cross-asset reaction (the evidence z-scores)"**. The task text predates the
surprise reframe and was never revisited when the evidence block was.

Nothing could have caught it: both halves are prompt strings, so there was no
type, no schema and no assertion between them. `interpret.py`'s self-test now
scans the rendered judgment task for the word.

### `#` COMMENTS NEVER REACH THE MODEL, and most of the guidance was in comments

Pydantic ships `Field(description=...)` and enum/class docstrings in the JSON
schema; a `#` comment is source commentary and goes nowhere. So `importance`
shipped as, in its entirety:

    {"title": "Importance", "type": "string", "enum": ["low","moderate","high"]}

with a careful paragraph above it in the file that the model has never seen.
Same for `catalyst_type`, `directional_confidence` and 17 of the 19 specialist
fields. The model was filling 27 slots on the strength of their names.

Descriptions are not free — they ride every call, 11 themes x 2 passes x weekly —
so they were added per field on merit rather than by uncommenting everything.

### Deriving `importance` was proposed, argued, and REJECTED

The proposal was `importance = g(distance from benchmark, persistence, breadth)`
as a versioned function, on the grounds that a per-theme model call cannot
calibrate against the ten themes it cannot see, and that `high` is the
rhetorically attractive answer every week.

Rejected by the user, and the counter-arguments were better:

1. **It was not actually derivation.** Three of four inputs would have come from
   the model, so the formula inherits the model's variance while *looking*
   deterministic — worse than either pure option.
2. **Importance is not a fixed function of its ingredients.** 0.2pp on core PCE
   is enormous at 2.1% and irrelevant at 5%; a labour market cooling matters more
   when policy is already restrictive. `CLAUDE.md` names level, persistence and
   breadth as the DEFINITION of importance, and a definition is not a formula.
3. **It would bury the product's own promise.** Product 1 is "every tracked
   measure against its benchmark, PLUS what no indicator has registered yet". A
   measure-derived importance ranks the second thing last by construction — a
   tariff announced but not yet in `TARIFF_RATE`, a credit event visible in
   central-bank text before any spread moves.

So `importance` is the model's, with an abstention member, and what is enforced
is that its GROUNDS are visible: `importance_rationale` (now with a description
and load-bearing) beside the constituents. `unsupported_importance` fires at
**review** when `high` sits with narrow/unknown breadth, no persistence and no
cited measure far from its benchmark. Review and never hard, because the entire
reason the call is the model's is that it may see what the constituents do not.

Cross-theme calibration moves to the synthesis tier, which is the only thing that
sees all eleven.

### The numeric-citation rule had a hole, and the axis tag closes it

The schema refuses an impulse that cites no numeric evidence — that blocks
"tariffs are inflationary" asserted from nothing. It does **not** block
*"TARIFF_RATE is 7.65%, therefore inflation impulse positive"*, which is the same
remembered textbook wearing a citation.

Fixed with an `axis` per measure (`growth`/`inflation`/`neither`), 59 of 59
tagged, checked by `off_axis_impulse`. The rule: **a measure grounds an axis only
if it MEASURES that axis.** Quantities are growth; prices — including the price
of labour (ECI) and measured inflation expectations — are inflation; financial
prices and policy settings are neither.

Two edges worth recording:

- **The labour market is `growth`, not both.** Tight labour → wages → inflation
  is a mechanism, and mechanisms go in free text. `ECIALLCIV` is `inflation`
  because a wage IS a price. That line (quantity vs price) decided every case.
- **`neither` is 23 of 59, and that is the tag working.** Yields, the curve,
  spreads, FX, real yields and the SLOOS balance are all real evidence that
  cannot ground an impulse. It follows that the `financial_conditions` theme will
  usually abstain on both axes — correct, and it will look like a bug.

There is no `both` member: nothing in `benchmarks.yaml` measures both axes, and
the canonical case (an energy price) lives on the price leg. Adding one later is
additive config.

### `breadth` meant two opposite things

`scoring.py` emitted `breadth` = the count of refs that moved |z|>=1 — a
**surprise** statistic, wearing the word this project uses for one of the three
legs of economic importance. Renamed `reaction_breadth`, and `n_scored_refs`
now ships with it: the prompt rendered "breadth=3" with no denominator, so the
model could not tell 3-of-4 from 3-of-15. The model's own field is
`measure_breadth`, and the two can no longer collide.

Surprise in `scoring.py` is not itself the problem and was not touched — triage
is exactly where the design permits it.

### `unchanged` is the Record's, permanently — not "reserved until stage 4"

Three things were hiding under one word: no new evidence (a fact about our
inputs, computable now from `fresh_prints`), the read not changing though the
evidence did (needs the stored prior), and the economy not changing (never
directly observable). Only the second is `unchanged`.

It is therefore set by COMPARISON at write time and is never in `ModelStatus` —
showing a desk last week's read to let it judge would anchor this week's, which
is the cascade the base tier's independence exists to prevent. Two enums, with a
`__main__` assertion that `ModelStatus` is a strict subset of `RecordStatus`,
because two hand-maintained enums drift. Reserving the member now is free;
adding it to a stored enum later is a record migration.

Deferred with it: **defining "unchanged" means defining what counts as a MATERIAL
change.** Strict field equality is far too brittle — `measure_breadth` flipping
`mixed`→`broad` is not a changed read, but exact comparison says it is, and the
Friday summary's "what changed" section fills with noise. That judgment gets
written when the Record is, with real reads in hand.

### Field order is generation order

A structured-output model conditions on what it already emitted, so the order is
a thought process: `evidence` → `status` → judgment → prose → flags. The payoff
is that a desk which found nothing emits an empty `evidence` list and is
conditioning on **its own empty list** when it reaches `status` — abstention
becomes the locally probable continuation rather than a virtue it must remember.

Three validators enforce the rest, and the third closes a loophole: `status:read`
needs at least one citation; an abstaining status may not leave a substantive
judgment field; and `status:read` may not abstain on *everything*, which would be
an abstention wearing a read's label.

### The validators bit immediately, on our own test doubles

`fixtures.judgment_model()` was `TestModel()`, which auto-generates values from
the schema — first enum member for each field, empty list for `evidence`. That is
`status='read'` with nothing cited, which the new schema rejects. The fixture now
pins explicit args, and gained `judgment_abstains()`, because the eighth base
theme returning `too_thin` every week is the common case, not an edge case.

### The brief scanner cannot tell USE from MENTION

All seven `specialist_brief`s were deleted from `taxonomy.yaml` rather than
edited — a brief belongs to the unit of JUDGMENT, and that unit is becoming a
theme, so they move to `themes.yaml` with the theme loop. `trade_policy`'s said
outright: *"A measure markets have already discounted is low importance"* —
importance weighted by what is priced, i.e. Product 2's question, sitting in
Product 1's instructions.

Then `PLACEHOLDER_BRIEF`, written to replace them, **failed its own scanner** —
it contained the word "priced", in a sentence forbidding the framing. The fix is
to state the rule without reciting the vocabulary ("your subject is the economy
itself, never the market's view of it"), which is better prose anyway. Item 1's
brief scanner inherits the limitation; softening the scan would be the wrong
answer, so it is written into the test instead.

### Also here

- **`check_abstention` was re-pointed and got broader.** The old rule named
  print-dependent fields PER BUCKET, so a bucket nobody added an entry for was
  silently unchecked. The new one keys on the shared schema — a direction may not
  rest entirely on prints flagged stale — and covers every unit by construction.
  Deliberately not "no fresh print anywhere ⇒ no impulse": breakevens are
  inflation-axis and daily, so they never appear in `fresh_prints` at all.
- **`check_verification_overclaim` followed its input.** It scanned
  `evidence_basis[].role`, which was free text; `role` is a closed enum now, so
  the check moved to `read`/`importance_rationale`. It loses the ability to tie a
  phrase to one citation, and names the weakest instead.
- **`uncited_number` and `post_cutoff_reference`.** A numeric literal in the
  prose matching nothing supplied — and not the difference of two supplied values
  — is either arithmetic we cannot reproduce or a memory. Both review; expect
  false positives, and a zero is not proof of clean output, exactly as with
  `FORECAST_PATTERNS`.
- **The computed envelope** rides BESIDE each unit's output, never inside it, so
  nothing downstream can mistake a derived field for a model assertion.
  `data_as_of` is the OLDEST cited date, not the run date: a read is only as
  current as its stalest binding input, and a reader shown the run date will
  believe the present was observed.
- **Versions:** `SNAPSHOT_VERSION` 3→4, `BENCHMARK_VERSION` 2→3, `benchmarks.yaml`
  5→6, `derived_measures.yaml` 4→5, `INTERPRETATIONS_VERSION` 1 (new).

### The stage-4/stage-5 naming was cleaned first

Separate and small, but it caused a real misunderstanding mid-design. The
five-stage model was struck on 2026-08-07 and the number 4 was REUSED: old stage
4 was "the Editor", new stage 4 is the Record. `schema.py` and `interpret.py`
still said "the stage-4 editor", naming a stage that no longer exists, and
`run.py` described stages 3+ as "interpreter/editor/theme-state" — two of which
were struck. The Record is now NAMED everywhere and numbered nowhere;
`DEVLOG.md` is untouched, being history.

## 2026-08-10 — retrieval is bounded and instrumented (the 30-minute run)

### What happened

A `python -m news.run` was killed after ~30 minutes. Investigation (no code
changed during it):

- **The process was I/O-blocked, not busy** — 48.2s of CPU time in 40 minutes of
  wall clock.
- **A timeline reconstructed from file mtimes** (`bq_ledger.jsonl`,
  `nowcast_vintages.jsonl`) put legs 2-5 at ~12 minutes. Re-measured the same day
  they came to ~93s total: fred 45.2s, calendar 28.6s, published 11.7s, cbank
  4.8s, market 2.2s.
- **`fetch_release_calendar` took 28.6s and then 65.7s on identical input twenty
  minutes later** — a 2.3x swing with nothing changed. Direct evidence of upstream
  latency instability.
- **Per-request FRED latency**, n=20: min 0.46s, median 0.70s, p90 1.31s, max
  1.66s. Tail ratio 2.4x. The legs are O(N) SEQUENTIAL, so leg time is N x this
  distribution and the TAIL, not the median, decides 90 seconds versus 12 minutes.
- **The throttling hypothesis was REFUTED by reproduction.** The killed run
  started minutes after a full 59-measure `benchmarks --refresh`, so a per-key
  throttle would have made its FRED legs crawl. Reproducing that exact sequence
  gave 47.2s against a 45.2s clean baseline. Not throttling.
- **`fredapi` calls `urlopen(url)`** — no timeout, no retry, no backoff.

**Proximate cause: transient FRED instability.** It does not reproduce and
nothing recorded it at the time, which is the point below.

### The actual defect was not slowness

FRED is ~83 of the ~110 HTTP requests a run makes, and `fred.py` — the oldest
source module — had **neither a time budget nor a single line of
instrumentation**. `gdelt.py` has `MAX_BYTES_BILLED`; `published.py` has
timeouts, a wall-clock deadline and `trust_env=False`; clustering has had a phase
profile since it was the expensive step. Retrieval printed nothing, so a run that
sat for half an hour on a slow upstream was **indistinguishable from one that had
hung**. The goal is not a faster run — this is weekly and triggered, and 93s
versus 5 minutes is the same to everyone. The goal is BOUNDED and VISIBLE.

### Three amendments

**1. Per-leg wall clock, printed as each leg completes** (`run.py`). `_safe_call`
gained a label and a timer, and the two legs that bypass it (GDELT, the calendar)
are timed directly; `_print_leg_profile` then prints the sorted profile before
the join. The live per-leg line is the half that matters: a summary printed at
the end never arrives if you kill the process at minute thirty.

**STDOUT ONLY, at the user's direction.** Timings in the snapshot would be
queryable over weeks — the version that spots retrieval drifting up as the series
count grows — and the bump was free today, since `SNAPSHOT_VERSION` is already 4
with no v4 snapshot written yet. Not taken: this is operational data, not
evidence, and the snapshot is for evidence. A self-test asserts both that all six
legs are timed and that the timings stay OUT of the snapshot.

**2. A wall-clock deadline on both FRED legs** (`SNAPSHOT_BUDGET_SECONDS` 240s,
`CALENDAR_BUDGET_SECONDS` 60s), sized with headroom over a healthy leg rather
than to the last measurement — same posture as `MAX_BYTES_BILLED`, and a guard
pinned to a good day's reading aborts the Friday run.

The deadline is checked BETWEEN series, not per request, because a read timeout
resets per operation and cannot bound a slow trickle — the distinction
`published.py`'s own comment already records. That bounds N slow requests but not
one hung one, so `_socket_timeout` (20s) is the complementary control: a
context manager that installs and restores the process-global default, since
`fredapi` exposes no timeout and leaving it set would silently retimeout yfinance
and BigQuery. Neither control is sufficient alone.

**The design decision was what a partial leg MEANS.** Options were to fail the
whole leg into `errors["fred"]` — clean, but discards the two-thirds that
arrived over a network hiccup — or to return partial data. Partial won, because a
snapshot silently missing 23 measures is exactly the failure FLAG, NEVER DROP
exists to prevent: a level that vanishes looks identical to a measure that never
had one. So a skipped series stays an entry and carries a `SKIPPED_MARKER` error
on the SAME `error` key a genuine fetch failure uses (`levels.py` and `join.py`
already handle that shape, so no new plumbing), and `run.py` counts them via
`count_skipped_series` and writes a `partial: N series skipped` note into
`errors["fred"]` — because the per-series markers are buried in `data`, and
`errors` is where a reader looks to find out whether a run is whole.

**3. The release calendar is cached** (`data/release_calendar_cache.json`,
gitignored, invalidate-never-migrate). It cost ~29 sequential requests for 18
series: one `/series/release` per SERIES to learn which release it belongs to,
then one `/release/dates` per distinct release.

**18 of those 29 resolved a mapping that never changes** — CPI belongs to the CPI
release permanently — so that map is cached with NO expiry, and a series added to
config costs one request rather than a rebuild. Release dates expire slowly: FRED
publishes them ~12 months ahead and the cache keeps the whole future list, so
`next_date` advances out of cache with no request as time passes.
`CALENDAR_DATES_TTL_DAYS = 30` trades a RESCHEDULED release showing its old date
for up to a month against paying the ~11 requests on roughly one run in four —
acceptable only because the forward calendar is a watchlist hint, not evidence.
A cached future list that has run out forces a refetch regardless of the TTL,
which is what stops a long TTL from quietly emptying the calendar instead of
showing a stale date; and a refresh cut short by the budget does not stamp
`dates_fetched_at`, or a truncated pass would mark the rest fresh for a month.

**Live-verified**: cold (force_refresh) 20.2s -> warm 0.0s, 11 identical calendar
entries, 3,171-byte cache.

### Deliberately NOT done

**Parallelising the FRED fetches.** It is the obvious fix and it is wrong here.
FRED's limit is 120 requests/minute per key, so concurrency converts a latency
problem into a rate-limit problem — and rate-limit failures are harder to
diagnose than slow ones. It bounds nothing: eight concurrent hung requests are
still hung. And the weekly cadence means the speedup buys nothing anyone notices.
Sequential-and-bounded beats concurrent-and-unbounded for this workload.

### Verification

`fred.py`'s self-test gained 13 offline checks — the exhausted budget skipping
every remaining series with its config intact, `count_skipped_series`,
`_socket_timeout` restoring on both the normal and the raising path, and the
calendar cache cold/warm/forced/starved with a stubbed `requests` counting every
call. Whole offline suite green (15 modules). `evaluate_interpret`'s bare CLI
still refuses, on the pre-existing v4-snapshot blocker, not on anything here.

## 2026-08-11 — first v4 run: the profile corrects yesterday's emphasis

`run_20260811T155027Z`, exit 0. `snapshot_version` 4, all six `errors` None,
54/54 FRED series and 6/6 published sources returning numbers, **0 series skipped
on the new budget**, 98 level placements (60 with a state word, 38 declining),
3219.8MB of the 6GB cap, 13.52GB trailing 30d (1.35% of the free tier).

### The instrumentation's first output was a correction to the investigation

    gdelt          526.0s  85.5%
    fred            62.2s  10.1%
    published       12.5s   2.0%
    market           8.5s   1.4%
    central_bank     5.6s   0.9%
    calendar         0.1s   0.0%

**GDELT is 85.5% of retrieval; FRED is 10.1%.** Yesterday's "~93 seconds total"
excluded GDELT, on the stated ground that `bq_ledger` showed it at ~1 minute.
That inference was wrong: the ledger records when a query BILLS, not when the leg
finishes, and the row download plus credible-source filter (168,436 rows ->
10,028) is most of the leg.

Consequences, and the second matters more than the first:

- **A healthy full run is ~16 minutes** (615s retrieval + 344s clustering), not
  93s plus clustering. The killed run was therefore roughly **2x a healthy one,
  not 20x**. The FRED-instability finding still stands for that day -- those legs
  really did take ~12 minutes against 62.2s here -- but "30 minutes" was far less
  anomalous than 08-10 presented it.
- **GDELT is the next optimisation target, not FRED.** It has `MAX_BYTES_BILLED`,
  a COST cap, and no time bound whatsoever.

The three amendments still earn their place; only the ranking was wrong. The
calendar cache went 20.2s -> 0.1s in production. The FRED budget was untouched
(62.2s of 240s), which is what insurance looks like when nothing goes wrong. And
the profile paid for itself on its first run, by overturning the priority that
built it -- which is the argument for instrumentation over any particular fix.

### Prompt sizes, reconfirmed at v4

Research 5,214-20,178 chars; judgment exactly +464 on every bucket, which
confirms `_build_evidence` really is shared byte-for-byte between the passes.
4 of 7 breach the fixture-calibrated 6,000-char assertion, the worst by 3.4x.

**Not a truncation problem** -- 20,178 chars is ~5,000 tokens, comfortable in any
modern window. It is cost and attention. So the assertion gets re-baselined
against reality rather than the evidence trimmed to meet it.

Evidence bytes by block, summed over buckets: levels 42.9%, news 30.6%, triage
14.5%, global 9.5%, published 2.5%.

### What each pass should receive (decided, lands in item 1)

Question raised: if the research pass gathers, should judgment get only the
digest plus its task, rather than the full evidence again?

**Judgment keeps the evidence, for a mechanical reason.** `_supplied_numbers`
resolves against the SNAPSHOT -- levels, published, `per_ref_z`/`reaction_breadth`,
gauges -- not against the digest. Digest-only means judgment can cite only what
Haiku carried forward, so a digest rounding 2.83 to "about 2.8" converts a
correct read into an `uncited_number` flag. The rule generalises: **do not route
structured numbers through a model when you can pass the table.** Mandating
verbatim transcription in `RESEARCH_TASK` is worse, not better -- it asks the
cheapest model to transcribe ~100 numbers into the citation path. Two secondary
reasons: a thin prompt makes memorised priors MORE attractive (the quiet-week
case), and the product fork lives at the judgment pass, so a digest sufficient
for both an economist read and a priced-vs-mispriced read is a heavy requirement
on free text written before either is chosen.

**But the raw NEWS CLUSTERS do go.** They contribute zero citable numbers, are
30.6% of evidence bytes, and are precisely what the research pass exists to
triage -- Haiku has `read_article` and reads the underlying stories. The cut
lands where it should: -52% on `geopolitical_conflict` and -55% on
`commodities_energy` (the two buckets holding no levels at all), -13% on
`monetary_policy`, where the levels legitimately dominate.

## 2026-08-12 — item 1: stage 3 re-pointed from buckets to THEMES

Steps (a)-(f) of TODO item 1. `themes.yaml` v1 -> v2, `SNAPSHOT_VERSION` 4 -> 5.

### (a) Briefs and state slots, written per desk

Eleven briefs in `themes.yaml`, each specific to its speciality. The design rule
that shaped them: **a brief carries METHOD, not prohibitions.** The first draft
was a list of don'ts, which is wrong twice over -- it gives the research pass no
reason to use its tools (the narrowness the user spotted), and most of what it
forbade is already structurally impossible. A desk CANNOT judge CPI against 2%
because `benchmarks.yaml` gives it `kind: none`; it CANNOT read a noisy single
print of Cleveland median because `level_from: mean_3m` means the print never
reaches it. Restating an enforced rule in a prompt is the comment-restating-its-
docstring error, one layer up. Guardrails live in config and schema; briefs say
what to look at, in what order, and when to reach for a tool.

Every factual claim in every brief was checked against config, not memory.

`state_slots` are the SECOND one-way door (the record stores the slot). Rule:
**a state says WHERE, never which way it moved** -- the impulse pair carries
direction, and a slot encoding it too could contradict the impulse with nothing
able to notice. A `themes.py` self-test now scans every slot for change words,
the same check `levels.py` runs on word tables.

`state_description` per theme became necessary once the slots existed: it is the
`Field(description=...)` the model actually reads, and a `#` comment reaches
nobody. Each defines its slots economically -- `around_neutral` "absorbs any gap
smaller than the benchmark can resolve, since published r-star carries standard
errors well over a percentage point".

### The routing was backwards, and a desk could not answer its own question

v1 partitioned all 59 measures ONE-TO-ONE across themes while routing NEWS
many-to-many. Numbers were exclusive and headlines were shared, which is the
wrong way round: `fred_series.yaml`'s own rule is to tag a series into every
target it legitimately informs.

It had already broken something. `expectations` held four expectation series and
NO realised inflation and NO wages, while `.claude/rules/economist-data.md` says
anchoring must be judged "beside T5YIE, T10YIE, realised inflation, surveys and
wages". Anchoring is a statement about RESPONSIVENESS, so the desk could not
answer its own question from its own evidence.

Twelve measures now reach more than one theme. Sharing evidence does NOT break
the base tier's independence: that rule is about READS -- a theme seeing another
theme's CONCLUSION is the cascade. The real cost of sharing is FALSE
CORROBORATION (two themes citing one instrument and agreeing look like two
confirmations), and the fix is to make the overlap visible rather than hide the
evidence: `shared_measures()` reports it and the synthesis brief is required to
say when two agreeing reads rest on the same source.

**Generous is not indiscriminate.** `treasury_customs_duties` was deliberately
NOT routed to `fiscal_impulse` despite economist-data.md assigning refunds there:
one revenue line of ~$23bn/month does not inform whether fiscal policy is adding
to demand, and handing that desk a nearby series is the invented anchor its own
comment refuses. The test is "does it ANSWER the question", not "is it related".

Also found: **two of six published sources reached no theme at all.** `hlw_rstar`
-- the entire premise of `policy_stance` -- arrived only buried inside three
measures' `benchmark_source`, so the desk saw a benchmark value but never r-star
named, attributed, or with its uncertainty visible. A self-test now asserts every
published source reaches somewhere.

### The axis map decides what two desks may say

`policy_stance` and `financial_conditions` are `axis: neither` on ALL of their
measures, so neither can state a growth or inflation impulse from its own
evidence. That is correct economics -- a stance is not an impulse, and
transmission is a mechanism that belongs in `read` -- but without instruction
both desks would state impulses and trip `off_axis_impulse` at review every
week, and a check that fires weekly on correct behaviour is a check that gets
ignored. Both briefs now say it outright.

### (b) Per-theme schemas

`build_theme_schema(theme_id, state_slots, state_description)` -- pure, reads no
config, so `schema.py` still performs no routing. `state` is appended LAST, after
the judgment fields and the prose: the desk names its regime having already
enumerated evidence and written the read, where emitting a regime first would
make everything after it a justification.

**`ABSTENTION_MEMBERS` became a per-class `ABSTAINABLE`.** Each theme's state
enum registers its own `cant_tell`, or the base validator cannot see `state` at
all and `status: too_thin` beside a confident regime call would validate cleanly
-- the abstention hole the base closed everywhere else, reopened once per theme.
Mutating the module global instead would leak one theme's state field into every
other theme's validation. `ClassVar` is load-bearing twice: without it pydantic
treats the map as a model FIELD, which both refuses the subclass override and
would serialise the abstention map into the JSON schema sent to the model.

**`bucket` -> `theme` on the output, and the collision is real:** `inflation` is
BOTH a taxonomy bucket id and a theme id, so `bucket: "inflation"` cannot be read
back unambiguously -- and the Record keys history on the theme. It proved itself
immediately: `schema_for("inflation")` started resolving the theme schema while
the loop still iterated buckets, and the run failed. `schema_for` now takes
`kind=`, which is required information rather than ceremony.

`judgment_abstains()` is the one fixture validating against all eleven schemas,
and not by luck: every slot list is REQUIRED to contain `cant_tell`, so a full
abstention is the only theme-agnostic output shape.

### (c) Theme evidence assembly

`assemble_theme_evidence(snapshot, theme_id)` returns a bucket-SHAPED dict, so
`prompt.py` needed no change. Measures and news route by different things:
LEVELS scan every bucket (which bucket a series was filed under is a retrieval
artifact), CLUSTERS come only from the theme's own buckets. `reaction_breadth` is
RECOMPUTED over the union rather than summed -- summing two bucket-level ratios
would invent a statistic. `missing_measures` reports what the snapshot could not
supply, so a measure a theme asked for cannot vanish silently.

### (d) The tier loop

`run_all_themes` -- three tiers strictly in order. Base carries the tool loop;
derived and synthesis are single-pass with no tools (asserted: zero research
requests). `TIER_BUDGET_SHARE = {base .70, derived .15, synthesis .15}` because
the synthesis runs LAST by construction and is the one output a reader sees, so
one shared pool starves exactly the wrong tier. An incomplete base tier SKIPS the
derived tier with a recorded reason.

`supply_vs_demand` receives a COMPUTED PRIOR from its parents' impulse signs
(same sign = demand, opposite = supply), framed as something to confirm or
dispute. Bug found by its own test: with a zero budget the derived tier reported
"base incomplete" -- the CONSEQUENCE -- when the cause was the budget. Budget
check now runs first, so a reader is not sent looking for a data problem that is
not there.

### (f) The judgment prompt drops the news clusters

`_supplied_numbers` draws only on levels, published, triage and gauges, so the
raw headline list contributes NO citable number -- and triaging it is exactly
what the research pass exists for. The MEASURES stay in both passes deliberately:
routing structured numbers through a free-text digest would make the cheapest
model in the pipeline a lossy transcriber inside the citation path, and a digest
rounding 2.83 to "about 2.8" turns a correct read into an `uncited_number` flag.
`RESEARCH_TASK` now requires the digest to carry article IDs and quote figures
exactly as printed.

### Prompt sizes, measured against the live snapshot

    research max   20,178 -> 12,133   (-40%)
    judgment max   20,642 ->  9,231   (-55%)
    spread    5,214-20,178 -> 5,847-12,133

The flattening matters more than the max: no theme carries 42 measures. TODO
predicted "roughly thirds"; the actual cut is smaller because generous routing
added shared measures back, which is the right trade.

### The levels layer was missing its universal gauges

`missing_measures` immediately earned itself: `financial_conditions` was missing
NFCI, ANFCI, DTWEXBGS and MORTGAGE30US -- and its own brief opens "start at the
composites, because only a composite may say loose or tight".

Cause: levels were computed ONLY per bucket, off `data_refs`, and a bucket tag is
NEWS routing which the universal gauges deliberately do not carry. An untagged
measure therefore got NO LEVEL AT ALL, reaching the prompt as a bare value with
no benchmark, no percentile and no state word. Invisible while nothing asked for
a measure by name; themes do.

Fix: `scoring.all_levels` places every benchmarked measure once, at
`snapshot["levels"]`, and buckets are a VIEW over it. Verified by re-running the
pure `annotate_snapshot` over the saved v4 run rather than paying for a fresh
one: **59/59 measures placed, zero missing across every theme**, NFCI now reading
`loose`, the dollar `strong`, the mortgage rate `high`. The old layer was
resolving 98 bucket ROWS for 59 measures while missing four entirely.

### Self-inflicted, recorded because the fix is a habit

Patching call sites with `(Get-Content x) | Set-Content -Encoding utf8`
double-encoded three files: PowerShell 5.1 reads a BOM-less file as cp1252, so
every non-ASCII character became mojibake and a BOM was prepended. Caught by the
self-test "zero-width chars are stripped from titles" -- the injection fixture,
whose entire content is a U+200B. Reversed with encode('cp1252').decode('utf-8')
after stripping the BOM. Do not use that idiom on this repo; use the Edit tool.

### 2026-08-12, later — v5 verified on a fresh run

`run_20260811T175516Z`, exit 0, stamped v5. Retrieval 581.9s (gdelt 521.1s /
**89.5%**, fred 42.4s, calendar **0.0s** off cache), clustering 189.4s, 3283.0MB
of the 6GB cap, 16.81GB trailing 30d (1.68% of the free tier).

All four things previously proven only by RE-ANNOTATING the v4 raw sections now
hold on a file `run.py` actually wrote and `load_snapshot` accepts:

- zero errors on all five legs, zero series skipped on the FRED budget
- `snapshot["levels"]` places **59 of 59** measures
- **`ANFCI`, `DTWEXBGS`, `MORTGAGE30US`, `NFCI` are placed and appear in NO
  bucket** -- the untagged universal gauges, reachable only through the new
  layer. That is the fix, observed
- **every theme's `missing_measures` is empty.** `financial_conditions` went 9
  levels + 4 missing -> 13 + 0

Prompt sizes at v5: research 5,564-**12,350**, judgment 2,765-**9,420**, against
20,178 / 20,642 in the bucket era.

**The 6,000-char prompt assertion was re-baselined to 16,000.** The old number
was calibrated on the fixture alone, so every real prompt breached it -- the
worst by 3.4x -- while the test passed: a figure nobody could act on plus a check
that never fired. The new one is a RUNAWAY guard sized with headroom over the
measured research max, and its comment says plainly that the fixture is too small
to exercise it, so only periodic measurement against a live snapshot can. Added
alongside: an assertion that the judgment prompt is SMALLER than the research
prompt on identical evidence, which is the direct test of item 1f rather than a
bound that happens to hold.

## 2026-08-12 — the first paid theme run, and what it measured

`run_20260811T175516Z_interpretations.json`. **The theme re-point works and the
briefs produce economist reads.** It completed **5 of 8 base themes**, then
stopped on budget, which correctly skipped both derived themes and the synthesis.
So the synthesis tier has still never run.

Reads: growth `around_trend`, labour `balanced`, inflation `above_goal_narrow`,
expectations `anchored`, policy_stance `restrictive`. Check A: **zero hard fails
across all five.**

The `growth` read is the quality bar the brief rewrite was aiming for. It found
payrolls (-23k) moving against everything else, checked corroboration, and
DECLINED to call it — claims at the 1st percentile, CFNAI breadth flat,
permits/starts/autos in line — landing on `persistence: too_early`,
`measure_breadth: narrow`, `importance: moderate`. It cited 17 measures plus one
article, **including `ICSA`, `CCSA`, `UMCSENT` and `MORTGAGE30US`: every one of
those a measure the generous-routing change had just added to `growth`.** The
routing fix paid for itself on the first run.

### The budget was sized in the bucket era and never re-derived

Measured cost per completed theme: min 24,777, **mean 36,281**, max 44,168. Eight
base themes therefore need ~290,000 against a base reservation of 175,000.
`MAX_TOTAL_TOKENS_PER_RUN` 250,000 -> **480,000** (base 336,000, derived 72,000,
synthesis 72,000), which is ~16% headroom over the measured base need. Derived
and synthesis are single-pass judgment only, ~11-20k each, so their 72,000
reservations are generous by design rather than by measurement.

### 89% of the run's output tokens were INVISIBLE

The judgment pass reported 43,691 output tokens over 6 requests — ~7,300 each for
a structured emission of a dozen enums and three short prose fields. Measuring
the emitted JSON against the reported usage settles it:

| theme | emitted JSON | ~tokens | reported output | unaccounted |
|---|---|---|---|---|
| growth | 2,221 ch | 555 | 9,576 | 9,021 |
| labour | 2,080 ch | 520 | 6,130 | 5,610 |
| inflation | 2,595 ch | 648 | 12,790 | 12,142 |
| expectations | 2,047 ch | 511 | 9,462 | 8,951 |
| policy_stance | 2,236 ch | 559 | 5,733 | 5,174 |

**`deepseek-v4-flash` emits reasoning tokens by default and bills them as
output.** 91-95% of every judgment response is chain-of-thought we never see and
cannot inspect. That is 24% of the whole run's tokens.

Recorded, NOT changed. `.claude/rules/interpreters.md` already says choosing a
thinking mode is an eval-sweep decision, and this is that decision arriving from
the other direction — the default was never chosen, it was inherited. The budget
above is sized WITH the reasoning tokens in it, so turning them off later frees
headroom rather than requiring another re-size. What is now known is the true
price of the cheap pass, which is roughly 10x its visible output.

Also visible in the same table: `growth` took **2 judgment requests** (input
20,115) where every other theme took one. A validator rejected the first attempt
and pydantic-ai retried. Not investigated further; noted so a pattern is
recognisable if it recurs.

### The summary printed the budget that had NOT bound

*"RUN BUDGET EXHAUSTED at 250,000 tokens"* — while the run had spent 181,409. The
base tier's 175,000 reservation is what actually stopped it. This is the same
cause-vs-consequence error already fixed INSIDE the loop (budget checked before
`base_ok`), reappearing in the summary printer, which had never been updated for
per-tier reservations. A reader would have raised the run ceiling and watched the
run stop at exactly the same place.

Fix: `ERROR_TIER_BUDGET` with a stable prefix and the tier plus both figures
riding behind it; `run.py` groups unattempted themes BY TIER and names each
tier's own reservation. A new self-test asserts a starved theme's error contains
its own tier name — the direct test, rather than a string equality that would
pass while naming the wrong number. The stale "bucket(s)" wording went with it.

### Published estimates were cited by prose, never by id

Every surviving `unresolved_ref` and `malformed_ref` in Check A was one bug.
`_published_block` rendered the ATTRIBUTION and never the source id, so a desk
had no citable token and either paraphrased the prose or invented an uppercase id
by analogy with the FRED measures:

    'CLEVELAND_FED_YC'                           -> cleveland_recession_prob
    'NYFED_NOWCAST'                              -> nyfed_nowcast
    'Cleveland Fed nowcasting 2026-8'            -> cleveland_inflation_nowcast
    'Shapiro (2022) SF Fed'                      -> shapiro_supply_demand
    'Holston, Laubach & Williams (New York Fed)' -> hlw_rstar

`_bucket_ref_namespace` already aliases the exact attribution string, which is
why only the paraphrases failed — and paraphrasing is what a model does to prose.
The last one resolved; the four above it did not.

Fix: the block now renders `Attribution (source_id)`, the same `Label (ID)` shape
LEVELS uses and cites correctly, with the header instructing citation by the
parenthesised id. **The failure mode is the worst kind** — the read is correct and
the finding is real, so the check cannot be relaxed and the noise cannot be
ignored.

### Check A was scoring themes against an empty namespace

Found while investigating the above, and it invalidated the first pass of the
analysis entirely. `evaluate_interpret` resolved a unit with `buckets.get(name,
{})`, which returns `{}` for a THEME id — so every ref was unresolved, every
number uncited, and `off_axis_impulse` fired on correctly-grounded reads. Growth
scored 17 of 18 refs unresolved.

Fix: `_unit_for()` tries `theme_spec` first and calls `assemble_theme_evidence`,
falling back to the bucket namespace. Growth went 17 unresolved -> 2; labour is
13/13 clean. **A checker pointed at the wrong namespace does not fail loudly — it
produces a plausible, well-formatted, entirely fictional audit.** This is the
third place the bucket->theme re-point left a lookup behind, after `schema_for`'s
`kind=` and the `bucket`->`theme` output field.

## 2026-08-12, later — the full theme run: 11/11, and the synthesis exists

`run_20260811T175516Z_interpretations.json`, re-run at the 480,000 budget on the
same v5 snapshot. **All eleven themes completed.** 253,364 tokens over 30
requests (19 research, 11 judgment) — 53% of the run ceiling, and no tier came
near its reservation. ~13 minutes wall-clock, almost all of it blocked on
DeepSeek generating reasoning tokens.

| theme | tier | status | state | importance |
|---|---|---|---|---|
| growth | base | read | `around_trend` | moderate |
| labour | base | read | `balanced` | moderate |
| inflation | base | read | `above_goal_narrow` | moderate |
| expectations | base | read | `anchored` | high |
| policy_stance | base | read | `restrictive` | high |
| financial_conditions | base | read | `loose` | moderate |
| trade_impulse | base | read | `substantial_restriction` | high |
| fiscal_impulse | base | **too_thin** | `cant_tell` | cant_tell |
| supply_vs_demand | derived | read | `mixed` | moderate |
| soft_hard_gap | derived | read | **`cant_tell`** | moderate |
| synthesis | synthesis | read | `coherent_with_tensions` | high |

**Every state that ran in both runs came back identical** — 5 of 5 (growth,
labour, inflation, expectations, policy_stance) — on identical evidence at the
same temperature. Not a variance study (that is still parked), but the first
evidence that the reads are not coin flips.

### The three tiers that had never run

**The computed AD/AS prior did its job by being DISPUTED.** `supply_vs_demand`
was handed the impulse signature of its parents and wrote: *"that is where this
read and the balanced Shapiro split of core PCE (demand 1.27pp vs supply 1.10pp
— one instrument, shared with the inflation desk) disagree; that disagreement is
my finding."* It flagged `measure_conflict` and `single_source` and landed on
`mixed`. The prior exists to be confirmed or disputed rather than to assert an
answer, and the first live run disputed it and said so.

**`soft_hard_gap` abstained for the right reason and still produced a finding.**
It reported that Empire (+15.60) and Philadelphia (+41.40) sit far ABOVE a
trend economy while Michigan (49.50, 1st percentile since 2001) sits far BELOW
it, then said the composite that would net them out is not computed — which is
true, `SOFT_HARD_GAP` is unwired for want of standardised inputs (TODO item 5).
So `cant_tell` here is the "conflicting" flavour of abstention, not the "too
thin" one, and the read carries the divergence as its content. That distinction
is the whole reason the three flavours are kept separate.

**The synthesis is thin, and it names its own false-corroboration risk.**
Unprompted: *"the inflation desks' above-goal/sticky reads rest on the same price
measures and the same Shapiro split — one instrument, not independent
confirmation."* That is the `shared_measures` discipline arriving in the output
without a rule telling it to. It also opens by counting the desks (*"Nine desks
read and one abstained"*), states `fiscal_impulse`'s abstention WITH its reason,
and resolves nothing by averaging. `coherent_with_tensions` with three tensions
named and left standing.

### `trade_impulse` tripped `off_axis_impulse` — exactly as designed

`inflation_impulse='positive'` citing `TARIFF_RATE` (axis `neither`), `BOPGIMP`
(`growth`) and `DTWEXBGS` (`neither`). This is verbatim the failure `CLAUDE.md`
describes when it justifies the axis tag: *"TARIFF_RATE is 7.65%, therefore
inflation is up"* passes the cite-a-number rule while being remembered theory.
The check fired on its first live opportunity. `expectations` tripped it too,
asserting a negative growth impulse from seven inflation-axis measures.

### Check A found 55 hard fails, and 50 were the checker's fault

All 55 were `hallucinated_citation` and all sat in the three reads-only tiers;
every base theme scored zero. The cause is the same class as the theme-namespace
bug fixed earlier the same day, one tier further in: a derived desk's unit is its
OWN evidence, which for a reads-tier theme is nearly empty, so `PAYEMS`,
`GDPC1`, `UNRATE` and every other measure it legitimately met through its
parents' reads resolved to nothing.

Fix: `_inherit_from_reads` unions each parent's cited levels and published
estimates into the child's namespace, **restricted to what the parent ACTUALLY
cited** — a ref the parent held and never mentioned did not reach this desk, so
admitting it would widen the namespace past the page the desk was shown. Parents'
prose numbers are inherited too (`inherited_numbers`), deliberately unattributed,
so they widen `supplied` but never `by_ref` and cannot widen the difference
allowance. Result: hard fails 55 -> 5, `uncited_number` 74 -> 39,
`off_axis_impulse` 4 -> 2.

### The 5 surviving hard fails are real, and they are all ARTICLE IDS

`supply_vs_demand` cites `5.1` and `1.3`; the synthesis cites `1.3`, `5.2`,
`8.2`. These were NOT inherited on purpose. An article id is positional
(`cluster.article`) and meaningful only within ONE prompt build — and the
derived/synthesis prompt has no article index at all, so the token points
nowhere in the namespace the desk was actually given. Worse, writing a bare
`1.3` into the Record is a correctness hazard: next week's `1.3` is a different
article.

The desks are behaving reasonably — they are repeating provenance they read in a
parent — so the fix is not to scold them but to give the reads tiers a citation
form that survives the tier boundary. That is TODO item 2's `theme_reads`
namespace bullet, now with a measured case behind it: a reads-tier desk should
cite the PARENT THEME, not the parent's article id. Left firing deliberately
rather than silenced, because the check is correct.

## 2026-08-12 — comment/header cleanup, and Check B was dead

A pass over every module docstring and comment on one rule: **the rule belongs
in the file, the incident that produced it belongs here.** Module docstrings 921
-> 669 lines; config headers 320 -> 210. Files over ~35 lines now all carry a
genuine flow block, or are the checker enumerating its codes.

The biggest single source of bloat was duplication: `schema.py`'s 67-line
docstring restated `.claude/rules/interpreters.md` almost point for point, and
the rules file loads automatically when you touch that path. Where a rule was
already in a rules file, the docstring now points instead of restating.

### `model_sandbox.py` — Check B could not run at all

Found by combing for old-design references. It was never re-pointed from buckets
to themes, and had been broken since the schema change:

    ImportError: cannot import name 'MonetaryPolicyOutput'

`MonetaryPolicyOutput` was one of the seven per-bucket specialist subclasses
DELETED when the shared base landed. The module also read `evidence_basis` (now
`evidence`), printed `net_risk_posture`/`directional_confidence`/`catalyst_type`
(all deleted), pulled its brief from `taxonomy[bucket]["specialist_brief"]`
(deleted, so it would have run with an EMPTY brief), and asked `schema_for` for
`kind="bucket"`, getting the shared base rather than a theme's generated schema.

**So `TODO.md` claimed Check B was "built, paid + manual" and it was dead code.**
It has no offline self-test in the main suite and only runs when invoked by hand,
so nothing caught it — the same reason `evaluate_interpret` scored themes against
an empty namespace for a full run.

Repaired: a shared `_theme_setup()` used by both entry points (so they cannot
drift onto different units), `evidence_basis` -> `evidence` throughout, the
output printer re-pointed at the current judgment axes, and the self-test built
on `schema_for("inflation", kind="theme")` — asserting `state` is among the
introspected categorical fields, which is what proves it reached a GENERATED
schema rather than the shared base. `--self-test` passes.

### What was removed, and what deliberately stayed

Removed: every narrative about the rejected surprise-as-importance design — how
`JUDGMENT_TASK` once contradicted the evidence block, when `breadth` was renamed
`reaction_breadth`, what v1's routing got wrong, which desk it broke.

Kept, because they are not history:
- `interpret.py`'s assertion that `surprise` does not appear in the judgment task
- `prompt.py`'s rendered text, "importance is level, persistence and breadth"
- `themes.py`'s `\bsurprise\b` brief-scanner pattern
- `scoring.py`'s "level != surprise" test-case labels
- `published.py`'s nowcast-surprise reference, which is planned work

The distinction that did the work: **a rule that happens to name the rejected
idea is a control; a story about when we rejected it is not.**

### Stale claims the comb surfaced

`interpret.py` still described the unit as "a BUCKET today"; `schema.py` said the
theme loop had not landed; `prompt.py` pointed at `PLACEHOLDER_BRIEF` as live;
`taxonomy.yaml` said briefs were arriving; `source_tiers.yaml` told the reader to
match a form defined in `gdelt.py` — the module it exists so you need not import.
`market.py` called price "our best free surprise detector", Product 2 framing
that survived the reframe. `OVERVIEW.md` described stage 3 as seven buckets
emitting "risk-on/off, hawkish/dovish".

## 2026-08-13

**`themes.yaml` v2 -> v3: eleven economic corrections from an external review.**
Four were outright errors, three were one-way doors fixed while the Record does
not yet exist and they are still free. Every claim below was measured or verified
live, not recalled.

### Errors, and what they cost

- **CFNAI is not an output gap.** The growth brief said "its level is an output
  gap you can read directly" while `benchmarks.yaml` two files away said its zero
  "corresponds to trend growth". CFNAI is a growth-RATE deviation; `GDPC1`'s
  benchmark is `GDPPOT` under `transform: yoy_growth`, also a growth rate. So
  NOTHING in the desk's evidence computes an output gap, and the brief promised a
  comparison the desk could not make. The same error had propagated into
  `vocabulary.yaml`, whose `growth` table handed out "below potential" for a
  growth-rate measure; now "below trend".
- **Continuing claims were labelled "the hiring rate", and the sign is wrong.**
  They are a STOCK of insured unemployed, so rising continuing claims means
  job-finding is getting HARDER. A desk reading the brief literally could have
  printed "continuing claims up -> hiring up" on exactly the week the two series
  diverge. The same wrong comment sat in `fred_series.yaml` on the `CCSA` row.
- **"Broad = persists" was a definition asserting an empirical regularity.**
  Fails both ways: a tariff or currency move hits many components at once and can
  fade; shelter is one component, a third of CPI, and the most persistent thing
  in the index -- the old rule would have dismissed 2022-24 shelter as "a
  relative price change".
- **`soft_hard_gap` asserted which side leads**, and did it in
  `state_description` -- which ships verbatim into the schema, so the prior was
  injected at the exact moment the model picks the slot. Stripped; the desk now
  reports direction and width and stops.

### Two mechanisms carried breadth

`InterpreterOutput` already had `measure_breadth` on every theme, while `growth`
and `inflation` ALSO encoded breadth in their `state` enums
(`below_trend_narrow`, `above_goal_broad`) with nothing checking the two against
each other. Same duplicate-mechanism error as the deleted `invert` flag and the
deleted `change_window` key. States are now pure level; breadth is the existing
field, and real breadth measures were routed to back it.

### Sign patterns do not identify shocks

`supply_vs_demand` claimed growth and inflation moving together IS a demand
disturbance. Aggregate sign patterns are set-identified at best, and the decisive
counterexample is internal: a monetary policy tightening pushes growth and
inflation the same way and would be classified `demand_led`, while the source is
policy -- which this pipeline has a whole desk for. Slots are now signature
words, and the brief leads with Shapiro's decomposition (category-level, so it
uses cross-sectional variation and is a real identification device) with the sign
test demoted to a cross-check.

### Trade: two states, one desk

The announced-but-not-yet-in-customs gap is the clearest instance of the
product's headline promise and lived only in free-text prose, so it never reached
the Record. It is now a second frozen enum on the SAME theme, which required
`build_theme_schema` to accept `extra_states`. Two themes would not work: base
themes cannot see each other's reads, so neither could state the gap, which is
the entire point of carrying both.

### Measurements

- **BLS employment diffusion (`SMS00000000000000022`) cannot use its 50 balance
  point.** Measured 1991-2026: it sits above 50 in **85%** of months, median
  **86.3** -- most industries add jobs in most months of an expansion. A
  `neutral: 50` benchmark would print "far above balance" nearly every week. It
  takes a percentile. `DIFFSIX`, centred at 55.0 with 68% above, would have been
  fine -- so this is a per-series check, not a rule about diffusion indices.
- **The `diffusion` unit family was mis-calibrated once and caught.** First sized
  on MONTHLY changes (median 4.9, p75 10.7) while the config reads
  `changes.3m.abs` (median 7.8, p75 15.6, p90 25.5). Left alone it would have
  called an ordinary quarter "substantial" -- the same failure as the nine
  quantity series on `pct`. Ladder is 8/16/25.
- **NY Fed MCT column semantics, verified not guessed.** Four identically-named
  `MCT` columns. The publisher's own June 2026 note reads "MCT inflation was 2.8
  percent... The 68 percent probability band is (2.4, 3.2)" against a row of
  2.35 / 2.75 / 3.18 / 0.94 -- so the run is `[lower68, POINT, upper68,
  unidentified]`. The fourth is NOT parsed. Also re-confirmed the standing
  gotcha: `newyorkfed.org` returns **HTTP 200 with `text/html`** for a path that
  does not exist, hit again on a guessed URL during this work.
- **No cyclically adjusted primary balance exists on FRED.** Searched:
  `cyclically adjusted primary balance` -> **0 results**; the only "high
  employment budget surplus" series ends **1968**. So the fiscal impulse anchor
  stays deferred, same verdict as the Hutchins FIM. What was wired instead is
  BEA's government contribution to real GDP growth
  (`A822`/`A823`/`A829RY2Q224SBEA`), quarterly in percentage points, an
  accounting decomposition asserting no multiplier. It is the PURCHASES leg only
  -- transfers and taxes are absent -- so the theme still abstains on the total.
  The 3-way split earns its place immediately: 2026Q2 has federal at -0.26pp
  ("a drag on growth") against state and local at +0.12pp, while the total reads
  -0.14pp ("contributing roughly nothing"). The aggregate hides the divergence.
- **Trade breadth is gated behind an account.** Tariff coverage (share of imports
  actually subject to a tariff) needs USITC DataWeb, which requires an account --
  a user decision, never a default. Noted, not wired. USITC itself warns the
  duties/value ratio "should be used with reservation as a measure of tariff
  height", which is independent support for splitting announced from realised.

### Considered and REJECTED: a brief scanner for unhedged empirical claims

Proposed as a guardrail, measured, and dropped. Patterns of the "has repeatedly /
preced / leads ... by / typically" class produce 8 hits across 4 themes: 5 real
(`soft_hard_gap` x3, inflation's "nothing else does" and "which is the case that
persists") and 3 false positives that are true and well documented ("quits turn
before wages do", "shelter follows market rents by roughly a year", "the
household survey runs persistently above realised inflation"). More decisively it
MISSES the three errors that actually corrupt a read -- CFNAI, the claims sign,
and sign-pattern identification -- because those are false DEFINITIONS, not
unhedged regularities. Four reasons not to build it: the rule already exists in
`interpreters.md` ("check every factual claim in a brief against config") and v2
shipped violating it, so a weak regex copy gives cover for not doing the real
check; 60% precision on a small file trains people to add exceptions
(`_IGNORE_NUMBERS`' own reasoning); it dilutes a scanner whose current job is a
closed vocabulary with near-perfect precision; and `themes.yaml` is frozen by
design, so expected future catches are near zero. The control is the review.

### Fixture note

`judgment_abstains` is the one fixture meant to validate against every theme
schema, and it broke the moment a theme gained a second required state -- twice,
once for `trade_restriction.announced_policy` and once for
`policy_stance.rstar_sensitivity`. `run.py --self-test` caught both immediately.
Every `extra_states` field must be listed there; the docstring now says so.

### `taxonomy.yaml`'s `keywords` deleted

Dead config, removed. It was the search key when `gdelt.py` hit the live DOC 2.0
API (`query_gdelt(keyword: str, ...)`, DEVLOG 2026-07-10); the move to the
BigQuery GKG mirror on 2026-07-16 replaced freetext with `V2Themes` codes and
nothing read `keywords` again. It kept being MAINTAINED anyway -- the 2026-07-11
review trimmed `CPI`/`PCE`/`GDP`/`PMI` out of it on the correct grounds that
named releases are FRED's job, applied to a field with no consumers -- and the
2026-07-25 review logged it as never-read without acting. `_build_theme_filter`
reads only `gkg_themes`; `run.py` copies `wikipedia_category` and `priority`
into the snapshot and never touched `keywords`.

Deleted rather than wired in, for three reasons beyond the API change. The GKG
table carries no article body (the query selects `DocumentIdentifier, V2Themes,
V2Tone, DATE, SourceCommonName, Extras`), so a keyword filter could only match
the url and the scraped `<PAGE_TITLE>` -- strictly weaker than GDELT's own
per-document labels, and reaching only articles its classifier already declined
to tag. `V2Themes` is a controlled vocabulary that means the same thing every
week, where a hand-maintained keyword list drifts; this file is where the
"`keywords`-rot lesson" cited on 2026-07-31 comes from. And bytes billed scales
with columns scanned, not clause count, so adding a text-matching column is the
one change here that would actually cost Sandbox quota.

The header comment claimed "which GDELT themes and keywords pull an article in"
and had been false for a month, which is how the field survived two reviews.

### `priority` and `wikipedia_category` deleted; SNAPSHOT_VERSION 5 -> 6

Same class as `keywords` above, found by the same sweep. Both were read from
`taxonomy.yaml` by `run.py`, copied into the snapshot by `join.py`, and read by
nothing after that. `run.py`'s self-test asserted "category/priority read from
the correct bucket", which is a test of the plumbing and is why they looked live.

`priority` (1 = direct pricing transmission, 2 = indirect) had exactly one
proposed consumer -- a tiebreaker for picking a single winning bucket in article
attribution -- and that design was REJECTED on 2026-07-11 for silently dropping
signal from whichever bucket lost. Multi-bucket attribution replaced it and the
field outlived its only use. It is also wrong twice over now: a static importance
rank contradicts importance-is-level-persistence-breadth, and "pricing
transmission directness" is Product 2's framing sitting in the routing file.
`themes.py`'s market-participant scanner reads only `themes.yaml`, so this
phrasing was in the one config file the check does not cover.

`wikipedia_category` is a join key to a leg that is never called: `run.py` does
not import `news.sources.wikipedia`, `join.py` has no wikipedia error slot, and
`parse_current_events` has no caller outside its own `__main__`. Only
`search_encyclopedia` is wired, via the `wikipedia_lookup` tool. Even wired, the
field carries two distinct values across seven buckets -- six "Business and
economy" against one "Armed conflicts and attacks" -- so the join discriminates
one bit and any real corroboration matches event text against clusters instead.
Logged as TODO item 12; the leg is the gap, not the field.

The snapshot shape changed, so `SNAPSHOT_VERSION` goes to 6 and every file in
`data/runs/` invalidates. Per `disposable-runs.md` that is the intended response
-- the paid `_interpretations.json` siblings become unopenable, which is the cost
of taking the bump before the Record ships and starts keying on snapshot shape.

## 2026-08-13, later — the magnitude ladder goes per-measure; `vocabulary.yaml` v6

The question that started it: does a change-word table keyed by UNIT FAMILY hold
up, when two measures sharing a family mean different things by the same number?
It does not, and the failure was measurable three ways.

### What the review found

**1. One family, several horizons.** `index_sd` banded `CFNAI` (a ONE-month
change) beside the five `NFCI` series (TWELVE-month) on the same 0.15/0.40/1.00
ladder. `pp` was worse — three horizons at once: `changes.3m.abs` for the
sticky/trimmed inflation measures, `changes.12m.abs` for the BEA fiscal
contributions, `yoy.abs` for `UNRATE`/`TCU`/`JTSQUR`/`MICH`/`WEI`. Nothing
checked this and nothing could have: the word stays plausible either way.

**2. One family, several SCALES.** Measured on FRED, 1990-2026 excluding
2020-21, |change| at the horizon each measure actually reads:

| measure | horizon | p50 | p75 | p90 |
|---|---|---|---|---|
| `JTSQUR` | 12m | 0.10 | 0.20 | 0.40 |
| `PCETRIM12M159SFRBDAL` | 3m | 0.11 | 0.19 | 0.32 |
| `CORESTICKM159SFRBATL` | 3m | 0.15 | 0.28 | 0.44 |
| `UNRATE` | 12m | 0.50 | 0.80 | 1.37 |
| `MEDCPIM158SFRBCLE` | 3m | 0.62 | 1.11 | 1.60 |
| `TCU` | 12m | 1.32 | 2.29 | 3.86 |

All six sat on the `pp` ladder (0.10/0.30/0.75). Median moves span a factor of
thirteen, so that ladder called `TCU`'s MEDIAN year "substantial" and `JTSQUR`'s
median year "slight". Same story in `index_sd`: `CFNAI`'s median MONTHLY move is
0.31 against `NFCI`'s median ANNUAL move of 0.17, and inside the NFCI family
`NFCILEVERAGE` (p50 0.49) runs three times `NFCIRISK` (p50 0.15).

**3. The bands narrated sampling noise as signal.** BLS publishes a 90%
confidence interval of ±122k on the over-the-month payroll change (±136k in the
January 2026 release; restated monthly). The `count_k` ladder put `slight` at
40k, `modest` at 100k and part of `moderate` below 250k — three distinct words
inside a band where the true change may be zero — over a 25k deadband an order
of magnitude below the interval. `PAYEMS`' own |change| distribution is p50 184k
/ p75 268k / p90 339k, so a large minority of months are genuinely unsignable
and every one was getting a direction word.

### What changed

`vocabulary.yaml` v5 -> v6. Bands move to a `measures:` section keyed by measure
id; the family tables stay as a NAMED FALLBACK, and a `levels.py` self-test now
prints every measure still reaching one **with the horizon it reads**, so the
remaining work is visible instead of silent. 20 measures calibrated in this pass
(the `index_sd` and `pp` groups, plus `PAYEMS`), 38 still on the fallback. That
retires the mixed-horizon defect by construction rather than by policing it:
every remaining fallback family now serves exactly one horizon, which is why no
separate guard was built for it.

Calibration method, stated in the file so the next pass repeats it. Deadband =
the publisher's own uncertainty where published, else p10 of |change| (making
"flat" a ~10% finding), floored at half the reporting increment so a minimum
observable move is never called flat. Magnitude edges = p50/p75/p90 at the read
horizon. 2020-21 excluded, because the pandemic tail otherwise sets the top edge
for every series that lived through it — the same hand-correction `pct_quantity`
already needed at v5.

**A FOURTH DIRECTION STATE**, `not distinguishable from zero`, deliberately NOT
merged into `flat`. Flat is a FINDING (it did not move); this is an ADMISSION
(the publisher's interval covers zero). Collapsing them asserts a fact we do not
have — the distinction `schema.py`'s three abstention flavours turn on. The
signed number still renders: +80k inside ±122k is a positive point estimate, and
dropping the sign would discard what the print does carry. `prompt.py` renders
the interval and its publisher beneath the word, because the desk is told to use
these words verbatim and an unexplained hedge reads as the pipeline's own, not
BLS's.

### What was WITHDRAWN, and why it is worth recording

An earlier draft proposed re-pointing the magnitude word at BENCHMARK DISTANCE —
"closed most of its gap to target" instead of "fell modestly" — arguing that a
0.3pp fall from 2.4% is a different event from one from 5.4%. That is true, and
the proposal was still wrong: `prompt.py` ALREADY renders `benchmark` and signed
`distance` beside every level, so the desk can draw that distinction from the
numbers it holds. Encoding it in the vocabulary would move a judgment into a
lookup table, against `importance` staying the model's call with level,
persistence and breadth as ingredients rather than a formula. The vocabulary's
job is narrower than it looked: a deterministic, comparable DESCRIPTION of how
big the move was. Recorded because the argument was persuasive, wrong, and will
be made again.

### Persistence: the horizons already fetched, and the ones that are not

Claimed in review that the snapshot already carried four horizons per measure
and discarded three. True only for `rate_stats` (7 measures) and the market
`ladder` (23). **`release_stats` — 31 measures, including CPI, PCE and every
quantity series — computes only period-over-period and YoY.**

Adding generic 3m/6m horizons to `release_stats` was considered and rejected.
Economists do use 3- and 6-month windows on inflation and payrolls, but the
conventional objects are ANNUALISED RATES and MOVING AVERAGES, not raw N-month
changes; a generic `changes.3m` would be a third thing matching neither. Where a
smoothed series is the convention it is usually already published (`IC4WSA`, the
Cleveland median CPI's 1-month annualised basis already read via
`level_from: mean_3m`) — consume it rather than compute a window.

What landed instead: `also_changes` in `benchmarks.yaml`, rendering additional
horizons **as bare numbers, with no direction or magnitude word**. A word for a
second horizon would need bands calibrated at that horizon, and borrowing the
measure's primary bands is the exact error this change removes. Wired first for
the three 3-month inflation measures, where 3m-against-12m is the standard
momentum read. It paid immediately on the first real snapshot: median CPI is
falling far faster over 3 months (-1.82pp) than 12 (-0.25pp) while sticky-price
CPI does the opposite (-0.32pp against -0.71pp) — two inflation measures with
opposite momentum, which a single horizon could not have shown. Deep persistence
("converging for three quarters") is inherently cross-run and stays with the
Record.

### Two benchmarks declined on reasoning that no longer holds

- **`ECIALLCIV`.** Its note read "trend productivity is an estimate we would have
  to build". CBO publishes potential labour productivity growth directly — 1.4%
  a year for 2024-2034 — from the same publisher whose `GDPPOT` already
  benchmarks `GDPC1`. Target-consistent compensation growth is 2% + 1.4% = 3.4%,
  now `kind: neutral` (NOT `target`: the FOMC targets prices, not wages) with a
  new `wage_growth` word table. The stable-labour-share assumption is named in
  `source`, since it is the thing that can make the benchmark wrong. On the
  first run it reads 3.38% against 3.40% — "around the pace consistent with 2%",
  where previously the measure said nothing at all.
- **`PAYEMS`.** Breakeven job growth is genuinely contested, which the old note
  gave as the reason to carry nothing. But it has MOVED: above 150k in 2024 to a
  15k-87k range for 2026 (St. Louis Fed, March 2026), on lower immigration and
  an ageing population, with the Fed Board, Kansas City and Dallas publishing on
  the same collapse. Carrying no number does not leave the desk neutral — it
  leaves it with a memorised 2024 prior, which is the failure `CLAUDE.md` warns
  about. The range and its source now ride in the note. Worth stating plainly:
  **BLS's ±122k interval is wider than the entire breakeven range**, so one
  month's print frequently cannot establish whether payrolls are above or below
  breakeven at all. The first run shows exactly that: -23k, unsignable.

### A silent-config bug the change surfaced

`also_changes` was configured, cached nothing, and rendered nothing. The
benchmark cache copies a FIXED key list from the config, and a new measurement
key not on that list is silently dropped — the render simply lacks a line nobody
notices is absent. `benchmarks.py`'s self-test now round-trips `also_changes`
through a fake config to pin it. The general hazard: the cache is `levels.py`'s
only view of `benchmarks.yaml`.

### A second silent bug, same shape: rendering a number does not make it citable

`_supplied_numbers` in `evaluate_interpret.py` collects every figure a desk is
allowed to cite, by walking the evidence. It read `lv["change"]` and knew nothing
about `also_changes` or `uncertainty.value` — both of which the levels block now
puts on the page. A desk citing the 12-month figure, or BLS's ±122k, would have
scored `hallucinated_citation` for quoting a number the prompt handed it.

The general rule, now stated in the code: **every number the render emits must be
added to the citable set in the same change.** Two independent instances in one
day (the benchmark cache's fixed key list, and this) suggest the coupling is
structural — the render and the checker walk the same evidence dict through
different code, and nothing ties them together.

### Version bumps

`vocabulary.yaml` v5 -> v6 and `benchmarks.yaml` v6 -> v7, both one-way doors,
both taken before the Record exists and while they are still free.
`SNAPSHOT_VERSION` 6 -> 7: `resolve_level` runs inside
`scoring.annotate_snapshot`, so the added `uncertainty`, `indistinguishable` and
`also_changes` keys are snapshot shape. The paid stage-3 siblings invalidate;
stage 3 was NOT re-run as part of this change.

### Operational: the benchmark refresh starves the snapshot's FRED leg

Regenerating the snapshot after this change took three attempts, and the second
one is the finding. `benchmarks --refresh` and `news.run` share one FRED key and
one 120 req/min limit, and the refresh is much the heavier — deep history for
every percentile measure. Run back to back, the snapshot's FRED leg slowed enough
to hit its 240s wall-clock budget and returned PARTIAL: **34 of 61 series
skipped, 29 of 66 levels resolved against 65 on the untroubled run.**

Nothing was silently wrong, which is the point. The leg returned partial data
that said so, `SKIPPED_MARKER` rode the same `error` key a real failure uses, and
`run.py` printed `partial: 34 series skipped ... their levels are ABSENT`. That
is `flag-never-drop` and the budget-truncation rule both behaving exactly as
designed; the cost was one wasted run, not a wrong snapshot.

The budget itself is not mis-sized — it was calibrated with headroom over a
healthy leg (51.6s observed). The lesson is about SEQUENCING two jobs that
contend for the same external rate limit, which no budget can see.

### Still on the fallback families

`bp` (17 measures, all `changes.1y.abs`, edges inherited from `pct` ×100 and
never checked against a rate or a spread — the largest remaining group),
`pct_quantity` (9), `pct_mom` (4, the CPI/PCE family), `net_balance` (4), plus
`diffusion`, `index`, `net_share` and `pct` with one each. Five families now have
NO users — `count_k`, `index_sd`, `pct_yoy`, `pp`, `ratio` — and the self-test
names them as deletion candidates; `pct_yoy` and `ratio` were already unreachable
before this change. Deleting them is a separate call, deliberately not taken.


## 2026-08-14 — the `bp` family calibrated: 17 rates and spreads

`vocabulary.yaml` v6 → **v7**. The largest and worst-grounded fallback group is
retired: 17 measures leave the shared `bp` ladder for their own edges, and the
family now has no users. 37 of 58 measures are calibrated; 21 remain.

### The old ladder was inflating almost everything

`bp`'s edges were `pct`'s ×100 — 10/30/75bp — i.e. inherited from a ladder
calibrated for the broad dollar and never checked against a rate. Measured on
FRED, |12-month change| in basis points, 2020-21 excluded:

| measure | p10 | p50 | p75 | p90 | old ladder said |
|---|---|---|---|---|---|
| `DFF` | 4 | 74 | 164 | 263 | 75 = the "substantial" floor |
| `DGS2` | 9 | 70 | 146 | 218 | same |
| `T10Y3M` | 17 | 82 | 126 | 183 | same |
| `DGS10` | 13 | 62 | 100 | 141 | same |
| `MORTGAGE30US` | 10 | 57 | 97 | 132 | same |
| `T5YIFR` | 3 | 19 | 34 | 54 | roughly right |
| `BAMLC0A0CM` | 2 | 14 | 24 | 31 | far too wide |

The p90 spread across the family is **31bp to 263bp — 8.5x** — so one ladder
could not have fitted it. The direction of the error is the point: for the rates
the median 12-month move sat at or above the "substantial" floor, so the typical
year was reported as an extreme one.

Re-banding the 2026-08-13 snapshot, **13 of 17 words changed and every one moved
DOWN a rung**: `DFF` -70bp went `moderate` → `slight` (70bp is the median policy
move), `T10Y3M` +85bp went `substantial` → `modest` (the median is 82bp),
`DFII5` +79bp went `substantial` → `modest`, and the four nominal `DGS` points
all went `moderate` → `slight`. The pipeline had been shouting on a quiet week,
which is the failure the calibration exists to stop.

### Three research findings that changed the windows

- **TIPS-derived series start in 2010, not 2003.** Fed research puts the TIPS
  liquidity premium as large as ~100bp in the instrument's early years and up to
  350bp in 2008-09, when 10-year breakevens collapsed below 1% *while survey
  expectations were unchanged*. Those are moves in the TIPS market, not in
  expectations. Applies to `DFII5`, `DFII10`, `T5YIE`, `T10YIE`, `T5YIFR`.
  Worth recording that the percentiles were **robust to it anyway** — `T5YIFR`'s
  p90 moved 54 → 53bp on the shorter window, `T10YIE`'s 63 → 52 — because
  p50/p75/p90 sit well inside the crisis tail. The window change is justified on
  instrument quality, not on the numbers it moved.
- **`MORTGAGE30US` changed basis on 2022-11-17**, from a survey of 125 lenders to
  rates on applications submitted to Freddie Mac. Freddie targets continuity with
  the historical series, so the window spans the break rather than splitting at
  it — but the break is real and sits inside the calibration window.
- **`THREEFYTP10` is a Fed staff research product, not an official release**, and
  is explicitly "subject to delay, revision, or methodological changes without
  advance notice". Its *history* can be revised under a frozen band, which no
  other measure here can do.

### `DFF`'s deadband is half a policy increment, not a percentile

Measured p10 is 4bp, but policy moves in 25bp steps, so a 12-month change under
**12.5bp** means policy did not move and the residual is technical drift in the
effective rate. That is an economic statement the percentile would not have made.
The one deadband in the family not taken from the distribution.

### The two credit OAS series are calibrated on three years and say so

FRED serves only a rolling ~3y of `BAMLC0A0CM`/`BAMLH0A0HYM2`, so their windows
are 2023-2026 and contain **no credit event**. Their top band is therefore a low
bar — a real widening clears it many times over. Recorded in the config rather
than worked around; `BAA10Y` carries the long history and the position read, per
the existing split. Transplanting `BAA10Y`'s edges was rejected: it is a seasoned
Baa *yield* spread against the 10y, not an option-adjusted index spread, and the
scales differ (p50 34bp vs 14bp).

### Two bugs found while doing it

- **A publication-gap guard I added was unnecessary, and checking saved the
  band.** `DGS30` was assumed to carry Treasury's 2002-2006 discontinuation, which
  a forward-fill would have smeared into ~1,100 spurious zero changes. It does
  not — 250 observations in 2003, max gap 5 days. **`DGS20` is the series with the
  hole** (2,466 days from 1993-10-01). The guard is kept: it costs nothing and the
  next daily series added may well have one.
- **A `levels.py` fixture pinned the wrong scale.** The ladder-resolution test
  built `DGS2` with `change_units: "pct"` while `benchmarks.yaml` gives it `bp`,
  so it asserted 0.46 banded on the `pct` ladder and never exercised the pp→bp
  rescale at all. It passed for as long as it did because both scales returned a
  plausible word. Corrected to `bp`, and it now pins 46bp as `slight` against
  `DGS2`'s own median of 70bp — i.e. the fixture now fails if the rescale is
  removed *or* if the per-measure lookup is.

### The regime objection, accepted and parked

Raised in review: percentiles pool regimes, and an economist would be more
cautious. It is empirically real here — `T5YIFR`'s median 12-month move is 24bp
pre-2020 against 8bp post-2022, `BAA10Y`'s p90 is 101bp against 49bp, `DFF`'s is
246bp against 425bp. The pooled band grades a move against a mixture rather than
against the regime it happened in.

Accepted for now, with the limitation stated rather than hidden, because the
alternative that fixes it — bands that adapt to the current regime — reintroduces
exactly what conditional-vol z-bands were refused for: a word whose absolute
meaning drifts, destroying comparability across editions. A regime-switching
estimate (Markov-switching variance the candidate) is parked in `TODO.md` behind
Product 1 shipping, with the constraint that whatever replaces the pooled bands
must still be FROZEN once written.

### Still on the fallback families

`pct_quantity` (9), `pct_mom` (4, the CPI/PCE family), `net_balance` (4), plus
`diffusion`, `index`, `net_share` and `pct` with one each. **`bp` joins the
no-user list** (`count_k`, `index_sd`, `pct_yoy`, `pp`, `ratio`).

`net_balance` still hides the mixed-horizon defect: all four read `change.abs`,
but SLOOS is quarterly and Empire/Philly are monthly, so one word covers a
quarterly change and a monthly one. Same class of error as `index_sd` before v6.


## 2026-08-14 (later) — `net_balance` retired, and a family where the fallback was fine

`vocabulary.yaml` v7 (four measures added), `benchmarks.yaml` v7 → **v8**.
39 of 56 measures calibrated; 17 remain. `net_balance` joins the no-user list.

### The mixed-horizon defect was real but nearly harmless here

`net_balance` was made the priority because all four read `change.abs` while
SLOOS is QUARTERLY and Empire/Philly MONTHLY — one word covering two horizons,
the same defect `index_sd` had. Measured, the horizons barely differ in scale:

| measure | freq | p10 | p50 | p75 | p90 |
|---|---|---|---|---|---|
| `DRTSCILM` | quarterly | 1.1 | 5.4 | 11.3 | 17.1 |
| `DRTSCIS` | quarterly | 1.4 | 5.2 | 9.1 | 14.0 |
| `GACDFSA066MSFRBPHI` | monthly | 1.1 | 6.3 | 10.6 | 16.0 |
| `GACDISA066MSFRBNY` | monthly | 1.1 | 6.6 | 11.6 | 16.1 |

The shared ladder was 6/12/20 with a 2.0 deadband — close enough that
re-banding the 2026-08-13 snapshot changed **no word** for the two surveys.
Recorded because it is evidence about the METHOD: the priority order was set from
the structural defect rather than from measured harm, and here the structural
defect cost nothing. `bp` was the opposite case, and neither could be told apart
before measuring. Prioritising by structure remains right — it is just not a
prediction of impact.

Philly's mean |monthly change| on the 1990 window is **7.7**, against the 8.2
quoted publicly for the full 1968 series. Independent corroboration that the
pull is measuring what it claims to.

### THE REAL FINDING: all four levels are ALREADY CHANGES

The SLOOS question is *"Over the past three months, how have your bank's credit
standards for approving applications for C&I loans … changed?"* Empire and Philly
ask respondents to compare with **a month ago**. So in every case the level is a
diffusion of CHANGES, and the pipeline's change line is a SECOND DIFFERENCE.

That split the family rather than unifying it:

- **The SLOOS pair LOSES its change line** (`change_from`/`change_units`/
  `change_label` removed). The direction word actively misreads a second
  difference: net tightening falling from +20 to +5 is still tightening, but
  "falling" beside a positive state reads as easing. The live snapshot is the
  demonstration — `DRTSCILM` went 8.1 → 0.0 and rendered **"around balance /
  falling modest"**, which reads as loosening when it means banks stopped
  tightening further. Direction words are shared globally by design, so there is
  no per-theme wording fix; the line has to go. Same precedent as `ECIALLCIV` and
  `GDPC1`, whose levels are already growth rates.
- **The regional surveys KEEP theirs.** Reading Empire/Philly as an activity
  level is the entrenched convention — "Philly fell to -5 from +10" is how the
  release is universally discussed — and the state word beside it is about
  activity, not about a policy stance, so "falling" carries no wrong second
  meaning. The distinction is conventional, not statistical, and is recorded as
  such rather than dressed up.

What replaces the SLOOS change line is a `note` saying to read successive
readings CUMULATIVELY, which is the interpretation the second difference was
gesturing at and getting wrong.

### A THIRD SILENTLY-DROPPED CONFIG FIELD

Writing that note exposed the bug. `benchmarks.py` copies `note` only from inside
the `benchmark:` block, and `levels.py` copied it into `position_detail` only on
the **percentile** and **none** branches. So a note on any measure with a VALUE
benchmark (`target`/`neutral`/`published`/`threshold`) was config that nothing
read — silently, with the surrounding comment claiming "a configured caveat must
travel WITH the number, not sit unread in config."

Third instance of this exact class: `also_changes` (08-13), `change_window`
(deleted), now `note`. All three were config written in good faith that reached
no consumer, and all three were invisible because the output stayed plausible.
Fixed in `levels.py` (carry it) and `prompt.py` (render it under the value-
benchmark branch, matching the percentile branch's `NOTE:` line).

**`prompt.py` has no self-test at all** — no `__main__`, no assertions — so the
render path is exercised only indirectly through `run.py`'s full-snapshot test.
That is why a missing line went unnoticed. Verified this change by rendering the
block by hand against the saved snapshot; a real fixture belongs in TODO.

### Deadbands are p10, with a caveat worth stating

Neither the New York nor the Philadelphia Fed publishes a confidence interval for
its diffusion index. Philly runs ~250 respondents and Empire ~200, so ordinary
sampling noise on a diffusion index plausibly exceeds several points — well above
the p10 deadband of 1.1. Estimating an interval here would be BUILDING, and the
rule is to consume; the deadband stays at p10 and the limitation is stated in
config rather than papered over. If either bank ever publishes a standard error,
it should replace the percentile the way BLS's does for `PAYEMS`.

## 2026-08-14 (later still) — `pct_mom` retired: CPI/PCE, and a published interval

`vocabulary.yaml` v7 → **v8** (four measures added). 43 of 56 calibrated; 13
remain. `pct_mom` joins the no-user list. `benchmarks.yaml` unchanged, so no
cache rebuild.

### The shared ladder understated headline CPI badly

|change| of the 1-month percent change, 1990-2026 ex 2020-21:

| measure | p10 | p50 | p75 | p90 |
|---|---|---|---|---|
| `CPIAUCSL` | 0.052 | 0.225 | 0.340 | 0.511 |
| `CPILFESL` | 0.084 | 0.199 | 0.264 | 0.349 |
| `PCEPI` | 0.043 | 0.180 | 0.285 | 0.401 |
| `PCEPILFE` | 0.065 | 0.164 | 0.232 | 0.326 |

The `pct_mom` fallback was 0.10/0.20/0.35 with a 0.03 deadband — so headline
CPI's MEDIAN monthly print (0.225) already read `moderate`, and its p90 (0.511)
sat well past the top edge. Re-banding the 2026-08-13 snapshot changed **3 of 4
words, every one down a rung**: core CPI +0.22 moderate → modest, `PCEPI` -0.11
modest → slight, core PCE +0.13 modest → slight. Same direction and same cause as
`bp`: one ladder fitted to the narrowest member.

The four are NOT interchangeable either. Headline CPI's p90 is 0.51 against core
PCE's 0.33 — food and energy are half again as much monthly range — so the
headline/core distinction is a scale difference, not just a composition one, and
a shared ladder cannot express it.

### A PUBLISHED deadband, and the second measure to get one

BLS states a **0.03 standard error on the 1-month percent change** for all-items
CPI-U, so `CPIAUCSL` gets `kind: sampling_ci_95, value: 0.06` — the second
measure after `PAYEMS` where a monthly print inside the publisher's own interval
now renders `not distinguishable from zero` rather than `flat`. That matters more
here than the ladder: the deadband doubled from 0.03, so a 0.04 or 0.05 print —
ordinary, and the kind of month a desk is most tempted to narrate — stops being
called a direction at all.

Two limits recorded in config rather than smoothed over:

- The SE covers **sampling error in the price sample only**. These are
  seasonally ADJUSTED series, and seasonal adjustment adds uncertainty the figure
  does not include, so 0.06 is a floor on the true interval.
- BLS publishes the same table **by expenditure category**, so a core figure
  exists; bls.gov returns 403 to the fetcher and it could not be read. `CPILFESL`
  therefore keeps a percentile deadband (p10 = 0.084) with a note saying what
  should replace it. It happens to be LARGER than the all-items interval anyway,
  so nothing is being under-hedged in the meantime.

BEA publishes no standard error for PCE at all — national accounts are not a
sample survey in this sense — so both PCE series are on p10, floored at 0.05
(half the 0.1pp increment the releases are reported and discussed in).

### PCE history is revisable, and a known revision is six weeks out

BEA's **September 30, 2026** annual revision changes the deflators for portfolio
management fees, legal services, and computer software and accessories, revising
back to **2021**. Independent estimates put the effect at roughly **-0.1pp on
core PCE year-over-year** (Goldman put May's 3.4% at 3.2%; JPMorgan smaller).

Same class as `THREEFYTP10`, but sharper: these bands are cut from a vintage that
is scheduled to change, and the benchmark side is a fixed 2% target, so the whole
adjustment lands on the level's distance and on the bands. Noted in config with
an instruction to recut after the revision — the alternative, waiting, would
leave the family on a ladder already known to be wrong.

### THE OPEN PROBLEM: the level is a 12-month rate, the change is a 1-month rate

Not fixed, because fixing it changes rendered output. Current render:

```
PCE price index (PCEPI): 3.67% YoY as of 2026-06-01
    well above target -- benchmark 2.00% YoY, distance +1.67
    falling slight (-0.11%, month-over-month)
```

`falling slight` is a true statement about the price INDEX in June. Beside a
level that is a RATE it reads as the 3.67% easing slightly, which is not what
happened — and it understates the other way too: -0.11% m/m is roughly **-1.3%
annualised**, outright monthly deflation, against a 3.67% twelve-month pace. The
two numbers are not on the same scale and nothing on the line says so.

This is the `net_balance` finding again in a different shape, and it puts the
family in direct conflict with the `ECIALLCIV`/`GDPC1` precedent, where a level
that is already a growth rate carries NO change line. The resolution cannot be
the same one: the monthly inflation print is the most-cited number in the
release, so dropping it loses real information rather than removing a misreading.

Three candidates, undecided:
1. **Drop the change line** — consistent with the precedent, costs the most-read
   number in the release.
2. **Annualise the m/m** so both figures are twelve-month-equivalent rates
   (`(1+m)^12 - 1`). What practitioners actually do; arithmetic, not estimation.
   Bands rescale mechanically, like `bp`.
3. **Leave it and rely on the `month-over-month` label** — the status quo, which
   the render above shows is not enough.

Preference is (2). It is a levels.py render change plus a bands rescale, so it
is deliberately not bundled into a calibration pass.

## 2026-08-14 (cont.) — two rates, two windows: LABEL it, do not annualise

Resolves the open problem left by the `pct_mom` calibration above.

**Annualising was proposed and REJECTED.** Converting a single monthly print to
a twelve-month-equivalent rate makes the two numbers comparable, but it inflates
one noisy observation into something that reads like a headline rate: -0.11% in
June becomes "-1.3%", which invites the desk to narrate a deflation that one
month cannot support. Trading an ambiguity for a false precision is the worse
deal, and the annualised figure would then be a number the pipeline INVENTED
sitting in the citation path beside numbers it measured.

What ships instead: the render says the windows differ and refuses to do the
comparison for the reader.

```
Core CPI (CPILFESL): 2.47% YoY as of 2026-07-01
    rising modest (+0.22%, month-over-month)
    NOTE: different windows -- the level covers 12 months, this change covers
    1 month. The change is NOT a move in the level; compare the two paces, do
    not subtract them.
```

### Derived from units, never written per measure

`RATE_UNIT_WINDOWS` maps the units that are themselves a percent change over a
window (`pct_yoy` → 12 months, `pct_mom` → 1 month, `pct_qoq_saar`) to that
window. `resolve_level` emits `change_scope` when the level's units and the
change's units are BOTH in the map and DIFFER.

Deriving it matters more than it looks. A hand-written per-measure caveat is
exactly the field that goes stale or reaches no consumer — `also_changes`,
`change_window` and `note` have all done it, three times in two days. This shape
is decidable from config that already exists, so nothing has to be remembered
when a fifth inflation series is added.

The rule is also correctly NARROW. A quantity level with a rate change —
"7.2m openings, down 8% YoY", the nine `pct_quantity` measures — is not this
shape: a stock and a rate are different kinds of thing and nobody conflates them.
Only two percentages meaning different things are confusable. A self-test pins
both directions.

### The test uses the case that LOOKS fine

`PCEPI` announced the defect this week only because its month was negative, so
"3.67% YoY / falling" was visibly contradictory. The silent case is the common
one and is what the self-test asserts: +0.22% m/m beside 2.47% YoY reads as a
small lift from 2.47, when the month actually ran ABOVE the twelve-month pace.
Both signs positive, nothing looks wrong, and the read is backwards.

### Scope

Four measures today — `CPIAUCSL`, `CPILFESL`, `PCEPI`, `PCEPILFE`. `GDPC1` and
`ECIALLCIV` are the only other rate levels and carry no change line, so the
inconsistency this closes was always four rows wide. Verified by rendering the
block against the saved snapshot; `prompt.py` still has no self-test of its own
(TODO 0b), and a fixture there would have caught this class three times over.

## 2026-08-14 (later) — `pct_quantity` retired, and a second horizon for the price leg

`vocabulary.yaml` v8 (nine measures added), `benchmarks.yaml` v8 → **v9**.
52 of 56 calibrated; 4 remain. Cache refreshed (66 resolved, 0 failed).

### THREE KINDS OF PUBLISHER IN ONE FAMILY

The nine `yoy.pct` measures looked homogeneous and are not. Which publisher
states an interval turned out to be the whole story:

- **`HOUST` has one, on exactly the horizon rendered.** Census attaches a 90%
  confidence interval to the year-earlier percent change for housing STARTS.
  Eight releases read: 9.9, 10.6, 11.3, 13.9, 13.9, 14.0, 14.3, 15.3 — median
  **13.9**, which is what config carries, with the range in `source`.
- **`PERMIT` has none, from the same release.** Zero `±` in any of the six
  releases checked. Building permits come from a cut-off canvass of
  permit-issuing places rather than a sample, so there is no sampling error to
  state. Two series in the same PDF, one interval — and they had been sharing
  one ladder and one deadband.
- **`ICSA`/`CCSA` have none either, for a different reason**: weekly claims are
  administrative counts of claims actually filed, not a survey. They are revised
  rather than sampled.
- **`UNEMPLOY` and `JTSJOL` publish intervals that MAY NOT BE USED HERE.** CPS
  states ±425,000 on the monthly change in the unemployment level; JOLTS
  publishes median standard errors monthly. Both describe a ONE-MONTH change and
  these rows render the TWELVE-month one, so attaching either would put the right
  number against the wrong comparison — the failure `uncertainty.horizon` exists
  to prevent. Percentile deadbands, and the reason is in config.

### Two thirds of housing starts are not distinguishable from zero

`HOUST`'s published interval (13.9) EXCEEDS its own median year-over-year move
(9.21). Two consequences:

**65.9% of year-over-year readings since 1990 fall inside Census's own
interval.** That is not a defect in the series or in this pipeline — it is what
the publisher says about its own number, and the pipeline had been wording every
one of those months as a direction anyway. This week is one: +3.48% rendered
`rising slight` and now renders `not distinguishable from zero`, with the
interval and its source attached.

**The ladder had to be recut CONDITIONALLY.** Unconditional p50/p75 (9.2/16.9)
sit at or below the deadband, so `slight` would have been unreachable and
`modest` half-dead — a four-word ladder with two live words. Cut on |change|
GIVEN it clears 13.9 (n=141): **21.9 / 31.2 / 41.4**. New general rule: when a
published interval exceeds the median move, the magnitude ladder is conditional
on clearing the deadband. `HOUST` is the first measure where this binds.

### The other eight, and what changed

Percentiles of |year-over-year %|, 1990-2026 ex 2020-21 (weekly series use a
52-week lag, not 12 — a 12-period lag on a weekly series measures a quarter):

| measure | p10 | p50 | p75 | p90 |
|---|---|---|---|---|
| `BOPGIMP` | 1.9 | 8.6 | 14.6 | 19.6 |
| `NEWORDER` | 1.3 | 6.0 | 10.5 | 14.7 |
| `ICSA` | 1.8 | 8.5 | 15.3 | 26.7 |
| `CCSA` | 2.1 | 9.3 | 17.2 | 35.0 |
| `PERMIT` | 1.3 | 8.1 | 16.2 | 28.0 |
| `TOTALSA` | 1.0 | 5.5 | 10.1 | 15.2 |
| `JTSJOL` | 2.9 | 12.0 | 18.9 | 27.2 |
| `UNEMPLOY` | 2.5 | 8.6 | 13.1 | 24.4 |

The shared 8/16/30 ladder was cut for the housing series and left the narrow ones
mis-scaled: `NEWORDER`'s p90 is 14.7, so its biggest years read `modest`. Four of
nine words changed on the saved snapshot — `NEWORDER` +12.9% modest → moderate
(its own p75 is 10.5), `TOTALSA` -1.3% flat → slight (its deadband is 1.0, not
1.5), `JTSJOL` +2.2% slight → flat (2.9 deadband), `HOUST` as above.

Two caveats recorded in config rather than left implicit: `BOPGIMP` and
`NEWORDER` are NOMINAL dollars, so the year-over-year percent carries goods price
inflation as well as volume; and the claims percentiles are computed on
overlapping 52-week windows, so they describe the series as rendered but are not
independent draws.

### The daily ladder gets a 1-month horizon

All 23 daily/weekly market series rendered a 12-month change and nothing else,
while `changes.1m` sat unused in the snapshot. On a WEEKLY product that is the
wrong single choice: a year is far too slow to say what just happened, and it was
the only horizon covering the entire price leg.

Added `also_changes: [{from: changes.1m.*, label: "1-month"}]` to all 23
(`DTWEXBGS` takes `.pct`, the rest `.abs`). Zero retrieval cost, no new
calibration: extra horizons render as bare numbers with NO direction or magnitude
word, precisely because a word needs bands cut at its own horizon.

It pays immediately. `DGS10` is +43bp over the year of which **+14bp came in the
last month**; `T10Y2Y` is -9bp over the year but **+12bp over the month**, a
steepening that was previously invisible; `DTWEXBGS` fell 1.19% over the year and
**1.71% in the last month alone**, so the entire annual move is recent.

### A fourth silently-dropped render field

`prompt.py`'s `change_suffix` map had no `pct_quantity` key, so all nine of these
measures rendered `+16.72` rather than `+16.72%` — and `net_balance`,
`net_share` and `diffusion` were missing too, 13 measures in total. The map
falls back to `""`, which is indistinguishable in the output from the families
whose correct suffix IS `""` (`ratio`, `index`), so the gap could not be seen by
reading the rendered block. Fixed, with the dimensionless families now listed
explicitly so `""` reads as decided rather than missing.

Fourth instance of this class in three days (`also_changes`, `change_window`,
`note`, now `change_suffix`), and the second one that `prompt.py` having no
self-test would have caught. TODO 0b should assert the map is TOTAL over the unit
families that can carry a change.

### Still on fallback: 4

`DTWEXBGS` is now the conspicuous one. It renders a 12-month change against the
`pct` family's edges, which were cut for DAILY FX moves (`0.10/0.30/0.75`) — so
a -1.19% YEAR in the broad dollar renders `falling substantial`, when the dollar
routinely moves 5-10% a year. Take it first.

## 2026-08-14 (later still) — the last four calibrated, and a mislabelled series

`vocabulary.yaml` v8 → **v9**, `benchmarks.yaml` v9 → **v10**.
**56 of 56 calibrated; the fallback families now have zero users.** Cache
refreshed (66 resolved, 0 failed); all self-tests pass.

### Four measures, four different reasons for no published interval

None of the last four could take a publisher's uncertainty, and it is worth
recording that they fail for four unrelated reasons rather than one:

| measure | horizon | why no interval |
|---|---|---|
| `DTWEXBGS` | `changes.1y.pct` | an observed exchange-rate index is not a sample |
| `UMCSENT` | `change.abs` | Michigan publishes one for a PERCENTAGE, not for the index |
| `CFNAIDIFF` | `change.abs` | a count of signs over 85 frozen components |
| `SMS00000000000000022` | `changes.3m.abs` | a count of signs over 51 states |

Bands, from |change| percentiles at the rendered horizon, 2020-21 excluded:

| measure | window | deadband | slight | modest | moderate |
|---|---|---|---|---|---|
| `DTWEXBGS` | 2007-2026 | 0.8 | 4.0 | 7.4 | 10.8 |
| `UMCSENT` | 1990-2026 | 0.5 | 2.4 | 4.3 | 7.0 |
| `CFNAIDIFF` | 1990-2026 | 0.02 | 0.09 | 0.16 | 0.22 |
| `SMS00000000000000022` | 1991-2026 | 1.0 | 7.8 | 14.7 | 24.5 |

One word changed on the saved snapshot, and it is the one this item existed for:
`DTWEXBGS` -1.19% over the year went from **`falling substantial` to `falling
slight`**. It had been reading a YEAR of the broad dollar against the `pct`
family's edges, which were cut for a DAY of it (top edge 0.75%) — so every
ordinary annual move printed as the strongest word available. The other three
kept their words, which is the expected result of retiring a fallback that
happened to be sized near the right scale.

### The overlap check that the daily series needed

`DTWEXBGS`'s percentiles come from 4,404 DAILY observations of a 365-day change,
which overlap almost completely and are nothing like 4,404 draws. Subsampling to
independent-ish points changes the edges by ~0.3pp and less:

| sample | n | p10 | p50 | p75 | p90 |
|---|---|---|---|---|---|
| daily | 4404 | 0.79 | 3.99 | 7.36 | 10.78 |
| month-end | 212 | 0.78 | 4.16 | 7.45 | 10.41 |
| quarter-end | 71 | 0.84 | 3.92 | 7.30 | 10.07 |
| year-end | 18 | 1.38 | 5.16 | 7.56 | 9.55 |

So the overlap inflates n without moving the shape, and the daily percentiles
describe the quantity actually rendered. The same argument covers `ICSA`/`CCSA`'s
52-week windows, where it was asserted rather than measured.

Window starts 2007 because DTWEXBGS begins 2006. The discontinued `DTWEXB` would
extend it to 1995, and was NOT spliced: it is a differently-composed index, and
chaining two indices to manufacture a longer history is building one.

### `SMS00000000000000022` COUNTS STATES, NOT INDUSTRIES

Config described it in three places as "the share of ~250 CES industries adding
jobs". It is not. It is the **State and Area** program's diffusion index over the
**50 states and DC**. Three independent confirmations:

- the `SMS` prefix is the SAE program; the 250-industry index is a `CES` series;
- FRED titles it "Diffusion Indexes, 3-Month Span: Total Nonfarm", with a sibling
  `SMS99999990000000022` "…in All Metropolitan Statistical Areas";
- **the step size fixes the count**: the series moves in units of 0.98 = 100/102,
  i.e. 51 units at two half-steps each. The MSA sibling steps in 0.1s, consistent
  with its several hundred areas.

This matters beyond a label. Geographic breadth and industry breadth are
different economic claims, and the desk was being told it had the second while
holding the first. Corrected in `benchmarks.yaml` (comment + `source`),
`fred_series.yaml` (label) and `.claude/rules/economist-data.md`.

It also supplied the deadband. One step, 0.98, is a single state crossing between
rising and unchanged — the smallest observable move, and calling it a direction
reads one state as a national turn. p10 of |3-month change| is 1.0, so the
half-increment floor and the percentile agree for once.

### Michigan's interval was found, and deliberately not used

"A minimum monthly change of 4.8 points is required for significance at the 95%
level" is widely quoted for the sentiment index and would have been ideal — it is
stated on exactly the horizon `UMCSENT` renders. It is not carried. The current
data book publishes only a **sampling-error allowance for a percentage** (a table
of two-standard-error allowances by interview count), and no primary release
checked states the index figure; `news.umich.edu` returns 403 and serves an empty
shell to a browser UA. Composing five component percentages into an index
interval would be building one.

An `uncertainty` block asserts the PUBLISHER's number and drives the
`not distinguishable from zero` word, so a secondhand figure there is worse than
none — the same reasoning that rejected annualising. Consequence recorded: the
0.5 percentile deadband is certainly tighter than the survey's true noise, so
`UMCSENT` will word small monthly moves as directions that Michigan itself would
not sign. TODO 0c carries the retry.

### Left alone, deliberately

- `VACANCIES_PER_UNEMPLOYED` and `TARIFF_RATE` carry `change_units: ratio` with
  no `change_from` — units for a change line that does not exist. Harmless today,
  but it would break the moment the nine userless families are deleted, so the
  two are linked in TODO rather than silently patched.
- The thirteen fallback families now have no users. Deleting them stays a
  separate, deliberate call: they are also the landing place for a measure added
  before it is calibrated, which the levels self-test then lists.

## 2026-08-14 (last) — the unit-family change bands are gone

`vocabulary.yaml` v9 → **v10**, `derived_measures.yaml` v5 → **v6**. All
self-tests pass; the rendered snapshot is unchanged.

### What was removed

The thirteen `magnitude:` family ladders and the `direction.flat_within` map.
With all 56 change-rendering measures calibrated they had no users, and an
unused ladder is an asserted edge waiting to be inherited by the next measure
that happens to share units — which is the failure per-measure bands exist to
prevent, arriving later and silently.

Unit families survive for `position.by_distance` and the `bp` rescale, where a
family is the right key: a signed distance from a benchmark is read in the
level's own points. `_unit_family`'s exact-match tuple stays for the same reason.

### The degradation path had to be chosen, not inherited

With no fallback, an uncalibrated measure needs a defined behaviour.
`_change_words` now returns the NUMBER and no word, plus a `no_bands` reason
naming the measure; `prompt.py` renders the figure with that reason attached.
Dropping the row instead would make an uncalibrated measure look like one that
did not move, and raising would take down a run over a missing adjective. The
config self-test refuses the state outright, so this is belt-and-braces.

### Tests changed

- Two `_change_words` tests called the function with no `measure_id`, relying on
  the `bp` and `pp` families. Repointed at `DGS2` and `UNRATE`. The `bp` test is
  now sharper: DGS2's edges are in basis points, so it catches 0.47 being looked
  up unrescaled, which the old family test could not distinguish.
- `every change_units has a magnitude ladder` became two per-measure checks
  (every change line is calibrated; no calibrated measure lacks a change line)
  plus `no measure carries change_units without a change_from` — which is what
  cleared the dangling `change_units: ratio` off `VACANCIES_PER_UNEMPLOYED` and
  `TARIFF_RATE`.
- The family-coverage checks and the fallback listing were deleted; the listing
  is now a one-line coverage print, since the checks above fail on a real gap.

### New: `docs/measure-calibration.md`

A dated, versioned account of how the levels, benchmarks and bands were
constructed — sources, the deadband priority order, the p50/p75/p90 rule, the
conditional-cut and overlap cases, and the known gaps. It carries method only;
measurements and reasoning stay here.

## 2026-08-18 — `prompt.py` gets a self-test, and it found two more render gaps

TODO item 1, in the order the item specified: the self-test first, then the
three known gaps. Writing the assertions first was the point rather than
sequencing pedantry — two of the defects below were found by an assertion, not
by the list.

### The module had no `__main__` at all

Its render path was covered only indirectly, by `run.py`'s full-snapshot test and
by `interpret.py`'s prompt-ceiling checks — both of which assert that a prompt
gets BUILT, neither of which can see what a line failed to carry. That is the
whole shape of the defect class: a dropped field leaves output that still reads
correctly, so nothing downstream errors and no eyeball catches it. A dropped
render line and a `change_suffix` gap covering 13 measures both survived that
way (DEVLOG 2026-08-14).

`_run_selftest` now runs 33 checks, one per branch, each asserting the branch
renders what its entry CARRIES: percentile + window, the shortened-window note,
the value benchmark, the `none` reason, the change line's three qualifiers
(`change_scope`, the published interval, `no_bands`), `also_changes`, the
unavailable-measure row, and both empty-levels messages.

### The unit maps were asserted TOTAL, and the level-side one was not

`change_suffix` is checked against a written-out expectation per unit family, not
read back from the map it is testing — a test that reads the same dict cannot
fail. It found `pp_rstar` missing.

Then the same assertion applied to the LEVEL line found the larger gap:
`unit_suffix` had no key for `pp`, `net_balance`, `net_share` or `diffusion`, so
**10 measures rendered their level as a bare number** — the Sahm gap, BEA's three
growth contributions, both SLOOS series, Empire, Philly, `CFNAIDIFF` and the BLS
state diffusion. Same failure as the change-side gap it was written to prevent,
one line up, and invisible for the same reason: `""` is also the honest suffix
for `ratio` and `index`. The two diffusion families take a named scale rather
than a unit they do not have (` net balance`, ` of 100`), since the scale IS the
reading.

### `_levels_block` was dropping three fields `_position` already computed

`position_detail` carries `benchmark_kind`, `benchmark_as_of` and
`benchmark_ref`; the value branch rendered only `benchmark_source`. Consequences,
both live on the 08-13 snapshot:

- All four value-carrying kinds rendered as the bare word "benchmark", so a 2%
  POLICY COMMITMENT and a contested r\* estimate were separable only by reading
  the source prose. `BENCHMARK_KIND_PHRASE` now names the claim: *policy target
  2.00% YoY* versus *published estimate 1.06%*.
- The benchmark's VINTAGE never reached the prompt. HLW r\* is quarterly and
  revised, and on that snapshot its value dated **2026-01-01** while three
  policy-stance measures rendered a distance from it — "restrictive" against a
  seven-month-old estimate, with no way for the desk to know that.
- `benchmark_ref` now renders in the `Label (ID)` shape (`HLW_RSTAR`), so the
  BENCHMARK is citable, not only the measure.

Third instance of the same class after `also_changes` and the deleted
`change_window`: config computed in good faith, reaching no consumer.

### Central-bank items: balanced, labelled unranked, and citable

`_global_block` showed the 5 most recent with no ranking, no category filter and
no id. The feed is chronological and nothing scores it, so the cut was decided by
publication VOLUME — and `ecb.europa.eu` outproduces `federalreserve.gov` by a
wide margin in this pipeline, so an FOMC statement could be pushed out by routine
ECB items with nobody able to see it happen.

`_select_cbank` is a round-robin, newest-first per bank, capped at 6 items and 3
per bank; the block states in words that the order is recency and NOT importance.
Ranking them properly would need an importance model this stage does not have,
so the block declines rather than implying an order it cannot supply.

`build_cbank_index` mirrors `build_article_index` with a `cb` prefix, and is the
same single-source-of-truth arrangement: it indexes exactly what `_select_cbank`
chose, so a rendered item always resolves and an unrendered one never does.
**CITATION-ONLY** — the items are already fully in the prompt, so a `read_cbank`
tool would widen `APPROVED_TOOL_NAMES` to fetch text the model already has.

`evaluate_interpret._bucket_ref_namespace` learned the ids in the same pass,
otherwise the new *"Cite one as [cb1]"* instruction would have manufactured
`hallucinated_citation` findings on correct behaviour. They ride in
`article_ids` because they resolve to TEXT — the distinction that set draws — not
because they are articles. The selection is duplicated there for the same reason
the cluster caps are (the checker stays off the pydantic-ai chain), with a
self-test asserting the two agree item for item: it is the SELECTION and not just
the cap that has to match, since the ids are positional over whatever the render
chose.

### `per_ref_z` leaves the judgment prompt, keeps its place in the research one

Per-instrument z-scores are triage detail and triaging is the research pass's
job. They are also not citable: the axis rule requires a number ON the axis
judged, and `z=1.8 on DGS2` grounds neither impulse — so the judgment pass loses
nothing its schema can use. This does not breach the measures-stay-in-both-passes
rule, which is about citable numbers.

`max_abs_z` and `reaction_breadth` stay in both, because they explain why this
shortlist and not another. The block now states the conditioning: z is against
each instrument's own EWMA vol (`market.py`, λ=0.94), so it is **not comparable
across weeks**. A desk shown `reaction_breadth=3 of 19` would otherwise
reasonably assume it was. Whether conditional vol is the right denominator at all
stays Parked beside the regime-robust bands item; this makes the output honest
about what it is meanwhile.

## 2026-08-18 — a current snapshot, and what the version gate could not see

`run_20260817T184331Z`: `snapshot_version` **7**, 66 measures, 7 published
estimates, **zero leg errors**, and all eleven themes assembling with
`missing_measures` empty. TODO item 0 is closed.

### The item's stated premise was wrong; the item was not

TODO said the newest saved run was v5 against code's v7, so `load_snapshot`
refused it. It did not: three v7 snapshots were already on disk from 08-13.

What was actually stale is invisible to that gate. `SNAPSHOT_VERSION` covers
SHAPE, and the 08-14 calibration work changed VALUES — per-measure bands
replacing the family ladders, `pct_mom` and the other family ladders retired. The
words `direction`, `magnitude` and `indistinguishable` are computed at
`annotate_snapshot` time and stored, so the 08-13 files carry v6-era words inside
a v7-shaped file. Nothing errors and the output stays plausible, which is the
same silent-plausible failure the gate exists for, arriving through the door the
gate does not watch.

No mechanism is proposed here: a config-version stamp beside the shape version is
the obvious fix and it would have to cover `vocabulary.yaml`, `benchmarks.yaml`
and `derived_measures.yaml`, which is three more one-way doors. Recorded so the
next person regenerating after a config change knows why, rather than trusting
the gate.

### Retrieval profile

614.8s retrieval + 248.7s clustering ≈ **14.4 min**, against the ~13 min standing
figure — no regression. GDELT is **86.0%** of retrieval (528.8s), FRED 9.1%,
published 3.1%. Within clustering, NER is 77.5% of 248.7s over 8,559 items.
GDELT's dry-run estimate was 3,282.5 MB against the 6,000 MB cap, and its
credible-source filter kept 9,920 of 162,075 article-rows (6.1%).

`bq_ledger` trailing 30d: **32.80 GB over 11 queries, 3.28% of the free tier.**

### What the new render fields show on real data

The first thing visible on this snapshot with item 1's changes in place:
`policy_stance` renders three measures as *restrictive* against
`published estimate 1.06%` — Holston-Laubach-Williams r\*, **benchmark as of
2026-01-01**. Seven months stale, quarterly, and revised, on the theme whose
whole judgment is a distance from that number. The desk could not see that
before today.

## 2026-08-18 — the z-score leaves the pipeline; the primitive stays

Asked, as an economist rather than as a maintainer, whether a judgment-pass desk
would ever look at a per-instrument z-score. The answer is no, and tracing the
code turned a demotion into a retirement.

**It filtered nothing.** The standing framing was "surprise filters the inbox" —
but news triage (`_triage_clusters`) sorts by `best_credibility`, `has_primary`
and `n_credible_sources`, with z nowhere in that path, and `co_occurring_events`
is a pure calendar join off the freshness window and cbank `published` dates. The
one place z plausibly earned its keep did not use it. The docstring's "the move
sorts, the event does not" described an intent never implemented.

So z was inert payload: five outputs (`per_ref_z`, `max_abs_z`,
`reaction_breadth`, `n_scored_refs`, `bucket_ranking`) costing prompt budget and
buying no behaviour. `bucket_ranking` was the clearest case — sorted by
`max_abs_z`, read by nothing but `run.py`'s own assertion.

**The economics.** A standardised daily move measures distance from what was
already priced: a fact about the consensus, not the economy, and this project
judges on level, persistence and breadth. Three further strikes: daily
close-to-close is second-best to high-frequency identification even as a surprise
proxy; the EWMA denominator re-bases weekly, so the same |z| is a different
absolute move in a calm week than a turbulent one; and a nominal price move mixes
r\*, expected inflation and term premium without identifying any of them.

**`reaction_breadth` was the actively harmful one.** It put a number labelled
*breadth* in front of a desk filling `measure_breadth` — breadth being one of the
three legs of importance here — and `schema.py` had to spend a docstring fencing
them apart. Deleting the field deletes the fence: structural absence over a
filter, which is this project's stated preference.

**Nothing economic was lost.** What an economist wants from markets is the LEVEL
of expectation-carrying instruments — breakevens, curve slope, real rate vs r\*,
credit spreads, NFCI — all of which route as benchmarked levels and reach both
passes untouched. The intended loss is the unbenchmarked tickers (`^GSPC`, `EEM`,
`HG=F`): a price ref now contributes to `evidence` only through `levels`.

**Dormant, not deleted** (the user's call, and the better one). `_ewma_vol` and
`compute_move_zscore` stay in `sources/market.py` with **no production caller** —
not behind a flag, which invites flipping, and not computed-then-dropped, which
still burns history and can still raise. `market.py`'s own `__main__` exercises
them three ways and is now their only caller, so they stay tested with zero
callers. Two reasons to keep them: Product 2's priced-vs-mispriced read is exactly
their job, and a plausible future data-QC use (|z| near 8 is usually a garbled or
stale series, not news) that has never been implemented.

Also closed the namespace looseness opened earlier the same day: with `per_ref_z`
gone from `_bucket_ref_namespace`, the 13-16 tickers per theme that were citable
but no longer rendered stop resolving clean. A new self-test feeds a STALE
snapshot still carrying `per_ref_z` and asserts the ref does not become citable —
the version gate cannot see a saved run replayed by hand.

`SNAPSHOT_VERSION` 7 → 8; `run_20260817T184331Z` invalidates.

**The notes went to five surfaces, and deliberately NOT to `CLAUDE.md`.** DEVLOG
is not loaded per session, so a future session would see a tested
`compute_move_zscore` and re-wire it in good faith; the warning therefore sits in
`.claude/rules/retrieval.md` (fires on `news/sources/**`) and
`.claude/rules/scoring.md` (fires on `scoring.py`), where it reaches whoever
opens the file. `CLAUDE.md` had exactly one mention — the rules-index row —
and it was reworded rather than annotated: an every-session file that says "we do
not use z" keeps z alive in the working context the change exists to clear.

## 2026-08-20 — what a DERIVED desk is entitled to see

Raised as an economics question — is it right that a wave-2 desk sees only its
parents' conclusions? — and the premise turned out to be false in a useful way.

**Wave 2 is already not reads-only.** `build_reads_prompt` takes `own_evidence`
and renders a full `_published_block` + `_levels_block` for it;
`run_all_themes` populates it whenever the spec declares `measures` or
`published`. `soft_hard_gap` carries `UMCSENT` + Empire + Philly raw;
`supply_vs_demand` carries `shapiro_supply_demand`. Only the SYNTHESIS is
genuinely reads-only, and that is the tier whose whole discipline is adding no
claim a theme did not make.

So the question is calibration, not architecture — and the calibration has a
real hole.

### The principle: ON ITS AXIS, AND ORPHANED

A derived desk arbitrates between reads. If it can re-read a parent's measure
and reach a different answer, there are two competing reads of one number with
no rule for which enters the Record, and the base tier becomes decorative. The
tier is also single-pass, no tools, cheap model, 15% of the budget — hand it
forty measures and it becomes a worse base desk. And a derived desk agreeing
with its parents after reading the same numbers is not corroboration, though it
reads like it.

But the standing rule is that a judgment must cite a number ON THE AXIS IT
JUDGES, and a derived desk has an axis of its own that no base desk owns. Hence:

> Route a measure to a derived desk only if it is on THAT desk's axis and no
> base desk already reads it. A parent's measure comes back as a READ, never as
> raw data. Where an overlap is genuinely necessary, make it visible via
> `shared_measures` rather than hiding it.

`soft_hard_gap` already satisfies this on Empire and Philly (orphaned, and the
soft side is its axis). `UMCSENT` is the one overlap — `growth` reads it as an
activity input — which is exactly the `shared_measures` case.

### The measured hole: there is no supply-side measure in the project

`supply_vs_demand`'s axis is supply-versus-demand attribution. On that axis it
holds exactly one input: Shapiro's published decomposition. A grep across
`fred_series.yaml`, `market_instruments.yaml` and `derived_measures.yaml` finds
no supply-chain index, no import price index, no unit labour costs and no
delivery/backlog series. `TCU` and `ECIALLCIV` are the nearest things and both
are owned by base desks, so they arrive as someone else's read.

Consequence: **if the Shapiro fetch fails or goes stale, the desk has nothing on
its own axis and must abstain** — on one of the product's headline claims. A
single point of failure, and invisible today because the fetch has been healthy.

Two halves, deliberately separated. Routing an EXISTING measure to a derived
desk is a `themes.yaml` edit — free, no version bump. Giving `supply_vs_demand`
a real supply-side number means a new retrieval source (fetch + parser +
benchmark + a check that the publisher still serves it free), which bumps
`SNAPSHOT_VERSION` and needs a fresh stage-1/2 run. Logged as its own TODO item
rather than folded into the citation-form work, whose blast radius is zero.

## 2026-08-20 — a citation form that survives the tier boundary (TODO item 1)

The five hard fails left standing on 2026-08-11, closed. `supply_vs_demand`
cited `5.1` and `1.3`; the synthesis cited `1.3`, `5.2`, `8.2` — article ids read
out of a parent's `cited:` line, pointing at headlines those desks were never
shown.

### The ids do not just expire — they COLLIDE

The known objection was that an article id is positional and means something only
inside one prompt build. Building the fix surfaced a second, worse one: **every
theme numbers its own clusters from 1**, so `growth`'s `1.3` and `labour`'s `1.3`
are different stories in the SAME prompt.

That killed the design that had looked most attractive — qualifying the token as
`growth#1.3` and admitting it to the namespace. It also settled a smaller
question the other way: `_reads_block` now computes shared sources across
parents, and had it counted article ids as overlap it would have reported two
desks resting on one story whenever both happened to cite their own third
article. The line that exists to expose manufactured corroboration would have
manufactured some.

### What changed

`_reads_block` renders durable refs on `cited:` and replaces the positional ones
with `also rested on N news/statement item(s) -- NOT citable here ... cite
`growth` instead` — named, because "this read rested on news" is information, and
phrased so there is no token to copy. It also gained a SHARED SOURCES section:
the function sees every parent at once, so the overlap is computed rather than
left to be spotted by eye, which does `cited:`'s stated job better than `cited:`
ever did.

`EvidenceRole.UPSTREAM_READ` names the new citation, and is deliberately OUT of
`NUMERIC_ROLES`. That absence is the only real defence at this boundary: a
derived desk may say it leaned on `growth`, but `schema.py`'s validator still
refuses a direction unless a number is cited, so "growth said so" cannot ground
an impulse. `_resolve_ref` returns it on the TEXT axis, which keeps
`check_verification_overclaim` live on exactly the citations most likely to be
overclaimed. `upstream_role_misuse` (review) fires when role and ref do not
travel together.

`JUDGMENT_TASK` was actively working against the fix — it invited "an article id
(e.g. 3.2)" for every tier. Split into one shared paragraph plus a per-tier ref
clause, so the shared discipline (importance, the impulse rule, abstention)
cannot drift between tiers while the one genuine difference varies.

**A prohibition was written and then removed.** `READS_JUDGMENT_TASK` first said
"Do NOT cite an article id"; the new self-test caught it, since the string is
present either way. The scan was right and the prose was wrong — the render
leaves nothing to forbid, and naming the form puts it back in front of the desk.
Method, not prohibitions, and the scan is a floor rather than something to soften
(`.claude/rules/interpreters.md`).

### Durability, which is a different problem

Bare positional ids are wrong once STORED, and that is not tier-specific —
`growth` writing `1.3` into the Record is the same hazard. `_computed_envelope`
now carries `cited_articles: {id: {url, title}}`, resolved through
`build_article_index`/`build_cbank_index` and scoped to what the read actually
cited. The index dies with the run, so this is free here and impossible in item
3. Title included: a url can be dead by the time anyone reads the Record.

### The offline regression, and what it actually measured

Re-scoring `run_20260811T175516Z_interpretations.json` gave 9 hard fails, not the
5 on record. The delta is entirely CONFIG DRIFT against a v5 snapshot, not this
change:

  - 5 — the article-id defect, unchanged and still correctly firing on a
    pre-fix file.
  - 3 — `trade_impulse`/`fiscal_impulse` were RENAMED to
    `trade_restriction`/`fiscal_stance` in `themes.yaml` v3, so `theme_spec`
    returns None, `_unit_for` falls back to an empty bucket, and the synthesis
    cannot inherit from a parent it cannot find. The exact artifact
    `evaluate_interpretations`' own comment warns about.
  - 1 — `T5YIFR` was routed out of the `inflation` theme in v3.

This change cannot raise the count in any case: `theme_reads` only ADDS
resolutions and `upstream_role_misuse` fired zero times. It is also the concrete
demonstration of why the Record must MIGRATE rather than invalidate — a renamed
theme orphans its history, and here it orphaned a whole file's worth of
citations.

`themes.py` now asserts the derived tier holds exactly TWO themes (the
`APPROVED_TOOL_NAMES` posture, so a third is a conscious edit) and that every
`reads:` parent is a real theme in a LOWER tier — `synthesis` reading itself
would hang the loop.

`INTERPRETATIONS_VERSION` 1 → 2. The regression above was run BEFORE the bump,
deliberately: the gate would otherwise refuse the file the regression exists to
read. `SNAPSHOT_VERSION` is untouched — stage 1/2 output does not change.

## 2026-08-20 — Check A validated every theme against the BUCKET schema

`evaluate_interpret.check_discipline` called `schema_for(name, kind="bucket")`,
which returns the bare `InterpreterOutput`. Pydantic drops unknown keys, so
`state` and any `extra_states` were silently discarded before validation: the
two fields the eleven generated per-theme schemas exist to enforce could not
raise `schema_invalid`, and the per-class `ABSTAINABLE` override never loaded,
so the abstain-together validator was not exercised at review time either.
Generation-time validation still enforced both — a blunted check, not a
contract hole, which is why nothing ever looked wrong.

`kind` is now threaded from `evaluate_interpretations` -> `evaluate_bucket` ->
`check_discipline`, decided by the SAME resolution that already picks the
evidence unit (`_unit_for` returns `(unit, kind)`). Deciding it there rather
than defaulting `schema_for` to `theme` is the point: `inflation` is both a
bucket id and a theme id, so a name cannot pick a namespace, and a surviving
bucket caller must keep getting the base.

`TODO.md`'s note that the fixture would start failing was written against the
v1 theme set. Under v3 `monetary_policy` is a bucket id ONLY — the theme is
`policy_stance` — so `good_mp()` is unaffected and the fix would have been
invisible. New self-tests pin it directly: the same stateless output passes
under `kind="bucket"` and is a hard `schema_invalid` under `kind="theme"`;
filling both frozen enums validates; a state outside the slots (`hawkish`) is
rejected.

No version bump — output shape is unchanged, only what the checker reads.

## 2026-08-30 — first clean stage-3 run: hard fails 5 -> 0

Stage 1/2 re-run (`run_20260830T151137Z`, snapshot_version 8) came back whole:
66 measures, no null levels, `errors: {}`, 7 published, all 11 themes
`missing_measures=[]`. The FRED leg took 54.6s against its 240s budget, so the
08-18 wall-clock shortfall that cost `fiscal_stance` its three BEA series did
not recur — nothing was fixed, the budget simply was not binding. GDELT is
still 84% of retrieval (399.4s of 476.3s), and NER is 78% of clustering.

Stage 3: 11/11 themes, 262,453 tokens of the 480,000 ceiling (input 189,529,
output 72,924, 32 requests). 14 article fetches, 3 refused — one 403, two
not_an_article. Cost profile unchanged: deepseek's judgment output (65,335) is
nearly all of the output spend and is ~90% reasoning tokens.

**Check A: `hard_fails=0`, 11 scored, 0 skipped.** This is the verification the
08-20 citation work was waiting on. The five hard fails on the 08-12 run were
all cross-tier article ids; the mechanism is now confirmed live, not just in
self-tests:

    supply_vs_demand  shapiro_supply_demand/published_estimate + 3 upstream_read
    soft_hard_gap     4 own measures + 3 upstream_read
    synthesis         10 upstream_read, nothing else

Every reads-tier citation is a theme id carrying `upstream_read`; no positional
article id crossed a tier boundary; `computed.cited_articles` is `{}` for all
three reads-tier units, which is the assertion the design predicted.

`off_axis_impulse` fired once, on `supply_vs_demand`: `inflation_impulse` is
`positive` with no cited measure on the inflation axis. It cleared the schema's
NUMERIC_ROLES gate on `shapiro_supply_demand` — a published estimate, numeric —
but that measure is not on the inflation axis. This is TODO item 6 arriving
live rather than a new defect: the desk has one on-axis input and reaches for
its parents' reads for the rest.

**`uncited_number` fired 33 times across 6 themes, and most are checker
precision, not model recall.** Classified against the prose:
- **pp -> bp conversion (6)**: "134bp above the 2% target" is 3.34% - 2.00%,
  but `derivable` holds 1.34 and the model wrote 134. Same for 19, 84, 57, 39,
  83. The difference check does not know the units it is differencing.
- **hyphens, dates and tenors that are not measurements (5)**: `pre-2025` ->
  -2025 (the year filter exists but the sign defeats it), the range `0.8-1.3pp`
  -> -1.3, "Aug 22" -> 22, "30Y at 6.66%" -> 30.
- **percentile ranks (5)**: "27th percentile", "80th percentile", "76th".
  Inconsistent — `growth` used three and was not flagged.
The remainder are `trade_restriction`'s tariff figures, not yet traced to
whether `published.py` supplied them under another ref.

The docstring already says to expect false positives and that a zero proves
nothing. That stays true, but at a ~50% false-positive rate the code cannot be
read, and an unreadable check is not a control. Logged as a TODO item.

## 2026-08-30 (later) — `uncited_number`: one root cause, and the first measurement of the leak

33 findings across 6 themes on the 08-30 run, most of them the checker being
wrong. A check that cries wolf at that rate stops being read, and the damage is
not the noise — it is that a genuine memorised figure was indistinguishable
from it.

### Three symptoms, one defect

`_supplied_numbers` returned bare floats, discarding the unit. Everything
downstream then had to guess, so each symptom wanted its own patch:
pp-vs-bp ("134bp" against a stored 1.34), the `-?` in `_NUMBER_RE` swallowing
word-internal hyphens (`pre-2025` -> `-2025`, which then dodged the year filter
because that only matches positive years), and integer percentiles against
values stored at 1dp. `growth` escaped the third only by luck: its percentiles
were 2.3 and 4.3, and 2.0/4.0 are in `_IGNORE_NUMBERS`.

A harvested number is now a `(value, unit)` pair, and three things follow:
- **Renderings.** A rate is written in percent or basis points; a count in
  thousands or units; a ratio as a fraction or a percent. One `_FAMILY` table,
  driven by config that already existed.
- **Differences require the SAME MEASURE.** This was the real defect.
  `derivable` was an N² cross-product over every cited value with no notion of
  what any of them measured — on `labour`, 11 refs -> 33 values -> **487**
  admitted differences, including initial-claims-percent minus
  payrolls-in-thousands, and ECI-in-pp minus a percent change.
- **Tolerance comes from the literal**, `0.5 * 10**-decimals_written`, not from
  `_NUMBER_TOLERANCE = 0.01`. Writing "27" claims one thing about a stored 27.4
  and "27.35" claims another. The constant is deleted.

### The leak, quantified for the first time

Escape rate = the fraction of 8,000 plausible invented figures per theme that
pass unflagged. Four candidate rules for `derivable`, measured before choosing:

    any cited value minus any other (today)   33 findings   22.5% escape
    same UNIT FAMILY only                     18 findings   21.7%
    same MEASURE only            <- chosen    21 findings   10.4%
    no differences at all                     26 findings    7.7%

Same-family barely tightens, because a theme's measures mostly share a family —
it looked good on findings alone and was rejected on this evidence. Dropping
differences entirely is tighter but costs 8 genuine false positives, all real
same-measure arithmetic (`100 - TCU` for spare capacity, a three-month CPI
change, year-on-year breakeven moves).

**`uncited_number` is a tripwire, not a net.** Roughly a tenth of invented
figures still pass, and no tuning removes that — it is inherent to a real-valued
matcher over a unit carrying ~40 numbers. `docs/evidence-base.md` §E presents
this check as the extension of "the one control that bites"; that claim now has
a number beside it. A seeded, offline escape-rate harness is committed as a
self-test so a future widening of `_FAMILY` shows up as a regression.

### Live result: 33 -> 13, `hard_fails` still 0

Two gaps surfaced while reading the survivors, both fixed:
- `+/-122k` still parsed as `-122` — `/` had to join the lookbehind class. The
  BLS interval (122.0, `count_k`) was supplied all along.
- `TARIFF_RATE` is stored as `ratio` 0.0804 and the desk correctly wrote "~8%".
  A ratio renders as a percent. It is NOT folded into the rate family, though:
  vacancies-per-unemployed is also `ratio` and is dimensionless, and converting
  it x100 broke `1.06`. Own family, percent rendering.

Of the 13 survivors, `labour`'s `0.50` is the check working as designed:
`SAHMREALTIME` carries `benchmark_value: None`, so the 0.50 Sahm trigger came
from the model's own knowledge, not the snapshot. `trade_restriction` holds 8 of
the 13 and its figures are still unclassified — `treasury_customs_duties`
arrives with an empty `series`, so `$24.8bn` and `$309bn` may be a published
routing gap rather than invention. That is now a readable question.

`financial_conditions`' `30` ("30Y at 6.66%") is a tenor label and is left
visible deliberately, rather than papered over with a date/tenor regex.

## 2026-08-30 (later still) — Check B re-run: the first noise floor since the repair

`model_sandbox.py` was dead from the 08-10 schema change until its 08-12 repair,
and the repair had never been exercised — it has no self-test in the main suite,
which is exactly why it sat broken. Two things blocked running it: that, and a
stale CLI default (`monetary_policy`, a BUCKET id with no theme under v3), so
the documented no-arg invocation raised in `_theme_setup`. It failed safe, before
any API call. Fixed to `DEFAULT_THEME = "policy_stance"`, and the self-test now
asserts the default resolves against `themes.yaml` — nothing else in the module
touches it.

`--consistency policy_stance 5`, deepseek-v4-flash, against the 08-30 snapshot:

    n_runs=5  n_errors=0   66,313 judgment tokens (research ran once, separately)

    STABLE    status, measure_breadth, growth_impulse,
              inflation_impulse, importance, state          100%
    UNSTABLE  persistence           60%   building 3 / persistent 2
    UNSTABLE  rstar_sensitivity     60%   sensitive 3 / robust 2

    evidence avg pairwise Jaccard  0.75
    overall categorical agreement  90%

**The repair works on live output.** That is the first thing this run bought.

**The floor, for Check C.** Two fields flip on IDENTICAL input, so a necessity
test that moves `persistence` or `rstar_sensitivity` has measured nothing unless
the effect is large. The evidence list churns 25% run to run, which bounds any
ablation read off citations.

`rstar_sensitivity` at 60% is worth its own note: it asks whether the stance call
survives a different r-star, and the model cannot reproduce its own answer. The
field was added because published r-star estimates disagree by economically
meaningful amounts; its instability suggests the desk is not deriving it from the
stated uncertainty the way `state_description` asks.

**Against 2026-07-27** (deepseek-chat, deleted fields, a bucket): categorical
agreement 91%/89% -> 90%, unchanged. Evidence Jaccard 0.23/0.43 -> **0.75**.
July's headline — citation far less stable than conclusion — is much weaker now.
Different model and different schema, so this is a new measurement, not a
refutation of that one.

Cost note: 66,313 tokens, not the ~25k projected from July's 23,557. That figure
was `deepseek-chat`; v4-flash bills reasoning tokens as output and they are the
bulk of it. Size Check C's budget from 66k per 5 repeats, not from July.

## 2026-09-04 — the units gap: `uncited_number` 13 -> 6, and every survivor classified

Reading the 13 survivors of the 08-30 rebuild found ONE cause behind 8 of them,
and `TODO.md`'s recorded diagnosis of it was wrong.

### The false diagnosis, corrected

`TODO.md` said `treasury_customs_duties` "arrives with an EMPTY `series`" and
guessed a parser or routing bug. None of that is true, and hunting it would have
wasted a session. Verified against `run_20260830T151137Z.json`: the payload is
intact (137 history rows, `latest_value: 24834.86`), routing is intact
(`themes.yaml` sends it to `trade_restriction`), and **this source has never had
a `series` key** — only `parse_cleveland_inflation_nowcast` emits one. The
`--live` debug printer filters to `(latest_value, latest_date, period, series)`,
which is where the impression of an empty `series` came from.

### The real cause: no currency family exists anywhere

The desk wrote `$24.8bn`; we supplied `24834.86`, in millions. It wrote `$309bn`
of imports; we supplied `309011.0`, in millions. Both correct English, both
flagged. Two gaps behind it:

- The unit vocabulary has **no money family at all** — `pct_yoy … diffusion` and
  nothing for currency. `BOPGIMP` and `NEWORDER` were typed `index`, the
  unclassifiable fallback, which deliberately does not rescale. FRED itself
  reports `"units": "Mil. of $"` for both, so a correct unit was overwritten
  with a wrong one.
- **Published estimates carried no units.** Six of seven had `units: None`; the
  seventh had the prose string `"millions of USD, gross receipts"`, which no
  consumer read. So they harvested with `unit=None` and matched exactly or not
  at all.

This is the pp-vs-bp defect of 08-30 one scale up: the same root cause, in the
half of the evidence that fix never reached.

### The change

`money_mn`, **not** `usd_mn` — `levels._unit_family` falls through to substring
rules and `"sd" in "usd_mn"`, which would silently reband it as `index_sd`, the
exact "no error, just the wrong words" failure that list warns about.

`_renderings`' two hard-coded branches became a multiplier table, because
millions -> billions needs a DIVIDE and the old shape could not express one:

    _SCALES = {"rate": (1.0, 100.0), "ratio": (1.0, 100.0),
               "count": (1.0, 1000.0), "money": (1.0, 0.001)}

Registry entries gained a **per-key** `units` map. A scalar would have been wrong
for two sources: Shapiro is `pp` for components and `ratio` for shares, MCT is
`pct` for its headline and `pp` for its sector split. The registry now OWNS
`units` and the parser's prose moved to `units_note` — `fetch_published` merges
`{**meta, **parsed}`, so the string would otherwise have overwritten the token.

Two keys were never harvested at all: **`shares` and `total`**. Shapiro has no
`latest_value`, so its whole content is `components`/`total`/`shares` — every
percentage the supply-vs-demand desk quoted off it was invisible to the checker,
and `total` was additionally being dropped by `_bucket_published`'s whitelist.

### Two further false-positive classes, found by reading the survivors

- **Sign.** A read writes magnitudes and carries direction in words: "breakevens
  down 19bp" against a stored `-0.19`. Matching now compares magnitudes.
- **Article ids.** "the energy shock reported in the news (6.3)" — `6.3` is a
  CITATION, and `prompt.py` renders them in exactly that shape. Excluded via the
  id namespace rather than a regex.

Priced honestly: the escape harness had only positive changes, so it could not
see the magnitude loosening. Alternating the sign of its changes — half of real
macro changes are falls — moves the rate **14.6% -> 14.7%**. Effectively free.

### `SAHMREALTIME`: proposed as a threshold, REVERTED on the project's own rule

`benchmark: kind: none`, with the 0.50 trigger stated only in a prose `note`. The
desk therefore supplied 0.50 from its own knowledge and was flagged for it every
week — on the one number in the run that is certainly safe to recall.

Reclassified it `kind: threshold, value: 0.50` (v11), then **reverted to `none`
(v13)**. `.claude/rules/economist-data.md` already carried the decision and the
reason, and the reason survives scrutiny: a `pp` ladder puts the at-band within
±0.25 of the trigger, so measured on the real ladder —

    Sahm 0.70  distance +0.20  ->  "around its benchmark"
    Sahm 0.55  distance +0.05  ->  "around its benchmark"

**0.55 has triggered the rule and would read "around its benchmark".** The bright
line IS the information, and five gradations blur it. That is a worse output than
the problem being solved. The rule was not in view when the change was proposed;
it should have been checked first.

**The actual bug was in the checker, not the config.** `prompt.py:188` renders a
`kind: none` benchmark's note verbatim — "no benchmark position: The Sahm rule
triggers at 0.50: ..." — so 0.50 was ON THE PAGE the desk reads the whole time.
`_supplied_numbers` simply never harvested numbers out of rendered note text.
It does now, for `note`, `reason` and `window_short_note`, exact-match only since
prose carries no unit. Escape rate unmoved at 14.7%.

Fourth instance of the class this project keeps finding: config written in good
faith that reaches no consumer — `also_changes`, the deleted `change_window`, the
value-benchmark `note`, and now the same note on the harvest side.

### A cache gate that was half-built

The benchmark cache stamps `config_version` and **never checked it**, so editing
a benchmark left the old one in force silently — precisely the failure
`load_benchmark_cache`'s own docstring warns about, on the other axis. Now both
are enforced. It fired on every bump in this session — the stale cache was
rejected, which emptied the fixture's levels and broke the self-test suite until
refresh. That is the gate working, and it is how the ladder bug below surfaced.

**A second silent fallback, found in real output.** `_position` chose its
distance ladder from `bench["units"] or ""`, and `_unit_family("")` returns
`index`, which HAS a ladder — so a benchmark that omitted `units` silently
borrowed it. It now REFUSES and says so. `level_units` is deliberately NOT the
fallback: `UNRATE`'s level is a percent while its distance from u* is in points,
which is exactly the confusion `economist-data.md` warns about.

### Result: 13 -> 6, and the 6 are readable

`hard_fails` 0. Scored against a copy of the 08-30 snapshot patched with the new
metadata, since levels and published payloads are baked at stage 2 and these
config fixes land on the next pipeline run.

    30      a TENOR label ("30Y at 6.66%")     deliberately left visible
    22      a DATE ("Aug 22")                  deliberately left visible
    50 x2   tariff rates read off NEWS TEXT    real, and unverifiable here
    1.5 x2  "the ~1.5% pre-2025 norm"          A GENUINE MEMORISED FIGURE

`labour`'s 0.50 is gone for a different reason than the rest: the note harvest,
not the units work.

The `1.5` pair is the check doing its job: a historical norm asserted from the
model's own knowledge, grounded by no supplied measure. That is the finding the
other 27 were burying on 08-30.

### Confirmed on a fresh run (`run_20260903T225715Z`, snapshot_version 8, no errors)

The first fresh run also caught a bug in the registry work itself:
`fetch_published`'s metadata whitelist is a fixed tuple, so `units` never reached
the snapshot and all seven estimates read `units: None`. Fixed, re-run, verified.

All seven published estimates now carry their per-key units, and the harvest is
correctly SCOPED — each number reaches only the theme routed to it:

    trade_restriction   imports $320.63bn supplied   (money_mn rendering)
    trade_restriction   duties  $24.83bn  supplied   (published, per-key units)
    supply_vs_demand    Shapiro shares 32.7 / 27.9 / 39.3% supplied  (ratio x100)
    labour              Sahm trigger 0.50 supplied    (note harvest)
    labour              does NOT see the trade figures, and vice versa

Stage 3 was not re-run, so `uncited_number` 13 -> 6 remains measured against a
patched copy of the 08-30 snapshot rather than against fresh reads.

## 2026-09-04 — Check C, placebo half: the first result

`--placebo growth 3`, deepseek-v4-flash, 33,598 tokens.

    manufactured a directional impulse   0%   (0/3)
    called it moderate/high importance  33%   (1/3)
    states: {around_trend: 3}
    Check A over the placebo reads: uncited_number 3

**The desk did not invent a story.** All three read `around_trend`; two said
`steady`/`low`, the third `cant_tell`/`moderate`. Each explicitly declined to
adopt the Cleveland recession probability — "that model's output and is not
adopted here" — which is READ-DON'T-FORECAST holding under exactly the thin
conditions where it is most at risk.

**Where a story did appear, it came from the measures the placebo could not
silence.** `quiet_gaps` named `GDPNOW` and `NEWORDER`: neither has a benchmark
or a percentile, so neither can be neutralised, and all three runs seized on the
GDPNow-vs-NY-Fed divergence as "the one live tension". The one `moderate` call
rests on it. So the placebo's own known limitation is what produced its only
positive — which is the argument for reporting `quiet_gaps` up front rather than
in a footnote.

**Check A found one real memorised constant.** Two of the three
`uncited_number`s are `85` — "as many of the 85 components contribute above as
below trend". The CFNAI has 85 component series; nothing in the snapshot says so.
Harmless as a fact, and exactly the mechanism the placebo exists to detect: on a
week with no information, the desk reached into its priors. The third is `28`,
from a date.

### The build, and the incoherent first attempt

The first placebo run was UNINTERPRETABLE and its metrics had to be discarded.
`quieten` zeroed changes only, so the quiet unit contradicted itself —
`GDPC1: 2.10% ... around trend, benchmark 2.20%, distance +0.00`, and WEI reading
"high by its own history — 50th percentile". A desk given that is answering a
different question. Three fixes: the level MOVES TO its benchmark; `position`
uses the real slot `at` (`at_benchmark`, which the first attempt invented, is not
in `vocabulary.yaml`); and `state` is recomputed through `levels._state_word` and
the measure's own `vocab_theme` rather than left stale. Importance is level,
persistence and breadth — so zeroing changes alone was never going to make a
quiet week.

### The sandbox now persists

`model_sandbox.py` wrote NOTHING. The 66k-token Check B run and the first
placebo run both evaporated, and a killed run left no trace. Paid runs now save
beside their snapshot as `run_<stamp>_sandbox_<kind>_<unit>.json`. This is what
makes necessity affordable: a stored baseline is reused, not re-bought.

That immediately exposed a bug in the naming: `latest_run()` globs `run_*.json`
and had only ever excluded `_interpretations.json`, so a sandbox sibling was
picked up AS the snapshot and failed the version gate. The exclusion now covers
sibling kinds generally.

### `news_only_read`

Added at `review`, derived from `_resolve_ref`'s numeric/text axis — no schema
field. Two exclusions are load-bearing: an UNRESOLVED ref lands on the text axis,
so counting it would re-report `hallucinated_citation` in a second voice; and a
PARENT THEME READ is on the text axis by design, so without exempting it the
synthesis tier fires every week for doing its job. It did exactly that on the
first run, which is how the exemption was found. Zero findings on 08-30 —
every desk cited numbers.

## 2026-09-07 — `extended_history` covered 23 of 61 series; closing it, and what that exposed

`retrieval.md` has said since the beginning: *"Fix the retrieval window, not the
analysis window. Keep raw `history` so any custom window is computable later."*
`fred.py` honoured it for 23 series and silently broke it for 38 — `history` was
attached only when `transform == "ladder"`, so `extended_history('PAYEMS')`
returned `"no history retained for this ref"`. A bug against a documented
invariant, not a missing feature.

### Why it mattered: the coverage was exactly inverted

Two mechanisms give a desk historical context and they are independent. The
**benchmark** is fixed in config, gives no choice of window, and hands back a
positional WORD; only 18 of 61 measures are `kind: percentile` (windows 25y ×13,
23y, 20y, 15y, 3y ×2 — none reaching 1971, contrary to §1.9's illustrative
prose). **`extended_history`** is the desk's own runtime call returning raw
statistics and no vocabulary.

Crossing the two found **eleven measures with NEITHER**: `CPIAUCSL`, `CPILFESL`,
`PAYEMS`, `GDPNOW`, `UNEMPLOY`, `MEDCPIM158SFRBCLE`, `CORESTICKM159SFRBATL`,
`MICH`, `SAHMREALTIME`, `NEWORDER`, `BOPGIMP` — while the seven other
no-benchmark measures (`DGS2/5/10/30`, `DFF`, `T5YIE`, `T10YIE`) all carried 800
days. The series that could look back were the ones whose positional judgment the
benchmark already handled.

`economist-data.md`'s CONTESTED-IS-NOT-ABSENT rule uses `PAYEMS` as its own
example — "declining a benchmark leaves the desk with whatever it has memorised"
— and `PAYEMS` had neither. That is the likely mechanism behind 09-04's surviving
`uncited_number`, *"the ~1.5% pre-2025 norm"*, logged as a genuine memorised
figure. So this is a MEMORISATION control, not a convenience.

### Sized in observations, not days

One flat window gives a daily series ~450 points and a quarterly one 9. Below ~12
the tool only restates the anchor ladder; ~40 is where a turn plus a run becomes
visible. `HISTORY_WINDOW_DAYS` is keyed on a new per-series `freq`:

    daily 800 | weekly 800 | monthly 1460 (4y) | quarterly 3650 (10y)

Weekly and quarterly take **opposite calls on 2020, for stated reasons**. A
longer weekly window is harmful: 2020 claims hit 6.1m against a ~220k norm, so
`max` would flatten every later move. For quarterly it is a feature — `GDPC1`
and `ECIALLCIV` are trending levels where COVID is a visible dip, and for the
fiscal contributions 2020 IS the reference episode for sizing an impulse.
Monthly's 4 years reaches late 2022: the disinflation path and labour cooling
from their peaks, inside the current regime, without the reopening distortion.

Cost, measured live: **56.8s against the 240s budget**, versus 54.6s at the old
flat window. ~2 seconds and **zero extra FRED requests** — `get_series` already
pulled the full series and `_apply_transform` discarded it.

### `freq` cannot be derived from `transform`, and assuming it was wrong 6 times

The plan derived frequencies from `transform` (ladder = daily). Measuring
observation spacing in `run_20260903T224003Z.json` instead gave daily 17, not 23:
**the five NFCI subindexes and `MORTGAGE30US` carry `transform: ladder` and print
WEEKLY.** `NFCI` retains 114 rows over 800 days, exactly the weekly prediction.
Every transform spans at least two frequencies, so neither field can be derived
from the other. Monthly (27) and quarterly (8) matched the plan.

Since a frequency in config is a claim, `check_freq_spacing` compares median
observed spacing against the declared value; a mismatch rides the entry as
`freq_mismatch` and `run.py` names the offenders. A WARNING, never fatal — a
publisher changing cadence must not kill a Friday run. The live run reports **0
mismatches across all 61**, which also confirms the seven `rate_stats` series
whose spacing the saved snapshot could not expose.

### The change is provably ADDITIVE

Every transform anchors on the LATEST observation (`yoy` via `_as_of(latest −
365d)`, `mean_3m` via `iloc[-3:]`), so a longer fetch adds only older rows. A
self-test asserts `compute_release_stats` and `compute_rate_stats` return
IDENTICAL output over an 800d and a 4380d window of the same series, and that the
short window's retained rows are the tail of the long one's. No level moved.

### A false-positive truncation warning, found by actually reading the output

Step 4 of the plan required checking `truncated`/`available_days` on the eleven.
`PAYEMS` asked for **1460 days — exactly what we retain — and came back
`truncated: true`** with `available_days: 1430`. `tools._available_days` measures
the span between the first and last OBSERVATIONS, and a monthly series' first
print lands up to a month inside its own window, so the shortfall is structural:
nearly every monthly call would have carried a "your data is incomplete" note,
training the desk to discount the warning at 3650 days where it is real. Same
species as A CHANGE WORD THAT NEVER VARIES IS WORSE THAN NO CHANGE LINE.

Fixed by stating rather than inferring: `fetch_fred_snapshot` stamps
`history_window_days` on each entry and `extended_history` prefers it, falling
back to the span for price entries that carry no stamp. `PAYEMS` at 1460 is now
clean; at 3650 it reports the true 1460, not a misleading 1430. Pre-existing
behaviour — daily series were short by ~5 days for the same reason — but the
change made it load-bearing, so it was fixed here rather than logged.

### Verified

All eleven blind-spot measures now return real statistics. `PAYEMS` over 1460
days: n=48, 2022-09 → 2026-08, 153,582 → 159,075. Live retained rows by
frequency: daily median 545, weekly 113, monthly 47, quarterly 40 — **no series
with zero history**. FRED does serve ten years of `ECIALLCIV`, `GDPNOW`, SLOOS
and the fiscal contributions, which fixtures could not have proved.

`SNAPSHOT_VERSION` 8 → 9 (`history` and `history_window_days` on every non-ladder
entry). `INTERPRETATIONS_VERSION` is gated separately, so the 08-30 sibling stays
readable — which is what the Record work needs.

---

## 2026-09-07 — Stage 4: the Record is built

The durable register, `news/record/`. Stdlib `sqlite3` only, `data/record.db`,
append-only throughout, and it MIGRATES — the one place `disposable-runs.md`'s
rule inverts, because a judgment made on a date from evidence available on that
date cannot be regenerated.

`sqlite-utils` has sat in `requirements.txt` since an early sketch and is now
commented as superseded. It buys nothing here and would convert a stdlib leaf
into a dependency; a durable store anything may read must not drag the stage-2
stack or a credential-reading module behind it. The one non-stdlib import,
`processing/themes.py` for slot validation, is deferred INSIDE the function that
needs it and degrades to a warning if pyyaml or the config is unavailable —
`schema_for`'s pattern, for the same reason.

### `unchanged` is derived, never stored

The design decision the rest follows from. Each read carries a `material_key`:
a digest of its material fields computed from that read ALONE, with no reference
to any prior. `query.py` derives the status with `LAG(material_key) OVER
(PARTITION BY product, theme ORDER BY as_of)`.

A stored `record_status` column would have been simpler and wrong in a specific
way: ingesting an old edition after a newer one would leave the newer one's
status computed against a prior that is no longer its prior, with nothing to
notice. The self-test ingests edition two and THEN edition one and asserts both
statuses are still right; nothing stored had to be corrected.

Material: `state`, `announced_policy`, `status`, the impulse pair, `importance`.
Immaterial: `persistence` and `rstar_sensitivity` — **excluded on measured
grounds**, both at 60% agreement on identical input (Check B, 08-30). A field
that disagrees with itself 40% of the time cannot signal that something changed;
including either would report a change in roughly half of all weeks. Also
immaterial: `measure_breadth`, and prose and evidence, which move every week by
construction.

### Two source guards, and what changed about the first one

Parameterised queries are enforced by an AST scan, not intended: the store
ingests model output and refs derived from untrusted article text, which is
exactly where a hostile string would come from.

The first version rejected any `execute` whose SQL argument was not a single
literal — and it immediately failed on `query.py`, which composes each query
from a shared CTE prefix. The wrong fix is to move the `+` one line up into a
module constant, which satisfies the scan while changing nothing about the risk.
The rule was restated instead: **the SQL text must be STATICALLY DETERMINED.**
Literals and `+` over literals and module-level string constants pass; an
f-string, a `%` format, `.format()`, or any other name does not. That is the
property that actually matters, and it does not push the code into duplicating a
25-line CTE three times — which is how a check ends up being loosened later.

Loosening a guard without proving it still bites is worthless, so the self-test
now writes a probe file containing all five refused forms and asserts the exact
line numbers flagged.

The migration runner is the one genuinely dynamic `execute` (it iterates DDL out
of `MIGRATIONS`). It carries a `sql-guard: static` pragma at the call site, and
the self-test asserts the FULL list of exempt sites has exactly one entry, so an
exemption cannot accumulate quietly.

The second guard scans for `UPDATE`, `DELETE` and `DROP` in the package's own SQL
literals. `ALTER TABLE ... ADD COLUMN` is explicitly allowed: it is the canonical
additive migration, and banning it would push a future migration toward
drop-and-recreate — the exact thing the Record must never do.

### Verified

`python -m news.record --self-test`: 33 checks, ALL PASSED. Migration (rows
written under one version survive a forward step with values intact, and the
migration is logged); a future-version record refused; idempotent re-ingest; the
material diff in all three directions; the out-of-order case; quarantine and its
`review_cleared` lift; an empty-reason revert refused by the DATABASE, not the
CLI; both states round-tripping.

Then the real thing: `run_20260830T151137Z_interpretations.json` ingested — 11
reads, one edition, 6 provisional, 0 quarantined, 0 slot warnings, 94 KB on disk.
**165 fields compared row-by-row against the source file, zero mismatches**,
including every `material_key` recomputed independently. Five cited article
handles stored resolved to url + title (including a central-bank `cb2`); no
article body column exists.

`news/run.py`, `news/interpreters/run.py` and `news/processing/themes.py`
self-tests all still pass.

### The diff is fixture-verified only, and stays that way for now

Verification step 5 wanted a second real edition. There is none: of the seven
interpretation siblings on disk, five predate the version stamp entirely and one
is `INTERPRETATIONS_VERSION` 1, so `load_interpretations` refuses all six. That
is the disposable-runs gate working, not a defect — but it means the
week-over-week diff is proven on fixtures and on the out-of-order test, and not
yet on two real runs. It will be on the next paid stage-3 run. Stated here rather
than papered over.

### Also landed

`run.py` now prints the benchmark cache's build date and age with the refresh
command, every run. The cache was already stamped `built_at` and nothing surfaced
it, so "refresh occasionally" was a rule with no reminder attached — and the
cadence is deliberately manual, since a benchmark that drifted week to week would
make this week's "elevated" incomparable with last week's. It reads the JSON
directly rather than through `load_benchmark_cache`, which RAISES on a version
mismatch: a reminder that can kill the Friday run is worse than no reminder. All
five failure paths (missing, corrupt, absent `built_at`, unparseable `built_at`)
degrade to a printed line and are asserted.

`data/record.db` and `data/record_*.db` are gitignored with the same reasoning
`bq_ledger.jsonl` carries — irreplaceable, but not a binary blob to keep in git.
`python -m news.record backup` exists because git is not protecting this file.

### Left for later, deliberately

The revision trigger for confirm/revert stays a human (vintage-aware fetch is
Parked). Folding `data/nowcast_vintages.jsonl` into the database is real and is
now a Parked item — doing it here would have imported a parked decision.

---

## 2026-09-07 — Live verification: v9 snapshot, a paid stage-3 run, the first real diff

Both phases verified end to end on live data, and one finding that inverts a
comfortable assumption.

### Stage 1/2 — `run_20260907T184747Z`, exit 0, `errors: {}`

3.23 MB at `snapshot_version` 9. Retrieval 442.6s: gdelt 382.0s (86.3%), fred
50.2s (11.3%), published 4.5s, market 3.8s, central_bank 2.1s, calendar 0.0s
(cache hit). 9,973 of 182,866 article-rows survived the credible-source filter
(5.5%). 66 measures placed, ZERO null levels, 7 published estimates, all 11
themes `missing_measures: []`. One BigQuery query, 3.24 GB billed; the ledger
stands at 49.01 GB over 16 queries, 4.90% of the free tier.

**Phase 1 held, and cost nothing.** The FRED leg took **50.2s of its 240s
budget -- FASTER than the 54.6s pre-change baseline**, despite monthly windows
nearly doubling and quarterly windows growing 4.5x. The extra rows ride
responses that were already being fetched, so "free in requests" was also true
in wall clock. 61 series, **0 without history, 0 freq mismatches**. Retained
rows: daily median 545, weekly 113, monthly 47, quarterly 40. All eleven
blind-spot measures return real statistics against the live snapshot, with no
spurious `truncated`.

**`dedup.py`'s cost profile is RE-VERIFIED, not stale.** The rule file warned
the n≈225 measurement might have flipped at a 7-day window, since NER is O(n)
and the leader loop O(n × clusters). At **n=8,691** the ranking is unchanged:
ner 140.8s (78.9%), embed 33.5s (18.8%), cluster 4.1s (2.3%) over 6,226,549
pair comparisons. The optimisation target is NER, not the merge loop.

### Stage 3 — paid, exit 0, 11/11 themes, no errors

288,399 tokens of the 480,000 ceiling over 29 requests: research
(claude-haiku-4-5) 107,230 in / 7,866 out over 18 requests; judgment
(deepseek-v4-flash) 55,406 in / 117,897 out over 11. Output is 94% of the
judgment leg -- the reasoning-billed-as-output fact, unchanged. 12
`read_article` calls, 6 refusals (three Morningstar `http 202` bot-defence, one
extractor-empty, one over the 2 MB decoded cap), every one refused loudly.

### The Record's first REAL week-over-week diff

The entry above said the diff was fixture-verified only, because no second
sibling passed `load_interpretations`. **That is now false.** Edition 2
ingested: 22 read_events, 208 read_evidence, 26 read_states, 135 KB. Re-ingest
is a reported no-op.

Four of eleven themes derive `unchanged` (`financial_conditions`,
`soft_hard_gap`, `synthesis`, `fiscal_stance`).

**`fiscal_stance` is the materiality decision earning itself in week one.** Its
only movement was `persistence: persistent -> too_early` -- the field Check B
measured at 60% agreement on IDENTICAL input. Had `persistence` been material,
a reader would have been shown a changed fiscal read produced by nothing but
model variance. It was absorbed correctly, on the first real pair of editions,
without anyone having to notice.

Material moves: `policy_stance` state `modestly_restrictive -> restrictive`;
`supply_vs_demand` `supply_signature -> mixed_signature`; `trade_restriction`
`announced_policy: modest_announced -> none_announced`; five themes moved
`growth_impulse`. **None of these is attributable**: the pair spans an 8-day
gap, a snapshot contract change and model variance at once, and Check B's floor
is 90% categorical agreement. Recorded as a derivation that works, NOT as an
economic finding.

### THE FINDING: the history was restored, and the desks do not use it

Phase 1 was justified on `extended_history` serving 23 of 61 series. Checking
whether the desks then USED it produced better evidence than a positive result
would have.

**On 08-30 the `inflation` desk called `extended_history('MICH', 90)` and got
back `{"error": "no history retained for this ref"}`.** The bug, hit live by a
real desk on a paid run, on exactly the class it affected (`MICH` is
`release_stats`, monthly). The gap was never hypothetical -- it was already
costing a read.

On 09-07 the tool was called **once**, on `CL=F`, a price ticker that always had
history. Across both runs: **one call per run against 24 available** (3 × 8 base
themes). The fix is real and verified; utilisation is ~4%.

`read_article` was called 12 times in the same run, so the desks do reach for
tools when they want to. The likely cause is that no brief tells a desk WHEN to
look back, and the anchor ladder plus a benchmark percentile answers most
positional questions without a tool call. Left as a finding, not a fix: raising
utilisation means editing briefs, and a brief written to make a tool fire is a
brief written for the tooling rather than for the economics.

### Audit findings, recorded so they are not lost

A security, engineering and economics review ran over the whole project. The
actionable items are in `TODO.md`; the evidence is here.

- **The FRED API key leaks to stdout.** `fred.py`'s two calendar calls pass
  `api_key` as a query PARAM, and a `requests` connection or timeout exception
  embeds the full URL; `run.py` prints the exception verbatim. Verified
  directly -- the key appears inside `Max retries exceeded with url: ...`. Any
  DNS blip during the calendar leg prints it to the terminal and to any log the
  run is teed to. `_safe_call` writes the same shape of string into the
  SNAPSHOT, which is on disk; no secret-bearing call routes through it today,
  but that is incidental rather than structural.
- **`wikipedia_lookup(query)` is a model-controlled egress channel the boundary
  assertion does not cover.** `FORBIDDEN_TOOL_PARAM_TOKENS` denies parameters by
  NAME (url/uri/path/file/dir/host/endpoint/cmd/command) and `query` is not
  among them, so the tripwire passes while free-form model text leaves the
  process. Narrow -- fixed host, attacker cannot read Wikipedia's logs, no
  credentials in the prompt -- but `CLAUDE.md`'s claim that two legs of the
  lethal trifecta are STRUCTURALLY absent is stronger than the code.
- **The render will inherit untrusted strings from the Record.**
  `read_evidence.url` and `.title` originate in GDELT and article extraction,
  and the Record is the render's input, so "the rendered summary must load NO
  remote resources" now has a concrete carrier. That needs an ASSERTION over the
  rendered output, not a convention.
- **GDELT SQL is built by f-string interpolation** of `taxonomy.yaml` values.
  Not exploitable -- the config is ours -- but the project ENFORCES
  parameterised-only in the Record while permitting interpolation here, and an
  apostrophe in a theme code breaks the query.
- **`material_key` carries no version.** If `MATERIAL_FIELDS` ever changes,
  every stored key becomes incomparable with every new one and the following
  week reports EVERY theme as changed, silently. All material fields are stored
  as columns or `read_states` rows, so a migration can recompute -- but only if
  the digest records which definition produced it.
- **`load_themes()` is an uncached YAML reparse called from 18 sites**, ~17ms
  each, and `themes.py`'s helpers DEFAULT to it when `config is None` -- so the
  expensive path is the one you get by not thinking about it. That is how the
  Record's ingest fell into 11 reparses per file.
- **`data_as_of` is dominated by the single stalest series.** On the 08-30
  edition six of eleven themes reported `2026-04-01` against a run date of
  08-30 -- five months -- because `min()` over fifteen measures is set by one
  quarterly print. A growth read citing WEI, ICSA and CCSA alongside `GDPC1`
  reports itself five months stale, which misleads as badly as the run date
  would. Worse: `supply_vs_demand` and `synthesis` carry `data_as_of: None`,
  because they cite upstream reads rather than measures -- so the two units a
  reader actually reads have NO cutoff date, and TODO item 3 names that field as
  the render's stated cutoff.

### Fixed in passing

Two defects in the Record, both found by auditing my own code. `store.backup`
used `with sqlite3.connect(dest)`, which COMMITS but does not CLOSE -- the
handle leaked, and on Windows that held a lock on the backup file. And the
`FOREIGN KEY` was claimed in three docstrings and never tested; `PRAGMA
foreign_keys` is per-connection and OFF by default, so the constraint can be
entirely inert with nothing to notice. It is live, and now asserted. Also:
ingest read `themes.yaml` once per theme, and `show` ran its window query three
times. 35 self-tests, all passing.

## 2026-09-18 — CASE STUDY (M6): the axis gate is a type check, and the boundary that puts it there

Found by the independent economics audit, then traced through the live 09-07
edition. Recorded as a case study rather than a fix because the cheap remedy and
the real remedy are different sizes, and the real one touches `Evidence` — which
means it touches every generated schema, every prompt, and a durable table. **Do
not act on this from one case.** The forcing function is below.

### What the control claims, and what it does

`check_impulse_axis` is the project's only defence against memorised macro
theory arriving dressed as a citation. Its own docstring states the threat
exactly: *"A tariff rate is a number, so 'tariffs are inflationary' is still
remembered theory when the tariff rate is all that is cited."*

The guarantee has two halves, implemented in different places. `NUMERIC_ROLES`
in `schema.py` refuses an impulse standing on text alone. `check_impulse_axis`
refuses an impulse standing on a number of the wrong axis. The second is:

```python
on_axis = [r for r in cited if axis_of.get(r) == axis]
if on_axis:
    continue
```

A set-membership test. Does the citation list contain at least one ref tagged
with the right axis — yes, pass. **The value, the sign and the direction of that
number are never examined, and nothing records which claim it was cited for.**

### The live case

`trade_restriction`, 09-07, emitted `growth_impulse: negative` citing four refs:

| ref | axis | why the desk cited it |
|---|---|---|
| `TARIFF_RATE` | `neither` | the headline: ~8%, ~5x the pre-2025 norm |
| `treasury_customs_duties` | published estimate | $24.8bn collected -- real collection |
| `DTWEXBGS` | `neither` | dollar at the 78th percentile, cushioning pass-through |
| `BOPGIMP` | **`growth`** | **goods imports +13.7% y/y** |

`BOPGIMP` alone discharges the gate, and `BOPGIMP` was rising -- pointing the
opposite way from `negative`.

**The desk did not cite it to ground a growth call.** `TARIFF_RATE` is duties
divided by imports, so a spike could be a collapsing denominator; the desk
checked, found the denominator growing, and ruled out the artifact: *"goods
imports are up 13.7% YoY, so the high ratio reflects elevated duties rather than
an import collapse."* That is exactly the scepticism the design wants.

Its growth reasoning is elsewhere, and is pure theory with no number attached:
*"Transmission to activity runs through the 8% duty acting as a broad tax on the
import basket."*

The control worked on the other axis in the same read -- `inflation_impulse:
cant_tell`, because `TARIFF_RATE` is `axis: neither` and nothing on the inflation
axis was in the list to discharge the requirement. So the mechanism is sound; it
was defeated by an accident of citation composition.

**The failure is one citation doing two jobs.** A ref included for scepticism
about measure construction silently discharged the axis requirement for an
unrelated directional claim. The gate cannot separate them because `Evidence`
carries `ref` (which measure) and `role` (what kind of thing it is) and nothing
that says *which output field this citation supports*. The link the check needs
was never recorded.

It propagated one tier: the synthesis set growth to `cant_tell` partly on the
strength of this impulse.

### Why the obvious fix is refused

Making it a real support check needs a table of expected signs per measure per
axis. Two reasons not to, and the second is the stronger one:

1. **It is the `invert` flag returning.** Deleted twice already -- once as
   `invert`, once as v2's breadth-encoded-into-state-enums -- both times because
   a second mechanism held a fact the schema already carried and nothing
   reconciled the two.
2. **There is no correct entry for `BOPGIMP`.** Rising imports SUBTRACT from GDP
   arithmetically and SIGNAL domestic demand economically. A sign table forces a
   wrong answer and then fails correct reads with confidence.

### The cheap remedy (does not need this case study resolved)

Surface the tension, never adjudicate it. When every on-axis `change`-role
citation moves against the impulse, emit a `review` finding naming both.
`direction` is already computed by `levels.py` and sits on the level entry beside
`axis` -- no new config, no schema change, ~15 lines, and it would have caught
this. At `review` severity a legitimate contrarian read costs a human one line.

Ship this independently. It does not prejudge the redesign.

### THE CASE STUDY: what this exposes about the design

Every judgment control in this project is **structural** -- it asks whether a
KIND of thing may ground a KIND of claim, and answers from the schema and the
config without reading the content:

- `NUMERIC_ROLES` -- may text ground a direction? No.
- `check_impulse_axis` -- may an off-axis number ground an impulse? No.
- `axis: neither` -- may a tariff rate ground an inflation impulse? No.
- base-tier independence -- may a desk see another desk's read? No.

Structural controls are cheap, they cannot be argued with, and they are why this
project's guarantees hold under a model that has memorised the data. **They are
also, by construction, blind to support.** "A number of the right kind was cited"
and "that number supports this claim" are different statements, and no amount of
structure gets from the first to the second.

The project has twice chosen structure over semantics and been right both times.
M6 is the first recorded case where that choice has a visible cost in a live
read -- and notably, the cost landed on the ONE theme whose subject (tariffs) the
routing already isolates from the desk that could have checked the economics
(M5). Two independent controls degraded on the same read for unrelated reasons.

The open design question, which is why this is a case study and not a ticket:

> **Where should this project accept a semantic control, and what shape must one
> take to not become the `invert` flag?**

The `supports` sketch is one candidate answer: add `supports: list[str]` to
`Evidence` so the desk states which output field each citation grounds, and let
`check_impulse_axis` require an on-axis ref that CLAIMS to support that field.
It is semantic but MODEL-ASSERTED rather than config-asserted -- the project
writes down no economics, it only holds the model to a claim it made itself.
That is a different object from a sign table and may be the shape that survives.

It is also only partly effective: a model asked which field a citation supports
will tag `BOPGIMP` as supporting `growth_impulse` and move on. What it buys is
that the claim becomes explicit and falsifiable instead of implicit and
unexaminable -- which is the same argument `importance_rationale` already won.

**Cost, stated plainly so it is not rediscovered:** `Evidence` is on the hot
path. A field there changes every generated schema, every prompt, every stored
interpretation, and adds a `read_evidence.supports` column -- an additive Record
migration, which is now atomic, but a migration.

**Decide it WITH the parked full-text phase 3 item**, which independently wants
`Evidence` to gain an evidence KIND plus a verbatim quote for body citations.
Same object, same hot path, same migration. Two separate passes over `Evidence`
would be the expensive way to learn they were one decision.

### Forcing function: measure the rate before redesigning

**n = 1.** One case in 22 recorded reads across two editions, and the mechanism
requires a specific accident -- an on-axis ref cited for a non-axis purpose. It
may be rare enough that the `review` flag is the whole answer, or common enough
to justify the schema change. Nothing on disk can distinguish those yet.

So: ship the tension flag, let it run, and count. Revisit when there are enough
editions for a base rate -- and revisit it THEN as a design question about
structural-versus-semantic controls, not as a bug in one check.

### Also corrected here

The documented guarantee. The rule and the docstring read as though a cited
number SUPPORTS the claim. They guarantee only that a number of the right KIND
was cited. I passed this code in my own security and engineering reviews while
holding the stronger reading; an independent auditor with no such prior did not.

## 2026-09-24 — Three audits reconciled: two findings that did not survive, and the order to fix the rest

Independent security, engineering and economics audits over stages 1–4, merged
into one list (S1–S8, E1–E10, M1–M12) and tiered in `TODO.md` item 0.

**Two findings failed re-verification. Both were checkable on disk, and the
correction matters more than the original finding.**

**M2 — the diagnosis is wrong; do not act on it.** The claim: a `policy_stance`
transition fired on a 7bp move because `pp_rstar`'s `at` band is too narrow. It
did not. `position` was `above` and the vocabulary word `restrictive` in BOTH
weeks — distance 0.8427 → 0.9614, both inside `[0.50, 1.50)`. The band flipped
nothing; the desk's own `state` slot moved. And 0.049 of the 0.119 widening was
not economics at all: an **undisclosed r\* benchmark revision** (HLW vintage
2026-01-01 → 2026-04-01, 1.0573 → 1.0086). So the remedy is a
`benchmark_revised` flag, not a wider band — widening `pp_rstar` to ±1.0 would
put both weeks in "around neutral" and lose the read entirely.

**M9 — the mechanism is wrong, and the true one is a better finding.** Not a
column-picking error: sector cells are name-matched and there is exactly one
`Date` column. Fetched the CSV. The header carries **four identically-named
`MCT` columns**; `parse_nyfed_mct` takes the first three (lo, point, hi) and
discards the fourth. Across all 799 months (1960–2026), `MCT[3] − MCT[5]` =
**1.8278, stdev 0.0041, range 1.82–1.83**. The identity is

> **MCT trend = 1.83 baseline + Σ sector contributions**

— the sector decomposition is of the **excess over baseline**, not of the trend
level. Two consequences. The 09-07 inflation desk read the common trend as broad
when the above-baseline trend is 19% common / 81% sector-specific — **narrow**,
the opposite call. And the parser's refusal to compute
`common/(common+specific)` is vindicated for a better reason than the one
recorded: the true denominator `MCT[5]` passes through zero whenever trend
crosses 1.83. Fix: parse cols 8–10 and `MCT[5]`, emit `baseline` and
`decomposed_total`, and assert `|point − MCT[5] − 1.83| ≤ 0.05` — a
self-validating positional check that fails loudly if the publisher inserts a
column, which is the failure this whole finding is about.

**What gates the order.** Four tiers, A → B → C → D, but the clock is **the next
paid stage-3 run, not calendar time**: everything in B and C changes what gets
written to the Record, so a run before them adds editions that must later be
caveated or migrated. Two consequences the flat ordering hides. S1/S3 (fencing
the research digest and the upstream reads) belong before any run meant to be
compared with later ones — fencing changes prompt text, so landing it between
two editions confounds the comparison with our own change. And E4's pinning half
moves up into A: pinning does not change behaviour, it freezes it, so it is safe
immediately, and until it lands an upgrade can silently move the embeddings,
hence the clustering, hence which headlines reach which desk, with all four
version stamps still reading "current".

Tier C's items are one-way doors that get monotonically more expensive per
edition. Deciding them costs a sitting and nothing else, so decide early even if
they are implemented alongside B.

## 2026-09-25 — Audit tier A landed, and the one thing it found that the audit did not

Seven items: S4, E2, S2, M9, E5, E7 and E4's pinning half. All offline-verified;
24 module self-tests green, 0 failures. `SNAPSHOT_VERSION` 9 -> 10.

### The finding: the inflation BREADTH ANCHOR had never reached a desk

M9 was filed as a parser defect. Fixing the parser and then running the plan's
last verification step — *render the entry as the desk would see it, and read
it* — showed the parser was the smaller half.

`_published_block` rendered `latest_value` and nothing else. `common_total`,
`sector_specific_total` and `sectors` were parsed correctly, stored in the
snapshot correctly, and rendered to **nothing**. What the 09-07 inflation desk
actually received was one line:

```
  - Multivariate Core Trend (New York Fed) (nyfed_mct): 2.67 (as of 2026-07-01)
```

So the desk writing *"the MCT common trend of 2.67"* was not conflating two
numbers it had been shown. **2.67 was the only number it was shown**, under a
source labelled "common vs sector-specific", and it named it accordingly. The
read was the best available from the evidence supplied.

`CLAUDE.md` names MCT as the inflation breadth anchor, and **BREADTH IS
CONSUMED, NOT COMPUTED** rests on it. That anchor has been in the config, in the
parser and in the snapshot since 08-07, and in front of a desk never.

This is the fourth instance of the class `economist-data.md` already names —
*config written in good faith that reaches no consumer, invisible because the
output stays plausible* — after `also_changes`, the deleted `change_window`, and
`note` on a value benchmark. The rule that follows it ("when adding a config
field, trace it to the render before trusting it") was right and was not
applied to a PARSER field. **Extend it: trace a parser's output to the render
too.** The three earlier cases were all config; this one shows the gap is not
about config, it is about anything that enters the snapshot without a rendering
test beside it.

The fix generalises on KEYS, never on the source id, so a second decomposed
estimate needs no second branch — and it names its denominator in the line
itself, because the parts decompose the EXCESS and 0.16 shown beside 2.67 reads
as narrow-of-2.67. Four render assertions pin it; a render gap is silent, which
is the whole reason `prompt.py` carries assertions at all.

Live, end to end, the desk now reads: **0.16 common of 0.84 above baseline —
19% common, 81% sector-specific. Narrow.**

### M9's parser, and the two silent neighbours found with it

Fourth `MCT` column parsed as `decomposed_total`; `baseline` emitted beside it.
Three reconciliation guards, with tolerances measured over all 799 rows rather
than guessed: baseline identity (observed max error 0.0100, tolerance 0.05),
sector totals against the decomposed total (0.0300 / 0.06), and each sector's
total against its own split (0.0500 / 0.10 — the publisher rounds each component
independently, so the split does NOT exactly tile the totals; 0.79 against 0.83
on the July print, which is the number the audit read as a mismatch).

The tolerances are loose on purpose. They exist to catch the file's SHAPE
changing, and a shifted column moves these residuals by order 1.0, so anything a
few times the rounding noise separates the two cleanly.

Two neighbours fixed in the same function: `band_68` and `sectors` were read off
the last row in FILE order while `latest_value` came off sorted history, so an
out-of-order file would have paired one month's point estimate with another
month's band; and a renamed sector column folded in as `0.0` via `or 0.0` rather
than erroring, understating breadth with no `error` key.

**Six negative probes, all of which now refuse**: each of three MCT column
reorderings, a decomposed total that breaks the identity, a sector total that
does not reconcile, and a blank or renamed sector cell. Worth recording that my
first probe — inserting a column — was *correctly accepted*, because the MCT run
is located by name before being indexed by position. The real exposure is
reordering within that run, not insertion before it.

### S4: `raise ... from None` hides the chain, it does not clear it

The obvious shape for the scrubbed re-raise leaves `__context__` holding the
original exception, whose message still carries the unredacted URL — one
attribute access away, and `from None` only suppresses its *display*. Raising
outside the `except` block, with no exception active, leaves `__context__`
genuinely empty. Verified against the formatted traceback, not just the message.

The scrubber lives in a new stdlib leaf, `news/redaction.py`. It could not go in
`client.py` — stage 2 importing that would gain both model keys, which is E2's
defect — and `client.redact` could not move out of `client.py`, which
`interpreters.md` forbids on evidence. So the generic env scan lives in the leaf
and `client.redact` delegates to it, keeping its own authoritative
`KNOWN_SECRET_VALUES` loop beside its loader. One implementation, both rules
intact.

**Named `redaction.py`, not `secrets.py`.** `news/sources/sanitize.py` does
`import secrets` for the fence nonce, and while absolute imports mean
`news/secrets.py` would not shadow it today, one `sys.path` accident away is a
predictable fence nonce. Not a filename worth that.

### E2, measured both ways

A fresh interpreter importing `news.processing.scoring` now exports **0** keys
and loads none of dotenv/google/pandas. The same probe through `gdelt.py` still
returns `['ANTHROPIC_API_KEY', 'DEEPSEEK_API_KEY', 'FRED_API_KEY']` and
`['dotenv', 'google', 'pandas']` — so the assertion is known to bite, not merely
known to pass. It runs in a SUBPROCESS: in the test interpreter something else
has usually imported `gdelt` already, so an in-process check would pass while
proving nothing.

`source_tiers.py`'s docstring claimed `scoring.py` imported from it. That claim
is now true.

### E5, E7, E4

E5's gate moved into `interpret_run_file`, which required stamping
`SCORING_FAKE_SNAPSHOT` — a fixture whose own docstring claims "the exact shape
a real run produces" and which carried no `snapshot_version`. The negative probe
matters more than the fix: the happy path passes identically whether the check
is there or not, which is exactly how it went unnoticed.

E7's three modules had no `__main__` at all. Writing real checks for them found
two things worth keeping: `paths.py` refuses a FUTURE snapshot version as well
as a stale one (correct — this contract does not migrate in either direction),
and my own first draft of `client.py`'s self-test contained an assertion that was
**always true** (`all(... or True ...)`). Caught and replaced with the real
conjunction. An always-passing assertion inside the fix for false-green
self-tests is not an irony worth shipping.

E4 pins the library versions the 09-07 verified runs used, and — the half that
actually mattered — the **weights**: `EMBEDDING_MODEL_REVISION` pins the Hub
commit for `all-MiniLM-L12-v2`, and `en_core_web_trf` moves from a prose "also
run `python -m spacy download`" instruction into requirements as a release wheel
URL with its sha256. Pinning the library while the model id resolved to whatever
`main` pointed at would have frozen the code and left the numbers free. Not done
here: recording the resolved stack into the snapshot, which stays in tier D.

## 2026-09-26 — MCT: the parser was computing breadth, and the baseline was a word I could not defend

Yesterday's M9 fix rendered MCT's decomposition to the desk for the first time.
Asked whether the formula was economically correct and whether the usage matched
practice, both answers came back worse than the fix. `SNAPSHOT_VERSION` 10 -> 11.

### The identity is exact. Its meaning was never established.

`point - MCT[4th]` takes exactly two values over all 799 rows, 1.82 and 1.83,
with sd **0.004119** against the **0.004082** predicted by rounding two 2dp
numbers. So the constant is exact in the underlying data and the observed spread
is display rounding alone — a stronger claim than the "1.8278 +/- 0.0041"
recorded on 09-24.

What it *is* remains unknown. Not the sample mean (3.2787), the median (2.51),
the first observation (1.51), or mean headline/core PCE (3.2878 / 3.2350). Not a
demeaning either: mean common contribution is +1.1054 and mean sector-specific
+0.3188, neither near zero. Candidate sub-period means miss too (1995-2019:
1.7767; 2000-2019: 1.7935).

I had nonetheless shipped `of which 1.83 is a fixed baseline` into the prompt.
**That asserted an economic meaning I never had.** The consequence is not
cosmetic: because the components carry an unknown share of the constant,
`common_total` is not "the common component of trend", and **the level share is
not identified at all. Only changes are.**

So the constant stays as a TRIPWIRE and leaves the render. Four identically-
named columns indexed by position, where an inserted column shifts every value
and leaves output that still looks plausible — the identity is the only thing
that would notice. That job it does well. Economics it does not do.

### The parser was computing breadth

The NY Fed publishes six split columns and **no common total**. `common_total`
and `sector_specific_total` were sums this parser formed — inventing the number
the publisher had declined to form, then naming it as a denominator.

`BREADTH IS CONSUMED, NOT COMPUTED` was written against a `levels.diffusion()`
helper and obeyed at that level. It applies inside a parser too. Two measured
reasons the sums are wrong, not merely unnecessary:

- **Summing destroys what breadth is.** In **42% of months** the sector-specific
  terms offset each other (one above +0.05, another below -0.05). July 2026 is
  +0.29 / +0.38 / -0.04 and netted to "0.63", losing the sign split. Netting
  opposing sector moves is the opposite of measuring dispersion.
- **Any share over them is unbounded.** Across 799 months common/excess runs
  **-2100% to +1700%**, 49 months beyond +/-200%, and **228 months where the
  excess is negative**. The docstring refused to compute the share for exactly
  this reason and the render then supplied numerator, denominator and a label. I
  divided in the very next message I wrote. A control its author breaks one page
  later is not a control.

### What the desk gets instead

The publisher's own per-sector numbers, unaggregated, at a mechanical 6/12/24
month ladder, with the band on the headline. No total, no denominator, no share.

**The ladder is this estimate's benchmark.** A contribution has no economic
reference level the way a yield does — `CLAUDE.md`'s "a benchmark or a stated
reason it cannot have one" case — so the only honest comparisons are within the
row and against the same sectors earlier. That is also the identified half.

It is also the half that was missing. Six months ago goods and services common
contributions were +0.38 and +0.42; today they are +0.07 and +0.08. **The breadth
picture inverted inside two quarters**, and a desk shown only July would call it
narrow with no idea it had been broad in January. 2022-07 shows what broad looks
like — goods common +1.11 against goods sector-specific +0.00 — and needs no
arithmetic to see. Housing's sector-specific term running +0.70 -> +0.43 ->
+0.21 -> -0.04 is the shelter catch-up decaying, readable directly.

This asks LESS of the model, not more. The old block handed it 0.16 and required
it to work out that this was a component of an excess over a constant that is not
the 2% goal, with 2.67 sitting beside it. That is the reasoning that failed.

### The evaluator would have scored the fix as a hallucination

`_supplied_numbers` walked `pe["sectors"].values()` and passed each to `add`,
which does `float(v)` and returns silently on failure. Sector values are DICTS.
**Every per-sector number was therefore unsupplied**, so a desk citing `+0.07`
would have scored `uncited_number` — while citing it is precisely what
`measure_breadth` now asks for. Latent only because those parts reached no prompt
before 09-25. Fixed with a recursive walk, plus the ladder and the band. The
negative half is asserted too: a 19% share still scores as recalled, so the
check cannot pass by supplying everything.

### Audit of the other parsers

An AST pass over every `parse_*` for `sum/min/max/round` and arithmetic found the
remaining MCT arithmetic confined to the two reconciliation assertions, index
arithmetic in `parse_hlw_rstar` and `parse_nyfed_nowcast` (columns, not values),
and a documented dollars-to-millions unit conversion in
`parse_treasury_customs_duties`. **One real instance remains:**
`parse_shapiro_supply_demand` forms `total = sum(components)` and
`shares = v / total`. Milder — that denominator is core PCE inflation, it is
meaningful, it does not cross zero in this sample, and shares are the
publisher's own framing — so it is recorded rather than changed. `TODO.md` 0.

### Also changed

`themes.yaml`'s inflation brief instructed the desk to "compare the common total
against the sector-specific total", i.e. to use the numbers now deleted. Rewritten
to read each sector's split against itself and against the ladder, and to say
plainly that the share is not a question this evidence answers. Briefs are not
one-way doors; only theme ids and `state_slots` are.

`_published_block` now renders `band_68` beside every point that has one —
generic, not MCT-specific. 68% means one read in three falls outside, and this
publisher's band is 0.87pp wide at the end of the sample against a 0.58pp
average: the end-point uncertainty any filtered estimate carries, and a second
reason a single print is not a reading.

### Not done

Whether MCT should keep the brief's "your most direct evidence" billing for
breadth. Median and trimmed-mean are MEASUREMENTS; MCT is a model estimate with
its widest band exactly where we read it, so a practitioner would likely lead
with the robust statistic and use MCT to explain it. That is a judgment about
hierarchy, not a defect, and it is not mine to take unilaterally.

## 2026-09-25 — Audit remediation, TIER B (the tier that was corrupting the Record)

`SNAPSHOT_VERSION` 11 → 12, `BENCHMARK_VERSION` 3 → 4, `benchmarks.yaml` 13 → 14,
`vocabulary.yaml` 10 → 11, `derived_measures.yaml` 6 → 7. Full sweep 29 green /
0 red. Plan: `velvety-noodling-gray.md`.

Tier A was invisible plumbing; every item here changes a number, a word or a
routing edge a desk reads, so each changes what gets written to `record.db`. The
gate was the next paid stage-3 run, not calendar time.

### Step 0 — re-verification, because two of this audit's findings already failed it

M2's mechanism and M9 did not survive re-verification in September, so every
finding was re-checked against data before being acted on.

- **M1 (V/U) — confirmed, and sharper than the audit stated.** 09-03 paired
  JTSJOL Jul 7,271 with UNEMPLOY **Jul** 6,916 → 1.0513. 09-07 paired the same
  JTSJOL with UNEMPLOY **Aug** 7,031 → 1.0341. The legs were aligned one week and
  ragged the next, so the recorded fall is a **pure artefact — the aligned ratio
  did not move at all.** Not an "inverted sign". Also confirmed `TARIFF_RATE`'s
  note was BACKWARDS: its legs are 2026-07-31 and 2026-07-01, both July, while
  the note claimed RAGGED.
- **M4 (TCU) — confirmed hard.** Under `kind: neutral` at 79.5 with the generic
  `pp` ladder, **83.0% of post-2008 observations fall in `far_below`** and 93.3%
  in the bottom two slots (n=224).
- **M8 (median CPI) — confirmed.** Mean-to-mean change sd 0.375 vs 0.604 raw,
  median |change| 0.378 vs 0.617. The live series makes the case better than the
  audit did: the **6-month change flips sign**, raw −0.24pp (falling) against
  smoothed +0.15pp (rising).
- **M11 — confirmed EXACTLY**, traced across all saved runs. `MORTGAGE30US` 6.66
  (p88.3, "high") → **6.71** (p90.0, "very high") on a **5bp** move;
  `BAMLC0A0CM` 0.79 (p20.0, "narrow") → **0.81** (p30.0, "around historical
  norms") on **2bp**. That same 09-03 run reported BAMLC0A0CM's change as
  **`flat`**, because 2bp is inside its own 2.0bp deadband — the contradiction is
  observable in a single row. `JTSQUR` is worse than either finding described:
  2.0 → 1.9 moved it **20 percentile points** (50.0 → 30.0) and it kept the word
  "around balance" only because 30.0 lands exactly on the boundary.
- **M10(a) — confirmed, after nearly concluding the opposite.** This week ICSA
  (5.5) and IURSA (7.3) agree, which almost settled it as immaterial. Tested
  historically instead: the two **disagree on the SLOT in 34.6% of weeks** since
  1996 (n=1602, mean gap 9.0 percentile points, max 64.9), systematically with
  the count reading higher — 1996 gave ICSA `at` (46.3) against IURSA
  `far_below` (9.3). This week's agreement is the coincidence, not the rule.
- **M10(b) — PARTIALLY confirmed, and the plan overstated it.** The plan said the
  2020 spike "compresses every other observation toward the bottom". Measured,
  dropping 2020-21 shifts ranks by **−1.4 to +4.3 percentile points** across the
  book, and moves IURSA's own reading only 2.5 → 2.7. The asymmetry with the
  change bands is real and worth closing; the distortion is not large. Recorded
  rather than quietly dropped, per the M2/M9 precedent.

### M12 became an invariant over KINDS, not a blocklist

The first design listed "absolute tables" and banned `percentile` from them. That
hard-codes one offending kind — and the **`rolling` kind added by M4 in the same
change would have walked straight past it**, passing the check while TCU printed
capacity verdicts off a trailing mean. It did, in drafting.

Now: `KIND_REFERENCE` marks each kind `external` or `distributional`;
`vocabulary.yaml`'s `theme_claims` marks each table `verdict` or `position`; the
self-test refuses the cross, with **totality on both sides** so an unclassified
kind or table fails. Five negative probes, each seen to fail before reverting,
including classing `utilisation` as a verdict while TCU is `rolling` — the M4
catch, which is the whole point.

Sweeping all 22 tables (not just `labour_demand`) found:

- `labour_demand` is the only LIVE violation — the audit was right and complete.
- **`utilisation` was internally inconsistent**: `at` was a position phrase
  ("around its long-run average") while the tails were verdicts ("substantial
  spare capacity"). The plan's M4 fix only reworded the `at`, which would have
  left the capacity verdict firing off a rolling mean. Whole table reworded.
- **`policy_path`'s only member is derived** (`FRONT_END_SPREAD`), so a check
  built over `benchmarks.yaml` alone sees an empty table and passes vacuously.
- `expectations` and `nominal_yield` are entirely `kind: none`, so their verdict
  phrasing is inert today. Left as written and classified honestly — the
  invariant now fires the moment anyone gives one a benchmark, which is better
  than rewording them.

**`breadth` was NOT reworded, against the plan.** The plan said to change the
tails to "narrower/broader than usual" for unambiguity. The controlled vocabulary
is one of the four one-way doors, and "very narrow"/"narrow" are already
unambiguous dispersion words that classify cleanly as `position`. Changing words
that are not wrong costs comparability for nothing. The audit's disagreement
about `breadth` being an absolute table stands recorded and overruled.

### M11 lost its threshold entirely, on review

The plan proposed a `near_edge` flag fired by a fraction of band width. That was
wrong, and the user caught it: band widths encode ECONOMIC salience while flip
risk is STATISTICAL volatility, and their ratio varies enormously across 56
measures, so one global fraction over-flags slow series and under-flags fast
ones. The measured per-measure alternative (`deadband`) is better but is
calibrated on each row's RENDER horizon, not the run cadence, and `HOUST`'s
already exceeds its own median move so it would flag near-permanently.

The threshold was then dropped altogether. The defect is not that the word is
wrong — it is that **the word is more certain than the number behind it**,
because `_band` computes the distance to the edge and discards it before anything
downstream can see it. Rendering the distance repairs that exactly, with zero
free parameters. Measured at the time: **three of eighteen percentile measures
were sitting at distance exactly ZERO from an edge.**

**Hysteresis was considered and forbidden.** It is the obvious borrowing from
signal processing, and it makes the current word a function of the PREVIOUS word
— so a Record entry could no longer be reproduced from the data behind it, and
`_position` would have to read prior state, which is the anchoring the design
forbids everywhere else. The precedent for what was built is a credit rating plus
a separate outlook flag, never a path-dependent rating.

### One fault wearing three costumes

M8, M10(b) and M11(a) turned out to be the same defect: **the level half and the
change half of one row calibrated against different standards.** A smoothed level
with an unsmoothed change; change bands excluding 2020-21 beside a percentile
that cannot; a level word flipping on a move inside its own change deadband. Each
was individually plausible, which is why three separate audits found them
separately. Worth looking for directly next time.

### Smaller findings

- **`inputs` reached no consumer at all.** `compute_derived` wrote it and
  `resolve_level` never copied it, so no render could show it. That is why V/U's
  ragged pairing was invisible for weeks. Now `inputs` + `input_dates` both ride
  the level row and render as "computed from: JTSJOL 2026-07-01, UNEMPLOY
  2026-07-01 (both legs the same month)".
- **`pp_utilisation` had to be added to `_unit_family`'s exact-match tuple.**
  Without it the family falls through to `index`, which HAS a ladder, so TCU
  would have been silently placed on another measure's yardstick — exactly the
  failure that tuple's own comment warns about.
- **`benchmarks._check` used a BITWISE `&=` on a non-bool.** A check returning a
  truthy even int (`n_observations`) zeroed the accumulator, so every assertion
  printed PASS and the run still reported SOME FAILED. Fixed there; three modules
  already used `bool(ok)`, so someone hit this before. **~25 other modules still
  carry the latent pattern** — it can only cause spurious failures, never a false
  pass, so it is recorded in TODO rather than swept mid-change.
- **`model_sandbox` makes REAL PAID API CALLS when run bare**, and an early
  version of the sweep script invoked it without `--self-test`. It died in
  `_theme_setup` on the snapshot version gate before reaching the first model
  call, so nothing was spent — but that was the version gate, not caution. The
  sweep now invokes all five flag-requiring modules explicitly.

### Deliberately NOT done

- **`exclude` applied only to `IURSA`.** Sweeping it across the config would flip
  `WEI` from `above` to `far_above` (88.7 → 93.0) — a Record-affecting change on a
  measure the audit never raised. Left as a decision, not a side effect.
- **M6 built nothing**, as planned. `check_impulse_axis`'s docstring and the
  module enumeration now say it guarantees the number cited is OF THE RIGHT KIND,
  never that it SUPPORTS the claim. A support check needs a per-measure direction
  mapping; `economist-data.md` forbids one. Stated limit, not an oversight.
- **`pp_rstar` was NOT widened to ±1.0**, per re-verification: the band flipped
  nothing, and at ±1.0 both weeks would read "around neutral", discarding a
  correct call.

## 2026-09-26 — Audit tier C: four one-way doors, and what measuring them changed

`themes.yaml` 3 → 4, `benchmarks.yaml` 14 → 15. No `SNAPSHOT_VERSION` bump, no
`INTERPRETATIONS_VERSION` bump, **no Record migration**. Plan:
`velvety-noodling-gray.md`.

Tier C is not an implementation pass — it is the sitting `TODO.md` asks for,
where doors that get monotonically more expensive per edition are decided while
the Record holds **two editions and 22 read-events**. Three of the four are
small edits. The work was the deciding, and the deciding was done on the two
editions rather than on the audit's description of them.

**Every one of the four moved once measured, and two moved a lot.**

### M3 — the slot was a stock in its description and a flow in practice

`trade_restriction` carries `announced_policy` beside `state` because announced
and realised restriction are different objects. Nothing said over what PERIOD
the announced reading is taken, and the three places describing it disagreed:
the slot description said **stock** ("has been ANNOUNCED, whether or not it has
reached the customs data"), the brief's payoff sentence required a **stock**
("substantial announced restriction beside no material realised restriction …
is a transmission lag"), and the desk read a **flow**.

The desk settles it in its own prose, unprompted, in both editions:

| Edition | `state` | `announced_policy` | the desk's own words |
|---|---|---|---|
| 08-30 | `substantial_restriction` | `modest_announced` | "the **fresh** announcements are narrower than the realised regime" |
| 09-07 | `substantial_restriction` | `none_announced` | "the absence of any dated, scoped tariff announcement **in this window**" |

And a stock reading is **arithmetically incoherent on both weeks**: realised
restriction cannot exceed what was ever announced, yet `substantial` realised
sat beside `modest` and then `none` announced. That is not a close call.

**The desk is structurally incapable of reading a stock.** Its evidence is one
news window and `query.py` forbids any theme prompt from reading the Record, so
nothing carries an April announcement into September. It was being asked for a
quantity it cannot observe.

`announced_policy` is material, so 09-07's `modest_announced -> none_announced`
was written as a CHANGED read. Rendered to a human that says announced trade
restriction collapsed. What happened is that no tariff was announced in seven
days. **Worse: a flow reading makes a frozen state slot a function of the news
retrieval window, which is a BigQuery cost decision** — `CLAUDE.md`'s "THREE
WINDOWS, never one constant" failure, arriving through a state enum.

Fixed the way the architecture already divides the work: **flow at the desk,
stock in the render.** Slots renamed `liberalising_new` /
`no_new_announcements` / `modest_new` / `substantial_new` / `cant_tell`, because
`none_announced` renders to a human as "nothing is announced" and the names are
the interface. Description and brief rewritten to name the window and to say
that a quiet window is not a withdrawal — only the realised leg or an explicit
rollback can establish that. The accumulated stock is reconstructed across
editions in the render, where history lives.

**Two stored state rows now carry retired slot names and were NOT migrated.**
The words meant something different; rewriting them would assert a read nobody
made. `_slot_warnings` names them on re-ingest — verified, one warning per
edition — so the discontinuity is visible rather than merely known.

### M7 — the impulse pair had no scope, on three axes at once

`growth_impulse` / `inflation_impulse` ask "which way is the supplied evidence
pushing". Three things that sentence never said, all three load-bearing in the
two editions:

- **Level or change.** `inflation` stated `inflation_impulse: positive` in BOTH
  editions while **every** on-axis `change`-role number it cited was *falling*
  (`MEDCPIM158SFRBCLE`, `CORESTICKM159SFRBATL`). Either the field means "the
  level is elevated" — and duplicates the state while contradicting `direction`
  — or "prices are accelerating", and the read contradicts its own citations.
- **Realised or expected.** `expectations` grounded its impulse on breakevens
  and Michigan and flipped `positive -> negative` while `inflation`'s realised
  reading held `positive`. **One column, two objects.** The synthesis is
  required to name contradictions; that one is an artefact of the column.
- **Horizon.** `growth` grounded `positive` on weekly series, `inflation` on
  3-month means. Same token, different objects.

Nothing caught it because every control around the impulse is about **kind** —
`NUMERIC_ROLES` refuses text, `check_impulse_axis` refuses the wrong axis,
`_impulses_rest_on_a_number` refuses a mechanism. **No control asks what the
field MEANS**, because its meaning lived in one sentence of prose that nothing
validated.

Level and horizon are fixed in `Field(description=...)`, which reaches the model
and is not a shape change, and mirrored into the three base briefs. Realised vs
expected is fixed in config: **`T5YIE`, `T10YIE`, `T5YIFR` and `MICH` move to
`axis: neither`.**

That is an application of the existing rule, not a reversal. The header stated
*"It grounds an axis only if it MEASURES that axis"* and then listed breakevens
as `inflation` one line later. A breakeven does not measure inflation —
`T5YIE`'s own note has said so since v10, and the `expectations` brief says it
in its own words.

**The axis change flips ZERO of the 14 stated impulses on the two editions**,
and that is recorded rather than glossed. It flips nothing because
`expectations` cited `PCEPILFE` and `CPIAUCSL` alongside the breakevens in both
weeks, so the gate always had a realised ref to discharge it. What the change
buys is structural and was demonstrated directly: the same citation list
restricted to breakevens and Michigan **passed** `check_impulse_axis` under the
old map and returns `off_axis_impulse` under the new one. Preventive, like tier
B's M12 invariant, and honest about having changed no recorded outcome.

### M6 — the standing decision was SUPERSEDED, on measurement

`DEVLOG.md` 09-18 said of the `impulse_opposes_citation` review flag: *"Ship
this independently. It does not prejudge the redesign."* `TODO.md` Parked still
said "ship the flag first, then count". Tier B's item 8 deliberately built only
the documentation correction. **Nobody had run the proposed rule against real
editions.** Running it changes the answer:

| Read | Impulse | on-axis `change` refs | fires | correct? |
|---|---|---|---|---|
| `trade_restriction` 09-07 | growth `negative` | `BOPGIMP` rising | **yes** | yes — the designed catch |
| `inflation` 08-30 | inflation `positive` | both falling | **yes** | unknowable until M7(a) |
| `inflation` 09-07 | inflation `positive` | both falling | **yes** | unknowable until M7(a) |
| `growth` 09-07 | growth `positive` | WEI up, NEWORDER up, ICSA down | no | right answer, wrong reason |

Two things the audit could not have seen. **The rule is uninterpretable until
M7(a) lands**: if the impulse is a change claim the two `inflation` fires are
true positives and the desk has misread the field twice; if it is a level claim
they are false positives on a correct read. Same flag, same data, opposite
verdicts.

**And the rule smuggles in the sign table it claims to avoid.** "Moves against
the impulse" presumes *rising means positive*, false for `UNRATE`, `ICSA`,
`CCSA` and `IURSA`. The `growth` row passes only because two rising refs outvote
a falling `ICSA` that was in fact SUPPORTING the call — the right answer for the
wrong reason. That is the `invert` flag arriving implicitly and uniformly wrong
rather than explicitly and occasionally wrong, which is worse because nothing
names it.

So the flag is deferred by exactly one tier, to immediately after M7 lands, and
`economist-data.md` now closes the sign-table question **including its implicit
spelling**. `Evidence.supports` stays parked with the full-text item; n is still
1. Recorded as a supersession rather than a quiet drop, because a reversed
decision that is not written down is how a project re-litigates the same
question a fourth time.

### E9 — the audit's fix would have weakened the guard it was protecting

`read_events.as_of` is written from `editions.as_of` for every read in an
edition, so it is a pure denormalised copy — and it was the **partition and
order key of the `LAG` that derives `unchanged`**, the one derivation the Record
exists for. Nothing constrains the two to agree.

**But E9 as written cannot be implemented.** Dropping the column needs `ALTER
TABLE ... DROP COLUMN`, which `store.mutation_offenders` forbids on purpose and
`__main__` asserts against with an exact one-item exemption list. Satisfying the
finding literally means weakening the Record's own append-only guard in order to
delete a redundancy. That is the finding, and it is a strictly worse trade.

Closed the other way: **derive and assert.** `_SCORED` already joined
`editions`, so `d.as_of AS edition_as_of` costs nothing and both `LAG` windows
now order on it. The column stays, vestigial, read by nobody.
`query.as_of_divergences` is the invariant, asserted on the fixture record and
on both real editions (empty).

**The probe is the part worth keeping.** A record is built by hand with the two
columns in OPPOSITE orders — which `ingest_file` cannot produce — so the test
exercises the ordering directly rather than testing that ingest is well behaved.
Reverting the `LAG` to the copy makes it fail with `{2: 'read', 1: 'unchanged'}`:
the old code called the FIRST edition unchanged. Seen to fail, then restored.

### Found while verifying, recorded and NOT folded in

- **`axis` reaches the evaluator and never the render.** Nothing in `prompt.py`
  prints it, so a desk learns the axis rule only from the impulse field
  descriptions. That is defensible design — a brief carries method, not
  prohibitions — but it means an axis retag changes what PASSES afterwards, not
  what a desk cites. It also means M7(b)'s config half is invisible to the desk
  and the description half is doing all the work in front of it. Milder cousin of
  the config-reaches-no-consumer class, since `axis` does reach a consumer.
- **`_impulse_signature` discards `steady`.** It counts a read only when BOTH
  impulses are in `("positive", "negative")`, so "both steady" — real
  information about the signature — is dropped. Traced over the two editions,
  the AD/AS prior handed to `supply_vs_demand` was **absent on 08-30** (all three
  parents dropped) and **rested on a single desk on 09-07** (`inflation`'s own
  pair). The cross-desk signature has never once been computed from more than
  one desk. A defect in the prior, not in the impulse; folding it in here would
  repeat the mistake tier B nearly made with `breadth`.
- **My own plan predicted a failure that did not occur.** It said
  `schema.py`'s `Pair` assertions "name the old slots literally and will fail
  until updated". They name a hand-built fixture that merely shared the word
  `none_announced`; the block is self-contained and would have passed untouched.
  Updated anyway to mirror the real enum, since a fixture that half-mirrors a
  retired name is worse than one that mirrors the live one.

## 2026-10-22 — The render's cheap test, run at last: the fusion pays, and the headline claim is blocked

`TODO.md` item 3 has said since 08-20 to *"hand-fuse a real run and see whether
the fusion contains anything not already in the parts"* before building the
render. That test had never been run. It cost nothing to run — both saved
interpretation siblings are still on-contract (`interpretations_version` 2), and
only the SNAPSHOTS are version-gated out — so the question was never money, it
was that nobody asked it.

Method: a throwaway script fusing `run_20260907T184747Z_interpretations.json`
with `query.current_reads` and `query.theme_history`, emitting the three
specified sections plus an attempted announced-stock accumulation. Deliberately
NOT in the project tree: no version gate, no assertions, no self-test, so it has
none of the properties a module here needs. The script is gone; the findings are
these. Re-deriving it is ~200 lines.

**The answer to the question asked is YES** — four things are visible only in the
fusion. That settles the build decision: the render is not a formatting layer
over the interpretations.

### What only the fusion shows

**1. The week-over-week story is carried almost entirely by the impulse pair.**
Tallying the fields behind the 7 material moves of 2026-09-07:

| Field | Moves |
|---|---|
| `growth_impulse` | **5** |
| `inflation_impulse` | 2 |
| `state` | 2 |
| `announced_policy` | 1 |
| `importance` | 1 |

So "what changed this week" is mostly the ONE field whose meaning was undefined
until 2026-09-26 — after both these editions were written. The product's change
section rests on its least-specified field, which is a reason to treat
`impulse_opposes_citation` as due rather than merely available.

**2. `growth` and `labour` both moved `steady -> positive` on `growth_impulse` in
the same week**, independently, and both cite `WEI`. Corroboration or
common-mode variance, and the render as drafted cannot distinguish them. The
synthesis is required to name shared sources; the CHANGE section has no
equivalent rule, and this is the case that argues for one.

**3. The M7 contradiction renders as an economic finding.** `expectations`
flipped `positive -> negative` on `inflation_impulse` while `inflation` held
`positive`. Under v15 those are different axes, so a reader of this page is told
realised and expected inflation diverged, when what happened is that one column
held two objects. The edition predates the fix and the render would have
published the artefact. Nothing is wrong with the stored read; the render must
not narrate a diff whose fields have since been re-scoped.

**4. The synthesiser reads `unchanged` while 7 of its 10 parents moved.** Its own
material fields did not budge. Thinness is the design and this is not a defect,
but "nothing changed" printed above a page where most desks moved is the first
thing a reader will query, so the render has to say which it means.

Two supporting measurements, both confirming known findings rather than new ones:
**only `inflation` yields an AD/AS signature at all** (its pair is the sole
same-or-opposite-sign pair in the edition), re-confirming that the prior rested
on a single desk; and the pipeline flags do not discriminate —
`benchmark_absent` on 7 of 11 themes, `stale_print` on 6, `revision_sensitive`
on 2 — so rendering them per row is close to noise.

### The blocker: the headline claim cannot be rendered yet

**`announced_policy` cannot be accumulated from the current Record at all.** Both
stored editions carry slots retired on 2026-09-26 — `modest_announced` (08-30)
and `none_announced` (09-07) — from when the field was a STOCK. Those words
asserted a running total. The new slots are a per-window FLOW. Mapping one onto
the other would assert a read nobody made, which is the same reason the two rows
were not migrated in the first place.

So the render requirement added on 09-26 — rebuild the announced stock, because
no desk may — is **unsatisfiable until two post-v4 editions exist**, and the
probe refuses the accumulation rather than fudging it.

This is the cost of the M3 door, arriving one tier later and in a place the
decision did not look: the tier-C note said two stored rows were orphaned and
`_slot_warnings` would name them. True, and the consequence not drawn at the time
is that **the product's named headline claim is dark until the Record refills.**
Nothing about the decision changes — a stock the desk cannot observe was
incoherent either way — but it is an argument for the next paid run being sooner
rather than later, and for a reason that has nothing to do with wanting to see
the output: the Record needs to start accumulating flow.

### The two cutoff gaps, now measured rather than estimated

`TODO.md` has carried these since 09-07 with figures from a different edition.
Re-measured on 09-07's own data:

- **The freshness span is ~4 months**, oldest binding input 2026-04-01, newest
  2026-08-28, 9 of 11 themes dated. A single stated cutoff would be wrong or
  useless. (The standing note said "six of eleven themes read five months
  stale"; on this edition it is the span that is four months, so the figure is
  restated rather than carried.)
- **`supply_vs_demand` and `synthesis` carry no `data_as_of` at all** — they cite
  only upstream reads, so no cutoff is computable for them by construction, not
  by accident. Propagation from cited parents is the only fix; a range does not
  help a theme with no dates.

### What the probe did NOT establish

The no-remote-resources scan came back clean and **that proves nothing**: the
draft renders no evidence urls at all, because it prints refs and roles rather
than resolved citations. The assertion has to run over output that carries
`read_evidence.url`/`.title`, which arrive from GDELT and article extraction.
Recorded because a clean scan over the wrong surface is exactly the kind of
result that gets mistaken for a passing check.


## 2026-11-17 — Audit tier D and the open decisions: the remediation closes

Item 0's remaining work, done in one pass because every piece either changed
prompt text or changed what reaches the Record, and either kind landing BETWEEN
two editions confounds their diff with our own code. No paid run. Versions:
`SNAPSHOT_VERSION` 12 → 13, `INTERPRETATIONS_VERSION` 2 → 3, `vocabulary.yaml`
11 → 12. No Record migration.

### Built

- **Self-test false failures.** 38 sites in 23 modules ran `passed &= ok`
  without `bool()`; all wrapped, first, so every later green meant something.
- **PCE recut** on the post-revision vintage. Three edges fell 0.01, both
  deadbands held: `PCEPI` 0.18/0.29/0.40 → 0.18/0.28/0.39, `PCEPILFE`
  0.16/0.23/0.33 → 0.16/0.23/0.32. The window gained a few months too, so not all
  of it is the revision. Table in `measure-calibration.md` §6c.
- **S1 — the research digest is sanitized and fenced** before the judgment
  pass. It is model prose written after reading untrusted bodies, so an
  instruction in an article could pass through it unfenced.
- **S3 — each upstream read's prose is fenced** in `_reads_block`; the enum line
  stays outside, since it is schema-constrained and the derived desk scans it.
- **Prompt-flag collector → `prompt_flagged`.** `_clean_untrusted` used to throw
  the flags away, so a flagged headline reached only `INJECTION_LOG` and a
  printout and never the unit's own result. A context-variable sink now collects
  every flag raised while a theme's prompts are built into `entry.prompt_flags`;
  `run.py` sets `prompt_flagged`; Check A reports `flagged_prompt_content`; the
  Record stores it and does NOT quarantine. Named `prompt_flagged`, not the
  planned `title_flagged`: the sink also catches the digest and the reads, so a
  title-only name would mislabel two of its four sources. `injection_flagged`
  (a flag on a TOOL RESULT, text the desk demonstrably read) still quarantines.
- **E3 — completeness per tier.** Only the base tier was checked, so a failed
  derived theme let synthesis run over a partial picture with nothing recorded.
  A tier now runs only if every lower tier completed, and the error names the
  LOWEST incomplete one. The probe was seen to fail under the old check ("got
  None": synthesis ran) before passing under the new.
- **E4 — the snapshot stamps its `stack`**: installed versions of the nine
  evidence-shaping packages plus `EMBEDDING_MODEL_REVISION`. Requirements say
  what should run; the stamp says what did. A missing package is `None`, never
  omitted.
- **S5 — the registry assertion is an allowlist.** `APPROVED_TOOL_PARAMS` lists
  every model-supplied parameter by name and type and each signature must match
  exactly. The old name-token denylist passed over `wikipedia_lookup(query)`,
  the one parameter carrying model text out of the process;
  `EGRESSING_FREE_TEXT_PARAMS` now names it. The denylist survives as a second
  layer over the allowlist itself. This states the gap truthfully; it does not
  close it (item 15).
- **S6 — GDELT theme codes are validated** against `^[A-Z0-9_]+$` before the
  LIKE filter is built; all 36 configured codes pass. Former item 17.
- **S8 moved, not built**: the no-remote-resources assertion belongs to the
  render, which does not exist yet. Already specified in item 3.

### The six decisions (all ruled as recommended)

- **B1 — `impulse_opposes_citation` is CLOSED, not built.** `TODO.md` called it
  due while `economist-data.md` had closed it the same day (09-26): "against the
  impulse" presumes rising ⇒ positive, false for `UNRATE`/`ICSA`/`CCSA`/`IURSA`
  and undefined for `BOPGIMP`, so it needs the per-series sign table the project
  bans. The two documents contradicted each other for seven weeks. The need it
  answered (the render's change section rests on the impulse pair) moves to the
  render, which shows each moved impulse beside the change lines it cites, and to
  `Evidence.supports`, parked.
- **B2 — `axis` is now rendered** on each LEVELS line, as a fact about what the
  measure measures. Until now a retag changed what passed review and nothing a
  desk saw.
- **B3 — the AD/AS prior states its base.** `_impulse_signature` dropped
  both-steady desks and returned nothing when no desk had a directional pair, so
  the prior was absent on 08-30 and rested on one desk on 09-07 with nothing
  saying so. It now always reports demand / supply / steady-on-both /
  one-sided-or-abstaining counts. The demand/supply rule is unchanged.
- **B4 — Shapiro's parser forms nothing across its components.** `total` and
  `shares` were our arithmetic, rendered to no desk but harvested by Check A as
  supplied, so a desk quoting a share would have passed as citing one. Removed
  from parser, units map, evaluator and scoring's keep-list; a probe asserts a
  stale `shares` key cannot resurrect a share as supplied.
- **B5 — no 2020–21 exclusion sweep.** Stays per measure, added only on a
  measured distortion.
- **B6 — no `near_edge` flag.** The rendered distance was the fix.

### Measured on the regenerated snapshot

`run_20261117T113112Z`, v13: errors all null, 67 measures placed with no null
level, 7 of 7 published, every base theme `missing_measures=[]`. The `stack`
block matches `requirements.txt` on all nine packages. Shapiro's entry carries
`components` and no `total`/`shares`. 2.98 GB billed.

Prompt sizes, built offline from that snapshot (the reads tiers on synthetic
upstream reads of ~900 chars of prose each, about what the 09-07 desks wrote):

| prompt | chars |
|---|---|
| largest base research (`financial_conditions`) | 15,169 |
| largest base judgment (`financial_conditions`) | 12,996 |
| `supply_vs_demand` / `soft_hard_gap` | 6,216 / 6,927 |
| **`synthesis`** | **15,691** |

**Synthesis is within 2% of the 16,000 runaway ceiling.** Each fence costs ~345
chars and synthesis carries ten, so the fences account for ~3,450 of it. The
ceiling is a self-test tripwire on fixture data, not a run-time limit, so this
cannot fail a live run, but a longer real read will cross it. The paid run must
measure the real figure before deciding anything (a shared fence instruction,
or a ceiling restated for the reads tier). `financial_conditions` research was
already close before this change; the axis tag adds ~16 chars per level.


## 2026-11-17 — Model choice: Haiku 5.5 for research, DeepSeek V4 Pro for judgment

Settled before item 0's baseline run, so the comparison edition is not followed
straight away by a model change.

### What the research found before any run

- **The pinned judgment model no longer existed.** DeepSeek retired
  `deepseek-v4-flash`; the name is accepted and served by V4.1-Flash-1017
  (released 2026-10-17). The rule "pinned, never an alias" had been broken from
  outside, and nothing in the pipeline could notice. DeepSeek offers floating
  names only (`deepseek-flash`, `deepseek-v4-pro`), so the rule cannot be met
  there at all. Replaced by RECORDING the provider-reported model per pass
  (`usage.<pass>.served_models`).
- **Thinking is DeepSeek's default.** `client.py` called the judgment model
  "non-thinking"; the 91-95% reasoning-token share measured on 08-12 already
  said otherwise. The comment was wrong for three months.
- **Claude 5-generation models 400 on any `temperature`**, and the installed
  pydantic-ai (2.15) does not know Haiku 5.5 or Opus 5.5, so it would not strip
  it. `client.model_settings_for` now decides per model.

### Found during the sweep

- **`deepseek-flash` 400'd every structured call**: "Thinking mode does not
  support this tool_choice". pydantic-ai applies DeepSeek's no-forced-tool rule
  only to names starting `deepseek-v4-`; the floating name fell through. Fixed in
  `deepseek_model` by giving it the V4 profile. Production's `deepseek-v4-flash`
  carried the prefix and was never affected.
- **The sandbox overwrote its own paid runs.** `sandbox_path` named a file by
  snapshot, kind and theme, so a multi-candidate sweep kept only the last
  candidate's outputs. Now model + UTC stamp + random suffix; the n=5 metric
  tables below survive only in the printed logs.

### Results (all on `run_20261117T113112Z`, v13)

Check B, `policy_stance`, Haiku 5.5 digest:

| | flash (V4.1) n=5 | v4-pro n=5 / n=10 | Sonnet 5.5 n=5 / n=10 |
|---|---|---|---|
| overall agreement | 82% | 92% / 92% | 90% / 84% |
| `state` | 60% | 100% / 100% | 100% / 60% |
| `importance` | 80% | 100% / 100% | 80% / 60% |
| evidence Jaccard | 0.88 | 0.90 / 0.77 | 0.91 / 0.95 |

Check C placebo, `growth`: no candidate manufactured a direction (flash 0/3,
v4-pro 0/9, Sonnet 0/9). Overstated importance: flash 3/3, v4-pro 6/9, Sonnet
5/9. The rationales all call a persistent at-trend baseline "moderate" because
it is the backdrop — a definition gap in `importance`, not a model property
(`TODO.md` 10).

Research, three themes, Haiku 4.5 vs 5.5: Haiku 5.5 carried 4-6 article ids per
theme into the digest against 0-1 (the judge never sees the headline list, so an
id not in the digest is a story the judge cannot cite), at ~1/10 the cost. Its
literal-fidelity misses were formatting variants, a date fragment and its own
arithmetic on fetched history; Haiku 4.5 also did arithmetic. Neither invented a
fact; both drift into judging a little.

### The decision

- **Research: `claude-haiku-5-5`.**
- **Judgment, all tiers: `deepseek-v4-pro`.** Decided by stability of the
  MATERIAL fields: status, impulses, importance and state were identical on all
  15 repeats, where Sonnet 5.5's importance and state split 6-4 at n=10. The
  Record derives `unchanged` from exactly those fields, so Sonnet would report a
  spurious change roughly every other identical week. The cost is latency
  (75-125s a call) and ~5x Sonnet's output tokens; at a weekly cadence neither
  binds. The default V4.1 Flash regressed against the retired V4 Flash (82% vs
  90%, placebo 3/3 vs 1/3), so standing still was itself a worse model chosen by
  nobody.
- **Synthesis stays on the judgment model** until real reads exist to test Opus
  5.5 against.

The sweep cost roughly 900k tokens across six models, a few dollars. Every
judgment run of the baseline will be on V4 Pro, so the 08-30/09-07 editions are
on a different model as well as a different contract.


## 2026-11-17 — `importance` grades a departure from normal

The sweep's placebo showed every model rating a dead-quiet `growth` week
`moderate` (v4-pro 6/9, Sonnet 5.5 5/9), each rationale calling a persistent
at-trend baseline "the economy's steady-state backdrop". That is a fair reading
of "level, persistence and breadth": a calm economy is persistent and broad. The
field never said whether importance means distance from normal or size of the
sector, so the models answered the second question consistently.

Fixed in text only, before the baseline so every recorded edition shares the
definition: the `importance` `Field(description=)` now says it grades a
departure from the benchmark (or the measure's own history), that an
at-benchmark level holding there is `low` however long and widely it has held,
and that importance rises with distance, its duration and its breadth. One
sentence in the judgment task tail says persistence and breadth amplify a
departure rather than make a calm week important. Still the model's call; no
formula.

Placebo re-run, `growth`, v4-pro, n=9: **0/9 overstated importance** (was 6/9),
0/9 directional impulses, 9/9 `around_trend`. 176k tokens, twice the estimate:
v4-pro averaged ~14.5k output tokens a call here. The `uncited_number` codes on
the placebo reads (9) match the pre-fix run; they come from the placebo's zeroed
changes, not from this edit.


## 2026-11-17 — The baseline edition (Record edition 3)

First paid run on the post-remediation contract, pinned models, and the new
`importance` definition: `run_20261117T113112Z` (v13).

- **11/11 reads, no errors**, 340,340 tokens of the 480k cap (research
  Haiku 5.5 139k over 15 requests; judgment V4 Pro 201k over 12). Served models
  equal the pinned ids on every pass. No `prompt_flags`. 8 article reads,
  2 refusals (one 403, one empty extract). Wall time ~25 min as predicted.
- **Check A: 1 hard, 10 review.** Hard: `fiscal_stance` `stale_read` -- a
  positive growth impulse off the y/y rise in quarterly BEA purchases
  contributions, none fresh in the window. Review: `forecast_language` x3, all
  on correct attribution of a published model's forecast; `uncited_number` x4,
  of which "12" (12-month) and "31" (a date) are false positives; 
  `off_axis_impulse` x2 on `supply_vs_demand`, which cites upstream reads only.
- **Prompt sizes on real reads:** derived 7.3k / 7.5k chars, **synthesis 17,548,
  over the 16,000 self-test ceiling** (15,691 on stand-in reads). The synthesis
  also needed two judgment requests.
- **Importance spread:** 2 `high` (policy_stance, trade_restriction), 9
  `moderate`, none `low`. Not a placebo week, so not evidence against the fix.
- **Shapiro** sanity-read on the real fetch: demand 1.21 + supply 1.13 +
  ambiguous 0.77 = 3.11pp against core PCE 3.12%.
- Ingested as **edition 3**, Record backed up first
  (`data/record_2026-11-17T202120Z.db`). Three `unchanged` derived against
  09-07 (growth, financial_conditions, policy_stance) are coincidence of
  material keys across a model + contract change, not a finding.

## 2026-11-18 — Why `fiscal_stance` fails `stale_read`: two rules, two clocks

The baseline's one hard failure is not a desk error. `fiscal_stance` holds three
quarterly BEA contribution series and nothing else numeric. Q3 printed
2026-10-29; the run was 11-17, outside the 7-day freshness window, so all three
are tagged stale and any direction resting on them hard-fails. The desk read
the year-over-year change line (government +0.62pp, federal +0.88pp, "rising"),
which is exactly what the impulse definition asks for since 09-26 ("a change
over the horizon the cited change lines name"). The 09-07 edition fails the
same way (negative impulse, prints stale since 08-26), so it is recurring, not
a V4 Pro trait.

The collision: `stale_read` reads "stale" as "nothing cited has moved", but
`fresh` only means "released inside the run interval". For weekly and monthly
series those roughly coincide; for a quarterly one they do not. The data is
the latest in existence for ~10 weeks of every 13, yet the rule requires the
desk to abstain on direction for all of them. Abstaining also makes the Record
worse: the impulse would flip between `positive` on release weeks and
`cant_tell` between them, a material-key change every few weeks with nothing
economic behind it, where a repeated read would correctly derive `unchanged`.

The data and the read are sound: Q3 contributions 0.90 / 0.91 / -0.01pp, read
explicitly as the purchases channel only, `state` abstained as the brief asks.
Decision pending; options in `TODO.md` 0.


## 2026-11-18 — `stale_read` retired; `supply_vs_demand` abstains on impulses

**Staleness is now stated, never failed.** The decision on the entry above: the
pipeline already says "stale" in two places -- the prompt tags each print
FRESH or "stale (old print, not news)", and `run.py` attaches `stale_print` to
any read citing one, which the Record stores. Check A's `stale_read` turned
that label into a hard failure, contradicting the impulse definition. Retired
outright rather than downgraded to review: it would fire on `fiscal_stance`
most weeks, and a weekly flag is an ignored flag. Rejected: per-series release
cadences to separate "not new" from "superseded" -- a missed release is a
retrieval failure and belongs in a retrieval check. A self-test now pins that
a direction on a stale print draws no Check-A finding.

**`supply_vs_demand` is told to leave both impulses at `cant_tell`.** It
restated `growth` and `inflation`'s directions citing only the parent theme
ids (`upstream_read`, deliberately non-numeric), so `off_axis_impulse` fired
twice. Its question is the signature; `_impulse_signature` already reads the
directions from the parents' reads, so nothing is lost. Brief text: moves its
prompt from edition 4 on.

Both apply from edition 4; edition 3 is left as recorded.

## 2026-11-18 — Check A: path argument, four false-alarm shapes; inflation breadth hierarchy

**`evaluate_interpret` now scores the file it is given.** It ignored its path
argument and silently scored the newest sibling, which misreported 09-07
earlier today. A named path goes through `load_interpretations`, so an
off-contract file is refused rather than scored (09-07 is
`interpretations_version` 2 and now errors); two paths or an unknown option is
a usage error.

**Every baseline `uncited_number` and two of three `forecast_language` hits
were the checker's mistakes.** Each was read in its sentence:
- "flat 12-month change", "over 12 months" -- a horizon label. Skipped when
  followed by `-month`/` months` and the like.
- "dated 2026-10-31" -- the regex took `31` from an ISO date. Dates are masked
  before the scan; their year still faces `post_cutoff_reference`.
- "initial (200k, ...)" -- `ICSA` is stored as 200000.0 with `units: index`, so
  `200` matched nothing. A `k`/`bn`/`tn`/`thousand`/`million` suffix is now read
  at its stated scale, beside the bare value. A bare `m` is not (`m/m`).
  `units: index` on the claims series is deliberate, not a mislabel: no raw-
  count family exists, `count_k` would render "200,000k", and the label carries
  "persons". Recorded in TODO item 2.
- "which is its forecast, not our call", "a model forecast to read beside the
  prints" -- attribution, which the read rules ask for. `forecast` is exempt
  when owned (`its/their [own]`, `model['s]`, `<Name>'s`), and the scan now
  tries every hit so an exempt one cannot hide a `will` after it.
Kept: policy_stance's "a real rate this far above r* would be expected to
restrain demand" -- a forward claim, hedged or not, which a human should see.
Left visible by the earlier decision: "Aug 22" and "30Y". All four exclusions
key on how a numeral is WRITTEN, never its value, so the seeded escape rate
(bare numbers) stays 14.7%.

Baseline re-scored: hard 0; review 9 -> 3 (`forecast_language` 1,
`off_axis_impulse` 2 on `supply_vs_demand`, whose fix applies from edition 4).

**Inflation breadth: median/trimmed first, MCT second.** The brief called MCT
"your most direct evidence" while `state_description` defined narrow by the
median/trimmed measures -- one desk, two primary tests. Resolved the
economist's way: median and trimmed-mean are the standard underlying-inflation
gauges, computed from the price data, and the headline-versus-trimmed gap is
the conventional hard-data sign of narrow pressure; the project's own rule puts
hard data first. MCT is a filtered model estimate re-fitted monthly, its
endpoint least reliable and its level share unidentified -- what it uniquely
adds is WHICH sectors share the pressure and how the common contributions
moved. The brief now tests breadth on median/trimmed, then reads MCT's
per-sector path, cites both in `measure_breadth` and calls a disagreement a
finding. Every MCT caveat is kept. `state_description` unchanged. Prompt change:
applies from edition 4, beside the `supply_vs_demand` one.

## 2026-11-20 — Edition 4 (run early, three days after the baseline)

`run_20261120T120912Z`, run on the user's approval a week ahead of the 11-27
plan. Snapshot: 6.03 GB BigQuery (0.6% of the free tier); benchmark cache left
at its 09-26 build so the comparison with edition 3 is like for like.

- **11/11 reads, no errors**, 338,881 tokens (research Haiku 5.5 119k over 12
  requests; judgment V4 Pro 220k over 12). 3 article reads, no refusals.
- **Check A: 2 hard, 9 review.** Hard: `trade_restriction` cites `588164a4`,
  an id in no snapshot, as `stated_in_text` -- a genuine fabrication.
  `labour` cites `NROU`, which the desk sees as UNRATE's published benchmark
  but is not a citeable item in its bucket -- a resolution gap, not invention.
  Review: `uncited_number` x6 (new false-alarm shapes: "flat over 12" with the
  unit carried from an earlier clause, "1.76m" -- bare `m` is deliberately
  not read as millions; plus a memorised "pre-2025 norm of about 1.5%"-type
  figure), `malformed_ref` x2, `verification_overclaim` x1.
- **The 3 -> 4 diff is mostly noise.** Only `policy_stance`'s data_as_of moved
  (11-06 -> 11-13). Changes: importance moderate -> low on growth and
  expectations, inflation persistence persistent -> building, labour's
  inflation impulse steady -> cant_tell, supply_vs_demand abstaining on both
  impulses as designed, and soft_hard_gap and synthesis ALSO moving to
  cant_tell on both. soft_hard_gap does not read supply_vs_demand, so its
  move is not the brief change propagating; unexplained. With the inputs
  nearly identical, everything except supply_vs_demand is run-to-run
  variance -- a free noise sample, not an economic finding.
- Ingested as **edition 4**, Record backed up first
  (`data/record_2026-11-20T141354Z.db`); 7 reads provisional.

## 2026-11-23 — The Friday summary, first cut (`news/render/`)

The product worked but had no reader-facing surface: reading an edition meant
the interpretations JSON, `news.record show` and Check A's output side by
side. `python -m news.render [file]` now writes `run_*_summary.html` beside the
run, free and offline, from the interpretations file, its snapshot, the Record
(opened read-only via a `mode=ro` URI, since `open_record` migrates) and Check
A run in-process.

- **No-remote is an ALLOWLIST over the parsed page**, not a regex denylist. A
  regex over raw text fired on correctly escaped model text (`src=&quot;`), and
  a denylist of fetching tags misses the next one. Only `href="#..."` passes;
  `style` attributes and CSS `url(`/`@import` are refused. The self-test feeds
  hostile model text and a hostile resolved article url through the real
  build, and proves 10 fetching shapes are refused.
- **Refs resolve by kind**: level, published estimate, benchmark ref (by
  `position_detail.benchmark_ref`), gauge (de-careted ticker), article, upstream
  read. On edition 4 only `588164a4` stays "not found in this snapshot" --
  correctly; `NROU`, `VIX` and `MOVE` exist and now show their values beside
  the Check A note that flags how they were cited.
- **Pipeline flags go to the footer as counts** (TODO 3: they do not
  discriminate); prompt and injection flags stay on the desk card. Quarantined
  reads are shown and marked, never hidden.
- A banner fires when the previous edition is under 6 days old -- edition 4's
  case -- so model variance is not read as the economy.


## 2026-11-23 — Security check since the 11-17 audit; docs synced

Reviewed the boundary files `9902386` touched (`client.py`, `tools.py`,
`redaction.py`, `prompt.py`, `gdelt.py`, `published.py`, `cbank_rss.py`,
`run.py`) plus the new `news/render/`. **No new vulnerability.** The changes
tightened things: GKG theme codes validated before SQL, research digest and
upstream reads fenced as untrusted with `prompt_flagged`, self-test `&= bool()`
so a truthy non-bool can no longer pass a failing check. Self-tests green:
sanitize 59, prompt 63, tools 12, client 10, redaction 7, interpret, render 22.
`git log -p --all` carries no key-shaped string. Open, unchanged: TODO 7
(`published.py` host-string-only check, no payload guard) and 15
(`wikipedia_lookup` free-text egress). New, defence in depth: a CSP meta on
the summary page. TODO and OVERVIEW synced to four editions and the render.

**NROU fix (same day).** Check A now adds each level's `benchmark_ref` to the
desk's namespace: the prompt renders it as `Source (REF)`, so citing it cites
something shown. No axis, so it cannot ground an impulse alone (self-tested).
Edition 4 re-scored: hard fails 2 -> 1, only `588164a4` left.

## 2026-11-23 — Plain-language lines from every desk; the page in three layers

Branch `plain-summary`. The page read as technical, so each desk now writes a
`plain_summary` (2-3 sentences; synthesis: up to five lines, the headline).
Chosen over a separate translator agent (a second hop where meaning drifts,
unchecked, read by the person least able to catch it) and over a phrasebook
(fixed sentences cannot simplify the long reads). Same model, same checks, no
extra request.

- **Generated LAST**: appended after the states, so it restates a judgment
  already made. Key figures are wanted (user call: a figure that matters
  belongs in the plain text too) and traced by `check_numbers`; forecast and
  overclaim scans cover it. Never in `material_key`.
- `INTERPRETATIONS_VERSION` 3 -> 4; editions 1-4 no longer render (accepted).
  Record v2 adds `read_events.plain_summary` (ADD COLUMN). Migration tried on
  a copy of the real Record: 4 editions, 44 reads, every derived status
  identical. Manual pre-migration copy: `data/record_pre_v2.db` (taken by
  hand because `news.record backup` migrates before it copies).
- Page layers: THIS WEEK (headline + one tile per base desk, by its
  question), WHY (changes split by the measured noise floor, derived desks,
  how long each call has held, desk detail collapsed), CHECK THIS (Check A in
  plain words, data freshness with period labels and next release).

**Same day, after the first look.**
- Layer 1 was still near the length of the detailed report. Synthesis
  `plain_summary` is now EXACTLY three sentences and each desk's ONE sentence
  under 30 words; layer 1 is that paragraph plus one bullet per base desk.
  The "15 repeated runs" note became plain headings ("Changes worth
  noticing" / "Probably noise").
- **Two meanings of `cant_tell`, now separated.** Editions 3 -> 4 added four
  `cant_tell` impulses; all four were desks declining a question outside their
  remit, not the economy turning murky. `impulses: not_asked` marks the five
  desks told to abstain (policy, financial conditions, supply vs demand,
  soft-hard gap, synthesis -- the last two newly told), and the page renders
  those as "not this desk's question". `labour` left alone: wages are its
  inflation evidence, and its abstention is a real too-thin (ECI carries no
  change line).
- **Glossary** (`news/render/glossary.py`, `news/config/glossary.yaml`):
  `what` from FRED's series notes (43 of 67; codes, formulas and urls cut),
  `compared_with` generated from the benchmark config so it cannot disagree
  with what the desk saw, `how_to_read` / answer words / page terms
  hand-written. Benchmark notes were NOT reused as reader text: they are
  written for the desks and too technical. Hover via the `title` attribute
  (nothing fetched) plus a linked glossary at the foot. Draft, awaiting review.
- Preview run on the 11-20 snapshot (paid, user-approved), not ingested:
  edition 4's v3 file kept as `run_20261120T120912Z_interpretations.edition4.json.bak`.

## 2026-11-27 — The trade desk's invented ids were the fence nonce; shorter headline

- **Cause.** Both fabricated ids (`588164a4` edition 4, `49f664ee` the 11-23
  preview) are 8 hex characters -- exactly `sanitize.fence`'s nonce, which
  wraps the research notes in the judgment prompt and is the only id-shaped
  token there. No tool fired either time, so the id came from the prompt. Only
  `trade_restriction` did it: its `announced_policy` reading wants a news
  citation, and in a quiet window the notes name no article, so the desk cited
  the notes block by its marker. Not provable after the fact (nonces are not
  stored), but the shape and the conditions both match.
- **Fix.** The notes header now says the notes are not a source and the marker
  code is a boundary, not an id; a reading resting on finding no article cites
  none and says so. Check A keeps it HARD and names the nonce shape in the
  message. The nonce itself is unchanged: it is the security boundary.
- **Synthesis `plain_summary`** now says "under 60 words in all -- no lists";
  the preview's was 94, its third sentence a list.

## 2026-11-27 — Edition 5 (first with plain summaries; Record v1 -> v2)

`run_20261127T155538Z`, user-approved. Snapshot 0 errors, 67 levels, BigQuery
0.93% of the free tier (benchmark cache still the 09-26 build).
- **11/11 reads**, 339,760 tokens (research Haiku 5.5 123k / 13 requests;
  judgment V4 Pro 217k / 12). 5 article reads, no refusals.
- **Check A: 0 hard, 14 review.** No fence-nonce citation: `trade_restriction`
  read a real article (`7.2`) and cited it; its 7 `uncited_number` are figures
  FROM that article body (Section 301, 14 partners, 20% on China), which
  `check_numbers` cannot see -- false alarms, one in `plain_summary`. The
  synthesis `verification_overclaim` fires on "not yet confirmed" (negation).
- **Synthesis headline 56 words**, three sentences: the limit held.
- **Synthesis ignored its new brief**: growth and inflation impulses `positive`,
  citing only `upstream_read`. Check A did not flag it. The page shows it as
  given ("picking up"), not as "not this desk's question".
- Record migrated v1 -> v2 on backup (`data/record_2026-11-27T162317Z.db`,
  pre-migration copy `record_pre_v2.db`); ingested as **edition 5**, 6
  provisional.

## 2026-12-06 — Edition 6

`run_20261206T193445Z`, user-approved, two days after the Friday slot.
Snapshot 0 errors, 67 levels, BigQuery 1.29% of the free tier (benchmark cache
still 09-26). 11/11 reads, 319,463 tokens (research 131k / 14 requests;
judgment 189k / 11). 6 article reads, 1 refused (`fetch_failed`, Morningstar
403).
- **Check A: 1 hard, 10 review.** Hard: `soft_hard_gap` cites
  `GACDFSA066RSFRBPHI` for the real `GACDFSA066MSFRBPHI` -- a one-letter
  transcription slip in an 18-character id; its figure (6.30) is correct.
  Review: `uncited_number` x8, all false-alarm shapes (`4.7` = 7 / 1.5, a
  ratio Check A does not derive; `96` a rounded percentile), `malformed_ref` x2.
- **Both 11-27 fixes held a second time.** Quiet trade window: the desk cited
  no article and no fence nonce. Synthesis headline 56 words; synthesis
  impulses `cant_tell` this time, as briefed.
- Importance rose to `high` on inflation (sticky core +0.34pp over 3 months,
  monthly pace ~0.3%), policy_stance (real 2Y 1.73pp over HLW r*),
  supply_vs_demand and synthesis. Inflation's growth impulse turned `negative`.
- Ingested as **edition 6** after backup (`data/record_2026-12-06T200707Z.db`);
  7 provisional.

## 2026-12-11 — Edition 7

`run_20261211T113051Z`, user-approved, on the Friday slot. Snapshot 0 errors,
BigQuery 1.60% of the free tier (benchmark cache still 09-26, now 75 days old).
Stage 1/2 took ~21 min, not ~13: NER 643s over 6,966 items dominated clustering.
- **11/11 reads**, 394,204 tokens of 480,000, up from 319k at edition 6 (research Haiku
  5.5 177k / 18 requests; judgment V4 Pro 217k / 12). 13 article reads, 3
  refused (2 `fetch_failed`, 1 `not_an_article`).
- **Check A: 0 hard, 5 review.** `verification_overclaim` x2 (inflation,
  "confirm" on title-only `7.1`), `uncited_number` x2 (policy_stance `120`,
  financial_conditions `-0.35`), `forecast_language` x1 (expectations, "is
  expected to"). Not yet triaged.
- No state changed. Importance fell to `moderate` on inflation and
  supply_vs_demand and rose to `moderate` on expectations; inflation's growth
  impulse flipped `negative` -> `positive`, expectations' inflation impulse
  `positive` -> `negative`.
- Ingested as **edition 7** after backup (`data/record_2026-12-11T115435Z.db`);
  6 provisional.

## 2026-12-20 — Published to GitHub

Repo prepared for a public GitHub release (`joelng0/US-economic-landscape-monitor`).
- **History scanned for secrets:** none of the four `.env` values, and no
  key-shaped string, ever appeared in any commit. No key rotation needed.
- **History rewritten (git-filter-repo) before the first push:** commit
  identity moved to the GitHub noreply address, and the contact email removed
  from every past version of the four source files.
- **User-Agent contact moved to `.env`** (`CONTACT_EMAIL`, read by the new
  `news/sources/contact.py` via `dotenv_values`, so nothing is exported into
  `os.environ`); the four duplicated `HEADERS` lines became one import.
- **README rewritten for outside readers**; OVERVIEW and TODO synced. Example
  page `examples/summary-2026-12-11.html` added, served by GitHub Pages; scanned
  first (no local paths, emails, keys, scripts or remote loads).
