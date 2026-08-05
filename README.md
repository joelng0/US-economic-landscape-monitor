# Macro tracker

An agentic macroeconomic tracker. One shared retrieval and interpretation
pipeline feeds two products that diverge only at the consumer end.

**Product 1 — the economic landscape monitor.** *Active.* An economist's read of
what the economy is doing: data releases in context, central-bank tracking,
economically-filtered geopolitics, and a rolling record of how the picture
changed. It reads market prices as *information about the economy* — breakevens
for expectations anchoring, the curve for the expected policy path, spreads for
financing conditions — and never hunts mispricings.

**Product 2 — the shadow book.** *Deferred* until Product 1 ships. A market
participant's scored prediction journal against a priced baseline.

**Design principle: run only when triggered. No background polling.**

## Status

| Stage | What it does | State |
|---|---|---|
| 1. Orchestrator | decide what matters today | not built |
| 2. Retrieval + processing | fetch, cluster, join, score → one snapshot | **complete** |
| 3. Interpreter sub-agents | one specialist LLM per bucket → structured judgment | **complete**, live-verified |
| 4. Synthesis | fuse the seven reads into a landscape assessment | next |
| 5. Persistent state | rolling themes: what changed, when, and why | next — *this is the actual product* |

Stages 1–3 are shared by both products; the split happens after stage 3.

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
it lives behind its own command with a y/N gate, per-pass and per-run token
ceilings, and a per-bucket tool-call cap. A typical run is well under 100k
tokens across seven buckets. Caps live in code, never in the prompt.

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
