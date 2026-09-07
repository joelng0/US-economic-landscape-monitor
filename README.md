# Macro tracker

An agentic macroeconomic tracker. One shared retrieval and interpretation
pipeline feeds two products that diverge only at the consumer end.

**Product 1 — the economic landscape monitor.** *Active.* A weekly read of what
the economy is doing: every tracked measure against its own history and an
explicit benchmark, plus what no indicator has registered yet. The object of
analysis is the economy — market prices are instruments for measuring it
(breakevens for expectations anchoring, the curve for the expected policy path,
spreads for financing conditions), never a definition of importance.
**Auditable, not accurate**: the narrative is not scoreable, but the levels and
transitions are, and what was claimed and when is a matter of record.

**Product 2 — the shadow book.** *Deferred* until Product 1 ships. A market
participant's scored prediction journal against a priced baseline.

**Design principle: run only when triggered. No background polling.** Cadence is
weekly, Friday.

## Status

Four stages. A stage boundary exists only where output *persists* or crosses a
cost boundary.

| Stage | What it does | State |
|---|---|---|
| 1. Retrieve | sources → the raw legs | **complete**; extending |
| 2. Measure | levels against benchmarks, triage, theme routing → one snapshot | clustering and join **complete**; the levels layer is the central gap |
| 3. Interpret | 8 base themes → 2 derived → 1 synthesis, each a structured judgment | **complete** as buckets, live-verified; being re-pointed to themes |
| 4. Record | the durable register: each read, its date, its evidence | not built — the only irregenerable artifact here |

**Render is a view over Interpret and the Record, not a stage** — the Friday
summary regenerates from the interpretations plus the record. The trigger is a
person or
a cron line, not an orchestrator.

Stages 1–2 and stage 3's *research* pass are shared by both products. The fork is
**inside stage 3**, at the judgment pass: gathering evidence is product-neutral,
but an economist's read and a priced-vs-mispriced read are different judgments
over the same evidence.

**Two structures, not one.** *Buckets* file the news — a retrieval routing
problem. *Themes* carry the judgment — the economic questions tracked over time,
connected to buckets many-to-many. Collapsing them is how a news taxonomy quietly
becomes a model of the economy.

## Quickstart

```powershell
# 1. Environment (Windows / PowerShell)
agent.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Credentials
cp .env.example .env      # then fill in the four keys
gcloud auth application-default login   # for the GDELT BigQuery mirror

# 3. Free: fetch + process → data/runs/run_<timestamp>.json
python -m news.run

# 4. PAID: interpret a saved snapshot → run_<timestamp>_interpretations.json
python -m news.interpreters.run

# 5. Free: deterministic quality checks on that interpretation
python -m news.interpreters.evaluate_interpret
```

Run modules from the project root (`python -m news.run`, not
`python news/run.py`) so imports resolve.

Every module has an offline self-test that hits no network, key, or spend:

```powershell
python -m news.run --self-test
python -m news.interpreters.run --self-test
```

## Costs

Step 3 is free. **Step 4 spends money** — it calls two paid model providers, so
it lives behind its own command with a y/N gate, per-pass, per-tier and per-run
token ceilings, and a per-theme tool-call cap. A full run over the eleven themes
is ~250k tokens and ~13 minutes. Caps live in code, never in the prompt.

Stage 2 queries GDELT's multi-terabyte BigQuery mirror under the free Sandbox
tier. Queries always filter on the partition column; a run reports its bytes
billed.

## Data

Organised by epistemic role, which drives how each source is used downstream.

- **Tier 1, hard/primary** — FRED (releases, the rates curve, credit spreads,
  financial conditions), Yahoo Finance (cross-asset prices), Fed and ECB RSS
  (policy text, unmediated). Never deduplicated or scored.
- **Tier 2, noisy discovery** — GDELT via BigQuery. Published evaluations put
  its key-field accuracy near 55%, which is why the credibility filter and
  clustering exist and why news is never promoted to primary evidence.
- **Tier 3, cross-check** — Wikipedia current events and encyclopedia lookup.
  Never reported as content.

**Saved runs are disposable.** A file in `data/runs/` or `data/raw/articles/` is
a frozen dump of that day's code, not an asset. Version constants invalidate
rather than migrate: regenerating is cheap, and no code should bend to keep an
older file working. Both directories are gitignored.

## Documentation

| File | Job |
|---|---|
| `OVERVIEW.md` | **Start here.** Plain-language guide to the pipeline, for a person |
| `docs/product-1-landscape-monitor.md` | The active product in full — philosophy, themes, data inventory |
| `docs/product-2-shadow-book.md` | Deferred; design preserved so it survives |
| `docs/evidence-base.md` | Sources by the decision each defends, including §E — evidence *against* the design |
| `CLAUDE.md` | Durable facts and gotchas an LLM needs every session |
| `TODO.md` | What to do next — `Next steps` and `Parked`, nothing else |
| `DEVLOG.md` | Append-only history: debugging journeys, evidence, decisions |

## Security posture

The interpreter agents read third-party text, so two legs of the "lethal
trifecta" are broken structurally rather than filtered:

- **The model picks which of N pre-authorised destinations, never what the
  destination is.** `read_article` takes an article *id* resolved against a
  per-bucket allowlist fixed before the model runs.
- **The final report loads no remote resources** — a remote image or link in a
  rendered report is an exfiltration channel that fires when a human opens it.

Untrusted text is stripped, scanned, and fenced before it reaches a model, and
suspicious content is **flagged, never dropped** — a silently cleaned page looks
identical to a genuinely clean one.
