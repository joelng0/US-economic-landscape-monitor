---
paths:
  - "news/sources/sanitize.py"
  - "news/sources/article.py"
  - "news/sources/source_tiers.py"
  - "news/interpreters/tools.py"
  - "news/interpreters/prompt.py"
---

# Untrusted text (`sanitize.py`, `article.py`)

Loads only when working on the fetch/sanitize path. **FLAG, NEVER DROP** and the
pre-authorised-destination rule also live in root `CLAUDE.md` — they must survive
compaction.

- **Four channels**: article bodies, article titles, wikipedia snippets,
  central-bank titles. All go through `sanitize()`; bodies also get `fence()`.
- **Model prose that RELAYS them is fenced too**: the research digest (written
  after reading bodies) and each upstream desk's `read`. Both are sanitized and
  fenced in `prompt.py`; the enum fields of a read stay outside the fence.
- **Prompt-time flags ride the UNIT, not just `INJECTION_LOG`.**
  `collect_prompt_flags` gathers every flag raised while a theme's prompts are
  built into its `prompt_flags`; `run.py` sets `prompt_flagged`, which the Record
  stores and does NOT quarantine — the desk may never have cited the flagged
  headline. A flag on a TOOL RESULT (`injection_flagged`) still quarantines.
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
- **The fetcher tells the model a taxonomy code and nothing else** —
  `blocked_by_policy`/`fetch_failed`/`not_an_article` are `article.py`'s three;
  `budget_exhausted` comes from the TOOL layer and never from the fetcher. Blind
  SSRF is read off response differentials. Real detail → `REFUSAL_LOG`, locally.
