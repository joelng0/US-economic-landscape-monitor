# TODO.md

What to do next, and where things stand. Nothing else — see `CLAUDE.md`'s
"Documentation conventions" for the five-job split.

**No reasoning, no evidence, no narrative.** If an entry explains *why* or *what
happened*, it belongs in `DEVLOG.md`; move it there and leave a date pointer.
A completed item leaves this file — it lives in the state table below, or in
`DEVLOG.md`, or nowhere.

**Two task lists, and only two:**
- **`Next steps`** — numbered, priority-ordered, actionable *now*. Position is
  the signal, so keep it honest: if an item can't be started, it doesn't belong
  here.
- **`Parked`** — real work, blocked on something external or awaiting a forcing
  function. Unnumbered, no priority implied.

Don't add further sections. Don't let `Parked` absorb things you're avoiding —
if an item is genuinely never happening, put it under `_Explicitly not planned_`.

## Current file states

Built, self-tested and live-verified unless noted. Detail lives in `DEVLOG.md`
at the date given.

| Module | State | DEVLOG |
|---|---|---|
| `sources/gdelt.py` | BigQuery discovery + credible-source filter | 07-18/21 |
| `sources/wikipedia.py` | `search_encyclopedia` live; current-events discovery built but UNWIRED (item 14) | 07-22, 08-13 |
| `sources/market.py` | 19-instrument snapshot, horizon ladder; `compute_move_zscore` retained but **DORMANT — no production caller** | 07-19/22, 08-18 |
| `sources/fred.py` | 62 series in 11 groups; 3 transforms incl. `rate_stats`; both legs wall-clock bounded, calendar cached. **Raw `history` on EVERY series (09-07), windowed per `freq` in OBSERVATIONS — 800d daily/weekly, 1460d monthly, 3650d quarterly; declared `freq` checked against observed spacing; `--live` smoke test wired** | 07-19/21, 08-09/10, 09-07 |
| `sources/cbank_rss.py` | Fed + ECB primary text, always included | 07-22 |
| `sources/article.py` | Guarded full-text fetch; 4-code taxonomy; `CACHE_VERSION` | 07-31, 08-01 |
| `sources/sanitize.py` | strip/scan/fence + `INJECTION_LOG`; stdlib-only leaf | 08-01 |
| `redaction.py` | **NEW 09-25.** Stdlib-only leaf: scrubs env-named secrets from any string before it is printed or persisted. `client.redact` delegates its env scan here, keeping `KNOWN_SECRET_VALUES` beside its own loader; `fred.py` and `run.py` import it directly (stage 2 must not import `client.py`) | 09-25 |
| `sources/bq_ledger.py` | Append-only bytes-billed log + rolling 30d total | 08-07 |
| `sources/published.py` | 7 published estimates, all parsed + live-verified; literal-URL registry (incl. the Treasury query string), numbers only. **Per-key `units` map on every entry (09-04); the registry owns units, the parser's prose is `units_note`**. Host check is string-only and 4 of 7 have no payload guard **`nyfed_mct` REWRITTEN 09-26: emits the publisher's per-sector split unaggregated plus a mechanical 6/12/24-month ladder, and NO total across sectors — `common_total`/`sector_specific_total`/`sector_total` were this parser's own sums and are gone. `baseline`/`decomposed_total` stay as the POSITIONAL TRIPWIRE only, never rendered (the constant is exact but its meaning is not established). 4 guards, 7 negative probes.** `parse_shapiro_supply_demand` still forms `total`/`shares` — same construction, milder (see item 0). Host check is string-only and 4 of 7 have no payload guard (item 8) | 08-07/09 |
| `sources/source_tiers.py` | Allowlist + suffix domain matching; stdlib-only leaf. **Own `__main__`, 20 checks incl. the `cnn.com.evil.com` suffix probe (09-25)** | 07-31, 09-25 |
| `processing/dedup.py` | `leader_cluster_articles()` + phase profiling. **Embedding WEIGHTS pinned by Hub commit (`EMBEDDING_MODEL_REVISION`, 09-25), not just the library** | 07-17/21, 08-09, 09-25 |
| `processing/join.py` | Builds the one snapshot from FIVE legs; leg failures in `errors` | 07-20/22, 08-09 |
| `processing/scoring.py` | **Imports the stdlib leaf directly, NOT via `gdelt.py` (09-25) — a fresh interpreter now exports 0 keys where it exported 3; asserted in a subprocess.** Objective signals + triage; `all_levels` is the authoritative levels layer and buckets are a VIEW over it; **emits no market-reaction magnitude and no `bucket_ranking`** | 07-22, 08-07/10/12, 08-18 |
| `processing/benchmarks.py` | Benchmark cache: fetch deep, store shallow. **Both `benchmark_version` AND `config_version` gated (09-04) — a yaml edit no longer leaves a stale benchmark in force** | 08-07, 09-04 |
| `processing/levels.py` | Level vs benchmark -> controlled word; derived measures. **Per-measure change bands + `not distinguishable from zero`**; fallback users printed with their horizon | 08-07/09, 08-13 |
| `processing/themes.py` | Loader, validator, brief scanner, theme evidence assembly; 17 fault-injection cases; derived tier capped at 2, every `reads:` parent asserted real and lower-tier | 08-09/12, 08-20 |
| `news/config/` | fred_series (**`freq` on all 61, measured**), market_instruments, source_tiers, cbank, **benchmarks (v10: `axis`, `also_changes`, ECI + PAYEMS benchmarks, SLOOS change lines removed, 1-month horizon on all 23 market series, state-diffusion series relabelled)**, **vocabulary (v10: per-measure bands ONLY — family ladders deleted; ALL 56 calibrated; published payrolls + CPI + housing-starts intervals)**, derived_measures (v7), **themes (v4: 11 briefs, state slots, generous routing; `announced_policy` re-scoped to a FLOW and its slots renamed 09-26)** | 08-07/09/10/12/13/14 |
| `interpreters/` (stage 3) | **`run_all_themes`: 3 tiers, per-tier budgets, base-incomplete skip.** 2-pass base; single-pass derived/synthesis. Budgets sized from a measured run; exhaustion names the TIER that bound | 07-24/30, 08-02/12 |
| `interpreters/schema.py` | Shared base + **11 generated per-theme schemas**; **the impulse pair is a CHANGE at the horizon cited, stated in `Field(description=)` (09-26)**; per-class `ABSTAINABLE`; output field is `theme`, not `bucket`; `upstream_read` role, deliberately NON-numeric | 08-10/12, 08-20 |
| `interpreters/tools.py` | `extended_history`, `wikipedia_lookup`, `read_article`. **`extended_history` now serves all 61 FRED series, not 23 (09-07); truncation is judged against the stamped `history_window_days`, not the span between prints** | 07-31, 09-07 |
| `interpreters/prompt.py` | Levels first; judgment prompt drops news clusters; neither pass renders a reaction magnitude, even from a stale snapshot; **`_reads_block` renders no cross-tier article id and NAMES shared sources**; per-tier ref clause on one shared task paragraph; computed AD/AS prior for the derived tier; published estimates and central-bank items carry a citable id; benchmark kind/vintage/ref rendered. **Own `__main__`, render assertions incl. the decomposition table; both unit maps asserted total.** `_sector_table_lines` (09-26) renders a published decomposition per component with a date ladder and asserts that NO total, denominator or share reaches the desk; `band_68` now rides every headline that has one | 07-31, 08-01/07/12, 08-18/20 |
| `interpreters/paths.py` | **Own `__main__`, 11 checks (09-25).** `SNAPSHOT_VERSION` **12** + `load_snapshot`; `INTERPRETATIONS_VERSION` **2** + `PRODUCT` gates | 07-30, 08-02/10/12, 08-13/14, 08-18/20 |
| `interpreters/evaluate_interpret.py` | Check A, 0 tokens, 9 checks incl. `off_axis_impulse` (**a TYPE check, not a support check — `DEVLOG.md` 09-18**), `unsupported_importance`, `uncited_number` (**unit-aware: renderings incl. money, same-measure differences, tolerance from the literal, magnitude matching, article-id exclusion; 14.7% escape rate, measured**), `news_only_read`; resolves THEME units via `_unit_for`, which now also returns the NAMESPACE so a theme is validated against its own schema; reads-tier namespaces via `_inherit_from_reads` (+ `theme_reads`, `upstream_role_misuse`); central-bank `cb` ids in the namespace, selection mirrored + drift-asserted. **`_supplied_numbers` walks NESTED published values (09-26): sector dicts were passed to `add`, which drops anything `float()` rejects, so every per-sector number scored as unsupplied — a desk citing the breadth split would have been marked as inventing it** | 07-26/27, 08-02, 08-10/12, 08-18/20 |
| `interpreters/model_sandbox.py` | Check B (consistency) **and Check C's placebo half**, both paid + manual. Re-pointed bucket->theme 08-12; it had been dead code since the schema change. Re-run 08-30 — first proof the repair works. **Placebo built and RUN 09-04; paid runs now PERSIST beside their snapshot** | 07-27, 08-12, 08-30, 09-04 |
| `record/` (stage 4) | **THE DURABLE REGISTER, BUILT 09-07.** stdlib `sqlite3`, `data/record.db`, append-only + migrating. `store` (schema, `MIGRATIONS`, two source guards), `ingest` (`material_key`, quarantine, idempotent), `query` (`unchanged` derived via `LAG`, never stored), `__main__` (ingest/show/history/citing/confirm/revert/backup). 40 self-tests. **The `unchanged` sequence orders on `editions.as_of`, never on the denormalised `read_events.as_of` (09-26); `query.as_of_divergences` asserts the two cannot diverge, probed with the two columns in OPPOSITE orders.** **TWO real editions ingested (08-30, 09-07); the diff is live-verified** | 09-07 |
| `run.py` / `interpreters/run.py` | Stage-1/2 CLI + per-leg retrieval profile; stage-3 PAID CLI + gate + per-provider usage; `computed.cited_articles` resolves positional ids to url+title | 07-22, 08-02, 08-10, 08-20 |
| `*/fixtures.py`, `ground_truth_*.json` | Offline test data + dedup labels | 07-17/18 |
| `docs/` | Design specs: product 1 (active), product 2 (deferred), evidence base, **measure calibration (v1, dated)** | 08-03, 08-06/07, 08-14 |
| `.claude/rules/` | 6 path-scoped rule files | 08-03, 08-06/07, 08-10 |

**Last stage-1/2 run: `run_20260907T184747Z` (09-07)** — `snapshot_version` 9, **so it is OFF-CONTRACT since the 09-25 bump to 10 and cannot be re-interpreted; regenerate (free) rather than reaching for it**,
3.23 MB, 66 measures, 7 published, all 11 themes `missing_measures=[]`, **no
null levels and `errors: {}`**. FRED took **50.2s** of its 240s budget — faster
than the 54.6s pre-history baseline; 61 series, 0 without history, 0 freq
mismatches. GDELT is 86.3% of retrieval; NER is 78.9% of clustering at n=8,691,
so the n≈225 profile is re-verified, not stale. One BigQuery query, 3.24 GB.
**Last stage-3 run: 11/11 themes against that snapshot (09-07)** — 288,399
tokens of the 480,000 ceiling, 29 requests; 12 `read_article` calls, 6 loud
refusals. `DEVLOG.md` 09-07. Check A has NOT been re-run against it.

**THE RECORD HOLDS TWO REAL EDITIONS** (08-30, 09-07) — 22 read-events, 135 KB.
The week-over-week diff is live-verified, not fixture-verified: 4 of 11 themes
derive `unchanged`, and `fiscal_stance` moved only `persistence`, which the
materiality definition correctly absorbed. `DEVLOG.md` 09-07.

**Two scoreable stage-3 runs now exist**, both `INTERPRETATIONS_VERSION` 2.
**Both siblings remain ON-CONTRACT; only the SNAPSHOTS are gated out** (v8 and
v9 against `SNAPSHOT_VERSION` 12), so anything reading interpretations plus the
Record — the render, the diff, item 3's cheap test — runs free and offline
today, and only eval items needing the snapshot are blocked. Nothing reachable
without a snapshot is waiting on a paid run.

**Standing operating facts**, each measured, each with its DEVLOG entry:
- A healthy full run is **~13 min stage 1/2 and ~13 min stage 3**. GDELT is ~90%
  of retrieval and is the next optimisation target, not FRED (08-11).
- **`deepseek-v4-flash` reasoning tokens are 91-95% of every judgment response**
  and are billed as output. Size any budget WITH them (08-12).
- Prompt size is bounded by a **16,000-char RUNAWAY assertion** that no fixture
  can exercise — only periodic measurement catches drift (08-12).
- No injection flag has ever fired live; those paths are self-test-verified only.
- **The judgment model's NOISE FLOOR** (Check B, `policy_stance`, n=5, v4-flash,
  08-30): 90% overall categorical agreement, evidence Jaccard **0.75**, and two
  fields unstable on IDENTICAL input — `persistence` and `rstar_sensitivity`,
  both 60%. Any ablation result smaller than that has measured nothing. A
  5-repeat batch costs **66k judgment tokens**, not the ~25k the July run
  suggested — v4-flash bills reasoning as output (08-30).
- **`uncited_number`'s ESCAPE RATE is 14.7%** on a 12-measure unit, seeded and
  offline. It is a tripwire, not a net, and a zero proves nothing (09-04).
- **The desk does NOT manufacture a story on a quiet week** (Check C placebo,
  `growth`, n=3, 09-04): 0/3 directional impulses, 3/3 `around_trend`. The one
  `moderate` importance rested on the two measures the placebo cannot silence.
  A 3-repeat placebo costs **34k tokens** and skips the research pass (09-04).

## Next steps, in priority order

0. **THE AUDIT REMEDIATION — four tiers, in this order.** Independent security,
   engineering and economics audits over stages 1–4 (S1–S8, E1–E10, M1–M12).
   `DEVLOG.md` 2026-09-24. **The gate is the next PAID stage-3 run, not calendar
   time** — everything in B and C changes what gets WRITTEN to the Record.
     - **MCT follow-up — DONE 2026-09-26**, out of tier order because it was
       the A work being read, not new scope. The parser was COMPUTING breadth
       (summing the publisher's six split columns into a common total it does
       not publish) and the render named a denominator over a constant whose
       meaning is not established. Both gone; the desk gets per-sector values on
       a 6/12/24 ladder. `DEVLOG.md` 2026-09-26. `SNAPSHOT_VERSION` 10 → 11.
       **Still open, deliberately:** `parse_shapiro_supply_demand` forms
       `total = sum(components)` and `shares = v/total`. Same construction, and
       milder on every axis — the denominator is core PCE inflation, it is
       meaningful, it does not cross zero in this sample, and shares are the
       publisher's own framing. Decide it on its own merits, not by analogy.
       **Also open:** whether MCT keeps its "most direct evidence" billing for
       breadth in `themes.yaml` over median/trimmed, which are measurements
       rather than model output. A hierarchy judgment, not a defect.
     - **A — DONE 2026-09-25** (S4, E2, S2, M9, E5, E7, E4-pinning).
       `DEVLOG.md` 2026-09-25. `SNAPSHOT_VERSION` 9 → 10.
     - **B — DONE 2026-09-25** (M1, M12, M4, M10, M8, M11+M2, M5, M6).
       `DEVLOG.md` 2026-09-25. `SNAPSHOT_VERSION` 11 → 12, `BENCHMARK_VERSION`
       3 → 4, `benchmarks.yaml` 14, `vocabulary.yaml` 11,
       `derived_measures.yaml` 7. Sweep 29 green / 0 red.
       **Every finding was re-verified first; two did not survive as stated.**
       M1 was sharper than reported (the aligned V/U did not move AT ALL — the
       recorded fall was pure artefact, not an inverted sign). M10(b) was
       weaker: dropping 2020-21 shifts ranks by only −1.4 to +4.3 percentile
       points, not the large compression claimed.
       **Three open items this left, each a deliberate decision rather than a
       gap:**
         - **`exclude: [2020, 2021]` is applied to `IURSA` only.** Sweeping it
           across the config would flip `WEI` from `above` to `far_above`
           (88.7 → 93.0) — a Record-affecting change on a measure no audit
           raised. Decide it on its own merits.
         - **A `near_edge` emphasis flag was NOT built.** The edge distance is
           now rendered with no threshold, which needs no calibration. Whether a
           flag on top is worth having should be decided from the book-wide
           distance sweep (DEVLOG 2026-09-25), not guessed.
         - **~25 modules still use a bitwise `passed &= ok` on possibly non-bool
           values**, which can report SOME FAILED while every check prints PASS.
           Fixed in `benchmarks.py`; `article.py`, `sanitize.py` and
           `record/__main__.py` already had `bool(ok)`. Mechanical, one line
           each, and it can only cause spurious FAILURES — never a false pass.
     - **C — DONE 2026-09-26** (M3, M7, M6, E9). `DEVLOG.md` 2026-09-26.
       `themes.yaml` 4, `benchmarks.yaml` 15. No snapshot bump, no
       interpretations bump, **no Record migration**.
       **All four doors were decided on the two recorded editions, and all four
       moved once measured:**
         - **M3** — `announced_policy` is a FLOW scoped to the evidence window,
           not a stock; slots renamed `liberalising_new` /
           `no_new_announcements` / `modest_new` / `substantial_new`. The
           accumulated stock is rebuilt in the render (item 3). Two stored state
           rows carry retired names and are NOT migrated; `_slot_warnings` names
           them on re-ingest.
         - **M7** — the impulse is a CHANGE at the horizon cited (schema
           descriptions + three briefs), and the four expectation instruments
           move to `axis: neither`. The axis change flips 0 of the 14 stated
           impulses on the two editions; it is preventive, and the probe that
           proves it bites is in `DEVLOG.md`.
         - **M6** — the standing "ship the flag first" decision is SUPERSEDED,
           not dropped. Deferred one tier; see Parked.
         - **E9** — ANSWERED, not deferred. The column is NOT dropped: that
           needs `DROP COLUMN`, which `mutation_offenders` forbids by design, so
           the audit's fix would weaken the append-only guard to delete a
           redundancy. The `LAG` now orders on `editions.as_of` and
           `query.as_of_divergences` asserts the two cannot diverge.
       **Three open items this left, each a deliberate decision rather than a
       gap:**
         - **`axis` reaches the evaluator and NEVER the render.** Nothing in
           `prompt.py` prints it, so a retag changes what PASSES afterwards, not
           what a desk cites. Decide whether the desk should be shown its
           on-axis measures, knowing a brief carries method rather than
           prohibitions. Changing it moves prompt text, so it belongs with
           tier D's S1/S3.
         - **`_impulse_signature` discards `steady`.** It counts a read only
           when BOTH impulses are `positive`/`negative`, so the AD/AS prior was
           ABSENT on 08-30 and rested on a SINGLE desk on 09-07. The cross-desk
           signature has never been computed from more than one desk.
         - **`impulse_opposes_citation` is now due**, immediately, since M7 has
           landed and "against the impulse" finally has a referent. Re-measure
           against the same two editions before shipping.
     - **D — engineering.** S1+S3 fence the research digest and the upstream
       reads, plus a title-flag collector — **both before any run meant to be
       compared with later ones**, since fencing changes prompt text. E4's
       snapshot stamp. E3 per-tier completeness. S5 invert the registry
       assertion. S8 the render assertion (item 3). S6 GDELT theme validation
       (item 14, second block).

1. **Check C's NECESSITY half.** The placebo half is done and run
   (`DEVLOG.md` 09-04): 0/3 manufactured impulses, 1/3 overstated importance,
   one real memorised constant found. Necessity is what remains — delete
   evidence the desk cited, re-run, and call the citation load-bearing only if
   the read moves by more than the model moves against itself. Reuses
   `_consistency_metrics`; the noise floor is in standing facts below.
   Budget from the stored baseline, not a fresh one: `model_sandbox.py` now
   persists paid runs beside their snapshot.
     - **Two measures cannot be silenced at all** — `GDPNOW` and `NEWORDER`
       have neither a benchmark nor a percentile, and all three placebo runs
       seized on exactly them. `quiet_gaps` reports it; a placebo over a theme
       full of them is weak evidence.
2. **What the units work left behind.** `DEVLOG.md` 09-04 closed
   `uncited_number` 13 -> 6 and classified every survivor. The residue:
     - **GAUGES still carry no units**, so they supply exact values and enter no
       arithmetic. Their `{ref, label, value}` shape is built in two places
       pinned as identical, and their units would have to come from three config
       files — hence deferred, not forgotten.
     - **`BOPGIMP` and `NEWORDER` are `kind: none`** because a nominal dollar
       level has no benchmark in its own history. Both are now correctly typed
       `money_mn`; what they still lack is something to be read against.
       Partly relieved 09-07: both now retain 4 years of history, so the desk
       can at least place the level itself with `extended_history` instead of
       reaching for a memorised norm. That is context, NOT a benchmark — the
       positional word is still absent and still should be.
     - **`SAHMREALTIME` keeps `kind: none`** — a `pp` ladder would call a
       TRIGGERED 0.55 "around its benchmark", so the bright line stays
       unladdered. Its 0.50 reaches the desk through the rendered `note`, which
       the eval now harvests. Reverted from a v11 threshold; see `DEVLOG.md`.
     - Still open, deliberately: a tenor label (`30Y`) and a date (`Aug 22`) read
       as bare numbers. Left visible rather than papered over with a regex.
     - Tariff rates quoted off NEWS TEXT (two `50`s) are real and unverifiable
       by a checker that only knows the snapshot. This is the honest floor of
       `uncited_number`, not a bug.

3. **The Friday summary — a VIEW over Interpret and the Record, not a stage.**
     - **AND CHECK WHAT THE PARSER FORMED ON THE WAY.** Rendering the field is
       half of it; 09-26 found the field itself was an aggregate we invented.
       `BREADTH IS CONSUMED, NOT COMPUTED` applies inside a parser, and the
       evaluator must register whatever the render shows — nested values were
       silently dropped, so the new citation would have scored as recalled.
     - **TRACE EVERY PARSER FIELD TO THE RENDER, not just every config field.**
       `_published_block` rendered only `latest_value`, so MCT's breadth split —
       the project's named inflation BREADTH ANCHOR — was parsed, stored and
       shown to no desk since 08-07. Fixed 09-25 with four render assertions.
       Fourth instance of the config-reaches-no-consumer class; the first from a
       parser. `DEVLOG.md` 2026-09-25.
   Consumes `run_all_buckets`'s `{unit: {output, tools_used, usage, error,
   computed}}` seam. Three sections: the picture (one line per theme), what
   changed and what changed it, per-theme detail. Stated cutoff date — use each
   unit's `computed.data_as_of`, the OLDEST cited date, not the run date.
   **MUST load no remote resources.** Carries the attribution several published
   sources require, and NAMES which r\* estimate was used. It must also present
   ABSTENTION well: `fiscal_stance` abstains on `state` every week until a
   total-impulse anchor is wired (it now reads the purchases leg, so it abstains
   on the STATE while still citing numbers), and a page of "cant_tell" reads as
   broken unless the render says why. It must also render a theme's SECOND state
   beside its first — the announced-vs-realised trade gap is the product's
   headline claim and is meaningless split apart.
     - **THE CHEAP TEST IS DONE — 2026-10-22, and the answer is BUILD IT.** The
       fusion carries four things neither part holds. `DEVLOG.md` 2026-10-22.
       Four consequences for the spec, each already measured:
         - **The change section rests almost entirely on the impulse pair** —
           `growth_impulse` carried 5 of the 7 material moves on 09-07, `state`
           only 2. Makes `impulse_opposes_citation` (tier C, open) a dependency
           of the render's credibility, not a separate nicety.
         - **Two desks moved the same way on one shared measure** (`growth` and
           `labour`, `steady -> positive`, both citing `WEI`). The synthesis must
           name shared sources; the CHANGE section has no such rule and needs one.
         - **Do not narrate a diff across a re-scoping.** 09-07's
           `expectations`/`inflation` impulse split renders as an economic finding
           and is an artefact of the pre-v15 axis map.
         - **Pipeline flags do not discriminate** — `benchmark_absent` 7 of 11,
           `stale_print` 6. Per-row rendering is noise; aggregate or drop.
     - **AND IT MUST REBUILD THE ANNOUNCED STOCK, because the desk cannot.**
       Since 2026-09-26 `announced_policy` is a FLOW scoped to one evidence
       window; the outstanding announced-but-uncollected total is a STOCK, and no
       desk may hold the memory to read one. So the render accumulates it across
       editions from the Record and reports the transmission lag there. A quiet
       window is NOT restriction being withdrawn and must never render as one.
       `DEVLOG.md` 2026-09-26.
         - **BLOCKED, and this is the gating fact for the whole item.** Both
           stored editions carry the RETIRED stock-semantics slots
           (`modest_announced`, `none_announced`), which cannot be mapped onto the
           flow slots without asserting a read nobody made. **The product's named
           headline claim is dark until two post-v4 editions exist** — i.e. until
           two more paid runs. Build the section to refuse the accumulation
           explicitly; do not fudge it. `DEVLOG.md` 2026-10-22.
     - The diff comes from `news.record.query.current_reads`, which carries the
       derived `record_status` per theme. **No theme prompt may read from it**
       (09-07) -- the comparison is REPORTED here, never formed by a desk.
     - **ASSERT the no-remote-resources rule, do not merely observe it.**
       `read_evidence.url`/`.title` come from GDELT and article extraction, so
       the Record is now a carrier for attacker-influenced strings into a file a
       HUMAN opens. Escape every stored string; emit no fetching tag; add a
       `__main__` check over the rendered output, the posture `prompt.py`
       already uses. `DEVLOG.md` 09-07.
         - **The assertion must run over output that CARRIES resolved
           citations.** The 10-22 draft scanned clean while rendering refs and
           roles only — a pass over the wrong surface. `DEVLOG.md` 2026-10-22.
     - `data_as_of` is UNUSABLE as the stated cutoff without work: it is the
       OLDEST cited date. Re-measured on the 09-07 edition: the span is **~4
       months** (2026-04-01 to 2026-08-28, 9 of 11 themes dated), so one stated
       date is wrong or useless — render a **range**. And
       `supply_vs_demand`/`synthesis` carry **no date at all**, by construction
       rather than by accident: they cite only upstream reads, so a range does
       not help them and propagation across cited parents is the only fix.
       `DEVLOG.md` 2026-10-22.
4. **`co_occurring_events` needs a RELEASE identity, not a group flag.** Two
   halves of one defect: the event set is both too narrow and, if widened
   naively, immediately too noisy.
     - **Too narrow.** `SCHEDULED_RELEASE_GROUPS = {"releases"}` (18 series), so
       five genuinely calendared discrete releases fire nothing: Michigan
       (`UMCSENT`/`MICH`), Empire, Philly, `CFNAI`, SLOOS. Weekly series and
       `GDPNOW` stay out — that part is correct and documented.
     - **Why widening the set is the WRONG fix.** Events are keyed per SERIES,
       not per RELEASE, so adding `fiscal` emits three events for one BEA GDP
       release, `surveys` emits two for one Michigan release, and `activity`
       double-fires `CFNAI`/`CFNAIDIFF`. That is the "co-occurrence becomes
       noise" failure the 3-day window exists to prevent, arriving by a different
       door.
     - **The fix**: a `release_id` per series, events deduplicated on it, so one
       release fires one event however many series it carries. FRED's release
       metadata supplies it and `fred.py` already fetches a release calendar — so
       this is consuming, not building. It also collapses `inflation_detail` and
       `fiscal` into the CPI and GDP events they follow.
     - Same item, central-bank side: map ECB monetary *decisions* by stable
       title — the mixed ECB `press` feed category can't be trusted wholesale.
5. **Wire `SOFT_HARD_GAP`.** `levels.soft_hard_gap()` is implemented, tested and
   unwired: it takes ALREADY-STANDARDISED inputs, and standardising needs the
   deep history this layer does not hold. Route each component's benchmark
   distance or percentile z out of the benchmark cache into `compute_derived`.
   The survey side is manufacturing-heavy (Empire, Philly, `UMCSENT`) because ISM
   is licensed — the output must say so rather than claim economy-wide sentiment.
6. **A DERIVED desk has no measure that is on ITS axis and no one else's.**
   `supply_vs_demand` holds exactly one on-axis input, `shapiro_supply_demand`;
   if that fetch fails or goes stale it must abstain on a headline claim. No
   supply-chain index, import price index, unit labour cost or delivery/backlog
   series exists anywhere in the config, so `TCU` and `ECIALLCIV` — both owned by
   base desks — are the nearest things and arrive as someone else's read.
   THE ROUTING RULE, which also governs any future derived theme: route a measure
   to a derived desk only if it is on THAT desk's axis and no base desk already
   reads it; a parent's measure comes back as a READ, never as raw data. Where an
   overlap is genuinely needed, make it visible via `shared_measures` (today's one
   case is `UMCSENT`, shared by `growth` and `soft_hard_gap`).
   Two halves, different blast radii: routing an EXISTING measure is a
   `themes.yaml` edit, free and no version bump; adding a real supply-side number
   is a new retrieval source (fetch + parser + benchmark + confirming the
   publisher still serves it free) and bumps `SNAPSHOT_VERSION`.
   `DEVLOG.md` 2026-08-20.
7. **One URL check, two callers — plus the payload guard `published.py` claims
   but does not have.** Both halves are in `published.py`; neither has a live
   exploit path today, so this is hardening a boundary the module docstring
   already asserts.
     - **`_check_hop` validates host STRINGS only** — scheme, userinfo, port,
       exact match against `registry_hosts()`, then the request goes out. A
       registry host resolving to loopback, a private range or link-local is
       fetched. `article.py` solves this at `_ip_blocked_reason` (236),
       `_as_ipv4_literal` (273), `_resolve_and_check` (287).
     - **Extract those three DOWNWARD into a stdlib-only leaf**
       (`sources/urlcheck.py`), do not import `article.py` sideways: that drags
       the cache, robots and refusal taxonomy across a boundary `published.py`
       sits outside, and lets the weaker contract (arbitrary url + runtime
       allowlist) win over the stronger one (registry key, no url parameter).
       Inherits `article.py`'s DNS-rebinding limitation, which `published.py`
       cannot excuse with the credibility-allowlist argument — mark it
       `TRIPWIRE:`.
     - **Content type is never checked** and `_MAGIC` is `None` for csv and
       json, so 4 of 7 sources rest rule 4 ("validate the payload, not the
       status code") on the parser happening to fail. `economist-data.md`
       specifies content type AND magic bytes; `newyorkfed.org` serves
       `text/html` with HTTP 200 for a missing path.
     - Chore 15(e) (`cbank_rss` redirects, no `trust_env=False`) is the third
       caller and lands here once the leaf exists.
8. **Published estimates reach a theme only through bucket refs.**
   `themes.py:212-215` resolves `published` from `bucket["evidence"]["published"]`
   (via `published_refs`), so a source with an empty or mistyped `buckets:` list
   is invisible to every theme naming it — and there is no `missing_published`
   beside `missing_measures`, so it is silent at both ends. `themes.py` validates
   that the id EXISTS in `PUBLISHED_SOURCES`, never that it can route. Currently
   clean (128/128 leg tags valid, all 7 sources routing), so this is preventive.
     - Read from `snapshot["published"]` directly — already a flat global list
       carrying `id` — bucket scan as fallback, mirroring what `snapshot["levels"]`
       did for measures. Add `missing_published`.
     - Same pass: `themes.py`'s validator already loads `taxonomy.yaml` and holds
       `known_buckets`, but sweeps only `themes.yaml`. Extend it over
       `fred_series.yaml`, `market_instruments.yaml`, `derived_measures.yaml` and
       `PUBLISHED_SOURCES` — a bad tag today creates a key nobody looks up and
       `join.py:120-122` returns `[]`.
9. **Eval check D: RESPECIFY OR DROP**, plus the cross-model harness. Trillion
   Dollar Words is public and pre-cutoff, so as written it plausibly scores
   recall, not judgment. Treat any pre-cutoff score as a ceiling.
10. **Decide the judgment-model DEFAULT from the harness sweep**, not the single
   baseline it inherited. Currently pinned `deepseek-v4-flash` — behaviour-
   preserving from a retired alias, not a choice made on evidence. A thinking
   model needs `PromptedOutput(schema)`, so this is not a one-line swap. Apply
   the free variance reduction (pinned model, low temperature, constrained
   output) here. **Now has a measured stake: v4-flash's reasoning tokens are
   ~10x its visible output and 24% of a run** (`DEVLOG.md` 2026-08-12), so the
   sweep must compare reads WITH and WITHOUT thinking, not only across models.
11. **Nowcast-surprise as a signal** — actual minus GDPNow / the Cleveland
    nowcast at release, feeding the growth and inflation themes. The one place
    surprise still earns its keep after the reframe, because it needs no price
    reaction. The vintage store is now accumulating (`data/nowcast_vintages.jsonl`,
    written every run), so this unblocks once it has depth. Needs irregular
    update cadence and quarter-boundary resets.
13. Interpreter token-cap tuning (`wikipedia.py`'s `max_chars`, `prompt.py`'s
    `MAX_TITLE_CHARS`/`MAX_TITLES_PER_CLUSTER`/`MAX_CLUSTERS`, `tools.py`'s
    `MAX_ARTICLE_CHARS`) — reasonable defaults, never measured. Sweep with
    `model_sandbox.py`. `MAX_CLUSTERS`/`MAX_TITLES_PER_CLUSTER` also size the
    `read_article` allowlist and the eval's article-id namespace, so changing
    them moves three things at once.
14. Wikipedia Current Events is BUILT BUT UNWIRED — `parse_current_events` has no
    caller outside its own `__main__`, and `run.py` never imports the module.
    Only `search_encyclopedia` (the `wikipedia_lookup` tool) is live. Wire it as
    a retrieval leg for independent significance corroboration, or drop the half
    module. Any join is on event text/links against clusters; the per-bucket
    `wikipedia_category` that would have keyed it is deleted, and had two
    distinct values across seven buckets.
15. Small chores: (a) Record `total_articles`/`surfaced_articles` per bucket in
    `scoring.py` — only `total_clusters` is recorded, so triage's article-count
    drop is invisible. (b) `model_sandbox.py` makes the same class of PAID calls
    as `interpreters/run.py` but has only a warning banner where `run.py` has a
    y/N gate + `--yes` + a non-interactive-stdin refusal. (c) Route ad-hoc
    BigQuery queries through `bq_ledger.record_query` — a query that skips it
    makes the rolling total fiction. (d) `wikipedia._fetch_parsed_html` passes no
    timeout, where `search_encyclopedia` beside it passes `_SEARCH_TIMEOUT`; only
    the UNWIRED current-events path reaches it today, so fix it with item 14 or
    it dies with the module. (e) `cbank_rss` fetches feeds with `requests.get`
    and no `trust_env=False`, following redirects wherever the library goes. The
    URLs come from config, not from a model or from fetched content, so the
    pre-authorized-destination rule holds and this is hardening, not a boundary
    gap — but unlike `article.py` there is no per-hop re-validation behind it.
    Do it with item 8, whose leaf it shares. (f) `scoring._bucket_levels` (124,
    called at 271) is superseded by `all_levels`; `themes.py:205-215` reads
    `snapshot["levels"]` first and calls the per-bucket scan the fallback for
    snapshots predating it. Delete both once no pre-v7 run needs reading — a
    second placement path is a second answer waiting to diverge.

12. **Close the `wikipedia_lookup` egress gap.** `query: str` is free-form model
    text leaving the process, and `FORBIDDEN_TOOL_PARAM_TOKENS` denies by NAME,
    so the boundary assertion passes. Cap length, restrict charset, record every
    query in `tools_used`, and restate the assertion as "no free-form parameter
    that egresses". `DEVLOG.md` 09-07.
13. **Version `material_key`.** No version prefix, so a future change to
    `MATERIAL_FIELDS` silently reports every theme as changed for one week.
    Every material field is stored, so a migration can recompute.
    `DEVLOG.md` 09-07.
14. **Parameterise or validate the GDELT theme filter.** `V2Themes LIKE
    '%{theme}%'` is f-string interpolation of config values — not exploitable,
    but the Record enforces parameterised-only and an apostrophe breaks the
    query. `DEVLOG.md` 09-07.
15. **Cache `load_themes()`.** Uncached YAML reparse from 18 sites, ~17ms each,
    and `themes.py`'s helpers default to it. `DEVLOG.md` 09-07.
16. **`extended_history` is used ~4% of budget** — one call per run against 24
    available, and the one pre-fix call hit the bug it was fixed for. Decide
    whether the briefs should say when to look back, or whether the ladder plus
    a percentile genuinely answers the question. `DEVLOG.md` 09-07.

## Parked

- **Fold `data/nowcast_vintages.jsonl` into the Record.** The store accumulates
  under the 08-17 write-only decision and the Record is now the durable home for
  point-in-time values. Separate from the Record build on purpose: doing it there
  would have imported a parked decision (`DEVLOG.md` 09-07).

Real work, blocked on something external or awaiting a forcing function.


- **NEWS TRIAGE + CLUSTERING. Deferred 2026-08-09; forcing function is Product 1
  shipping.** One thread, four defects, all measured on the first 7-day run
  (`DEVLOG.md` 2026-08-09). Absorbs the former dedup-ground-truth and junk-row
  items.
    - **Ranking is inverted.** `has_primary` is a boolean FIRST key, fired on
      34/70 clusters (up from 17%), and all 34 were `ecb.europa.eu` —
      `federalreserve.gov` contributes zero GDELT articles. It tests containment,
      not composition, so one ECB page promotes a 23-filing blob. Fix: make it a
      RESERVED SLOT, not a sort key, then rank on `(n_credible_sources, size)`.
    - **`best_credibility` is a dead key** — 1.0 for all 70, because
      `tier_primary` and `tier_1` both weight 1.0. `CREDIBILITY_FLOOR` is inert
      for the same reason.
    - **The shortlist is cut twice** — `TOP_N=10` (`scoring.py`) vs
      `MAX_CLUSTERS=8` (`prompt.py`). They cannot share a constant: `prompt.py`
      runs in the paid process and importing `scoring.py` crosses the isolation
      boundary. Fix is one CUT, not one variable.
    - **The entity gate cannot fire on boilerplate.** 22/23 blob titles have no
      ORG/GPE/PERSON, and the gate only vetoes when BOTH sides have entities.
      Since `size` ranks, a false merge manufactures importance. Candidate entity
      sources all share one defect — `isdisjoint()` treats a ubiquitous entity as
      equally identifying as a rare one — so the generalising fix is a
      distinctiveness weighting (IDF over the batch), not a new source.
    - Do the ground-truth round here: bigger/cleaner sample INCLUDING the
      boilerplate family (the existing 2x200 sets are 16-17% entity-free but
      contain no filing templates, so they cannot see this bug); a
      multi-article-only metric slice; order-invariance as a fixture assertion
      locking the `(date,url)` tiebreak.
- **PRODUCT 2 — the shadow book. Forcing function is Product 1 shipping and
  running for a couple of months.** A market participant's scored prediction
  journal against a priced baseline. Do NOT build toward it while Product 1 is
  unfinished, and do NOT fork the repo — fork the consumer. SCHEMA CONSTRAINT:
  a position is a claim about the future, so this needs ONE explicitly-labelled
  forecast object on the otherwise read-only shared base — relaxed there or not
  at all. Known before starting: at a true Sharpe ~0.5 the book will never be
  statistically conclusive, so the product is the RECORD, not the call. **Full
  design: `docs/product-2-shadow-book.md`.** `DEVLOG.md` 2026-08-03.
- **Full-text retrieval, phase 3 — verifiable grounding.** Technically unblocked;
  parked on a design decision the user wants to discuss first. Sketch:
  `schema.py`'s `Evidence` gains an evidence KIND (numeric/title/body/tool) + a
  verbatim quote for body citations; hard checks for span-grounding and
  read-before-cite; plus an ablation check (delete the body — does the read
  change?).
- **CASE STUDY — structural vs semantic judgment controls (M6).** Awaiting a
  base rate: n=1 across two editions. The candidate fix is `Evidence.supports`,
  which is the SAME hot-path/migration decision as the full-text item above —
  decide the two together, never in two passes. `DEVLOG.md` 2026-09-18.
    - **"Ship the flag first, then count" was SUPERSEDED 2026-09-26.** Measured
      against the two editions, the proposed `impulse_opposes_citation` rule
      fires 3 times: once on the case it was designed for and twice on
      `inflation`, where whether it is right depended on M7's then-undecided
      level-vs-change question. It also presumes *rising means positive*, false
      for `UNRATE`/`ICSA`/`CCSA`/`IURSA` — the `invert` flag implicit and
      uniformly wrong. M7 has since landed, so the flag is now BUILDABLE and is
      listed under item 0's tier C. `DEVLOG.md` 2026-09-26.
- **Recut the PCE bands after BEA's 2026-09-30 annual revision**, which changes
  the portfolio-management, legal-services and software deflators back to 2021
  (~-0.1pp on core y/y). `PCEPI`/`PCEPILFE` are calibrated on the pre-revision
  vintage. Two published intervals also remain unobtained, both blocked by the
  publisher rather than by the method: the per-category CPI variance table (a
  core-CPI standard error should replace `CPILFESL`'s percentile deadband;
  bls.gov returns 403), and Michigan's minimum significant monthly change for the
  sentiment index (widely quoted as 4.8 points at 95%, on exactly the horizon
  `UMCSENT` renders, but absent from every primary release checked — so
  `UMCSENT`'s deadband is certainly tighter than the survey's true noise).
- **Vintage-aware fetch.** Backfill runs on latest-revision data for now.
  Expected to change once accountability claims depend on what was knowable
  *when*. Scope to `PAYEMS`/`GDPC1`/JOLTS — revisions are enormous there and at
  rounding level for `CPIAUCSL`/`UNRATE`. Bumps `SNAPSHOT_VERSION`.
  **DECIDED 2026-08-17: the vintage STORE keeps recording and NOTHING consumes
  it.** `record_vintage` is a collector, not a feature — dormant code loses
  nothing, a dormant collector loses data permanently, and Cleveland's daily path
  is unrecoverable once the publisher overwrites. So no reader, no ALFRED layer,
  no eval and no render field until Product 2 forces it; the file is reference
  material for that product's real-time baseline. Two follow-ons, neither
  urgent: add `nyfed_mct` and `shapiro_supply_demand` to `VINTAGE_SOURCES` (both
  re-estimated model output served current-vintage-only, so their history is
  regenerable in shape but not in fact — MCT is the inflation BREADTH anchor,
  which makes it the one worth having), and label backfilled level history
  explicitly latest-revision in the Record rather than letting it read as
  real-time. `nyfed_nowcast` needs the store least: its own workbook is one row
  per weekly vintage already.
- **Regime-robust change bands.** The per-measure bands pool one distribution
  across regimes, so a move is graded against a mixture rather than against the
  regime it occurred in. Investigate a regime-switching estimate (Markov-switching
  variance the candidate) in place of pooled percentiles. Forcing function is
  Product 1 shipping — the pooled bands are the interim, accepted with the
  limitation stated. Constraint fixed now: whatever replaces them must stay FIXED
  once written, or the words stop being comparable across editions, which is the
  same reason conditional-vol z-bands were refused. `DEVLOG.md` 2026-08-14.
- ~~**Assess whether CONDITIONAL volatility is the right z denominator.**~~
  **CLOSED 08-18 by retiring the measure**, which answers all three of its parts
  at once: the adaptive denominator, the ~19 instruments loading on two or three
  common factors (so a breadth COUNT was one factor with many manifestations),
  and the news-routing scoping of a theme's reaction signals. No
  market-reaction magnitude is emitted, `bucket_ranking` is gone, and prices
  reach the desk only as benchmarked levels. `compute_move_zscore` stays
  DORMANT in `market.py` for Product 2 — **do not re-wire it into `scoring.py`**;
  `.claude/rules/scoring.md` and `retrieval.md` carry the reasoning, `DEVLOG.md`
  2026-08-18 the full argument.
- **Measure the model-variance floor.** Run one theme repeatedly on identical
  evidence; the field-level disagreement rate is the threshold below which a
  cross-theme "conflict" isn't real. Deferred: the result would not change the
  setup, and every mitigation presupposes a working product.
- **A chat interface over the record.** Forcing function: a record with enough
  history to be worth asking. Needs no new pipeline. ONE constraint fixed now
  because it is cheap now and expensive later: **it retrieves and cites, it does
  not judge.** `docs/product-1-landscape-monitor.md` §7.
- `gdelt.py`'s `english_only` filter drops machine-translated articles, cutting
  non-US central-bank signal specifically. Revisit once there are real
  central-bank-tracking users to judge the cost against.
- No dedicated FX or bond/credit-market *retrieval bucket* — a currency-crisis or
  bond-stress story has no home in the news taxonomy. A retrieval-coverage gap,
  not an interpretation one: the financial-conditions THEME covers the economics.
- Survey-consensus data gap. No free source for *survey* actual-vs-expected.
  A nice-to-have feeding item 12 (nowcast-surprise), not a gap in the product —
  surprise does not define importance here.
- Hosted extraction (Firecrawl / Jina Reader) behind `article.py`'s
  `fetch_article` seam. Not needed: 76.2% extraction success with trafilatura
  alone. Revisit only if that degrades.

_Explicitly not planned_: reproducing the dedup scale/timing benchmark as
committed code — flaky, machine-dependent, a one-time decision; numbers stay in
`DEVLOG.md`. Validating the live GDELT DOC-API retry/cadence fix in isolation,
and alt-egress testing — both optional fallback-path checks now that BigQuery is
primary. **M2 as written** — widening `pp_rstar` to ±1.0 would put both
weeks of the 09-07 comparison in "around neutral", a regression; the real defect
was an undisclosed r\* revision (`DEVLOG.md` 2026-09-24). Audit E6, E8, E10 and
S7, all judged not worth their cost.
