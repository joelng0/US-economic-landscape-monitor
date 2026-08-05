---
paths:
  - "news/interpreters/**"
---

# Stage 3 interpreters

Loads only when working in `news/interpreters/`. The security-boundary rules also
appear in root `CLAUDE.md` on purpose — they must survive compaction.

- **Framework is Pydantic AI, NOT Google ADK.** Don't reintroduce `google-adk`.
- **Two passes per bucket**: research (Claude Haiku, has tools, `output_type=str`)
  then judgment (DeepSeek, NO tools, structured output). The cheap model burns
  the tool-loop tokens. Each pass gets its **own** task prompt — never one shared.
- **Structured-output mode is per model family.** pydantic-ai's default forced
  tool call fails on Claude *thinking* models; they need `PromptedOutput(schema)`.
- **Every schema field must be a READ of evidence, never a forecast.**
  Transmission logic goes in free-text `summary`. Abstention is first-class.
  SCOPE: this is Product 1's rule and it holds for everything built today. A
  position is a claim about the future, so Product 2 will eventually need ONE
  explicitly-labelled forecast object (direction + horizon + falsification
  trigger), kept separate from the read fields, which stay reads. Relax it in
  that one place or not at all — letting forecasting leak into the read fields
  destroys the property that makes the output honest.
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
  v4-pro or a thinking mode is an eval-sweep decision, and a thinking model also
  needs `PromptedOutput(schema)`.
- **`run_all_buckets` returns `{bucket: {output, tools_used, usage, error}}`** —
  the stage-4 seam, per-bucket failures isolated. `tools_used` records
  `{tool, args, result}` read from real run messages, not model self-report.
  Stage 3 writes a **sibling** file; the snapshot stays immutable.

## Base-schema defects to fix before the products diverge

`TODO.md` item 3. `InterpreterOutput` is the contract BOTH products inherit:

- `importance` has no abstention member, violating `schema.py`'s own stated
  principle — a desk that saw nothing must pick `low`, which is a claim, not an
  abstention.
- `net_risk_posture` has no `unclear`; `NEUTRAL` and `MIXED` are both reads.
- `flags` is an unvalidated `list[str]`; `"insufficient_evidence"` is a
  convention in a description, not a controlled vocabulary.
