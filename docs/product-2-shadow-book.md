# Product 2 — The Shadow Book

> **STATUS: DEFERRED.** Do not build toward this while Product 1 is unfinished.
> The forcing function is Product 1 shipping and running for a couple of months —
> that experience is itself the input that says whether this is worth building.
> This document exists so the design survives the wait.

A market participant's scored prediction journal against a priced baseline.
Falsifiable, unlike Product 1 — which is the entire reason it is worth having.

Reasoning: `DEVLOG.md` 2026-08-03. Citations: `docs/evidence-base.md` §C.
Parked entry with constraints: `TODO.md`.

---

## 0. Read this before anything else

**Macro is a weak predictor of asset returns at almost every horizon.** Correct
macro calls routinely produce wrong market calls because of what was already
priced. Global macro as a fund category has mediocre aggregate performance
despite enormous resources. And the arithmetic is brutal: at a true Sharpe near
0.5 you need *many years* before a track record separates from luck.

**This book will never be statistically conclusive.** The product is therefore
**the record, not the call.** Its value is forcing a prior to be written,
compared against what was priced, and scored — the discipline that measurably
improves forecasters. Any returns are a byproduct, and treating them as the goal
is how the discipline gets abandoned the first time it is inconvenient.

**It is not reinforcement learning.** A slow shadow book yields ~50–100 scored
decisions in two years: hopelessly data-starved for training a policy, sufficient
to calibrate a human. Build it as a scored prediction journal. The reward updates
*you*, not a weight matrix.

---

## 1. What it emulates

| Candidate | Fit | Verdict |
|---|---|---|
| **Discretionary global macro fund** | Top-down, cross-asset, thesis-driven, few concentrated positions. Vocabulary matches well. | Aspirational. They have intraday execution, positioning data, paid consensus, and a risk department. |
| **Systematic macro / GTAA** | Rules-based cross-asset allocation on carry, value, momentum. Well documented, definitions public. | Partly — but systematic macro is largely *price*-based, not macro-narrative-driven. Adopting it wholesale makes the seven desks ornamental. |
| **Forecasting tournament (Good Judgment Project)** | Explicit probabilistic claims, resolution dates, Brier scoring, express goal of improving the *forecaster*. | **Best fit.** This is what the product actually is. |

GJP numbers worth internalising: superforecasters averaged Brier ≈ 0.166 against
≈ 0.259 for regular forecasters, and beat professional analysts *with access to
classified intelligence* by ~30%. About 1.5% of ~14,300 participants reached that
tier; skill persisted (~70% year-to-year retention). **Calibration is real and
trainable — and rare.**

---

## 2. Scope decision to make first

The flow below is the **full stock book**. Before committing, weigh the
alternative:

> **An eleven-sector ETF book** captures essentially the entire macro-to-equity
> transmission, has clean price history, no survivorship problem, and needs no
> fundamentals plumbing. Roughly 90% of the value for roughly 10% of the build.
> Steps 3, 4 and 9 disappear entirely.

Recommendation: start there and add single names only if the sector layer proves
it works.

---

## 3. The flow

1. **Shared snapshot** — identical to Product 1, from the same paid stage-3 run.
   This is why the split belongs after stage 3: one paid run feeds both products.
2. **Extract the priced baseline** — forward rates from the curve, `T5YIFR`, NY
   Fed ACM term-premium decomposition. *Without this the product has no thesis to
   hold.*
3. **Resolve the universe** — *new.* Which names are investable **as of this
   date**, with sector classification. Point-in-time membership, or every
   backtest is survivorship-biased.
4. **Load fundamentals** — *new.* Earnings, revenue, margins, share count per
   name, stamped with the filing date so the data is point-in-time.
5. **Aggregate to sector** — *new.* Cap-weighted and median multiples, earnings
   revision breadth, margin trend — each **relative to that sector's own
   history**, never cross-sector.
6. **Estimate macro→sector transmission** — *new, and load-bearing.* Rolling
   sensitivity of each sector to rates, oil, dollar, growth surprises. **The only
   thing connecting the macro desks to a position.** Without it the desks are
   decorative.
7. **Form or update a thesis** — a macro claim with direction, horizon, explicit
   probability, and a falsification trigger.
8. **Translate to sector tilts** — thesis + transmission estimates imply
   over/under-weights. Mechanical and inspectable.
9. **Select within sector** — *optional sleeve.* Quality, momentum, valuation. Be
   honest that macro has stopped helping by this point.
10. **Size** — volatility-scaled, with sector caps and single-name limits. Not
    conviction-scaled.
11. **Record before the outcome** — prior written and timestamped before
    resolution. This is the whole discipline; everything else is bookkeeping.
12. **Resolve, score, attribute** — Brier on the claim, P&L on the book after
    costs, and a decomposition into market beta, sector allocation, and selection.

---

## 4. What must be built

### The macro spine

- **Priced-baseline extraction.** Forwards are computable from the curve already
  fetched; `T5YIFR` is on FRED; ACM term premium is published free by the NY Fed.
  No paid feed required. The one genuine gap is the priced policy path from fed
  funds futures / OIS, which is not cleanly free — forwards off the Treasury
  curve are a workable approximation.
- **The thesis register.** Claim, probability, horizon, falsification trigger,
  status — **immutable once written.** An edited prior is worthless; the
  immutability *is* the epistemic value.
- **Position ledger with costs.** Entry, size, and *modelled transaction costs
  and slippage*. Shadow books without costs flatter enormously.

### The equity layer

- **Point-in-time universe.** Building from today's constituents and backtesting
  is survivorship bias in its purest form; it manufactures returns that never
  existed.
- **Fundamentals with filing dates.** SEC EDGAR's XBRL `companyfacts` API is
  free, structured, covers every filer, and carries filing dates — far more
  reliable here than yfinance, whose fundamentals are its weakest area.
- **Sector aggregation engine.** Roll names up, then express every metric against
  that sector's own history. "Semis at 28×" is uninterpretable; "semis at the
  80th percentile of their own ten-year range" is a statement.
- **Macro→sector transmission estimates.** Rolling regressions of sector excess
  returns on macro factor changes. Re-estimate often — these are **not stable**,
  and that instability is the biggest open risk in the design.
- **Attribution engine.** Decompose realised P&L into market beta, sector
  allocation, and selection. Without it you cannot answer the only question that
  matters: *did the macro view add anything, or did I own equity beta in a rising
  market?* Nearly every amateur book skips this and learns nothing from years of
  data.

### Discipline, not code

- **Multiple-testing hygiene — worse here than anywhere.** With hundreds of names
  and many candidate factors the search space is enormous. Log every variant
  tried, including abandoned ones, and deflate the reported Sharpe for selection
  bias.
- **Restatement risk.** Filing-date stamping handles first-print; decide
  explicitly whether a later restatement may change history. For scoring: it must
  not.
- **Minimum track record length.** See §0.

### Schema constraint

A position is a claim about the future, so this needs **one explicitly-labelled
forecast object** (direction + horizon + falsification trigger) on the otherwise
read-only shared base schema. Relaxed in that one place or not at all — letting
forecasting leak into the read fields destroys what makes the output honest.

---

## 5. Data additions beyond Product 1

Everything in Product 1's inventory is available here — same snapshot, same
desks. The organising difference: **Product 1 reads prices as information about
the economy; Product 2 reads them as the competition's forecast.**

| Addition | What it gives you |
|---|---|
| **Implied forward rates** (derived from `DGS2/5/10/30`, no new fetch) | The path of short rates already priced. Being right that the Fed cuts earns nothing if three cuts are in the curve. |
| **ACM term premium** (NY Fed, daily, free) | Splits a yield into expected short rates and risk compensation. A 10y rising on term premium means something completely different from one rising on rate expectations. |
| **CFTC Commitment of Traders** (free, weekly) | **The biggest single gap.** Positioning is why good news sells off: when everyone is long, a good number has nobody left to buy it. Frequently more explanatory than the macro itself. |
| **Carry / momentum / value** (derived) | Not a strategy — **the benchmark.** If a seven-agent LLM pipeline can't beat 12-1 trend-following, that is the finding. |
| **Stock–bond correlation** (derived) | Flipped sign in 2022 after two decades negative. Determines whether the 60/40 null even functions as a hedge. |
| **Options skew, vol term structure, variance risk premium** | VIX gives the *level* of expected vol; skew says which tail is being paid for; term structure says whether stress is now or later. |
| **Funding plumbing** (`SOFR`, `EFFR`, `IORB`, `RRPONTSYD`, `WRESBAL`, `WTREGEN`) | All free and on FRED. A large share of moves are mechanical; without these you write confident macro narratives about repo. |
| **SEC EDGAR XBRL** | Filing-date-stamped fundamentals — only if building the full stock book. |

**On P/E specifically:** cross-sector comparisons are close to meaningless —
semis and utilities differ structurally for real reasons. Two adjustments make it
usable: read it *relative to the sector's own history*, and weight **earnings
revision direction** far more heavily than the multiple's level. Over these
horizons, revisions move sectors and multiples mostly don't.

---

## 6. Tools

Everything in Product 1's built list is inherited unchanged. Additions:

| Tool | What it extracts |
|---|---|
| **Forward-rate bootstrapper** | Implied forwards from the spot curve. Pure arithmetic on data already held, producing the single most important object in the product. |
| **Surprise-versus-priced** | What happened vs what was priced. The honest version of the z-score proxy: the z-score says a move was large, this says what it was large *relative to*. |
| **Carry / momentum / value calculators** | Three formulas per asset class. Their combined series is the benchmark every thesis must beat. |
| **Positioning z-score** | Net speculative position as a share of open interest, standardised. Turns a raw COT number into "95th percentile of the last three years". |
| **Shrunk covariance estimator** (Ledoit–Wolf) | **Necessary, not optional.** With ~20 instruments and a few hundred observations a raw sample covariance inverts into nonsense. Underpins the risk model, turbulence, and correlation-regime detection. |
| **Turbulence index** (Mahalanobis, Kritzman–Li) | How unusual today's whole cross-asset vector is, accounting for normal correlations. Catches what individual z-scores cannot: correlated assets decoupling, uncorrelated assets converging. |
| **Absorption ratio** (PCA variance share) | How tightly coupled markets are. High absorption means one shock, not seven stories — and that diversification is not working. |
| **Macro→sector transmission betas** | Rolling regressions. The load-bearing component of the equity version. |
| **Volatility-targeted sizer** | Size inversely proportional to instrument volatility, scaled to a portfolio target. Sizing by *risk* rather than conviction stops one violent instrument dominating. |
| **Portfolio risk model** | Expected vol, correlation, drawdown limits, stress scenarios. Answers what a ledger cannot: do I hold three positions or one position expressed three ways? |
| **Brinson attribution** | Allocation vs selection decomposition. |
| **Brier scorer** | Calibration and resolution decomposition. Calibration improves fastest with feedback and transfers to every other decision you make. |
| **Deflated Sharpe / trial log** | Corrects reported Sharpe for selection bias under multiple testing. Without it, "the best of forty things I tried" reads as skill. |

---

## 7. How it all comes together

*Written as the market participant would explain the design.*

The premise is one sentence: **prices already contain a forecast, and I only get
paid where my view differs from that forecast and turns out to be right.**

This is where an economist's instincts actively mislead. Being right that
inflation falls earns nothing if the curve already prices it. The question is
never "what will happen" but "what will happen that is not already in the price".
So the first substantive step is not analysis at all — it is **extracting the
priced baseline**. Only against that does a macro read become a position rather
than an opinion.

The macro desks do their work unchanged. What changes is the question put to
them: not "what does this mean for the economy" but "does this differ from what
is priced". Most days the answer is no, and that is the correct answer.

Where a genuine gap appears it becomes a **thesis**: a claim, a probability, a
horizon, and — the part that does the work — *a falsification trigger written
before the outcome*. An unrecorded prior is unfalsifiable; an editable one is
worse than none, because it launders hindsight into apparent skill.

Translating a thesis into a position is mechanical rather than intuitive. The
transmission betas do it: a rates thesis implies particular sector exposures
because sectors have measurable, if unstable, rate sensitivities. Then
**volatility targeting** sizes it — not conviction, which is exactly the quantity
I am worst at estimating.

Around all of this sits the **risk model**, answering what a ledger cannot:
whether I hold three positions or one bet wearing three costumes. Macro trades
correlate viciously, and a book that looks diversified by name is regularly a
single bet on the dollar.

Then resolution — where nearly every amateur effort ends and the value begins.
Brier on the claim. P&L after modelled costs. And **attribution**, because
without it I cannot distinguish a good macro call from having owned equities in a
rising market, and I will confidently learn the wrong lesson for years.

Running alongside, permanently, are two benchmarks: the **null** (60/40 or
buy-and-hold), because beating nothing is not a result; and **carry, momentum,
value**, because most discretionary macro P&L decomposes into those three with a
narrative laid over the top. Finding out that mine does too would be among the
most valuable things this project could teach me.

---

## 8. Open risks

- **Transmission-beta instability.** Sector sensitivities are estimated on
  rolling windows and are genuinely unstable — the rate beta of banks is not a
  constant of nature. How badly this degrades the equity version is unknown.
- **Any LLM edge decays.** Published results show an LLM-driven strategy's Sharpe
  falling sharply year over year as adoption rises. The premise must survive that.
- **Volatility targeting is risk control, not alpha.** Defensible for stabilising
  exposure and bounding drawdown; not defensible as a claimed return source.
- **Daily close-to-close rules out anything tactical.** No release-window trading,
  no reaction-function work.
- **The LLM layer's contribution is unvalidated.** Existing evals check honesty,
  not accuracy. The cheapest disconfirming test is whether the pipeline beats
  carry + momentum — run that before building the rest.
