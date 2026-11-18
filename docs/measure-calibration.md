# How the measure numbers were built

**Version 4 · 2026-11-17** · `vocabulary.yaml` v12 · `benchmarks.yaml` v15 ·
`derived_measures.yaml` v7

`benchmarks.yaml` moved 14 → 15 on 2026-09-26 **without bumping this file**: that
edit changed four `axis` tags and the header rule behind them, and `axis` governs
which impulse a measure may ground, not how any level, band or window is built.
No number in this document is affected.

Bump the version and the date whenever a band edge, a benchmark or a window
changes here. The DEVLOG carries the reasoning and the measurements; this file
carries only the method, so it stays readable.

---

## 1. What a measure row is made of

Every measure renders up to four things, from two config files:

| Part | Question | Config | Example |
|---|---|---|---|
| **level** | where is it? | `benchmarks.yaml` `level_from` | `2.47%` |
| **position** | high or low *relative to what*? | `benchmarks.yaml` `benchmark` | `above target` |
| **change** | how did it move? | `benchmarks.yaml` `change_from` | `+0.22, m/m` |
| **word** | how big was that move? | `vocabulary.yaml` `measures` | `rising modest` |

Position and word are both **computed, never chosen by the model** — the prompt
tells the desk to use them verbatim so editions stay comparable.

## 2. Where the levels come from

Four retrieval legs, all consumed and attributed, none re-fitted:

- **FRED** — hard data and rates (`sources/fred.py`).
- **yfinance** — market instruments (`sources/market.py`).
- **Central-bank RSS** — policy communication.
- **Published estimates** — `sources/published.py`: nowcasts, r\*, recession
  probabilities, the supply/demand decomposition, customs duties. Somebody
  else's model output, cited as a fact about that model.

Plus **derived measures** (`derived_measures.yaml`) — arithmetic over series we
already hold, where nobody publishes the combination: V/U, the effective tariff
rate, real rates, the soft–hard gap. Component sets are frozen and versioned.

Three transform shapes decide which horizons exist at all:

| Shape | Measures | Horizons available |
|---|---|---|
| `release_stats` | 31 | period-over-period, YoY |
| `ladder` (daily) | 23 | 1d, 1w, **1m**, **1y**, ytd |
| `rate_stats` | 7 | 1m, 3m, 6m, 12m, `mean_3m` |

## 3. Benchmarks — economic reference first

Order of preference, and `percentile` is a fallback rather than a default:

1. **`target`** — a policy commitment (2% on PCE). `source` names whose.
2. **`neutral`** — a midpoint the series was *built* around (NFCI's zero).
3. **`threshold`** — a definitional boundary (zero on a curve slope). Nobody
   chose it, so crossing it is arithmetic, not a judgment.
4. **`published`** — somebody's estimate (u\*, potential growth). Named in output.
5. **`percentile`** — `window_years` required, and always stated in the output.
6. **`none`** — none survives a regime change. Says what to read instead.

**`SAHMREALTIME` stays `none`, and the reason is worth recording (v13,
2026-09-04).** It was briefly moved to `threshold` at 0.50 so the desk would stop
supplying that constant from memory, then reverted: a `pp` distance ladder places
the at-band within ±0.25 of the trigger, so a Sahm gap of 0.55 — which has
TRIGGERED the rule — renders "around its benchmark". A bright line needs no five
gradations. The constant reaches the desk through the benchmark's `note`, which
`prompt.py` renders verbatim; the eval now harvests numbers out of that note, so
quoting 0.50 is grounded without giving the measure a ladder it cannot support.

**A value benchmark must declare its own `units`.** The distance ladder is keyed
on the BENCHMARK's units, never `level_units` — `UNRATE` is `pct` at the level
and `pp` at the distance. Omitting it used to fall through to `index`'s ladder
silently; it now refuses to place the measure and says why.

**Roughly half the measures carry `none`, and that is the honest answer.** CPI
gets no target because the 2% goal is defined on PCE and the wedge is not
constant. A nominal yield gets none because no level survives a regime change.

## 4. Change bands — the calibration method

Two separate questions, deliberately never one ladder.

### 4a. The deadband — *can we tell it moved?*

In priority order:

1. **The publisher's own interval**, if one is published **on the horizon the
   row actually renders**. This drives a distinct word, `not distinguishable
   from zero` — an *admission*, kept apart from `flat`, which is a *finding*.
2. Otherwise **p10 of |change|**, which keeps `flat` about a 10% outcome,
3. **floored at half the reporting increment**, so a minimum observable move is
   never called flat.

Only three measures carry a published interval, and the constraint is horizon
matching, not availability:

| Measure | Interval | Publisher |
|---|---|---|
| `PAYEMS` | ±122k on the monthly change | BLS, 90% |
| `CPIAUCSL` | ±0.06 on the 1-month percent change | BLS, 95% (2 × 0.03 SE) |
| `HOUST` | ±13.9% on the year-earlier percent change | Census, 90% |

CPS (±425,000) and JOLTS publish intervals for the **monthly** change while those
rows render the **12-month** one, so neither may be attached. A right number
against the wrong comparison is worse than no number.

### 4b. The magnitude ladder — *was it a big move?*

**p50 / p75 / p90 of |change| at the horizon the row renders**, over a stated
window, **excluding 2020–21** — the pandemic tail otherwise sets the top edge for
every series that lived through it. Four words: `slight`, `modest`, `moderate`,
`substantial`.

Two special cases:

- **Conditional cutting.** When the deadband exceeds the median move, cut the
  ladder on |change| *given it clears the deadband* — otherwise two of the four
  words sit below the deadband and can never fire. `HOUST` is the only case:
  Census's interval (13.9) exceeds its median year-over-year move (9.2), so 66%
  of readings are inside the publisher's own interval.
- **Overlapping windows.** Daily observations of a 365-day change are not
  independent draws. Check the edges against month-end and quarter-end
  subsamples; if they hold, the daily percentiles are honest. (`DTWEXBGS`: they
  held to ~0.3pp.) The same applies to the claims series' 52-week windows.

### 4c. Bands are PER MEASURE. There is no fallback.

A unit family is a *scale*, not a concept, and one family can hold several scales
and several horizons at once — so a shared ladder hands one measure another's
yardstick and reads plausibly while doing it. All 56 measures that render a
change line have their own bands; a self-test fails if one does not. The
comparability that matters is **across time for one measure**, not across
measures within one edition.

Unit families survive in exactly one place: `position.by_distance`, where they
are the right key, because a signed distance from a benchmark is read in the
level's own points.

## 5. Horizons

- **`horizon` must equal `change_from`.** A percentile or an interval is only
  valid against a change over the same span. A self-test asserts it; nothing
  else would catch a mismatch.
- **Extra horizons render as bare numbers with no word** (`also_changes`). A
  magnitude word needs bands cut at its own horizon, so a second horizon either
  gets its own calibration or gets no adjective. All 23 daily market series
  carry a 1-month figure beside the 12-month one on this basis.
- **`change_scope`** fires when the level and the change are rates over
  *different* windows (a 12-month rate beside a 1-month change). The render says
  so and refuses the comparison. It never annualises to force one — that would
  put a pipeline-invented number in the citation path.

## 6. Research rules that shaped specific numbers

These are the ones that generalise; the individual findings are in the DEVLOG.

- **A published interval covers the error it measures, and no other.** BLS's CPI
  standard error is sampling error in the price sample — not seasonal
  adjustment, which the seasonally adjusted series carries on top.
- **A publisher may publish the figure and still not supply it.** Michigan
  publishes a sampling-error table for a *percentage response*, not for the
  index. Composing components into an index interval would be building one.
- **A widely-quoted interval is not a published one.** Michigan's "4.8 points at
  95%" is quoted everywhere and appears in no primary release checked, so it is
  not carried — an `uncertainty` block asserts the *publisher's* number.
- **Ask which publisher, not which family.** Census attaches a CI to housing
  *starts* and none to building *permits*, in the same PDF: permits come from a
  cut-off canvass, not a sample.
- **A series id is not a description — read the granularity off the data.**
  `SMS00000000000000022` was documented as ~250 CES industries and counts the 50
  states and DC; the 0.98-point step size (100/102) settles it.
- **Check whether the level is itself a change** before giving it a change line.
  That removed the SLOOS pair's entirely — a change in a net percentage of banks
  *changing* standards is a second derivative nobody reads.
- **Nominal-dollar levels** (`BOPGIMP`, `NEWORDER`) carry goods price inflation
  in their year-over-year percent, so the band is not a volume band.
- **Don't splice a discontinued predecessor to lengthen a window.** State the
  shorter window instead.

## 6b. Tier B recalibrations — 2026-09-25

Three bands were rebuilt from data and one benchmark changed kind. Method is §4
throughout; only the departures are recorded here. Measurements in DEVLOG
2026-09-25.

### `TCU` — from a fixed 1972 mean to a trailing one, and a new distance ladder

`kind: neutral` at the G.17 long-run mean of 79.5 put **83.0% of post-2008
observations in `far_below`** (measured, n=224), because the series has a
structural downtrend. The benchmark was charging falling manufacturing share to
the cyclical account, in a consistent direction.

Now `kind: rolling, window_years: 10` — the series' own trailing mean. One-sided,
so it is never revised; no smoothing parameter; reproducible from history. An HP
or band-pass filter was **rejected**: two-sided, so the trend at the last
observation — the only one a weekly read consumes — revises every month, which
recreates an undisclosed benchmark revision on a monthly cadence. A long
percentile was rejected too: on a trending series the early window sits
systematically higher, which is the same disease as the 1972 mean, milder.

**`pp_utilisation`** is the first per-measure position ladder after `pp_rstar`.
Cut from the distribution of `TCU − trailing-10y-mean`, 1977–2026 ex 2020–21
(n=572), so that slot frequencies reproduce `by_percentile`'s own 10/20/40/20/10:

| ladder | far_below | below | at | above | far_above |
|---|---|---|---|---|---|
| generic `pp` (±0.25/1.0) | 28.7% | 11.9% | 10.5% | 18.2% | 30.8% |
| `pp_rstar` (±0.5/1.5) | 23.3% | 13.6% | 20.8% | 19.9% | 22.4% |
| **`pp_utilisation` (±1.0/2.5)** | 18.2% | 10.5% | **40.6%** | 19.6% | 11.2% |

The residual fat bottom slot is crisis observations, which should read far below.
The distribution is left-skewed (p10 −5.46, p90 +2.76), but that skew **halves**
once 2008–09 and 2020–21 are excluded and reverses on 2012+, so it is a recession
artefact rather than a property of the series — hence a symmetric ladder, keeping
the convention of all eight existing ones. ±1.0 also sits above TCU's 0.2pp
deadband and below its 1.35pp `slight` edge, so a word change needs more than
noise and less than a big move.

### `MEDCPIM158SFRBCLE` — the change line now matches the smoothed level

`level_from: mean_3m` beside `change_from: changes.3m.abs` differenced two RAW
prints, so the change reintroduced exactly the noise the level suppresses. Now
`changes.3m.mean_abs` (new in `compute_rate_stats`). Measured over the same
window, the smoothed series is materially quieter — **sd 0.375 against 0.604,
median |change| 0.378 against 0.617** — so the bands were recut on it:

| | deadband | slight | modest | moderate |
|---|---|---|---|---|
| old (raw) | 0.12 | 0.62 | 1.11 | 1.60 |
| **new (mean-to-mean)** | **0.07** | **0.38** | **0.65** | **0.99** |

Keeping the old edges would have made every smoothed move read a rung too small.
The method reproduced the OLD edges to within rounding on the raw series
(p10/p50/p75/p90 = 0.097/0.617/1.097/1.659), which is what validates the recut.

### `IURSA` — new series, and why its change is in POINTS

Added so claims carry a scale-free historical position; `ICSA`/`CCSA` moved to
`kind: none`. Measured justification: the raw count and the published rate
**disagree on the slot in 34.6% of weeks** since 1996 (n=1602, mean gap 9.0
percentile points, max 64.9), and the count reads systematically higher — in 1996
it said `at` (46.3) where the rate said `far_below` (9.3). This week they happen
to agree, which is the coincidence, not the rule.

`change_from: yoy.abs`, **not** `yoy.pct`, against the convention of its ICSA/CCSA
neighbours: IURSA is a *rate* rounded to 0.1 at a level near 1.1, so one tick is
an 8% "change" and the measured p10 comes out 0.00. In points the distribution
behaves, and it matches `UNRATE` and `JTSQUR`, which are also rates. Deadband is
the reporting-increment floor (half of 0.1), since p10 of |52-week change| is
itself 0.00 — the series is frequently unchanged year over year. Bands
0.20/0.40/0.80.

### `exclude` on a percentile window, and what it is worth

The percentile branch now takes `exclude: [years]`, recorded and rendered. It
closes a real asymmetry — the change bands have excluded 2020–21 since they were
cut, and the percentile could not — but **the measured effect is modest**:
dropping 2020–21 shifts ranks by −1.4 to +4.3 percentile points across the book,
and moves IURSA's own reading only 2.5 → 2.7. Applied to `IURSA` alone for now.
Applying it to `WEI` would move it 88.7 → 93.0 and flip its word from `above` to
`far_above`; that is a Record-affecting change on a measure the audit did not
raise, so it is left as a decision rather than a side effect.

## 6c. PCE recut on the post-revision vintage — 2026-11-17

BEA's 2026-09-30 annual revision restated three deflators back to 2021. Recut
with the §4 method (|1-month % change|, 1990-2026 ex 2020-21, n=417, through
2026-09):

| measure | p10 | p50 | p75 | p90 | deadband | edges (was) |
|---|---|---|---|---|---|---|
| `PCEPI` | 0.048 | 0.181 | 0.280 | 0.389 | 0.05 | 0.18/0.28/0.39 (0.18/0.29/0.40) |
| `PCEPILFE` | 0.066 | 0.164 | 0.234 | 0.324 | 0.07 | 0.16/0.23/0.32 (0.16/0.23/0.33) |

Three edges moved down by 0.01; both deadbands held. The window also gained the
months since the first cut, so not all of the shift is the revision.

## 7. Known gaps

Carried in `TODO.md` items 0 and 0c:

- **PCE bands describe the 2026-09 vintage.** Recut after BEA's next annual
  revision (§6c).
- **Two published intervals remain unobtained**, both blocked by the publisher:
  the per-category CPI variance table (bls.gov returns 403 — a core-CPI standard
  error should replace `CPILFESL`'s percentile) and Michigan's index figure. Both
  deadbands are therefore tighter than the true uncertainty.
- **Regime-robust bands are parked** behind Product 1 shipping. Every window here
  assumes one regime.
- **`BOPGIMP` and `NEWORDER` had the wrong unit until 2026-09-04**, typed `index`
  when both are nominal USD millions — FRED reports `"Mil. of $"` for each, so a
  correct unit was overwritten by the unclassifiable fallback. Now `money_mn`,
  a new currency family. Both still carry `benchmark: none`: a nominal dollar
  level drifts up with prices, so its own history is not a benchmark, and
  neither yet has anything else to be read against.
- **Gauges carry no units at all.** Universal context (NFCI, VIX, MOVE) reaches
  the desk as `{ref, label, value}`, so the eval's unit-aware matching does not
  cover them. `TODO.md` item 2.

## 8. Reproducing any of this

```powershell
agent.venv\Scripts\Activate.ps1
python -m news.processing.benchmarks --refresh   # rebuild the benchmark cache
python -m news.processing.levels                 # band + config coherence tests
python -m news.processing.themes                 # routing validation
python -m news.run --self-test                   # full pipeline, no spend
```

Calibration scripts pull from the FRED API and print percentiles per measure at
the configured horizon; the pattern is recorded in DEVLOG 2026-08-13/14. **None
of this requires running paid stage 3** — bands are verified offline against a
saved snapshot in `data/runs/`.
