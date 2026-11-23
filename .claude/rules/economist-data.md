---
paths:
  - "news/sources/fred.py"
  - "news/sources/published.py"
  - "news/config/**"
  - "news/processing/scoring.py"
  - "news/processing/join.py"
  - "news/processing/benchmarks.py"
  - "news/processing/levels.py"
---

# Product 1 — economic data mechanics

Loads when touching the data layer or config. The governing *philosophy* stays in
root `CLAUDE.md`, in full in `docs/product-1-landscape-monitor.md` §1. Items
below were measured or sourced on 2026-08-03 and 2026-08-06 — see `DEVLOG.md`.

- **LEVELS, NOT JUST CHANGES.** A level says where something *is*; a change says
  how it moved. The pipeline measured changes almost exclusively — `release_stats`
  computes `latest_value`/`change`/`yoy` and `_evidence_block` renders only a
  FRESH/stale tag and a date, so the inflation desk was never shown the inflation
  rate. Every measure needs its current value, where it sits historically, and
  how long it has been there.
- **EVERY LEVEL NEEDS A BENCHMARK — economic reference first, percentile only as
  fallback.** Use the 2% target, a published r\*, CFNAI's and NFCI's constructed
  zeros, TCU's published long-run average, V/U's 1.0 balance point. 2% is a *target*, not the
  40th percentile of anything. Where no reference exists, a percentile is the
  fallback and **the window must be stated**: full history carries the Great
  Inflation, and any recent window is dominated by the ZLB era, which distorts
  rate percentiles badly.
- **FOUR ONE-WAY DOORS**: the **theme set**, each measure's **window**, each
  measure's **benchmark**, and the **controlled vocabulary**. Changing any of
  them retrospectively breaks the comparability that is the only reason to have
  them. Fix and version each before the first real run.
- **THE BENCHMARK CACHE: FETCH DEEP, STORE SHALLOW.** A percentile since 1971
  needs history since 1971 to compute, and the snapshot must not carry it. Deep
  history is fetched, used and **discarded** — never serialised into the snapshot
  — and only the resulting statistic is cached, stamped `BENCHMARK_VERSION`.
  Recompute infrequently: benchmark statistics are near-static, and that
  stability is a feature, not staleness. A benchmark that shifted every run
  would make this week's "elevated" incomparable with last week's, which is the
  one-way-door rule above restated as an implementation constraint.
  **This governs the BENCHMARK path, not the retained snapshot window.** The
  target is multi-decade DAILY history for a percentile — thousands of rows per
  series. The snapshot separately retains a per-frequency window sized in
  OBSERVATIONS (`fred.HISTORY_WINDOW_DAYS`), which reaches 10 years for the
  quarterly series and is ~40 rows, not thousands. Those two are different
  mechanisms answering different questions: the benchmark is fixed in config and
  hands the desk a positional WORD, while `extended_history` is the desk's OWN
  runtime call returning raw statistics and no vocabulary. Cross them and the
  coverage used to be exactly inverted — eleven measures (`PAYEMS`, `CPIAUCSL`,
  `GDPNOW`, `SAHMREALTIME`, `NEWORDER`, `BOPGIMP`, `MICH`, `UNEMPLOY`,
  `CPILFESL`, `MEDCPIM158SFRBCLE`, `CORESTICKM159SFRBATL`) had NEITHER, which is
  CONTESTED-IS-NOT-ABSENT below with no way for the desk to answer it.
- **THREE WINDOWS, never one constant.** News crawl (BigQuery cost and coverage),
  print freshness (the run interval), and event co-occurrence (~3 days, market
  mechanics) are unrelated questions. `DAYS_BACK` once answered all three, which
  made abstention behaviour depend silently on a cost decision. The event window
  must **not** track the run interval: at seven days every release in the week
  attaches to every move, and co-occurrence becomes noise.
- **CONSUME, DON'T BUILD.** If a maintained published tool exists, use it and
  name it. If not, put the raw components in front of the agent — an agent reads
  six series every run, so the composite index a human analyst needs is the one
  thing this design does not. Build only what must be comparable over time
  (diffusion), then freeze it. **Test: spreadsheet in ten minutes = assembly,
  compute it; needs estimation or a model choice = building, consume or skip.**
- **Revisions are huge for PAYEMS/GDPC1 and negligible for CPI/UNRATE.** Since
  2024: 26 of 30 payroll months revised >50k, largest **1,246k**, with the 2024
  months each cut 570-756k; GDP quarters revised up to **+368bn**. CPI's largest
  was 0.2 index points. So a vintage layer is NOT an all-or-nothing decision —
  scope it to payrolls/GDP (and the JOLTS family) first. Every series in
  `fred_series.yaml` has ALFRED vintages; coverage is not the constraint.
- **Vintage COUNT is not revision risk.** `DGS2` shows 5,081 vintages — ~one per
  business day, because daily series get a new vintage when data is *appended*,
  not revised. Reading that as "heavily revised" sends the work the wrong way.
- **Seasonal-adjustment factors are re-estimated annually**, so past values move
  even when the underlying collection didn't. Compounds with vintages.
- **The present is never observed.** GDP lands ~1 month after the quarter and is
  revised twice; payrolls a week; CPI two weeks. "What is the economy doing now"
  is always an inference — the formal name is **nowcasting**, and it is a solved
  literature with public reference implementations. `GDPNOW` is one.
- **Mixed frequency = a ragged edge.** Weekly (`ICSA`/`WEI`/`NFCI`), monthly,
  and quarterly (`GDPC1`/ECI/SLOOS) series in one snapshot under one `as_of`
  need an explicit alignment decision. Deciding it implicitly yields a snapshot
  nobody can reason about.
- **Never a conditional-volatility band.** Volatility estimated off a decaying
  window is regime-varying, so such a band makes "moderate" mean different
  absolute magnitudes in calm and turbulent periods — the opposite of the
  cross-period comparability the vocabulary exists for. The POSITION word maps to benchmark distance; the MAGNITUDE word maps to
  |change| in the measure's own units. **Do not re-point magnitude at benchmark
  distance**: `prompt.py` already renders benchmark and signed distance beside
  every level, so the desk can already tell a fall from 2.4% from one from 5.4%.
  Encoding that in a lookup table takes a judgment away from `importance`, whose
  ingredients are supposed to be numbers rather than a formula. Argued and
  rejected — see DEVLOG 2026-08-13.
- **BREADTH IS CONSUMED, NOT COMPUTED.** Do not add a `levels.diffusion()`
  helper. A diffusion index needs a frozen component set, and making that
  somebody else's problem is the point — publishers already do it, on every axis
  this project needs: `CFNAIDIFF` (net share of 85 activity components),
  `SMS00000000000000022` (BLS, share of the 50 states and DC adding jobs),
  `DIFFONE`/`DIFFSIX` (Fed, industrial production), and the NY Fed's MCT
  common-vs-sector-specific split for inflation. Rolling our own would also have
  to pick a partition: `IPMAN`/`IPMINE`/`IPUTIL` is the INDUSTRY cut while
  `IPBUSEQ`/`IPCONGD` is the MARKET-GROUP one — two cuts of the same total, so a
  diffusion over all five double-counts and either alone gives three components.
  **THE RULE APPLIES INSIDE A PARSER TOO, and that is where it was broken.**
  `parse_nyfed_mct` summed the publisher's six split columns into a
  `common_total` and a `sector_specific_total` — the one number the NY Fed
  declines to form — and rendered them beside a denominator, which the desk (and
  the author, one page after writing the docstring forbidding it) duly divided.
  Aggregating across components is computing breadth. **Render what the
  publisher published, per component, unaggregated, at several dates**, and let
  the desk compare. See DEVLOG 2026-09-26.
- **A DIFFUSION INDEX'S BALANCE POINT IS OFTEN NOT ITS BENCHMARK.** 50 is
  definitional on a 0-100 diffusion, but the BLS employment diffusion sits ABOVE
  50 in 85% of months (median 86.3, measured 1991-2026) because most industries
  add jobs in most months of an expansion — so `kind: neutral, value 50` would
  print "far above balance" nearly every week, a word that never varies. It takes
  a percentile, with the balance point stated in `source` as context. Check the
  distribution before assuming a definitional midpoint discriminates; `DIFFSIX`,
  centred at 55, would be fine. Opposite call to `SAHMREALTIME`, where the bright
  line IS the information and gradations would blur it.
- **NO SURPRISE MEASURE IS EMITTED AT ALL.** Even a perfect one answers "did
  this differ from consensus" — a question about the consensus, not the economy —
  while importance here is level, persistence and breadth. The standardised-move
  proxy was also second-best on its own terms: the standard is high-frequency
  identification (30-minute windows around FOMC on rate futures), and daily
  close-to-close cannot isolate an announcement. Retired from the pipeline
  2026-08-18; see `.claude/rules/scoring.md`. Should surprise ever be wanted —
  scheduled releases only — **nowcast-surprise** (actual minus GDPNow or the
  Cleveland Fed's daily CPI/PCE nowcast) is direct and needs no price reaction.
- **FRED's OECD-mirrored international series are stale** while still listed
  active (euro-area HICP ends 2023, China CPI 2025). Check `observation_end` on
  anything international; source global data from the ECB and national
  statistics offices directly.
- **Verify every FRED series id before wiring it.** Ids get renamed and
  discontinued. `SAHMREALTIME`/`SAHMCURRENT` already exist — do not reimplement
  the Sahm rule. **Do not fit a recession probit either**: the NY Fed and
  Cleveland Fed publish yield-curve recession probabilities, a fitted object
  would need freezing to stay comparable, and a recession probability is a
  *forecast* — report a published model's output, never form our own.
- **Not everything worth having is on FRED.** Verified live 2026-08-07 and wired
  in `sources/published.py`:
    - **NY Fed Staff Nowcast** — `.xlsx`, every Friday. Its report carries
      per-release attribution, so attribution is CONSUMED, not built.
    - **HLW r\*** — quarterly `.xlsx` under `.../williams/data/`, in `current` and
      `real_time` variants. Lubik-Matthes (Richmond) disagrees by meaningful
      amounts: **pick one and name it in the render.**
    - **Cleveland recession probability** — clean CSV to 1960, with the model's
      forecast in a SEPARATE column from realised output. Keep them separate.
    - **Cleveland inflation nowcast** — a 7.5MB FusionCharts JSON, not a data
      export. Carries the realised "Actual" values alongside the nowcasts, which
      is what nowcast-surprise needs. The period lives in `chart.subcaption`, not
      in the row labels.
    - **SF Fed Shapiro** — take the `.xlsx`; the chart CSVs cover only 5 years,
      too short for a percentile benchmark.
    - **NY Fed MCT** — the chart's own `.csv`, full history from 1960 in ~70KB,
      splitting trend inflation into a COMMON component and SECTOR-SPECIFIC ones.
      That split is the inflation breadth DECOMPOSITION, read beside the
      median/trimmed measures, which are the primary test (hard data first;
      DEVLOG 2026-11-18). Its four identically-named
      `MCT` columns are `[lower68, POINT, upper68, DECOMPOSED TOTAL]`, verified
      against the publisher's own prose ("2.8 percent... band is (2.4, 3.2)")
      rather than guessed. `point - MCT[4th]` takes exactly two values across
      all 799 rows, 1.82 and 1.83, sd 0.004119 against the 0.004082 predicted by
      rounding two 2dp numbers -- so `trend = 1.8278 + sum(sector contributions)`
      holds EXACTLY and the observed spread is display rounding alone.
      **WHAT THAT CONSTANT MEANS IS NOT ESTABLISHED**: not the sample mean
      (3.2787), the median (2.51), the first observation (1.51), or mean headline
      or core PCE (3.2878 / 3.2350), and neither component is zero-mean, so not a
      demeaning either. It is therefore a TRIPWIRE AND NOTHING ELSE -- the four
      MCT columns are indexed by position, and the identity is what fails loudly
      if the publisher reorders them. `baseline` and `decomposed_total` are
      parsed for that assertion and **never rendered**: a denominator nobody can
      interpret is one a desk should not divide by, and the share it invites is
      unbounded (common/excess runs -2100% to +1700% over the sample, with 228
      months where the excess is negative).
      **THE LEVEL SHARE IS NOT IDENTIFIED; THE PATH IS.** The components carry an
      unknown part of the constant, so how much of the headline is common is not
      a question this file answers — how the common contributions have MOVED is.
      The desk gets the publisher's per-sector numbers at a fixed 6/12/24-month
      ladder, which is also this estimate's only reference frame, a contribution
      having no benchmark level the way a yield does. NOT the GitHub mirror,
      which is MATLAB source last pushed 2024-02.
  DEFERRED, failed verification: **Hutchins FIM** — Brookings date-stamps the CSV
  path and filename quarterly, and the GitHub route is dead. No stable route that
  is not HTML scraping. DROPPED: the **NY Fed recession probability** — legacy
  `.xls` needing a second Excel parser, and the same model family as Cleveland's.
- **THE FISCAL IMPULSE IS STILL DEFERRED, AND FRED CANNOT CLOSE IT.** The measure
  economists use is the change in the CYCLICALLY ADJUSTED PRIMARY BALANCE, and it
  is not on FRED: `cyclically adjusted primary balance` returns zero series, and
  the only "high employment budget surplus" series ends in 1968. CBO publishes it
  inside annual *Budget and Economic Outlook* workbooks; IMF/OECD structural
  balances sit behind their own APIs. What IS available is BEA's contribution of
  government purchases to real GDP growth (`A822`/`A823`/`A829RY2Q224SBEA`) —
  quarterly, in percentage points, an ACCOUNTING decomposition that asserts no
  multiplier. It covers the PURCHASES leg only: transfers and taxes reach demand
  through household income and are absent, which is exactly why the FIM exists.
  So it grounds a partial read and the theme still abstains on the total. Do NOT
  substitute the headline deficit — it is heavily cyclical, so a wide deficit in
  a downturn is mostly automatic stabilisers rather than a policy choice.
- **GROSS versus NET customs duties is not a detail.** MTS **table 9** reports
  duties NET of refunds and went NEGATIVE in May/June 2026 (−$0.04bn, −$25.6bn)
  after the Supreme Court voided the IEEPA tariffs and CBP began refunding. Gross
  receipts never moved (~$22-24bn/month). **The effective tariff rate uses table
  4's `current_month_gross_rcpt_amt`** — a refund repays duties collected in an
  earlier period, so charging it against this month's imports is a timing error.
  Refunds are real and large ($81.3bn FYTD) but belong to FISCAL impulse.
- **Take BOTH GDP nowcasts, but NOT both recession probabilities.** GDPNow uses
  bridge equations onto subcomponents and the NY Fed a dynamic factor model, so
  their agreement is informative. The NY Fed and Cleveland recession models are
  both yield-curve probits on the same term spread, so their agreement is close
  to mechanical. Independence is what makes triangulation pay; check for it
  before adding a second source of anything.
- **A published source is not wired until its url and format are verified**, and
  a source that needs HTML scraping is dropped or deferred, not worked around.
  Anything failing verification, requiring a key or account, constraining cadence,
  or requiring attribution is a decision for the user, never a default. **A theme
  whose anchor is deferred still runs and says so** — that is what "too thin to
  tell" exists for.
- **`latest_value` IS NOT THE LEVEL.** CPIAUCSL's is an INDEX (332.6); the level
  with a benchmark is the YoY rate (3.5%), and comparing 332.6 to a 2% target
  computes fine and is absurd. Every measure states `level_from` as a dotted path
  (`yoy.pct`, `changes.1y.abs`, `latest_value`) in `benchmarks.yaml`. Same for
  `change_from`: a yield going 4.18 -> 4.20 moved 2bp, not 0.48%.
- **A NOMINAL YIELD HAS NO BENCHMARK.** It decomposes into (r\* + expected
  inflation) + term premium and every term is regime-varying, so a percentile
  over any window prices the REGIME MIXTURE, not the economy — a 25y window is
  mostly the ZLB era. `DGS2/5/10/30` therefore take `kind: none` and point at the
  three relational measures that do have benchmarks: **`T10Y2Y`** (slope; zero is
  definitional, so `neutral` and no window to argue about), **`THREEFYTP10`**
  (Kim-Wright term premium — model output, and ACM differs materially, so the
  source names which), and **`REAL_RATE_2Y`** vs r\*.
- **THE 2% GOAL IS DEFINED ON PCE**, so only `PCEPI`/`PCEPILFE` carry a benchmark
  at all — `kind: target`, and the only rows allowed the word "target". Every
  CPI-based measure (CPI, core CPI, the breakevens) takes **`kind: none`**:
  judging them against 2% is biased in a knowable direction, since when the Fed
  hits its goal exactly CPI does not print 2%. Do NOT correct for the wedge — it
  is real (shelter is ~a third of CPI against ~a sixth of PCE) but has been both
  positive and negative, so a frozen translation is wrong too. A breakeven is
  also inflation COMPENSATION, not expectation: it pays for inflation risk and
  TIPS illiquidity, so equality with 2% is not the success case.
- **CONTESTED IS NOT ABSENT — carry the RANGE and name whose it is.** Declining a
  benchmark does not leave the desk neutral; it leaves it with whatever it has
  memorised. `PAYEMS` is the case: breakeven job growth fell from above 150k in
  2024 to a 15-87k range for 2026, so a 2024-era prior misreads every print. Note
  that BLS's ±122k interval is wider than that whole range, which is itself the
  finding — one month usually cannot place payrolls against breakeven at all.
- **A WAGE BENCHMARK IS THE PRICE TARGET PLUS TREND PRODUCTIVITY, and CBO
  publishes the productivity leg** (1.4%/yr, 2024-2034) — the same source whose
  `GDPPOT` already benchmarks `GDPC1`, so this is consuming, not building.
  `ECIALLCIV` takes `kind: neutral` at 3.4%, **not `target`**: the FOMC targets
  prices and does not target wages. State the stable-labour-share assumption in
  `source` — it is what can make the benchmark wrong.
- **NO SINGLE SERIES HANDS OUT "ANCHORED".** A level cannot identify anchoring —
  expectations can sit above the goal and be perfectly anchored, or at it and
  reprice on every print. **`T5YIFR`** takes a percentile as *descriptive*
  positioning under `vocab_theme: inflation_compensation`; the conclusion belongs
  to a theme agent reading it beside `T5YIE`, `T10YIE`, realised inflation,
  surveys and wages. Encoding the conclusion in a word table lets one series
  settle a question that takes several.
- **A CAVEAT IN CONFIG DOES NOT STOP THE ARITHMETIC.** GDPNow was labelled
  `pct_yoy`, differenced against a YoY potential growth rate and given a
  confident state word, while its own `note` said not to quote the gap. **GDPNow
  is QUARTER-OVER-QUARTER ANNUALISED**; it takes `kind: none` and
  `level_units: pct_qoq_saar`, and `GDPC1` carries the realised-versus-potential
  comparison. When a comparison is invalid, remove it — do not annotate it.
- **A WORD TABLE MUST FIT WHAT THE LEVEL CAN SUPPORT.** The broad dollar and the
  30y mortgage rate both inherited `financial_conditions` and were reported as
  "tight" — a dollar index is neither tight nor loose, and a mortgage rate is a
  price, not a stance. They take `fx` and `mortgage`, deliberately descriptive
  (strong/weak, high/low). Same error as the DGS-to-`policy_stance` mapping.
- **`threshold` IS A FOURTH VALUE-CARRYING KIND.** Same arithmetic as
  `target`/`neutral`, different claim: a mathematical or definitional regime
  boundary that nobody chose and nothing was built around (zero on a curve
  slope). Crossing it is a fact about arithmetic — and inversion is **not** by
  itself a recession call.
- **RATES ARE STORED IN PERCENTAGE POINTS AND SPOKEN IN BASIS POINTS.** The `bp`
  family rescales inside `_change_words` — one rule, rather than a multiplier
  written into twenty config rows. `pp` (percentage points, for a level that is
  itself a rate) is deliberately distinct from `pct` (a percent change): "the
  dollar fell 1.66%" and "unemployment fell 0.20pp" are different claims, and the
  change line renders the unit because a bare `+47` is not a fact.
- **A SPREAD IS NARROW OR WIDE, NEVER LOOSE OR TIGHT.** The credit series take
  `credit_spread`, not `financial_conditions`. Two reasons: "loose" is a
  conclusion about conditions rather than a description of the measure, and
  **NFCI builds its reading partly FROM credit spreads** — so three spreads
  echoing NFCI's word manufactures breadth from one piece of evidence counted
  four times. Only a conditions COMPOSITE may say loose/tight.
- **A DISTANCE IS IN POINTS; `pct` IS A RELATIVE PERCENT CHANGE.** `by_distance`
  is keyed `pp`, and the family lookup uses the BENCHMARK's `units`, never
  `level_units` — UNRATE's level is a percent while its distance from u\* is in
  points, and a check written against `level_units` passed for years only
  because the two names happened to match. `pct_yoy`/`pct_mom` keep their names
  because they identify the level's nature; their edges are still points.
- **`REAL_RATE_2Y` HAS ITS OWN WIDER *DISTANCE* LADDER (`pp_rstar`).** Published
  r\* carries standard errors well over a point, so a ±0.25 at-band called a 30bp
  gap "restrictive" — a precision the benchmark does not have. Still the only
  per-measure POSITION ladder: u\* is contested but not on this scale. Per-THEME
  overrides remain refused; the measure's own uncertainty is the ground, not the
  desk reading it.
- **CHANGE BANDS ARE PER MEASURE, position ladders are still per unit family.**
  A family is a scale, not a concept, and one can hold several scales AND several
  horizons at once — which is unfalsifiable from the output, since the word stays
  plausible either way. The comparability the vocabulary exists for is **across
  time for one measure**, never across measures inside one edition. Families
  survive only as a named fallback, and `levels.py` prints every measure still
  reaching one, with its horizon.
- **THE DEADBAND AND THE LADDER ANSWER DIFFERENT QUESTIONS.** *Can we tell it
  moved?* is the publisher's own uncertainty where one exists — BLS states a 90%
  interval for the payroll and unemployment-rate changes, and publishes CPI
  variance tables annually. *Is it a big move?* is percentiles of that measure's
  own |change|. Conflating them puts several distinct words inside a band where
  the true change may be zero.
- **A CHANGE INSIDE THE PUBLISHED INTERVAL IS NOT A SMALL MOVE.** It gets its own
  word (`not distinguishable from zero`), never `flat`: flat is a FINDING, this
  is an ADMISSION, and merging them asserts a fact nobody has. Render the
  interval and its publisher beside the word — the desk uses these words verbatim,
  so an unexplained hedge reads as the pipeline's rather than the statistician's.
  Keep the SIGNED number: a point estimate is still information.
- **MATCH THE UNCERTAINTY TO THE HORIZON RENDERED.** BLS's payroll interval
  covers the ONE-month change and says nothing about a twelve-month one. A
  `levels.py` self-test pins `horizon == change_from`; without it the right
  number gets attached to the wrong comparison and nothing looks wrong.
- **CALIBRATE ON THE HORIZON ACTUALLY READ, AND EXCLUDE 2020-21.** Deadband =
  published uncertainty, else p10 of |change|, floored at half the reporting
  increment so a minimum observable move is never called flat. Edges = p50/p75/
  p90. The pandemic tail otherwise sets the top edge for every series that lived
  through it.
- **PERCENTILE WORDS SAY "HISTORICAL NORM", NOT "AVERAGE"**, and never "normal" —
  a percentile is a position in a distribution, not a mean, and "average" invites
  reading it as fair value. `inflation.at` is "around target", not "at target":
  the band is a ±0.3pp tolerance and the stronger word overstates it.
- **A DISTRIBUTIONAL BENCHMARK MAY NEVER FEED A VERDICT TABLE.** A word table
  makes one of two claims: a POSITION ("high by its own history") or a VERDICT
  about equilibrium ("around balance", "around full employment", "substantial
  spare capacity"). A rank supports the first exactly and **cannot support the
  second** — a level at the median of a decade of slack is still slack. The rule
  is stated over the KINDS, not as a blocklist: `benchmarks.KIND_REFERENCE` marks
  each kind `external` (target/neutral/published/threshold) or `distributional`
  (percentile/rolling), `vocabulary.yaml`'s `theme_claims` marks each table
  `verdict` or `position`, and `levels._run_selftest` refuses the cross. **Both
  sides are TOTAL** — an unclassified kind or table fails — which is what makes
  this preventive rather than a one-time cleanup. A blocklist naming `percentile`
  would have let the new `rolling` kind walk straight past it, and did, in
  drafting. `JTSQUR` and `LNS12300060` were printing "around balance" off a rank.
- **`kind: rolling` IS THE ANSWER TO A STRUCTURAL TREND, AND HP IS NOT.** A
  two-sided filter's trend at the LAST observation — the only one a weekly read
  consumes — is revised every month, which recreates an undisclosed benchmark
  revision on a monthly cadence, and λ is a free parameter reproducible only
  against a data vintage that itself revises. A trailing mean is one-sided,
  never revised, parameter-light and reproducible. It is `distributional`, so it
  licenses a position word and no verdict.
- **A PERCENTILE WINDOW MAY EXCLUDE YEARS, AND THE EXCLUSION IS PART OF THE
  CLAIM** — recorded on the cache, carried into `position_detail`, rendered.
  Without it the two halves of one row disagree about whether the pandemic
  counts, since the change bands have excluded 2020-21 since they were cut. The
  measured effect is small (−1.4 to +4.3 percentile points across the book), so
  apply it where it is part of a measure's definition rather than sweeping it
  across the config: it can flip a word for anything sitting near an edge.
- **A CATEGORY WITHOUT ITS DISTANCE IS MORE CERTAIN THAN THE NUMBER BEHIND IT.**
  `_band` computes where a level sits and DISCARDED the distance, so a desk got
  "very high" with no sign that 5bp would have made it "high" — inside that
  measure's own 10bp deadband, and the Record keys history on the word. Three of
  eighteen percentile measures were sitting at distance exactly ZERO from an edge
  when measured. Render the distance; add NO threshold and NO flag. Hysteresis is
  **forbidden**: it makes the word depend on the previous word, so a Record entry
  could no longer be reproduced from the data behind it, and `_position` would
  have to read prior state. The precedent is a credit rating plus a separate
  outlook, never a path-dependent rating.
- **A PUBLISHED BENCHMARK IS RESTATED, SO CARRY ITS PRIOR VINTAGE.** `--refresh`
  overwrites the cache wholesale, so the outgoing copy is the only record of the
  previous value: `carry_prior_vintages` reads before writing and `_position`
  sets `benchmark_revised`. 0.049 of a 0.119 widening in `REAL_RATE_2Y` was the
  HLW r* vintage advancing, with nothing saying so. Do NOT add a store for this
  — the Record holds no benchmark statistic and growing one is a migration.
- **THE LEVEL HALF AND THE CHANGE HALF OF A ROW MUST BE CALIBRATED THE SAME WAY.**
  Three separate findings turned out to be this one fault: a smoothed level with
  an unsmoothed change (`mean_3m` beside `changes.3m.abs`), change bands that
  exclude 2020-21 beside a percentile that cannot, and a level word flipping on a
  move inside its own change deadband. When adding or auditing a measure, read
  the two halves against each other — each was individually plausible.
- **`fred_series.yaml` AND `benchmarks.yaml` MUST HOLD THE SAME IDS**, asserted
  in `levels._run_selftest`. Nothing checked this, and it fails silently in BOTH
  directions: a series in the fetch config only is fetched every run, retained
  with history, and reaches no desk — no error, no warning, just an absence
  nobody can see.
- **ALIGN A DERIVED MEASURE'S LEGS, AND COMPARE MONTHS, NOT DATE STRINGS.**
  `compute_derived` took each leg's `latest_value` unconditionally and dated the
  result by the OLDEST, so V/U divided July vacancies by August unemployment and
  reported the mismatch as a fall — 1.0513 to 1.0341, where the aligned ratio had
  not moved at all. `align: reference_month` reads every leg for one month and
  **errors** if a leg lacks it; a missing value is an error, never a fallback.
  Compare `(year, month)`: customs duties arrive month-END and BOPGIMP
  month-START, so a string match calls an aligned pair ragged. This is only
  possible because the snapshot retains per-series history.
- **NO PER-SERIES DIRECTION FLAG, EVER.** A `direction: {higher: tighter}` field
  is the deleted `invert` flag wearing a new name. The word table already carries
  the sign; a second mechanism is what double-applied and called a slack labour
  market very tight. Rejected again on external review.
    - **CLOSED 2026-09-26, including the IMPLICIT spelling.** The proposal keeps
      returning as a *support check* on the impulse pair — "flag when the cited
      number moves against the claim" — which reads as needing no config because
      `direction` is already computed. It does need one: "against" presumes
      *rising ⇒ positive*, which is false for `UNRATE`, `ICSA`, `CCSA` and
      `IURSA`, so the rule carries a uniform sign table rather than a per-series
      one. That is worse, not better — nothing names it and nothing can correct
      it. And `BOPGIMP` has no right entry in any such table: rising imports
      subtract from GDP arithmetically and signal domestic demand economically.
      Measured on the two recorded editions the naive rule fires 3 times, once
      correctly. A support check is MODEL-ASSERTED or it does not exist; see
      `Evidence.supports`, parked. DEVLOG 2026-09-26.
- **`axis` IS RENDERED AND CHECKED.** Each LEVELS line carries `[axis: ...]`,
  stated as a fact about the measure (what it measures), not as a prohibition, so
  a retag now changes what the desk SEES as well as what passes review. It was a
  check only until 2026-11-17, when a retag changed what passed and nothing a
  desk cited. DEVLOG 2026-11-17.
- **EXPECTATIONS ARE `axis: neither`, NOT `inflation`.** A breakeven or a survey
  measures belief about prices, not prices, and the rule is that a measure grounds
  an axis only if it MEASURES it. Until v15 the header stated that rule and then
  listed breakevens and Michigan as `inflation`, so the `expectations` desk's
  impulse and the `inflation` desk's landed in one Record column describing two
  different objects — and moved OPPOSITE ways on 2026-09-07. The desk keeps
  `PCEPILFE`, `CPIAUCSL` and `ECIALLCIV`, so it can still ground a REALISED
  impulse, which is why no abstention instruction was added.
- **STATE WORDS SAY WHERE, THE DIRECTION LINE SAYS HOW IT MOVED.** `resolve_level`
  returns `state` AND `direction`/`magnitude`, rendered as separate lines, so a
  change word in a state table both duplicates the second line and can contradict
  it — unemployment can sit above u\* and be falling. `labour: above` once read
  "loosening"; it now reads "some slack". A `levels.py` self-test scans every word
  table for change words. `anchoring` is the one exemption, since its slots really
  are about drift. Likewise `growth: far_below` is "well below trend", NOT
  "contracting": growing more slowly than trend is not shrinking.
- **NOTHING HERE COMPUTES AN OUTPUT GAP, so do not use the words.** CFNAI's zero
  is trend GROWTH by construction and `GDPC1`'s benchmark is `GDPPOT` under
  `transform: yoy_growth`, i.e. potential GROWTH — both are growth-RATE
  comparisons. An output gap compares output to potential OUTPUT and no measure
  in this project does. The `growth` word table therefore says "trend", not
  "potential"; a brief once claimed CFNAI's level "is an output gap you can read
  directly" while `benchmarks.yaml` said otherwise two files away.
- **`change_from` names the horizon; `change_label` renders it. There is no
  third field.** A `change_window` key existed, was read by nothing, and
  disagreed with `change_from` on the CPI rows — the same two-mechanisms-for-one-
  fact error as the deleted `invert` flag.
- **`vocab_theme` lives on the MEASURE, never on the caller.** A first run let
  the caller pick, mapped the nominal DGS series to `policy_stance`, and reported
  a 10y at its 95th percentile as "very restrictive" -- a claim about the real
  rate versus r\*, unmakeable from a nominal yield. Measures whose level supports
  no theme-specific claim take `default`.
- **`PUBLISHED_SOURCES` is `published.py`'s security boundary**, mirroring
  `APPROVED_TOOL_NAMES`: literal URLs only, `_fetch` takes a registry KEY not a
  url, `__main__` asserts no interpolation hole. **Numbers only** -- free text is
  discarded, keeping this out of the untrusted-text path entirely. `.xlsx` reads
  `data_only=True` so no formula is evaluated.
- **A LITERAL URL PINS ONLY HOP 0.** A 302 sends the second request wherever the
  publisher's response says, so `requests`' automatic following would undo the
  registry. Redirects are followed MANUALLY and re-checked per hop against
  `registry_hosts()` -- **derived from `PUBLISHED_SOURCES`**, never a second list,
  and an EXACT host match so a new subdomain fails loudly. Same rule for hop 0:
  no privileged first request. Also `trust_env=False` (proxy env vars, `~/.netrc`
  credential attachment, `REQUESTS_CA_BUNDLE`) and a **wall-clock deadline**,
  because a read timeout resets per chunk and cannot bound a slow trickle.
- **`_safe_label` is where "numbers only" is ENFORCED rather than promised.** The
  Cleveland nowcast returns three remote-controlled strings (`chart.subcaption`,
  `chart._comment`, `dataset[].seriesname`); a docstring saying prose is
  discarded did not make it so. Charset strip + length cap + `sanitize`'s scan,
  and **a flagged label is DROPPED**. Note this INVERTS flag-never-drop, on
  purpose: an article body is the evidence, so dropping it hides a story, but a
  column heading is not -- dropping costs a label while every number survives.
  `period` goes further and must match `\d{4}-\d{1,2}`; it is structurally a
  date, so anything else is not a period. A self-test walks every parser's output
  and fails on any string that is neither a vetted label nor one of the file's
  own snake_case keys (`_` cannot survive `_safe_label`, so snake_case is proof
  of authorship).
- **XXE in a workbook is the PARSER's property, not ours** -- verified absent
  (openpyxl 3.1.5 + lxml, `defusedxml` NOT installed) and pinned by a self-test
  that builds a poisoned `sharedStrings.xml`, because a dependency bump could
  turn entity resolution back on invisibly. Same posture as `article.py`'s XXE
  regression check.
- **HLW's sheet has a TWO-LEVEL header** with four variable groups each carrying
  US/Canada/Euro Area, so `US` appears four times and position is meaningless --
  the first one is trend growth. Anchor on the row whose first cell is `Date` and
  require the country column inside the r\* group's span. Do NOT anchor on the
  text "natural rate": the sheet's own prose in A1 matches first.
- **Credit: level and change from the ICE OAS series, POSITION from `BAA10Y`.**
  FRED serves only a rolling ~3y of `BAMLH0A0HYM2`/`BAMLC0A0CM`, and three calm
  years have no tail -- the same 1.62% Baa spread sat at the 40th percentile of
  3y and the 7th of 25y on 2026-08-07, which are opposite readings. `BAA10Y` runs
  daily to 1986. Its price: not option-adjusted, lowest-tier IG. No long-history
  HY equivalent exists, so HY keeps 3y and says so.
- **VALIDATE THE PAYLOAD, NOT THE STATUS CODE.** `newyorkfed.org` returns **HTTP
  200 with `text/html`** for a path that does not exist, so a fetcher trusting the
  status code will happily store an error page as a data file. Check content type
  and magic bytes (`PK\x03\x04` for `.xlsx`, `\xd0\xcf\x11\xe0` for legacy `.xls`).
- **WATCH THE TRANSFORM.** `MEDCPIM158SFRBCLE` and `TRMMEANCPIM158SFRBCLE` are
  **1-month annualised rates**, not index levels. `release_stats` computes MoM/YoY
  off a level, so feeding a rate series into it yields silently meaningless
  numbers. They need a separate transform, not a new config row. Supercore is
  likewise not a subtraction of index levels — it needs CPI relative-importance
  weights, which are re-based annually.

- **`rate_stats` FOR A SERIES THAT IS ALREADY A RATE.** `release_stats` computes
  MoM/YoY *percent* changes off a level, so feeding it a rate reports the percent
  change of a percentage — "core inflation rose 12%" when the rate went 2.5 to
  2.8. `rate_stats` returns POINT changes over 1/3/6/12m plus `mean_3m`, and has
  no `pct` key at all. `MEDCPIM158SFRBCLE` is 1-month ANNUALISED and reads its
  `mean_3m`, not the print: a single month swings a full point on a rounding-level
  move in one component.
- **MIS-SCALING A FAMILY SILENTLY DESTROYS THE VOCABULARY.** Nine quantity series
  pooled a median |YoY| of 8.6% against `pct`'s 0.75% "substantial" edge, so ten
  measures all read "substantial" in one run and the word stopped discriminating;
  they took `pct_quantity`. That is the failure per-measure bands now prevent
  generally — but the remaining fallback families still carry it. Calibrate a
  measure before trusting its change word. `bp` was the largest case and is now
  retired: its edges were `pct`'s ×100, so for the RATES the median 12-month move
  sat at or above the "substantial" floor and a typical year read as an extreme
  one. Re-banding one snapshot moved 13 of 17 words, every one DOWN a rung.
- **CALIBRATE ON THE INSTRUMENT'S USABLE HISTORY, not on everything FRED serves.**
  TIPS-derived series (`DFII*`, `T5YIE`, `T10YIE`, `T5YIFR`) start in **2010**:
  the liquidity premium reached ~100bp in the instrument's early years and ~350bp
  in 2008-09, when breakevens collapsed below 1% while survey expectations were
  unchanged — moves in the TIPS market, not in expectations. The percentiles were
  robust to it anyway (`T5YIFR` p90 54 → 53bp), so justify a window on instrument
  quality, never on how much it moves the answer.
- **A DEADBAND CAN BE AN ECONOMIC QUANTITY, and where one exists it beats the
  percentile.** `DFF` takes **half a policy increment (12.5bp)**, not its measured
  p10 of 4bp: policy moves in 25bp steps, so a smaller 12-month change means
  policy did not move and the rest is technical drift in the effective rate. Same
  precedence as a published confidence interval — the distribution is the
  fallback, not the first answer.
- **A SERIES WHOSE HISTORY IS REVISABLE CANNOT BE FROZEN AGAINST.**
  `THREEFYTP10` is a Fed staff research product, "subject to delay, revision, or
  methodological changes without advance notice" — so its band describes the
  current vintage. `MORTGAGE30US` changed basis on 2022-11-17 (lender survey →
  submitted applications); Freddie targets continuity so the window spans the
  break, but the break sits inside it. State both in config rather than assuming
  a series' past is fixed. PCE is the sharpest case: BEA's 2026-09-30 annual
  revision changes three deflators back to 2021 (~-0.1pp on core y/y), so bands
  cut before it are known-stale on a KNOWN date. Calibrate anyway and record the
  recut — waiting leaves the family on a ladder already measured to be wrong.
- **A PUBLISHED INTERVAL COVERS THE ERROR IT MEASURES, AND NO OTHER.** BLS's
  0.03 standard error on the 1-month CPI percent change is SAMPLING error in the
  price sample. The series consumed is seasonally ADJUSTED, and adjustment adds
  uncertainty the figure excludes, so the published number is a FLOOR on the true
  interval. Say which error a `sampling_ci_*` block covers; a reader otherwise
  reads it as total uncertainty.
- **A PUBLISHER MAY PUBLISH THE FIGURE AND STILL NOT SUPPLY IT.** BLS's variance
  tables cover every expenditure category, so a core-CPI standard error exists,
  but bls.gov returns 403 to the fetcher. Falling back to a percentile is right;
  inferring the value from the all-items one is not. Record what should replace
  it, in config beside the fallback, and check the fallback is not the LOOSER of
  the two — `CPILFESL`'s p10 of 0.084 exceeds the all-items 0.06, so nothing is
  under-hedged meanwhile.
- **TWO RATES OVER DIFFERENT WINDOWS ARE LABELLED, NEVER RECONCILED.** A level
  that is a 12-month rate beside a 1-month change makes the direction word read
  as a move in the level (`3.67% YoY / falling slight`). Annualising the shorter
  one was REJECTED: it turns one noisy print into a headline-looking rate the
  pipeline invented, sitting in the citation path beside measured numbers.
  `RATE_UNIT_WINDOWS` derives the flag from the two units, so no per-measure
  caveat has to be written or remembered. Keep it NARROW — a quantity level with
  a rate change ("7.2m openings, down 8% YoY") is not this shape.
- **ASK WHICH PUBLISHER, NOT WHICH FAMILY — one release can state an interval on
  one series and none on its neighbour.** Census gives housing STARTS a 90% CI on
  the year-earlier percent change and gives building PERMITS none, in the same
  PDF: permits are a cut-off canvass of permit-issuing places, not a sample.
  Weekly claims are administrative counts, so they have no sampling error either
  — they are revised instead. CPS and JOLTS both publish intervals for the
  MONTHLY change, which may NOT be attached to a row rendering the 12-month one.
- **WHEN THE PUBLISHED INTERVAL EXCEEDS THE MEDIAN MOVE, CUT THE LADDER
  CONDITIONALLY** — on |change| GIVEN it clears the deadband. `HOUST`'s interval
  is 13.9 against a median year-over-year move of 9.2, so unconditional p50/p75
  would leave `slight` unreachable and `modest` half-dead. That 65.9% of readings
  land inside the publisher's own interval is the FINDING, not a defect to hide.
- **A LADDER FITTED TO ONE MEMBER UNDERSTATES THE REST.** `pct_mom` topped out at
  0.35 while headline CPI's p90 is 0.51 and its MEDIAN monthly print is 0.225 —
  so the typical month read `moderate`. Headline and core are not one scale
  either: food and energy give headline CPI half again core PCE's monthly range.
  Same failure as `bp`, and it is only visible after measuring.
- **`_unit_family`'s exact-match tuple means "do not substring-match me", NOT
  "I have a ladder".** It falls through to `if "pct" in u`, so any family whose
  name contains `pct` and is missing from the tuple is silently rebanded as a
  relative percent change. `pct_qoq_saar` is in the tuple with no ladder at all.
- **A NOMINAL-DOLLAR LEVEL HAS NO USABLE PERCENTILE.** `NEWORDER` and `BOPGIMP`
  drift up with prices, so their own history reads "very high" every month in any
  inflationary period — measuring cumulative inflation, not order strength. Both
  take `kind: none` and point at the YoY change. Unit-count series (`PERMIT`,
  `HOUST`, `TOTALSA`) are real quantities and keep their percentiles.
- **CHECK FRED'S UNITS, NOT THE FAMILY THAT SOUNDS RIGHT.** `ICSA`/`CCSA` are
  served as a raw count of PERSONS ("Number"), not thousands, so `count_k` would
  render 199,000 as `199,000k`. JOLTS, `UNEMPLOY`, `PERMIT` and `HOUST` really
  are in thousands. Treasury reports customs duties in DOLLARS while `BOPGIMP` is
  in MILLIONS — `parse_treasury_customs_duties` converts, or the effective tariff
  rate would be off by 1e6 and read as zero rather than as an error.
- **A CHANGE WORD THAT NEVER VARIES IS WORSE THAN NO CHANGE LINE.** `ECIALLCIV`
  and `GDPC1` carry no `change_from`: the level already IS the growth rate, and
  the only available alternative (the QoQ index change) runs 0.8-1.0% virtually
  every quarter, so the magnitude word would read "substantial" forever.
- **CHECK WHETHER THE LEVEL IS ITSELF A CHANGE BEFORE GIVING IT A CHANGE LINE.**
  SLOOS asks how standards changed "over the past three months" and the regional
  surveys ask against "a month ago", so all four levels are diffusions of CHANGES
  and a change line is a second difference. The **SLOOS pair therefore carries
  none**: net tightening falling from +20 to +5 is still tightening, but "falling"
  beside a positive state reads as easing, and direction words are shared
  globally so there is no wording fix. A `note` telling the desk to read
  successive readings CUMULATIVELY replaces it. **Empire and Philly keep theirs**
  — reading those indices as an activity level is the entrenched convention and
  the state word beside them is about activity, so "falling" carries no second
  meaning. The distinction is conventional, not statistical; do not generalise
  either way.
- **A `note` ON A VALUE BENCHMARK MUST REACH TWO CONSUMERS, and did neither.**
  `benchmarks.py` copies `note` only from inside the `benchmark:` block, and
  `levels.py` carried it into `position_detail` only on the `percentile` and
  `none` branches — so a note on a `target`/`neutral`/`published`/`threshold` row
  was config nothing read. Third instance of this class after `also_changes` and
  the deleted `change_window`: config written in good faith that reaches no
  consumer, invisible because the output stays plausible. **When adding a config
  field, trace it to the render before trusting it.**
- **DIFFUSION SURVEYS PUBLISH NO INTERVAL, so the deadband is p10 and says so.**
  Philly runs ~250 respondents and Empire ~200, so sampling noise on the index
  plausibly exceeds the p10 deadband of 1.1 points. Estimating an interval would
  be BUILDING; if either bank publishes a standard error it should replace the
  percentile, the way BLS's does for `PAYEMS`.
- **A WIDELY-QUOTED INTERVAL IS NOT A PUBLISHED ONE.** Michigan's "4.8 points at
  95%" for the sentiment index is quoted everywhere and appears in no primary
  release checked; the current data book states an interval for a PERCENTAGE
  response only. An `uncertainty` block asserts the publisher's own number and
  drives an abstention word, so a secondhand figure there is worse than none.
  Percentile deadband, gap recorded, retry in TODO.
- **A SERIES ID IS NOT A DESCRIPTION — READ THE GRANULARITY OFF THE DATA.**
  `SMS00000000000000022` was documented as ~250 CES industries and counts the 50
  states and DC. The STEP SIZE settles it: 0.98 = 100/102, so 51 units. For a
  count-of-signs series the smallest step is also the deadband, since one unit
  flipping is the minimum observable move.
- **A DAILY SERIES READ AT A LONG HORIZON NEEDS AN OVERLAP CHECK.** `DTWEXBGS`'s
  4,404 daily readings of a 365-day change are not 4,404 draws. Compare against
  month-end and quarter-end subsamples: if the edges hold (they did, to ~0.3pp),
  the overlap inflates n without moving the shape and the daily percentiles
  describe the rendered quantity honestly.
- **DO NOT SPLICE A DISCONTINUED PREDECESSOR TO LENGTHEN A WINDOW.** `DTWEXB`
  would take the dollar back to 1995, with a different composition. Chaining two
  indices to manufacture history is BUILDING one; state the shorter window.
- **`SAHMREALTIME` takes `kind: none` deliberately.** A `pp` ladder puts the "at"
  band within ±0.25 of the 0.50 trigger, so a clearly triggered 0.70 would read
  "at the trigger". A bright-line rule needs no five gradations, and a state word
  here would edge toward a recession CALL, which is a forecast.
- **The Treasury fiscal-data API is the one non-Fed host in `PUBLISHED_SOURCES`.**
  Its query string is part of the LITERAL url — filters, fields, sort and page
  size all pinned — because `_fetch` takes a registry key and `__main__` fails on
  an interpolation hole. So there is no runtime paging and no runtime date
  filter: request a fixed window and filter in the parser. The parser also
  re-checks `classification_desc` rather than trusting a remote filter to have
  applied.
