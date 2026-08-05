# TODO.md

Living task list — current status and what's next only. See `CLAUDE.md`'s
"Documentation conventions" for the full five-job split. Rule of thumb for
this file specifically: one line per file/item once it's done or stable, with
a `DEVLOG.md` date pointer for anyone who needs the detail. No reasoning, no
evidence, no narrative — if an entry is explaining *why* or *what happened*,
it belongs in `DEVLOG.md`; move it there and prune this back down.

**Two task lists, and only two:**
- **`Next steps`** — numbered, priority-ordered, actionable *now*. Position is
  the signal, so keep it honest: if an item can't be started, it doesn't
  belong here.
- **`Parked`** — real work, but blocked on something external or awaiting a
  forcing function (a paid feed, real users, a decision that isn't due yet).
  Unnumbered, no priority implied. Revisit when the blocker clears.

Don't add further sections. Don't let `Parked` become a dumping ground for
things you're avoiding — if an item is genuinely never happening, it belongs
under `_Explicitly not planned_` instead.

## Current file states

Everything below is built, self-tested, and live-verified unless the note says
otherwise. One line each — detail lives in `DEVLOG.md` at the date given.

| Module | State | DEVLOG |
|---|---|---|
| `sources/gdelt.py` | BigQuery discovery + credible-source filter | 07-18/21 |
| `sources/wikipedia.py` | Current-events discovery + `search_encyclopedia` | 07-22 |
| `sources/market.py` | 19-instrument snapshot, horizon ladder, `compute_move_zscore` | 07-19/22 |
| `sources/fred.py` | Releases, rates curve, credit, conditions, calendar | 07-19/21 |
| `sources/cbank_rss.py` | Fed + ECB primary text, always included | 07-22 |
| `sources/article.py` | Guarded full-text fetch; 4-code taxonomy; `CACHE_VERSION` | 07-31, 08-01 |
| `sources/sanitize.py` | strip/scan/fence + `INJECTION_LOG`; stdlib-only leaf | 08-01 |
| `sources/source_tiers.py` | Allowlist + suffix domain matching; stdlib-only leaf | 07-31 |
| `processing/dedup.py` | Standardized on `leader_cluster_articles()` | 07-17/21 |
| `processing/join.py` | Builds the one snapshot; leg failures in `errors` | 07-20/22 |
| `processing/scoring.py` | Objective signals + triage, NOT a blended score | 07-22 |
| `interpreters/` (stage 3) | 2-pass per bucket; least-privilege; derived caps + run budget | 07-24/30, 08-02 |
| `interpreters/tools.py` | `extended_history`, `wikipedia_lookup`, `read_article` | 07-31 |
| `interpreters/prompt.py` | Article-id index; untrusted-title sanitization | 07-31, 08-01 |
| `interpreters/paths.py` | Paths + `SNAPSHOT_VERSION` / `load_snapshot` gate | 07-30, 08-02 |
| `interpreters/evaluate_interpret.py` | Check A, 0 tokens, 5 checks | 07-26/27, 08-02 |
| `interpreters/model_sandbox.py` | Check B (consistency), paid + manual | 07-27 |
| `run.py` / `interpreters/run.py` | Stage-1/2 CLI; stage-3 PAID CLI + gate + per-provider usage | 07-22, 08-02 |
| `*/fixtures.py`, `ground_truth_*.json` | Offline test data + dedup labels | 07-17/18 |
| `docs/` | Design specs: product 1 (active), product 2 (deferred), evidence base | 08-03 |
| `.claude/rules/` | 6 path-scoped rule files; root `CLAUDE.md` trimmed to ~170 lines | 08-03 |
| repo | Under git as of `2c74f33`; `.gitattributes`, `.env.example`, `README.md` added | 08-03 |

**Latest verification (2026-08-02).** Self-tests green across 10 modules. Live
end-to-end on `run_20260802T094448Z`, first run on the reworked cost/contract
controls (derived tool cap, run-level token budget, per-provider usage split,
pinned `deepseek-v4-flash`, snapshot version gate): stage 2 clean (462/1500 MB);
stage 3 7/7 buckets, 0 errors, 87,552 tokens / 19 requests at the DEFAULT cap
(no `--tool-calls` override), 8 `read_article` calls; Check A `hard_fails=0`,
0 malformed refs. A quiet data day, so abstention discipline was exercised and
passed. The run exposed an evaluator bug (bracketed ids scored as unresolved --
fixed) and one structural gap (central-bank items have no citable id -- now
item 13). No injection flag has ever fired live, so those print/finding paths
remain self-test-verified only. See `DEVLOG.md` 2026-08-02.

## Next steps, in priority order

Stages 1-3 complete and live-verified end to end on 2026-08-02 (7/7 buckets,
Check A `hard_fails=0`, default caps). Eval checks A + B built.

**Direction change 2026-08-03: the project is now TWO products sharing stages
1-3.** Everything below is Product 1 (the economic landscape monitor, economist
lens). Product 2 (the shadow book) is deferred -- see Parked. Reasoning,
measurements and sources: `DEVLOG.md` 2026-08-03.

1. **Hand-fuse the 7 interpretations in `run_20260802T094448Z` -- by hand, no
   code, ~1 hour.** Answers two questions before any stage-4 schema is
   committed: is anything in the fusion not already in the parts, and what did
   you reach for that wasn't there. Cheapest possible test of whether stage 4
   earns its existence. DO THIS FIRST.
2. **Fix the shared base schema BEFORE the products diverge** -- one edit now or
   two later, and stage 4 reads exactly these fields:
     - `importance` has no abstention member, violating `schema.py`'s own stated
       principle; a desk that saw nothing must currently pick `low`, which is a
       claim ("nothing happened"), not an abstention ("I couldn't tell").
     - `net_risk_posture` has no `unclear`; `NEUTRAL` and `MIXED` are both reads.
     - `flags` is an unvalidated `list[str]`; `"insufficient_evidence"` is a
       convention in a description, not a vocabulary.
     - Decide whether the shared axis stays `net_risk_posture` (market
       vocabulary) or becomes a growth/inflation impulse pair (economist-native,
       and what stage 5 would track over months).
3. **Stamp and gate the interpretations sibling.** `paths.load_snapshot` rejects
   a stale snapshot; nothing checks `run_*_interpretations.json`. Add
   `INTERPRETATIONS_VERSION` + `load_interpretations` + a product stamp, so
   Product 2 can never silently read Product 1's file.
4. **Stage 4: synthesis/editor.** Consumes `run_all_buckets`'s
   `{bucket: {output, tools_used, usage, error}}` seam. MUST load no remote
   resources. Design its output as the state-update record stage 5 consumes.
   Open question to settle cheaply: does an LLM editor beat a deterministic
   renderer over the 7 structured outputs?
5. **Stage 5: persistent state. THE ACTUAL PRODUCT**, not an enhancement.
   Rolling themes with current read, when it last changed, and what changed it.
   DESIGN CONSTRAINTS: (a) must not ingest `injection_flags`-flagged content
   unreviewed -- today a bad read dies with one report, persistent memory would
   launder it into established context; (b) guard the disposition effect --
   committees defending past consensus is a documented pathology and rolling
   memory introduces it into a system that structurally cannot have it today.
6. **Vintage-aware fetch, scoped to where it matters.** `PAYEMS`/`GDPC1` (and
   the JOLTS family) only -- measured revisions are enormous there and at
   rounding level for `CPIAUCSL`/`UNRATE`. Decide explicitly whether the
   snapshot stores vintage-resolved values, latest, or both. Bumps
   `SNAPSHOT_VERSION`. Numbers: `DEVLOG.md` 2026-08-03.
7. **Tier-1 data additions** (all free, all FRED-verified 2026-08-03):
     - inflation detail: `MEDCPIM158SFRBCLE`, `TRMMEANCPIM158SFRBCLE`,
       `PCETRIM12M159SFRBDAL`, `CORESTICKM159SFRBATL`
     - labour depth: `JTSQUR`, `JTSJOL`+`UNEMPLOY` (V/U), `ECIALLCIV`,
       `LNS12300060`, `FRBATLWGTUMHWGO`
     - high-frequency: `ICSA`, `CCSA`, `WEI`
     - conditions: `ANFCI` (we hold `NFCI` but not the adjusted version)
     - surveys: `GACDISA066MSFRBNY`, `GACDFSA066MSFRBPHI`, `UMCSENT`, `MICH`
     - recession: `T10Y3M`, `USREC`, `SAHMREALTIME` (do NOT reimplement Sahm)
8. **Eval checks C + D + cross-model harness** (A + B done):
     - **C:** necessity + placebo (delete key evidence -> read must change;
       dead-quiet snapshot -> must not manufacture a story).
     - **D: RESPECIFY OR DROP.** Trillion Dollar Words is a public, pre-cutoff
       FOMC dataset, and LLMs have memorised pre-cutoff macro data in a way no
       instruction or masking defeats -- so as written it plausibly scores
       recall, not judgment. Restrict C/D to POST-CUTOFF snapshots and treat any
       pre-cutoff score as a ceiling. See `DEVLOG.md` 2026-08-03.
     - **Harness:** ties A-D across candidate judgment models.
9. Decide the judgment-model DEFAULT from the eval-harness sweep above, not the
   single baseline it inherited. Currently pinned `deepseek-v4-flash`
   (non-thinking) -- behaviour-preserving from the retired `deepseek-chat` alias,
   NOT a choice anyone made on evidence. A thinking model needs
   `PromptedOutput(schema)`, so this is not a one-line swap. (The decorated
   `evidence_basis.ref` half of this item is DONE -- 0/7 buckets on 2026-08-01
   and again on 2026-08-02. NOTE the 08-01 reading was luck: article ids came
   back bare that day, and when 08-02 cited them bracketed -- the format the
   prompt asks for -- the RESOLVER was wrong, not the model. Fixed in
   `_resolve_ref`; see `DEVLOG.md` 2026-08-02.)
10. **Sector breadth.** Diffusion over `IPMAN`/`IPMINE`/`IPUTIL`/`IPBUSEQ`/
   `IPCONGD` + `TCU`, and the rate-transmission chain in order
   (`PERMIT` -> `HOUST` -> `TOTALSA` -> `NEWORDER`). Freeze and version the
   component set or the index stops being comparable over time.
11. **Objective anchor for `geopolitical_conflict`.** It is the only bucket with
   no objective grounding beyond oil and gold -- it reasons from news salience,
   the exact failure the project exists to avoid. Caldara-Iacoviello GPR index
   (NOT on FRED; matteoiacoviello.com, monthly). Consider `USEPUINDXD` alongside.
12. **Cleveland Fed inflation nowcast** -> the `expectations` group, as the
   inflation twin of `GDPNOW`. Partly un-parks the consensus item below:
   nowcast-surprise is a direct surprise measure that needs no price reaction.
13. **`_global_block`'s central-bank items: rank them AND give them ids.** One
   edit to one function, two defects:
   (a) it shows the 5 most-recent items with NO importance ranking and NO
   category filter (unlike GDELT clusters, which get `scoring.py`'s credibility
   sort) -- a routine item can crowd out a genuine FOMC statement, and ECB's
   mixed `press`/`blog` feed has no policy-vs-administrative split. Fix: balance
   the top-N per bank (not global recency) + label the block honestly as
   unranked. See `DEVLOG.md` 2026-07-24.
   (b) the items are rendered with NO citable id, so a desk that cites one has
   to improvise free text (`'ECB wage tracker 2026-07-29'`, live on 2026-08-02)
   which no machine check can resolve. Fix: a `build_cbank_index` mirroring
   `build_article_index`, distinct `cb1` prefix so the namespaces cannot
   collide, resolved by `evaluate_interpret`. **CITATION-ONLY**: these items are
   already fully in the prompt, so there is nothing to fetch -- a `read_cbank`
   tool would widen `APPROVED_TOOL_NAMES` and needs a security review, and must
   not be added "for symmetry" with `read_article`. Unlike `article_index` this
   one is global, not bucket-scoped, which is safe ONLY because no fetch hangs
   off it. See `DEVLOG.md` 2026-08-02.
14. Map ECB monetary *decisions* to `co_occurring_events` by stable title --
   the mixed ECB `press` feed category can't be trusted wholesale for this.
15. Promote `GDPNOW` (and similar nowcasts) from "gated out of release events"
   to a z-scored growth-surprise signal feeding `growth_and_labor`'s anchor --
   needs `history` on the series + irregular update cadence + quarter-boundary
   resets.
16. **Dedup ground-truth + regression consolidation** (one labeling round
   covers all three): a bigger/cleaner sample; a multi-article-only metric
   slice (singleton-heavy sets flatter absolute homogeneity); order-invariance
   as a fixture-scoped assertion locking the `(date,url)` tiebreak. Do before
   leaning hard on `monetary_policy` cluster sizes -- its set (66 true stories
   over 200 articles) is small for a heavy-entity-overlap bucket. See
   `DEVLOG.md` 2026-07-17/18.
17. Junk-row data-quality guard (scraped nav pages / SEO-tag titles polluting
    clusters, `DEVLOG.md` 2026-07-17) -- decide dedup-vs-scoring ownership
    before writing a fixture. Partly mitigated by 2a's plausibility predicate,
    which now rejects nav-fragment extractions at read time.
18. Interpreter token-cap tuning (`wikipedia.py`'s
    `_parse_search_json(max_chars=500)`, `prompt.py`'s `MAX_TITLE_CHARS`/
    `MAX_TITLES_PER_CLUSTER`/`MAX_CLUSTERS`, `tools.py`'s `MAX_ARTICLE_CHARS`)
    -- reasonable defaults, never measured. Blocker cleared (A + B now exist);
    sweep with `model_sandbox.py`'s instrumentation to check whether a longer
    snippet changes the judgment or just burns tokens. NOTE `MAX_CLUSTERS`/
    `MAX_TITLES_PER_CLUSTER` now also size the read_article allowlist and the
    eval's article-id namespace -- changing them moves three things at once.
    See `DEVLOG.md` 2026-07-24.
19. Small chores: (a) `schema.py`'s module docstring claims `interpret.py`
    asserts each bucket's `BUCKET_SCHEMAS` entry against the loaded taxonomy --
    no such assertion exists (`schema_for()` silently falls back to the base
    schema); add it or fix the docstring. (b) Record `total_articles`/
    `surfaced_articles` per bucket in `scoring.py` -- only `total_clusters` is
    recorded, so triage's article-count drop is invisible. (c) `taxonomy.yaml`'s
    `keywords` is defined per bucket but never read by any code -- wire it in
    as a fallback signal or delete it. (d) `model_sandbox.py` makes the same
    class of PAID calls as `interpreters/run.py` but only prints a warning
    banner where `run.py` has a y/N gate + `--yes` + a non-interactive-stdin
    refusal. Align it (audit: `DEVLOG.md` 2026-07-30 later 2).
    ((e) DONE by deletion 2026-08-03 -- the stale `has_primary` "almost never
    fires" claim went with the `CLAUDE.md` trim; the measured 17% now lives in
    `.claude/rules/scoring.md`.)

## Parked

Real work, blocked on something external or awaiting a forcing function. No
priority order.

- **PRODUCT 2 — the shadow book. Deferred; forcing function is Product 1
  shipping and running for a couple of months.** A market participant's scored
  prediction journal: extract the priced baseline (forwards off the curve,
  `T5YIFR`, NY Fed ACM term premium), form theses with probability + horizon +
  falsification trigger, size by volatility, score Brier + P&L against a null
  (60/40) and against carry/momentum/value. Do NOT build toward this while
  Product 1 is unfinished, and do NOT fork the repo for it -- fork the consumer
  (`CLAUDE.md`, target architecture). SCHEMA CONSTRAINT: a position is a claim
  about the future, so this needs ONE explicitly-labelled forecast object
  (direction + horizon + falsification trigger) on the otherwise read-only shared
  base -- relaxed in that one place or not at all, because forecasting leaking
  into the read fields destroys what makes the output honest. Known before
  starting: macro is a weak predictor of returns; at a true Sharpe ~0.5 the book
  will never be statistically conclusive, so the product is the RECORD, not the
  call; it is a calibration journal, not reinforcement learning (~50-100 scored
  decisions in two years is far too few to train anything, enough to calibrate a
  human). **Full design: `docs/product-2-shadow-book.md`.** Sources:
  `docs/evidence-base.md` §C. Decision narrative: `DEVLOG.md` 2026-08-03.
- **Full-text retrieval, phase 3 — verifiable grounding.** Technically unblocked
  (2a persists tool results, so `(source_run, article_id)` recovers the exact
  body a model read), but parked on a design decision the user wants to discuss
  first. Sketch: `schema.py`'s `Evidence` gains an evidence KIND
  (numeric/title/body/tool) + a verbatim quote for body citations; new hard
  checks in `evaluate_interpret.py` for span-grounding (quote appears in the
  stored body) and read-before-cite; plus an ablation check (delete the body --
  does the read change? the honest test of whether this earned its tokens).
- `gdelt.py`'s `english_only` filter drops all machine-translated articles,
  cutting non-US central-bank signal specifically (ECB/BOJ/PBOC commentary
  often breaks in local-language press first). Revisit once there are real
  central-bank-tracking users to judge the cost against.
- No dedicated FX/currency or bond/credit-market taxonomy bucket exists -- a
  currency-crisis or bond-market-stress *story* (as opposed to yfinance's
  price reaction) has no home in the taxonomy.
- Survey-consensus data gap, NARROWED 2026-08-03. No free source for
  *survey* actual-vs-expected (Econoday/Bloomberg/Reuters polls are paid). But
  the question for judging surprise is what was EXPECTED, and free
  point-in-time nowcasts answer it: `GDPNOW` (already held) and the Cleveland
  Fed's daily CPI/PCE nowcast (item 12), historically similar to the Greenbook.
  The Philadelphia Fed SPF adds a quarterly professional baseline plus forecast
  dispersion. So `inflation`'s `vs_expectations` is revivable without a paid
  feed -- reconsider once item 12 lands. See `DEVLOG.md` 2026-07-24, 2026-08-03.
- Hosted extraction (Firecrawl / Jina Reader) behind `article.py`'s
  `fetch_article` seam. Not needed: measured 76.2% extraction success with
  trafilatura alone (2026-07-31). Revisit only if that rate degrades.

_Explicitly not planned_: reproducing the dedup scale/timing benchmark
(6-20x slowdown) as committed code -- flaky, machine-dependent, a one-time
decision; numbers stay in `DEVLOG.md`. Validating the live GDELT DOC-API
retry/cadence fix in isolation, and alt-egress (mobile/VPN) testing -- both
optional fallback-path checks now that BigQuery is primary.
