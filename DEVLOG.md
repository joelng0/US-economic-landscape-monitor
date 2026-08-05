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
