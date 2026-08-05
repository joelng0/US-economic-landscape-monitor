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

## Environment

- Windows, PowerShell, VS Code. Flat domain-organized folders (no `src/`).
- Activate venv: `agent.venv\Scripts\Activate.ps1`
- **Run modules from project root** so imports resolve: `python -m news.run`
- **BigQuery Sandbox** (no billing account; 1TB/month free, permanent). Auth via
  `gcloud auth application-default login`. **Always filter on the partition/date
  column** — unfiltered queries against GDELT's multi-TB tables are the only
  realistic way to blow the free tier. No API gives a monthly running total; sum
  per-job `total_bytes_processed`, or check Cloud Console → Quotas.

## Target architecture

**Stages 1-3 are SHARED by both products; the split happens after stage 3.**

1. Orchestrator — **not built**
2. Retrieval + processing — **complete**
3. Interpreter sub-agents — **complete**, live-verified end-to-end 2026-08-02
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
proxy for *importance*. For Product 1, importance is whether something changes
the **economic picture** — and the test of that is *surprise*: the gap between
what printed and what was already expected. Market reaction is the broadest free
proxy for that gap (the market computed actual-minus-consensus and printed it),
which is why `scoring.py` z-scores every move. But it is a PROXY: for scheduled
releases a nowcast-surprise is the sharper measure, and daily close-to-close
cannot isolate an announcement at all — see `.claude/rules/economist-data.md`.
Either way `scoring.py` computes signals and *judgment* is deferred to stage 3.
(`DEVLOG.md` 2026-07-19, 2026-08-03.)

**Buckets are a generous pre-sort, not routing.** Each item is tagged into
*every* bucket it legitimately informs (a hot CPI is both `inflation` and
`monetary_policy`), with a rationale per tag in config. Stage 3 makes the final
relevance call — optimize for not missing, not for precision. Universal gauges
(NFCI, VIX, MOVE) stay **untagged** and travel as global context to every desk.

Data sources are tiered by *epistemic role* — tier 1 hard/primary (FRED,
yfinance, central-bank RSS), tier 2 noisy discovery (GDELT), tier 3 cross-check
(Wikipedia). Detail and the rejected-approaches list: `.claude/rules/retrieval.md`.

## Non-negotiables — these must never be forgotten mid-session

Everything else is scoped to the files it applies to (see the rules index below).
These are cross-cutting and safety-critical, so they live here.

- **`APPROVED_TOOL_NAMES` is THE security boundary** — what the model can *do*
  versus say. A `__main__` assertion fails if the registry drifts or a tool grows
  a free-form url/path/host/command parameter. Widening it must be deliberate.
- **The model may choose WHICH of N pre-authorized destinations, never WHAT the
  destination is.** N is fixed before the model runs, from data it didn't
  produce. This is what keeps two legs of the "lethal trifecta" structurally
  absent rather than filtered.
- **FLAG, NEVER DROP.** Suspicious untrusted content is still shown to the model;
  the flag rides `tools_used[].result` and surfaces in `run.py` + Check A. A
  silently cleaned page looks identical to a genuinely clean one.
- **Stage 4's report must load NO remote resources.** A remote image or link in a
  rendered report is an exfiltration channel that fires when the *human* opens
  it — the standard way injected content escapes an agent pipeline.
- **Credential separation is structural.** `client.py` reads ONLY the two model
  keys; `article.py` must never import `gdelt.py`. Both would put every project
  secret into the paid process.
- **Caps and spend limits live in code, never in the prompt**, and spend is
  bounded on REPORTED tokens, never an estimate.
- **Buckets are a filing system, not an economic framework.** No aggregate
  demand/supply split, no flow-of-funds, no reaction function as an object. Never
  let them start being treated as a model of the economy.
- **LLMs have MEMORISED pre-cutoff macro data.** Instructing them to respect
  historical boundaries does not work, and masking does not work. So evaluating
  interpreter *judgment* on historical snapshots is non-identified. Restrict eval
  checks C/D to POST-CUTOFF snapshots and treat any pre-cutoff score as a
  ceiling. Live runs are safe by construction — "run only when triggered" means
  fresh data — so this bounds evaluation, not operation.

## Where the rest lives

`.claude/rules/*.md` load automatically when you touch matching files. Evidence
for every rule is in `DEVLOG.md`; only the rule lives in the file.

| Rule file | Loads when working on |
|---|---|
| `retrieval.md` | `news/sources/**`, dedup, join — plus the data-source tiering |
| `scoring.md` | `scoring.py` — z-score kinds, co-occurrence-never-causation |
| `interpreters.md` | `news/interpreters/**` — two-pass design, caps, the stage-4 seam |
| `untrusted-text.md` | `sanitize.py`, `article.py`, `tools.py`, `prompt.py` |
| `disposable-runs.md` | `paths.py`, `join.py`, run entry points — version gates |
| `economist-data.md` | `fred.py`, `news/config/**` — vintages, ragged edge, series ids |

## Documentation conventions

Five jobs, and putting content in the wrong one is how docs rot. `CLAUDE.md` —
durable facts + gotchas needed *every* session; keep under ~200 lines.
`TODO.md` — what to do next; two lists only (`Next steps`, `Parked`).
`DEVLOG.md` — append-only history; length is free. `OVERVIEW.md` —
plain-language guide for a human. **`docs/` — the design specs**: what each
product is, its flow, its data inventory, the tools to build, and the citations
defending it. Living documents, updated as the design changes — unlike `DEVLOG`,
which records what we decided and when. Each file states its own rules in its
header; follow those.

- `docs/product-1-landscape-monitor.md` — the ACTIVE product, in full
- `docs/product-2-shadow-book.md` — DEFERRED; design preserved so it survives
- `docs/evidence-base.md` — sources organised by the decision each defends,
  including §E, evidence that cuts AGAINST the design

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
