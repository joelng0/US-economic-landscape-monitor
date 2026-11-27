# CLAUDE.md

## What this project is

An agentic macroeconomic tracker. One shared Retrieve → Measure → Interpret
pipeline feeding **two products** that diverge only at the consumer end:

- **Product 1 — the economic landscape monitor. THE ACTIVE PRODUCT.** A weekly
  read of what the economy is doing: every tracked measure against its own
  history and an explicit benchmark, plus what no indicator has registered yet.
  **Auditable, not accurate** — the narrative is not scoreable, but the levels
  and transitions are, and what was claimed and when is a matter of record.
- **Product 2 — the shadow book. DEFERRED** until Product 1 ships. A market
  participant's scored prediction journal against a priced baseline. Do not
  build toward it; see `TODO.md` Parked and `DEVLOG.md` 2026-08-03.

**The object of analysis is the ECONOMY; prices are instruments for measuring
it** (Product 1's governing rule). Prices enter in two roles only: as
measurements of expectations (breakevens, the curve, spreads), and as a fast,
noisy proxy for what others learned from a release. "What's priced" is Product
2's question and belongs in no Product 1 field, prompt or brief.

**SURPRISE FILTERS THE INBOX; IT DOES NOT JUDGE THE ECONOMY.** Surprise is
finance's definition of importance — only the unexpected moves prices — and it is
wrong here. **Economic importance is level, persistence and breadth.**

**Design principle: run only when triggered. No background polling.** Cadence is
**weekly, Friday** — daily brings nothing but prices, the one input this design
demotes, and latency is cheap once surprise is demoted. Full philosophy and the
reasoning behind every choice: `docs/product-1-landscape-monitor.md`.

## Environment

- Windows, PowerShell, VS Code. Flat domain-organized folders (no `src/`).
- Activate venv: `agent.venv\Scripts\Activate.ps1`
- **Run modules from project root** so imports resolve: `python -m news.run`
- **BigQuery Sandbox** (no billing account; 1TB/month free, permanent). Auth via
  `gcloud auth application-default login`. **Always filter on the partition/date
  column** — unfiltered queries against GDELT's multi-TB tables are the only
  realistic way to blow the free tier. No API gives a monthly running total, so
  `bq_ledger.py` keeps a local one: every real query appends its REPORTED
  `total_bytes_billed` and `run.py` prints the rolling 30-day total.

## Target architecture

**FOUR stages. A stage boundary exists only where output PERSISTS or crosses a
cost boundary.** Anything failing that test is a function call, not a stage.

1. **Retrieve** — sources → the raw legs. *Complete: five legs, incl. published
   third-party estimates.*
2. **Measure** — levels against benchmarks, triage signals, theme routing → the
   snapshot. *Complete: 66 measures placed, every theme's routing consumed by
   `processing/themes.py`.*
3. **Interpret** — theme agents, base → derived → synthesis. *Complete and RUN
   (2026-08-12): eleven briefs, eleven generated schemas, three tiers with
   reserved budgets; 11/11 themes on a real model.* **The paid stage.**
4. **Record** — the durable register. *Built 2026-09-07 (`news/record/`, stdlib
   `sqlite3` at `data/record.db`): append-only, migrating, `python -m
   news.record`.* The only irregenerable artifact in the project. **`unchanged`
   is DERIVED, never stored** — each read carries a `material_key` and the query
   compares it to the prior with `LAG`, so out-of-order ingest is automatically
   correct. **No theme prompt reads from it**; anchoring a desk on its own prior
   read would destroy the drift detector.

**Render is a VIEW over Interpret and the Record, not a stage** — the Friday
summary regenerates from the interpretations plus the record, so nothing is lost
by deleting it. *Built 2026-11-23 (`news/render/`, `python -m news.render`):
writes `run_*_summary.html` beside the run, in three layers; the readable
text is each desk's own `plain_summary`; the no-remote rule is an ALLOWLIST
assertion over the parsed page.* The old "orchestrator" is **struck**: the
trigger is a person or a cron line.

**The record is the AUDIT TRAIL, not the product.** Levels history backfills
cleanly; read history does not (asking a model what it would have concluded in
2024 measures recall). So the product ships in week one on backfilled levels
while the read record accumulates. Record from week one; build no features on it.

**Retrieve, Measure, and Interpret's RESEARCH pass are SHARED by both products;
the fork is INSIDE Interpret, at the judgment pass.** Gathering evidence is
product-neutral; an economist's read and a priced-vs-mispriced read are different
judgments over the same evidence.

**Fork the CONSUMER, never the repo.** One `sources/`, one `processing/`, one
snapshot, one article cache, one security boundary. Only judgment schemas,
prompts, the record/render and evals may diverge — mostly config and prompt, not
code. The deciding test: *would you want to fix this once and have both products
benefit?* Two copies of `sanitize.py` means two security boundaries to audit and
a patch applied to one and forgotten in the other.

**LEVELS, NOT JUST CHANGES.** The present is not observable (GDP a month stale
and revised twice, payrolls a week, CPI two weeks), so the current state must be
INFERRED — that is nowcasting, and the mechanism by which the central claim gets
made, not an optional layer. **Every level needs a benchmark OR a stated reason
it cannot have one** — economic reference first (2% PCE target, published r\*, a
definitional threshold), percentile only as fallback with the window stated, and
`none` where no benchmark survives a regime change, saying what to read instead.
Nearly half the measures now decline to place themselves, and that is the honest
answer, not a gap. **Use published instruments; build almost nothing.** See
`.claude/rules/economist-data.md`.

**Four measured legs, not one: data, price, news, and PUBLISHED ESTIMATES**
(`sources/published.py` — nowcasts, r\*, recession probabilities, the
supply/demand decomposition, customs duties: somebody else's model output,
consumed and attributed, never re-fitted). News measures *salience* (~55%
key-field accuracy); prices measure expectations; hard data is slowest and most
trustworthy — and carries the most weight because triangulation only pays when
errors are INDEPENDENT, while news salience and market reaction are driven by the
same events read through the same model prior.

**TWO STRUCTURES, not one taxonomy doing two jobs.** **Buckets file the news** —
a routing problem, so tag each item into *every* bucket it informs and optimise
for not missing. **Themes carry the judgment** — economic questions tracked over
time, connected to buckets many-to-many by a routing table. Collapsing them is
why the filing system kept becoming the economic framework. Universal gauges
(NFCI, VIX, MOVE) stay **untagged** as global context.

**THREE TIERS: 8 base → 2 derived → 1 synthesis.** Base themes run independently
on evidence; derived themes (supply-vs-demand, the soft–hard gap) read the base
themes' *reads*; the synthesiser restates the picture in the themes' own
vocabulary and adds no claim a theme did not make. Thinness is the discipline.
Admission tests and the full spec: `.claude/rules/interpreters.md`.

**THREE WINDOWS, never one constant** — news crawl (retrieval), print freshness
(the run interval), and event co-occurrence (~3 days, market mechanics) are
unrelated questions. `DAYS_BACK` once answered all three, making abstention
behaviour depend silently on a BigQuery cost decision.

Sources are tiered by *epistemic role* — tier 1 hard/primary (FRED, yfinance,
central-bank RSS, published estimates), tier 2 noisy discovery (GDELT), tier 3
cross-check (Wikipedia). Detail: `.claude/rules/retrieval.md`.

## Non-negotiables — these must never be forgotten mid-session

Everything else is scoped to the files it applies to (see the rules index below).
These are cross-cutting and safety-critical, so they live here.

- **`APPROVED_TOOL_NAMES` is THE security boundary** — what the model can *do*
  versus say. `APPROVED_TOOL_PARAMS` allowlists every model-supplied parameter by
  name and type, and a `__main__` assertion fails if the registry drifts or any
  signature departs from it. Widening it must be deliberate.
- **The model may choose WHICH of N pre-authorized destinations, never WHAT the
  destination is.** N is fixed before the model runs, from data it didn't
  produce. That holds for `read_article` (an id, resolved against a per-bucket
  allowlist) and `extended_history` (a local slice). **IT DOES NOT HOLD FOR
  `wikipedia_lookup`, whose `query` is free-form model text that leaves the
  process** — the host is fixed but the content is not. The assertion names it
  in `EGRESSING_FREE_TEXT_PARAMS` rather than passing over it. Narrow (no
  credentials in the prompt, and the attacker cannot read Wikipedia's logs) but
  real: say "one leg structurally absent, one narrowed", not two absent.
  `TODO.md` 15.
- **FLAG, NEVER DROP.** Suspicious untrusted content is still shown to the model;
  the flag rides `tools_used[].result` (or the unit's `prompt_flags`, for text
  flagged while building the prompt) and surfaces in `run.py` + Check A. A
  silently cleaned page looks identical to a genuinely clean one.
- **The rendered summary must load NO remote resources.** A remote image or link
  in a rendered report is an exfiltration channel that fires when the *human*
  opens it — the standard way injected content escapes an agent pipeline. The
  Record stores `read_evidence.url`/`.title` straight from GDELT and article
  extraction, so this rule now has a concrete carrier and needs an ASSERTION
  over rendered output, not a convention.
- **The RECORD migrates; everything else invalidates.** Saved runs and caches are
  disposable frozen dumps, so a version mismatch regenerates them. The record
  accumulates judgments that cannot be, so a shape change must MIGRATE it. This
  is the one place `disposable-runs.md`'s rule inverts, and why the theme set
  must be fixed before the record ships — a renamed theme orphans its history.
- **Credential separation is structural.** `client.py` reads ONLY the two model
  keys; `article.py` must never import `gdelt.py`. Both would put every project
  secret into the paid process.
- **Caps and spend limits live in code, never in the prompt**, and spend is
  bounded on REPORTED tokens, never an estimate.
- **Buckets file news; THEMES carry judgment. Never let buckets become the
  economic framework.** If a theme starts being defined by which bucket feeds it,
  the news taxonomy has quietly become the model of the economy again — which is
  exactly what the two-structure split exists to prevent.
- **READ, DON'T FORECAST.** Every structured field is a read of supplied
  evidence; transmission logic goes in free text. A recession *probability* is a
  forecast — report a published model's output as a fact about that model, never
  form our own. Abstention is first-class, and in three distinct flavours:
  "unchanged" (a finding), "too thin to tell" (an admission), "conflicting" (a
  finding about the evidence). **Only two of the three are the model's**:
  `unchanged` compares against a stored prior, so the Record sets it and the
  desk never sees last week's read — that would anchor this week's.
- **A STRUCTURED JUDGMENT MUST CITE A NUMBER, ON THE AXIS IT JUDGES**
  (`benchmarks.yaml`'s per-measure `axis`) — the only control that bites on
  memorised macro data, since no instruction prevents recall. Otherwise "tariffs
  are inflationary" arrives from theory wearing a citation. **`importance` stays
  the model's call**: level/persistence/breadth are its ingredients, not its
  formula. Its grounds are checked, never its value.
- **LLMs have MEMORISED pre-cutoff macro data**, and neither instructions nor
  masking prevent recall — so evaluating *judgment* on historical snapshots is
  non-identified. Restrict eval checks C/D to POST-CUTOFF snapshots; treat any
  pre-cutoff score as a ceiling. Live runs are safe from lookahead on the DATA,
  but NOT from memorised priors colouring a thin-evidence read — the quiet-week
  case, and therefore the common one. Check C's placebo half tests exactly that,
  so it bounds operation, not only evaluation.

## Where the rest lives

`.claude/rules/*.md` load automatically when you touch matching files. Evidence
for every rule is in `DEVLOG.md`; only the rule lives in the file.

| Rule file | Loads when working on |
|---|---|
| `retrieval.md` | `news/sources/**`, dedup, join — plus the data-source tiering |
| `scoring.md` | `scoring.py` — triage signals, co-occurrence-never-causation |
| `interpreters.md` | `news/interpreters/**` — the three tiers, two-pass design, caps |
| `untrusted-text.md` | `sanitize.py`, `article.py`, `tools.py`, `prompt.py` |
| `disposable-runs.md` | `paths.py`, `join.py`, run entry points — version gates |
| `economist-data.md` | `fred.py`, `news/config/**` — vintages, ragged edge, series ids |

**THE THEME SET IS FROZEN** in `news/config/themes.yaml` (v3): eight base, two
derived, one synthesis, each with a brief, frozen `state_slots` and its
many-to-many bucket routing. `processing/themes.py` validates every id, scans
every brief for market-participant framing, and assembles each theme's evidence.
**The ids AND the state slots are the one-way doors** — the record keys history
on both — and routing edges are not.

**A STATE IS A LEVEL. Breadth is `measure_breadth`, direction is the impulse
pair.** v2 encoded breadth into the growth and inflation state enums while the
schema already carried a breadth field, so two mechanisms held one fact and
nothing compared them — the deleted `invert` flag again. Where a published
breadth measure exists it is routed and cited (`CFNAIDIFF`, the BLS employment
diffusion, the NFCI subindexes, MCT's common-vs-sector-specific split).

**`extra_states` gives ONE theme a SECOND frozen enum**, for states only
meaningful as a pair: `trade_restriction` carries realised restriction beside
announced policy, and `policy_stance` carries whether its call survives a
different r\*. Splitting a pair across two themes would put it in two base desks
that cannot see each other, so nobody could state the gap — which is the only
reason to carry both. Same one-way door; every enum needs its own `cant_tell`,
and `fixtures.judgment_abstains` must list every one or `run.py --self-test`
fails.

**ROUTE MEASURES GENEROUSLY — the test is "does this ANSWER the theme's
question", not "is it related".** v1 made numbers exclusive and headlines shared,
which is backwards, and left `expectations` holding four expectation series and
no realised inflation. Sharing evidence does not break base-tier independence:
that rule is about seeing another theme's READ. The real cost is false
corroboration, so make the overlap VISIBLE (`shared_measures`; the synthesis must
say when two agreeing reads cite one source), never hide the evidence.

## Documentation conventions

Five jobs, and putting content in the wrong one is how docs rot. `CLAUDE.md` —
durable facts + gotchas needed *every* session; keep under ~200 lines, so
philosophy goes to `docs/` and only the operative rule stays here. `TODO.md` —
what to do next, and where things stand; two lists only. `DEVLOG.md` —
append-only history; length is free. `OVERVIEW.md` — plain-language guide for a
human. **`docs/` — the design specs**, living documents updated as the design
changes, unlike `DEVLOG` which records what we decided and when:
`product-1-landscape-monitor.md` (ACTIVE product in full, philosophy §1),
`product-2-shadow-book.md` (DEFERRED, preserved), `evidence-base.md` (sources by
the decision each defends, §E = evidence AGAINST the design),
`measure-calibration.md` (how every level, benchmark and change band was
constructed — dated and versioned, so re-read the version before trusting a
number). Each file states its own rules; follow those.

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

## Process conventions

- Build processing modules against small hand-built fixtures with known ground
  truth first, then validate against real saved runs. **Choosing between two
  working algorithms needs human-verified ground truth**, not fixtures +
  eyeballing (`.claude/rules/scoring.md`).
- The interpreter package must stay **independently importable** — no stage-2
  stack (spacy/bigquery/yfinance). `run.py --self-test` asserts this;
  `interpreters/fixtures.py` is the one deliberate, test-only exception.
