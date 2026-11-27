---
paths:
  - "news/interpreters/**"
---

# Stage 3 — Interpret

Loads only when working in `news/interpreters/`. The security-boundary rules also
appear in root `CLAUDE.md` on purpose — they must survive compaction.

- **Framework is Pydantic AI, NOT Google ADK.** Don't reintroduce `google-adk`.
- **THE UNIT IS A THEME, NOT A BUCKET.** Buckets file news (a retrieval routing
  problem); themes are the economic questions tracked over time. A routing table
  connects them many-to-many — a theme draws measures answering *its* question
  plus news from whichever buckets inform it. The agent loop is unchanged in
  architecture; it iterates over a different list and evidence assembly gains a
  routing step. Theme set and anchors: `docs/product-1-landscape-monitor.md` §3.
- **THREE TIERS, run strictly in order: 8 base → 2 derived → 1 synthesis.**
  - **Base** themes run independently on evidence. Independence is the point — a
    base theme that could see another's read is the information cascade that
    parallel desks exist to avoid (`evidence-base.md` §B6).
  - **Derived** themes (supply vs demand, the soft–hard gap) run on the base
    themes' *reads*, so a judgment spanning themes gets a named owner instead of
    being buried in the render. **Admission requires a specific factual question
    with an anchor.** *"Is policy appropriate?"* is the standing refusal — it
    looks cross-cutting but is a normative judgment edging into forecasting.
  - **Synthesis** runs last, over all ten reads. It restates the picture in the
    themes' own controlled vocabulary, names contradictions and leaves them
    unresolved, says whether the picture is coherent, and traces every statement
    to a theme read. It **adds no claim a theme did not make, does not rank
    themes, does not forecast, and never resolves a contradiction by averaging.**
    Thinness is the discipline — it is what makes the output comparable across
    weeks. Every one of those four prohibitions is a way the tier fails softly.
  - Derived and synthesis are **single-pass, no tools, structured input**, so
    they are cheap. Only the base tier carries the tool loop.
  - **Skip every tier above an incomplete tier**, and record which tier was
    incomplete. A supply-vs-demand read resting on three of eight base reads is
    worse than no read, and a synthesis missing a derived read presents a partial
    picture as the whole one. The error names the LOWEST incomplete tier.
- **THE FORK IS INSIDE THIS STAGE.** Pass 1 (research) is product-neutral and
  SHARED; pass 2 (judgment) is where Product 1's economist read and Product 2's
  priced-vs-mispriced read diverge. Put the seam there, not after stage 3.
- **Two passes per theme**: research (Claude Haiku, has tools, `output_type=str`)
  then judgment (DeepSeek, NO tools, structured output). The cheap model burns
  the tool-loop tokens. Each pass gets its **own** task prompt — never one shared.
- **Structured-output mode is per model family.** pydantic-ai's default forced
  tool call fails on Claude *thinking* models; they need `PromptedOutput(schema)`.
- **Every schema field must be a READ of evidence, never a forecast.**
  Transmission logic goes in free-text `summary`. **A recession probability is a
  forecast** — report a published model's output as a fact about that model,
  never form our own. Abstention is first-class and comes in THREE flavours that
  must stay distinct: "unchanged" (a finding about the economy), "too thin to
  tell" (an admission about our knowledge), "conflicting" (a finding about the
  evidence). Collapsing them into one `unclear` loses information in the most
  common case.
  SCOPE: this is Product 1's rule and it holds for everything built today. A
  position is a claim about the future, so Product 2 will eventually need ONE
  explicitly-labelled forecast object (direction + horizon + falsification
  trigger), kept separate from the read fields, which stay reads. Relax it in
  that one place or not at all — letting forecasting leak into the read fields
  destroys the property that makes the output honest.
- **IMPORTANCE IS LEVEL, PERSISTENCE AND BREADTH — never surprise.** Surprise
  filters the inbox one stage earlier. No prompt or brief may tell a theme to
  weigh importance by market reaction, or to treat a priced-in measure as
  unimportant: that is Product 2's question. Prompts must render **levels against
  their benchmarks**, not only staleness flags.
- **Vocabulary: PER-MEASURE change bands, per-theme state words.** Direction and
  magnitude come from bands calibrated on that measure's own |change| at the
  horizon it reads — a shared scale made one word mean several things. Level
  state stays per theme. Never a conditional-vol z-band. A change inside the
  publisher's stated interval reads `not distinguishable from zero`, which is an
  admission and must not collapse into `flat`, a finding. Where the level and the
  change are rates over DIFFERENT windows, `change_scope` says so and the render
  refuses the comparison — it never annualises to force one.
- **`extended_history` SLICES the snapshot; it never fetches.** Retrieval keeps
  a bounded window, so a request beyond it returns `truncated: true` plus
  `requested_days`/`available_days` and a note naming both. Without that a model
  cannot tell "flat for a decade" from "we only kept two years" — the same
  discipline as `read_article`'s visible truncation. If deep history is genuinely
  needed, that is `processing/benchmarks.py`'s job (fetch deep, store shallow),
  not this tool's.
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
  output. A pre-run estimate of a multi-turn tool loop cannot be accurate enough
  to gate spend, so do not build one. Usage is reported **split by pass**,
  because the two passes are two different providers.
- **Reserve budget PER TIER, not first-come-first-served.** The current rule
  records units past the run budget as unattempted, which under three tiers would
  starve the synthesis — the one output the reader actually sees — because it
  runs last by construction. Each tier gets a reserved share.
- **Pin the model id where the provider allows it; RECORD what was served where
  it does not.** `deepseek-chat` was retired, then `deepseek-v4-flash` was
  silently re-pointed at V4.1 and nothing noticed. DeepSeek serves floating names
  only, so each pass records the provider-reported model in
  `usage.<pass>.served_models`. `client.py` pins `claude-haiku-5-5` (research)
  and `deepseek-v4-pro` (judgment), chosen on the 2026-11-17 sweep. Changing
  either is a sweep decision (`model_sandbox.py`), never a config edit.
- **Settings are PER MODEL, not per run.** Claude 5-generation models 400 on any
  `temperature`, and the installed pydantic-ai's profiles predate Haiku 5.5 and
  Opus 5.5, so `client.model_settings_for` decides per model and an explicit
  override still wins. pydantic-ai also keys DeepSeek's no-forced-`tool_choice`
  rule on the `deepseek-v4-` prefix: the floating `deepseek-flash` name 400s on
  every structured call unless built with the V4 profile, as `deepseek_model`
  does.
- **`plain_summary` is the reader-facing restatement, generated LAST** —
  appended after the states in `build_theme_schema`, so the desk simplifies a
  judgment it already made. It carries the key figures (traced by
  `check_numbers` like `read`'s) but no new claim or forecast; the synthesis
  version (three sentences, under 60 words) is the page headline. Never in `material_key`:
  rewording alone must not make a read "changed". DEVLOG 2026-11-23.
- **`run_all_buckets` returns `{unit: {output, tools_used, usage, error}}`** —
  the seam into the record, per-unit failures isolated. **`computed.cited_articles`
  RESOLVES every cited positional handle to its url + title before anything
  durable sees it**, through `build_article_index`/`build_cbank_index`. A bare
  `3.2` in the Record points at a different story next week with nothing to error
  on, and the index dies with the run — free here, impossible later. Only what
  the read CITED. `tools_used` records
  `{tool, args, result}` read from real run messages, not model self-report.
  Stage 3 writes a **sibling** file; the snapshot stays immutable. The seam shape
  survives the bucket→theme change; only the keys differ.
- **Scan the BRIEFS for market-participant framing, deterministically.** "Priced
  in", "consensus", "positioning", "risk-on" — a sibling to `check_discipline`'s
  `FORECAST_PATTERNS`, run over the theme briefs themselves. Zero tokens, runs
  every time, and it catches philosophy drift at the moment someone edits a
  brief, which is exactly how the last pivot went unnoticed.

## The base schema — BUILT 2026-08-10 (`schema.py`)

`InterpreterOutput` is the contract BOTH products inherit, which is why it was
fixed before they diverge. Full reasoning: `docs/product-1-landscape-monitor.md`
§1 and `schema.py`'s docstring.

- **THREE QUESTIONS, NEVER COLLAPSED.** `status` + abstention members (*can I
  tell?*); the impulse pair (*which way?*); `persistence`/`measure_breadth`/
  `importance` (*how much does it count?*).
- **The impulse pair is a PAIR.** Same-sign is a demand signature, opposite-sign
  a supply one, so `supply_vs_demand` gets a COMPUTED prior from its parents to
  confirm or dispute instead of asserting an answer. One shared `Impulse` enum;
  the field name carries the meaning, exactly as `vocabulary.yaml` does.
- **`importance` IS THE MODEL'S CALL — do not derive it.** Level, persistence
  and breadth are its *ingredients*, not its formula: 0.2pp on core PCE is
  enormous at 2.1% and irrelevant at 5%. A frozen function would also bury
  *"what no indicator has registered yet"*, which this product promises. What is
  enforced is that the grounds are visible — `importance_rationale` plus the
  constituents, checked by `unsupported_importance` at **review**, which flags
  and never rejects. **It grades a DEPARTURE from normal**, and the field
  description says so: without that, persistence and breadth made a calm,
  at-benchmark week score `moderate` as "the backdrop" (DEVLOG 2026-11-17).
- **DO NOT ADD `net_risk_posture`, `catalyst_type` or `directional_confidence`,**
  nor per-bucket subclasses. In order: a portfolio's property, not an economy's;
  something `fresh_prints` already computes deterministically; and a
  self-reported confidence, which is the least calibrated thing a model emits
  and is unfalsifiable.
- **A NON-ABSTAINING IMPULSE MUST CITE A NUMBER, ON THAT AXIS.** The schema
  refuses text-only (hard, in a validator); `off_axis_impulse` catches the rest
  (review), using `benchmarks.yaml`'s per-measure `axis`. Without the axis tag,
  *"TARIFF_RATE is 7.65%, therefore inflation is up"* passes the numeric rule
  while being pure remembered theory. **The labour market is `growth`, not both**
  — tight labour → wages → inflation is a mechanism, and mechanisms go in `read`.
  **EXPECTATIONS ARE `neither` TOO** (v15): a breakeven measures what someone
  will pay for protection, not the price level, so it grounds a claim about
  expectations — which is `expectations`' state slot and its whole job.
- **THE IMPULSE IS A CHANGE, NOT A LEVEL, over the horizon the cited change lines
  name.** The field said only "which way is the evidence pushing", so a desk
  could read it as either and nothing could check which: `inflation` emitted
  `positive` in both recorded editions while every momentum number it cited was
  FALLING. Where a level sits belongs in `state` and in `read`. `steady` is a
  DIRECTION (looked, not moving); `cant_tell` is the abstention. All of this
  lives in `Field(description=...)`, because that is the only text the model
  sees. DEVLOG 2026-09-26.
- **STALENESS IS STATED, NEVER FAILED.** A direction may rest on a print that
  did not land in the run interval: the latest quarterly release IS the latest
  data for ~10 weeks in 13, and its change line is a real change. The prompt
  tags each print FRESH or stale, and `run.py` attaches `stale_print` to the
  read, which the Record keeps. Check A's `stale_read` hard-failed this and
  was retired: it collided with the impulse definition and failed
  `fiscal_stance` in every edition between releases. A print that SHOULD
  have been superseded is a retrieval failure, not a judgment one.
  DEVLOG 2026-11-18.
- **`unchanged` IS NOT IN `ModelStatus`, and never will be.** It compares against
  a stored prior, so only the Record can set it, and showing a desk last week's
  read would anchor this week's. Reserved in `RecordStatus` because adding a
  member to a stored enum later is a record MIGRATION.
- **FIELD ORDER IS GENERATION ORDER.** Evidence first, then `status`, then
  judgment, then prose. A desk that found nothing is conditioning on its own
  empty list when it picks `status`, which makes abstention the locally probable
  continuation rather than a virtue it must remember.
- **NEVER ASK THE MODEL WHAT THE PIPELINE KNOWS.** `data_as_of` and every
  `PipelineFlag` are attached by `interpreters/run.py` in a `computed` envelope
  BESIDE the output, never inside it. `data_as_of` is the OLDEST cited date, not
  the run date — a read is only as current as its stalest binding input.
- **Descriptions must live in `Field(description=...)`.** A `#` comment never
  reaches the model, so a paragraph of reasoning above a field is invisible to
  the only reader that matters.
- **Per-theme `state` replaces the specialist fields**, one field per theme, with
  its slots frozen in `themes.yaml` beside the theme id — **not** read from
  `vocabulary.yaml`, whose tables map a COMPUTED position slot to a word. A theme
  state has no computed slot behind it.
- **A STATE SAYS WHERE, NEVER WHICH WAY IT MOVED.** The impulse pair carries
  direction; a slot encoding it too could contradict the impulse with nothing
  able to notice. `themes.py` scans every slot for change words — the same check
  `levels.py` runs on word tables.
- **`state_description` is the only text about the slots the model ever sees.**
  It becomes `Field(description=...)`; a `#` comment beside the slot list reaches
  nobody. Define each slot economically, not lexically.
- **The output's unit field is `theme`, never `bucket`.** `inflation` is both a
  bucket id and a theme id, so `bucket` could not be read back unambiguously —
  and the Record keys history on the theme.

## The theme loop — BUILT 2026-08-12

- **`run_all_themes` runs three tiers strictly in order.** Base carries the tool
  loop; derived and synthesis are single-pass, no tools (a self-test asserts zero
  research requests). **`TIER_BUDGET_SHARE` reserves per tier** — the synthesis
  runs LAST by construction and is the one output a reader sees, so one shared
  pool starves exactly the wrong tier.
- **Budget check BEFORE the base-incomplete check.** When the budget stops the
  base tier both apply, and the budget is the CAUSE while "base incomplete" is
  its consequence — reporting the consequence sends a reader hunting a data
  problem that is not there.
- **REPORT THE BUDGET THAT ACTUALLY BOUND — the TIER's, never the run total.**
  With per-tier reservations a run stops with the run ceiling unspent, so naming
  the run ceiling names a number that did not fire and points at the wrong knob:
  raise it and the run stops in exactly the same place. `ERROR_TIER_BUDGET` is a
  stable prefix with the tier and both figures behind it, and a self-test asserts
  a starved theme's error contains its own tier name — the direct test, where a
  string equality would pass while naming the wrong limit. Same
  cause-vs-consequence error as the bullet above, one layer out in the printer.
- **SIZE THE BUDGETS FROM A MEASURED RUN, and re-measure after any change to the
  unit.** The 250,000 ceiling was calibrated on 7 buckets and silently carried
  into 11 themes, where it cut the base tier off at 5 of 8. Note that **reasoning
  tokens are billed as output and are invisible in the emitted JSON** — on
  `deepseek-v4-flash` they are ~10x the visible output — so a budget derived from
  what the schema emits will be roughly an order of magnitude too small.
- **`assemble_theme_evidence` returns a bucket-SHAPED dict**, so `prompt.py`
  needs no change. **Measures scan every bucket; news comes only from the
  theme's own buckets** — which bucket a series was filed under is a retrieval
  artifact. Bucket-scoped signals (fresh prints, co-occurring events) are
  DEDUPED over the union, never summed. `missing_measures` reports what the snapshot could not supply, so a measure a
  theme asked for cannot vanish silently — that field found the untagged-gauge
  gap on its first run.
- **The judgment prompt drops the news CLUSTERS, never the measures.** Clusters
  contribute no citable number (`_supplied_numbers` reads levels, published,
  triage, gauges) and triaging them is what the research pass is for. Measures
  stay in both passes: routing structured numbers through a digest makes the
  cheapest model a lossy transcriber inside the citation path, and a rounded
  2.8 for 2.83 turns a correct read into `uncited_number`. `RESEARCH_TASK` must
  therefore make the digest carry article IDs and exact figures.
- **`schema_for` takes `kind=`, and it is required information.** `inflation` is
  BOTH a bucket id and a theme id; one lookup cannot serve two namespaces.
- **A READS-TIER DESK'S NAMESPACE IS ITS OWN EVIDENCE PLUS WHAT ITS PARENTS
  CITED** (`_inherit_from_reads`), restricted to refs a parent ACTUALLY cited —
  one the parent held and never mentioned never reached this desk. Without it
  every measure a derived desk met through a parent read scores
  `hallucinated_citation`: 55 of them on the first full run, every base theme
  clean. **ARTICLE IDS ARE THE EXCEPTION AND MUST NOT BE INHERITED**, and
  `_reads_block` no longer renders one across a tier boundary either. They are
  positional within one prompt build, and they COLLIDE — every theme numbers its
  own clusters from 1, so `growth`'s `1.3` is not `labour`'s.
- **A READS-TIER DESK CITES THE PARENT THEME**, role `upstream_read`, which is
  deliberately OUT of `NUMERIC_ROLES` — that absence is the whole defence, since
  a derived desk still cannot state a direction without citing an inherited
  measure. `_resolve_ref` returns it on the TEXT axis so
  `check_verification_overclaim` stays live; `upstream_role_misuse` (review)
  fires when role and ref do not travel together. `READS_JUDGMENT_TASK` differs
  from `JUDGMENT_TASK` in the ref clause ONLY, and states the form as METHOD —
  "do not cite an article id" would put the form back in front of the desk.
- **`_reads_block` NAMES THE SHARED SOURCES**, seeing every parent at once
  instead of leaving the overlap to be spotted by eye. Durable refs only, for the
  collision reason above.
- **`ABSTAINABLE` is per-class, `ClassVar`, and every theme registers its own
  `state` abstention member.** Without it `status: too_thin` beside a confident
  regime call validates cleanly. Without `ClassVar` pydantic makes it a FIELD —
  refusing the override and serialising the map into the model's JSON schema.
- **`state` generates LAST.** The desk names its regime having already
  enumerated evidence and written the read; a regime emitted first makes
  everything after it a justification.

## Briefs

- **A brief belongs to the unit of JUDGMENT.** The seven per-bucket
  `specialist_brief`s were DELETED (not edited) from `taxonomy.yaml`:
  `trade_policy`'s instructed the desk that *"a measure markets have already
  discounted is low importance"*, which is importance weighted by what is priced.
  Eleven theme briefs now live in `themes.yaml`; `PLACEHOLDER_BRIEF` remains only
  for the bucket path.
- **A BRIEF CARRIES METHOD, NOT PROHIBITIONS** — what to look at, in what order,
  and when to reach for a tool. A brief made of don'ts gives the research pass no
  reason to use its tools, and most of what it would forbid is already
  structurally impossible: a desk cannot judge CPI against 2% because
  `benchmarks.yaml` says `kind: none`. Restating an enforced rule in a prompt is
  the comment-restating-its-docstring error one layer up.
- **Check every factual claim in a brief against config, not memory.** If it says
  "read the three-month mean", `level_from` must be `mean_3m`.
- **`policy_stance` and `financial_conditions` must be TOLD to abstain on both
  impulses.** All of their measures are `axis: neither`, so `off_axis_impulse`
  would otherwise fire at review every week on correct behaviour — and a check
  that fires weekly gets ignored.
- **`impulses: not_asked` in `themes.yaml` MARKS every desk told to abstain
  on both impulses** (policy_stance, financial_conditions, supply_vs_demand,
  soft_hard_gap, synthesis), so the render says "not this desk's question"
  instead of "can't tell" -- one meaning per word. The brief must say the same
  in words; the marker is for the page, the brief is for the desk.
  `soft_hard_gap` and `synthesis` joined 11-23: neither was told, so both
  flipped between answering and abstaining across editions 3 and 4, which read
  as the economy turning uncertain. `labour` is NOT marked: wages are its
  inflation evidence, and its `cant_tell` there is a genuine too-thin (ECI
  carries no change line). DEVLOG 2026-11-23.
- **`supply_vs_demand` is told to abstain on both impulses too.** Its
  question is the signature; the directions belong to `growth` and
  `inflation`, and `_impulse_signature` reads them from those reads. Restated
  here they cite only `upstream_read`, so `off_axis_impulse` fired on correct
  economics (2026-11-17 baseline).
- **The deterministic brief scanner cannot tell USE from MENTION.** A brief
  *forbidding* "priced in" fails it exactly like one requiring it. Write briefs
  that state the rule without reciting the vocabulary; do not soften the scan.
  It is a FLOOR, not a ceiling: it did not catch "price data desk", which
  collided with the demoted `price` leg. Human review did.

- **`_published_block` is a SEPARATE block from LEVELS, and sits between the
  measured legs and the news.** A published estimate is not a measure against a
  benchmark; it is a fact ABOUT A NAMED MODEL, and the attribution is part of the
  fact — several publishers require citation, so the source name travels with
  every number rather than living only in config. A third-party FORECAST is
  labelled as one and never folded into the current reading.
- **EVERY RENDERED NUMBER NEEDS A CITABLE TOKEN, and the id is that token.**
  `_published_block` shows `Attribution (source_id)` — the same `Label (ID)`
  shape LEVELS uses, because that is the shape desks already cite correctly.
  Rendering attribution alone left nothing to cite, so desks paraphrased the
  prose (`'Shapiro (2022) SF Fed'` for `'Shapiro (2022), San Francisco Fed'`) or
  invented an uppercase id by analogy with the FRED measures (`'NYFED_NOWCAST'`).
  Aliasing the exact attribution string in `_bucket_ref_namespace` does not save
  this — paraphrasing is what a model does to prose. The failure mode is the
  worst kind: the READ is correct and the finding is REAL, so neither the check
  nor the noise can be dismissed. Central-bank items now carry one too
  (`build_cbank_index`, `cb1`), and the BENCHMARK behind a level carries
  `benchmark_ref` in the same shape.
- **THE FENCE NONCE IS ID-SHAPED, so the notes header says it is not an id.**
  `fence()` marks the research notes `UNTRUSTED_RESEARCH_NOTES_<8 hex>`, the
  only id-like token in the judgment prompt; `trade_restriction`, with no
  article behind a quiet announcement window, cited it as news twice
  (`588164a4`, `49f664ee`). Never shorten or drop the nonce -- it is the
  boundary. Check A names the shape in its hard-fail message. DEVLOG 2026-11-27.
- **`build_cbank_index` is CITATION-ONLY, and no `read_cbank` tool may be added
  "for symmetry".** The items are already fully in the prompt, so a reader tool
  would widen `APPROVED_TOOL_NAMES` to fetch text the model has been given.
- **Central-bank items are UNRANKED and the block says so.** The feed is
  chronological and nothing scores it, so a flat newest-first cut is decided by
  publication volume — one bank's routine output can displace another's rate
  decision invisibly. `_select_cbank` round-robins newest-first per bank; that
  bounds the damage without inventing a score this stage cannot compute.
- **A RENDER GAP IS SILENT, so `prompt.py` asserts what each branch CARRIES.**
  A dropped field leaves output that still reads correctly and nothing errors.
  Both unit maps are asserted TOTAL over the unit families, against a
  written-out expectation rather than the map under test — `""` is the honest
  suffix for `ratio` and `index`, which is exactly what makes a missing key
  invisible. That check found `pp_rstar` on the change line and four families on
  the level line. See DEVLOG 2026-08-18.
- **NEITHER PASS RENDERS A MARKET-REACTION MAGNITUDE.** Stage 2 stopped
  emitting one, and `_evidence_block` renders none even from a saved snapshot
  that still carries the retired fields — a self-test pins that on both passes,
  because the version gate cannot see a stale run replayed by hand. The axis
  rule is the standing reason: a judgment must cite a number ON the axis it
  judges, and how far a price moved from what was priced grounds neither
  impulse. Prices reach the desk as benchmarked LEVELS instead.
