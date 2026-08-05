# A Field Guide to the Trackers — Technical Companion

*Deep-dive companion to `economic_tracker_guide.md`, written for a dedicated reading session at
roughly a university intermediate-macro / fixed-income-elective level. Every formula, model, and
empirical claim below is cited to its primary academic source (a peer-reviewed paper, an official
central-bank/statistical-agency methodology document, or an NBER/BIS working paper) — not a
financial-media paraphrase. Where a claim rests on a secondary source, that's stated explicitly.*

---

## How to read this document

Each section follows the same arc: **(1) the object being measured, (2) the exact mathematical
construction, (3) the theory that justifies watching it, (4) a worked numerical example using
real levels from this project's own live pull, (5) primary sources.** Skip freely between
sections — they're written to stand alone.

---

## 1. Price indices: CPI, Core CPI, and PCE

### 1.1 The index-number problem

A price index tries to answer: "how much more expensive is *the same* consumption basket than
it was in a base period?" The naive approach — a **Laspeyres index** — fixes the basket at
base-period quantities and reprices it every period:

$$
L_t = \frac{\sum_i p_{i,t} \, q_{i,0}}{\sum_i p_{i,0} \, q_{i,0}}
$$

where $p_{i,t}$ is the price of good $i$ in period $t$ and $q_{i,0}$ is the *base-period*
quantity purchased. The problem: it assumes people keep buying exactly what they bought in the
base period even after relative prices shift. In reality, consumers substitute — if beef gets
relatively more expensive, households buy more chicken. A fixed-basket index overstates the true
cost-of-living increase because it never lets the basket adapt. This is **substitution bias**,
and it is not a rounding error: an official BLS-commissioned estimate found the CPI's overall
upward bias ran about **1.1 percentage points per year** in the mid-1990s, of which
**0.4 points** came from substitution bias specifically (0.25 pts lower-level, 0.15 pts
upper-level), before methodological fixes were introduced (Bureau of Labor Statistics,
["Incorporating a Geometric Mean Formula into the CPI," *Monthly Labor Review*, 1998](https://www.bls.gov/mlr/1998/10/art1full.pdf)).

**CPI's partial fix.** In 1999 BLS introduced a **geometric-mean formula** at the elementary
(lowest) level of aggregation for roughly 61% of CPI item strata (excluding categories where
substitution isn't economically meaningful, like utilities or medical services, which still use
modified Laspeyres):

$$
I_t^{\text{geo}} = \prod_i \left(\frac{p_{i,t}}{p_{i,0}}\right)^{w_{i,0}}
$$

This assumes a unit elasticity of substitution within the elementary category, which BLS
estimated reduced lower-level substitution bias by about **0.2 points/year** relative to the
prior approach ([BLS, *Monthly Labor Review*, 1998](https://www.bls.gov/mlr/1998/10/art1full.pdf)).
But this is a partial fix — it only operates *within* narrow item strata, not across the full
basket (that's "upper-level" substitution, still uncorrected in headline CPI).

**PCE's full fix.** The PCE price index, published by the BEA, uses a **Fisher ideal index** —
the geometric mean of a Laspeyres index (base-period weights) and a **Paasche index**
(current-period weights):

$$
F_t = \sqrt{L_t \times P_t}, \qquad P_t = \frac{\sum_i p_{i,t}\,q_{i,t}}{\sum_i p_{i,0}\,q_{i,t}}
$$

The Fisher index is theoretically the best available approximation to a true, substitution-aware
cost-of-living index — it was adopted for U.S. national accounts explicitly to fix the
composition-bias problem of fixed-weight indices ([BEA methodology, cited in Cahill, *Journal of
Economic Education*, "Teaching Chain-Weight Real GDP Measures"](https://college.holycross.edu/faculty/mcahill/jee/jeepaper.pdf)).
Crucially, PCE also updates its expenditure weights **every month** (from business/administrative
survey data feeding the national accounts), while CPI weights update only **annually** from
household expenditure surveys. This combination — Fisher-ideal formula *and* monthly reweighting
— is why PCE inflation has historically run roughly **0.4 percentage points below** CPI inflation
over long samples, and why the Fed's statutory 2% target is defined in PCE terms, not CPI
([Federal Reserve Bank of Atlanta, "What Is PCE?"](https://www.atlantafed.org/what-we-study/inflation/2026/05/20/what-is-pce-explaining-the-feds-preferred-inflation-measure); [Cleveland Fed infographic, CPI vs. PCE](https://www.clevelandfed.org/collections/infographics/2024/infogr-20241205-cpi-versus-pce-price-index)).

### 1.2 Worked example (from this project's live pull)

From the earlier live `fred.py` fetch: CPI (`CPIAUCSL`) printed **332.568** with YoY **+3.46%**,
while PCE (`PCEPI`) printed YoY **+4.07%** — a wider-than-typical CPI/PCE gap and, notably, in
the *opposite* direction from the textbook expectation (PCE usually runs lower). That's exactly
the kind of divergence this reference should make you stop and interrogate rather than average
away: it means either a compositional shift concentrated in a category PCE weights more heavily
(e.g., imputed owner's-equivalent-rent-style services PCE treats differently) or a base-effect
timing mismatch between the two series' release dates. The tracker surfaces both numbers
precisely so a divergence like this is visible rather than hidden behind a single blended figure.

### Sources — Section 1
- [BLS — Incorporating a Geometric Mean Formula into the CPI, *Monthly Labor Review* (1998)](https://www.bls.gov/mlr/1998/10/art1full.pdf)
- [BLS — Research Issues Related to the Geometric Mean Formula for Elementary Indexes](https://www.bls.gov/news.release/cpi.br121996.geors.htm)
- [Cahill — Teaching Chain-Weight Real GDP Measures, *Journal of Economic Education*](https://college.holycross.edu/faculty/mcahill/jee/jeepaper.pdf)
- [Federal Reserve Bank of Atlanta — What Is PCE?](https://www.atlantafed.org/what-we-study/inflation/2026/05/20/what-is-pce-explaining-the-feds-preferred-inflation-measure)
- [Federal Reserve Bank of Cleveland — CPI vs. PCE infographic](https://www.clevelandfed.org/collections/infographics/2024/infogr-20241205-cpi-versus-pce-price-index)

---

## 2. Real GDP and the chain-weighted Fisher quantity index

### 2.1 The accounting identity

The expenditure-approach identity that defines GDP:

$$
Y = C + I + G + (X - M)
$$

$C$ = personal consumption, $I$ = gross private domestic investment, $G$ = government
consumption and investment, $X - M$ = net exports. This is an *accounting identity*, not a
behavioral theory — it holds by construction because every dollar of output must be purchased by
someone in one of these four categories.

### 2.2 Why "real" GDP needs a *quantity* Fisher index, not just deflation

To measure real growth you need a **quantity index**, not merely nominal GDP divided by a price
index. The BEA switched from fixed-weight (Laspeyres) real GDP to a **chain-weighted Fisher
ideal quantity index** in 1996, for the mirror-image reason discussed in Section 1: a
fixed-weight quantity index gets distorted whenever the *composition* of output shifts
meaningfully away from the weight-base year (this was a real, growing problem through the 1980s
computer-price collapse, where using a distant base year wildly overstated computing's
contribution to growth). The chain-Fisher quantity index takes the geometric mean of a
Laspeyres-quantity and Paasche-quantity index **between each pair of adjacent periods**, then
chains (multiplies) these period-over-period links together like compound interest:

$$
Q_{0,T} = \prod_{t=1}^{T} \left(\frac{L_{t-1,t} \times P_{t-1,t}}\right)^{1/2}
$$

Because the weights used are always the *most recent adjacent-period* prices, they "never become
obsolete," which is precisely the problem chain-weighting was built to solve ([Statistics Canada,
Chain Fisher Volume Index methodology](https://www150.statcan.gc.ca/n1/pub/13-605-x/2003001/concept/fisher/metho/index-eng.htm); [Whelan, "A Guide to the Use of Chain Aggregated NIPA Data," Federal
Reserve Board FEDS 2000-35](https://www.federalreserve.gov/pubs/feds/2000/200035/200035pap.pdf)).

### 2.3 GDPNow's bridge-equation nowcasting methodology

GDPNow doesn't wait for the quarterly GDP release — it **synthesizes a same-day estimate** by
mapping already-released monthly source data onto their corresponding NIPA subcomponents through
a **bridge equation** approach, an econometric technique adapted from a 1996 Minneapolis Fed
methodology (Miller & Chin) and a 2008 approach from Federal Reserve Board economists Giannone,
Reichlin, and Small. The model:

1. Decomposes GDP into **13 subcomponents** (consumption of goods/services, various investment
   categories, government spending, net exports, etc.).
2. For subcomponents whose source data hasn't been released yet in the current month, a
   **dynamic factor model** (conceptually related to the Stock-Watson approach discussed in
   Section 7) fills the gap by extracting the common signal from correlated series that *have*
   already released.
3. Aggregates the 13 subcomponent nowcasts, weighted by their NIPA expenditure shares, into a
   single real-GDP-growth nowcast — updated every time a relevant monthly release lands
   ([Federal Reserve Bank of Atlanta, GDPNow official page](https://www.atlantafed.org/cqer/research/gdpnow)).

**Empirical accuracy** (self-reported by the Atlanta Fed): since 2011, the average absolute error
of the *final* GDPNow forecast (i.e., its last pre-release estimate) is **0.77 percentage points**,
with an RMSE of 1.17 points; a separate ten-year read reports RMSE of ~1.5 points for early
advance estimates narrowing to ~1.2 points by the final pre-release update. GDPNow is a *pure*
statistical nowcast — no judgmental adjustment — which is exactly why it's a legitimate free
substitute for a subjective survey consensus rather than a competing forecast philosophy
([Atlanta Fed — An Evaluation of GDP Nowcasts During the Pandemic](https://www.atlantafed.org/blogs/macroblog/2022/05/19/evaluation-of-gdp-nowcasts-during-pandemic)).

### Sources — Section 2
- [Statistics Canada — Chain Fisher Volume Index, Methodology](https://www150.statcan.gc.ca/n1/pub/13-605-x/2003001/concept/fisher/metho/index-eng.htm)
- [Whelan — A Guide to the Use of Chain Aggregated NIPA Data, FEDS 2000-35 (Federal Reserve Board)](https://www.federalreserve.gov/pubs/feds/2000/200035/200035pap.pdf)
- [Cahill — Teaching Chain-Weight Real GDP Measures](https://college.holycross.edu/faculty/mcahill/jee/jeepaper.pdf)
- [Federal Reserve Bank of Atlanta — GDPNow official methodology page](https://www.atlantafed.org/cqer/research/gdpnow)
- [Federal Reserve Bank of Atlanta — An Evaluation of GDP Nowcasts During the Pandemic](https://www.atlantafed.org/blogs/macroblog/2022/05/19/evaluation-of-gdp-nowcasts-during-pandemic)

---

## 3. Labor market statistics: two surveys, and two formal empirical laws

### 3.1 Two independent surveys, not one

The monthly "jobs report" actually blends results from **two structurally different surveys**:

- **CES (Current Employment Statistics, "establishment survey")** — a survey of ~119,000
  businesses and government agencies, producing `PAYEMS` (nonfarm payrolls). Counts *jobs*, not
  people (someone with two jobs is counted twice), and has a much smaller sampling margin of
  error on month-to-month *change* because of its far larger, panel-based sample.
- **CPS (Current Population Survey, "household survey")** — a survey of ~60,000 households,
  producing `UNRATE` and all the U-1 through U-6 alternative labor-underutilization measures.
  Counts *people* by labor-force status, capturing self-employment and agricultural work that
  CES misses entirely.

Because they use different definitions and different survey/estimation methods, month-to-month
divergences between payroll growth and the unemployment rate are common and not necessarily
contradictory signals — they're measuring different things through different windows
([BLS — Comparing employment from the household and payroll surveys](https://www.bls.gov/web/empsit/ces_cps_trends.htm); [BLS — Monthly Employment Situation Report: Quick Guide to Methods](https://www.bls.gov/bls/empsitquickguide.htm)).

**U-3 vs. U-6.** `UNRATE` reports **U-3**, the official rate: unemployed people actively seeking
work, divided by the labor force. **U-6**, the broadest of the six BLS alternative measures,
additionally includes people "marginally attached" to the labor force (want a job, looked in the
past 12 months, not in the past 4 weeks) and people working part-time *involuntarily* for
economic reasons. All six measures are derived solely from CPS data
([BLS — Concepts and Definitions](https://www.bls.gov/cps/definitions.htm); [Britannica Money — U-3 vs. U-6](https://www.britannica.com/money/u3-unemployment-vs-u6-underemployment)).
U-6 isn't currently in this project's tracker set — worth flagging as a genuine additional gap
alongside those identified in Part 3 of the companion guide, since U-3 alone can understate labor
slack when involuntary part-time work is elevated.

### 3.2 Okun's Law: the growth–unemployment link

Arthur Okun's 1962 paper established an empirical (not theoretical-first-principles) relationship
between output and unemployment. Okun's own original estimate, from 1947:Q2–1960:Q4 U.S. data:

$$
\Delta u_t = -0.36 \,(g_t - g^*)
$$

where $g_t$ is real GNP growth and $g^*$ (~3.72% per year in Okun's estimate — his fitted
constant) is the growth rate needed just to keep unemployment constant (absorbing labor-force
and productivity growth). The commonly cited **"gap version"** restates this as: a 1-point rise
in the *output gap* (actual vs. potential GDP) associates with roughly a **0.36-point** rise in
unemployment in Okun's original estimate, though later literature finds the coefficient is
unstable across time and country, typically estimated between **-0.15 and -0.85** depending on
sample and specification (Okun, 1962, cited in [MDPI, "Unboxing Okun's Relation," 2025](https://www.mdpi.com/2227-7099/13/3/59); [Federal Reserve Bank of New York, "Okun's Law and Long Expansions"](https://libertystreeteconomics.newyorkfed.org/2012/03/okuns-law-and-long-expansions/)).
This instability is itself an important lesson: Okun's Law is a useful rule of thumb for
translating a GDP surprise into a labor-market read, not a structural constant you should treat
as fixed across regimes.

### 3.3 The Beveridge Curve and why JOLTS matters

The **Beveridge curve** is the empirical, robustly-observed negative relationship between the
job-vacancy rate (y-axis) and the unemployment rate (x-axis) — vacancies are high when
unemployment is low, and vice versa. It's one of the most consistently reproduced regularities in
labor economics, holding across countries, time periods, and levels of sectoral aggregation. Its
modern theoretical foundation is the **Diamond–Mortensen–Pissarides (DMP) search-and-matching
model**, in which costly, random search by both firms and workers generates a *matching function*
whose steady-state condition (inflows to unemployment = outflows via matching) traces out the
curve ([LSE Centre for Economic Performance](https://cep.lse.ac.uk/_new/publications/abstract.asp?index=2521); [St. Louis Fed, "The Type of Job Vacancy Matters When Reading the Beveridge Curve"](https://www.stlouisfed.org/on-the-economy/2024/oct/type-job-vacancy-beveridge-curve)).

This is exactly why `JTSJOL` (JOLTS job openings — the vacancy side of the curve) is a genuinely
different signal from `UNRATE` (the unemployment side), not a redundant one: a labor market can
be tight (many vacancies, low unemployment — the curve's lower-right region) or "cooling from
strength" (vacancies falling while unemployment stays low — a movement *along* the curve toward
its origin, generally read as a soft landing) versus a demand-driven downturn (both vacancies
falling *and* unemployment rising — a curve *shift*, generally read as the labor market weakening
from genuine job destruction, not just less poaching). Reading the two series together, not
separately, is what lets you distinguish those regimes.

### 3.4 The Sahm Rule, formally

Developed by Claudia Sahm, then a Federal Reserve Board economist, as the trigger mechanism for
an automatic-stabilizer stimulus-payment proposal, not originally as a forecasting tool in its
own right. The formal rule:

$$
\text{Sahm}_t = \overline{u}_{3m,t} - \min_{t-12 \le s \le t} \overline{u}_{3m,s}
$$

where $\overline{u}_{3m,t}$ is the three-month moving average of the U-3 unemployment rate. A
recession-onset signal fires when $\text{Sahm}_t \geq 0.50$ percentage points, using **only data
that was actually available in real time** — i.e., it is designed to be computed on unrevised,
as-published figures, not retrospectively "cleaned" data, which is what makes it usable as a live
trigger rather than a historical curiosity (Sahm, "Direct Stimulus Payments to Individuals," in
*Recession Ready: Fiscal Policies to Stabilize the American Economy*, Brookings/Hamilton Project,
2019 — [full paper PDF](https://equitablegrowth.org/wp-content/uploads/2019/06/Direct-Stimulus-Payments-to-Individuals-%E2%80%93-Sahm.pdf)).
Empirically, it triggered during all eleven U.S. recessions since 1950, on average about three
months into the recession — well ahead of the NBER's own official (retrospective) recession
dating ([Wikipedia summary of the rule and its track record, citing Sahm's own published work](https://en.wikipedia.org/wiki/Sahm_rule)).
Its known failure mode: it can false-positive when unemployment rises from a **labor-supply
surge** (more people entering/re-entering the labor force, mechanically raising the denominator
and headline rate) rather than genuine **labor-demand contraction** — the rule cannot on its own
distinguish these two very different economic situations.

### Sources — Section 3
- [BLS — Comparing employment from the household and payroll surveys](https://www.bls.gov/web/empsit/ces_cps_trends.htm)
- [BLS — Concepts and Definitions (CPS)](https://www.bls.gov/cps/definitions.htm)
- [MDPI — Unboxing Okun's Relation Between Economic Growth and Unemployment Rate, 1948–2024](https://www.mdpi.com/2227-7099/13/3/59)
- [Federal Reserve Bank of New York — Okun's Law and Long Expansions, *Liberty Street Economics*](https://libertystreeteconomics.newyorkfed.org/2012/03/okuns-law-and-long-expansions/)
- [LSE Centre for Economic Performance — The Beveridge Curve](https://cep.lse.ac.uk/_new/publications/abstract.asp?index=2521)
- [Federal Reserve Bank of St. Louis — The Type of Job Vacancy Matters When Reading the Beveridge Curve](https://www.stlouisfed.org/on-the-economy/2024/oct/type-job-vacancy-beveridge-curve)
- [Sahm — Direct Stimulus Payments to Individuals (Brookings/Hamilton Project, 2019)](https://equitablegrowth.org/wp-content/uploads/2019/06/Direct-Stimulus-Payments-to-Individuals-%E2%80%93-Sahm.pdf)
- [Wikipedia — Sahm Rule (summary of track record, cites Sahm's published work)](https://en.wikipedia.org/wiki/Sahm_rule)

---

## 4. The term structure of interest rates

### 4.1 The Expectations Hypothesis and where it breaks

The **Expectations Hypothesis (EH)** of the term structure says a long-term yield equals the
average of expected future short-term yields over the bond's life, plus a (in the "pure" EH,
constant) term premium:

$$
y_t^{(n)} = \frac{1}{n}\sum_{k=0}^{n-1} \mathbb{E}_t\left[y_{t+k}^{(1)}\right] + \phi^{(n)}
$$

If $\phi^{(n)} = 0$ for all maturities $n$, that's the "pure" EH. Decades of empirical testing
have **rejected** the pure EH — the standard interpretation is that the term premium $\phi^{(n)}$
is **time-varying**, not constant, reflecting changing compensation investors demand for
duration/inflation/liquidity risk over the holding period ([summary in New York Fed Staff
Report 992, "The Term Structure of Expectations"](https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr992.pdf)).
Operationally: $\phi^{(n)}$ is *defined* as the residual between the observed yield and the
average expected future short rate — it's what's left over once you subtract out the pure
rate-expectations component.

**Why this matters for reading the 2Y vs. 10Y.** The 2-year yield's term premium is small (short
horizon, little duration risk), so it's a fairly clean read on the market's average expected Fed
policy path over two years. The 10-year embeds a much larger and more time-varying term premium,
so 10Y moves conflate "the market's growth/inflation expectations changed" with "the market's
required compensation for holding duration risk changed" — two economically different things
that a single yield can't separate without a model like Nelson-Siegel (below) or a full
term-premium decomposition.

### 4.2 Estrella–Mishkin: the exact recession probit model

Arturo Estrella and Frederic Mishkin's canonical paper, "Predicting U.S. Recessions: Financial
Variables as Leading Indicators," *Review of Economics and Statistics* 80(1), 1998, pp. 45–61,
estimated a **probit model** using monthly U.S. data from 1959–1995:

$$
P(\text{recession in } t+12 \mid \text{spread}_t) = \Phi(\alpha + \beta \cdot \text{spread}_t)
$$

where $\text{spread}_t$ is the 10-year Treasury yield minus the 3-month T-bill yield, and
$\Phi(\cdot)$ is the standard normal CDF. Their fitted coefficients: **$\alpha = -0.5333$,
$\beta = -0.6629$**, with in-sample pseudo-$R^2 \approx 0.30$ and AUC $\approx 0.92$
([citation and coefficients confirmed via Federal Reserve Bank of New York, "The Yield Curve as a
Predictor of U.S. Recessions"](https://www.newyorkfed.org/medialibrary/media/research/current_issues/ci2-7.pdf), and the New York Fed's own live-updated version of this model:
[Federal Reserve, "Predicting Recession Probabilities Using the Slope of the Yield Curve," 2018](https://www.federalreserve.gov/econres/notes/feds-notes/predicting-recession-probabilities-using-the-slope-of-the-yield-curve-20180301.html)).
The negative $\beta$ means a *more negative* (more inverted) spread raises recession probability
— consistent with their reported result that recession probability rises from about **10%** when
the spread averages +0.76% to about **90%** when it averages **-2.40%**.

**A subtlety worth internalizing:** Estrella-Mishkin's canonical model uses **3-month/10-year**,
not the 2s10s this project tracks. Both are legitimate and widely used, but they answer slightly
different questions. 3m10y is closer to the Fed's *current* policy stance relative to long-run
expectations (the 3-month bill tracks the Fed funds rate almost exactly), making it the more
historically-validated *pure recession-timing* signal. 2s10s is more sensitive to the market's
expected *path* of policy over the next two years specifically, which is more useful for a report
tracking near-term Fed communication and meeting-to-meeting repricing, at some cost to
recession-prediction purity. If you ever see this project's curve read disagree with an official
Fed recession-probability publication, this is very likely why — check which spread each is
using before assuming an error.

### 4.3 The Nelson-Siegel model (mentioned for completeness)

To go beyond a single spread and characterize the *entire* curve's shape with just a few
interpretable parameters, the standard tool is the Nelson-Siegel parametrization:

$$
R_t(\tau) \approx \beta_0 + \beta_1 \left[\frac{1 - e^{-\tau/\lambda}}{\tau/\lambda}\right] +
\beta_2\left[\frac{1 - e^{-\tau/\lambda}}{\tau/\lambda} - e^{-\tau/\lambda}\right]
$$

where $\tau$ is maturity, $\beta_0$ is the long-run level, $\beta_1$ is the slope (short-vs-long
differential), $\beta_2$ is curvature (the medium-term "hump"), and $\lambda$ controls how fast
the effects decay with maturity. Central banks and institutional fixed-income desks use this (or
its Nelson-Siegel-Svensson extension) to smooth and interpolate a full curve from a finite set of
observed yields. This project doesn't currently fit a Nelson-Siegel curve — it just pulls the
four raw `DGS*` points and one spread — worth knowing as the natural "if you wanted more than a
single spread" extension point.

### Sources — Section 4
- [New York Fed Staff Report 992 — The Term Structure of Expectations](https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr992.pdf)
- [Estrella & Mishkin (1998), cited via NY Fed — The Yield Curve as a Predictor of U.S. Recessions](https://www.newyorkfed.org/medialibrary/media/research/current_issues/ci2-7.pdf)
- [Federal Reserve Board — Predicting Recession Probabilities Using the Slope of the Yield Curve (2018)](https://www.federalreserve.gov/econres/notes/feds-notes/predicting-recession-probabilities-using-the-slope-of-the-yield-curve-20180301.html)
- [BIS — The Bond Market Term Premium: What Is It, and How Can We Measure It?](https://www.bis.org/publ/qtrpdf/r_qt0706e.pdf)

---

## 5. Inflation expectations: the Fisher equation and TIPS breakevens

### 5.1 The Fisher equation

Irving Fisher's foundational decomposition of a nominal interest rate:

$$
i = r + \pi^e
$$

(more precisely, the exact form is $(1+i) = (1+r)(1+\pi^e)$, which linearizes to the additive
approximation above when rates are small). $i$ = nominal rate, $r$ = real rate, $\pi^e$ =
expected inflation. Fisher's key behavioral point: it is the **real** rate, not the nominal rate,
that governs saving/investment/consumption decisions — a lender who ignores expected inflation is
being systematically fooled about the true return they're locking in.

### 5.2 What a TIPS breakeven actually decomposes into

The naive reading of a TIPS breakeven — nominal Treasury yield minus TIPS real yield, same
maturity — as "the market's inflation forecast" is a simplification. The rigorous decomposition,
following the academic term-structure literature (e.g., Abrahams, Adrian, Crump & Moench,
"Decomposing Real and Nominal Yield Curves," New York Fed Staff Report 570, and D'Amico, Kim &
Wei, Federal Reserve FEDS 2010), is:

$$
\text{Breakeven}_t^{(n)} = \mathbb{E}_t[\pi^{(n)}] + \text{IRP}_t^{(n)} - \text{LP}_t^{(n)}
$$

where $\mathbb{E}_t[\pi^{(n)}]$ is genuine expected inflation over the horizon, $\text{IRP}$ is
the **inflation risk premium** (compensation investors demand for the *uncertainty* around that
inflation forecast, not the forecast itself), and $\text{LP}$ is a **TIPS liquidity premium**
(TIPS trade in a much thinner, less liquid market than nominal Treasuries, so they carry a
liquidity discount that inflates the breakeven upward when subtracted). A variance-decomposition
exercise found that the TIPS liquidity premium alone explains **over 40%** of the variation in
observed breakevens over some sample periods — meaning breakevens can move sharply for reasons
that have nothing to do with genuine inflation expectations, particularly during liquidity
stress episodes (e.g., March 2020) ([Federal Reserve Board FEDS 2012-06, "Inflation Risk Premium:
Evidence from the TIPS Market"](https://www.federalreserve.gov/pubs/feds/2012/201206/201206pap.pdf); [Gürkaynak & Sack, "The TIPS Yield Curve and Inflation Compensation"](https://refet.bilkent.edu.tr/gsw_tips_revised.pdf); [New York Fed — Decomposing Real and Nominal Yield Curves, Staff Report 570](https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr570.pdf)).

**Practical implication for this project:** the raw `T10YIE`/`T5YIE` breakevens `fred.py` pulls
are a reasonable free proxy for inflation expectations in *normal* market conditions, but during
a liquidity event you should discount a sharp breakeven move until you've checked whether it's a
genuine inflation repricing or a TIPS-liquidity artifact — the two look identical in the raw
series and only a full term-premium model (beyond this project's current scope) can separate
them.

### Sources — Section 5
- [Federal Reserve Board FEDS 2012-06 — Inflation Risk Premium: Evidence from the TIPS Market](https://www.federalreserve.gov/pubs/feds/2012/201206/201206pap.pdf)
- [Gürkaynak & Sack — The TIPS Yield Curve and Inflation Compensation](https://refet.bilkent.edu.tr/gsw_tips_revised.pdf)
- [New York Fed Staff Report 570 — Decomposing Real and Nominal Yield Curves](https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr570.pdf)
- [Federal Reserve Board — TIPS Yield Curve and Inflation Compensation (data page)](https://www.federalreserve.gov/data/tips-yield-curve-and-inflation-compensation.htm)

---

## 6. Credit risk: the Merton model and Option-Adjusted Spreads

### 6.1 Merton (1974): equity as a call option on firm assets

Robert Merton's structural credit model treats a firm's **equity** as a European call option on
the firm's **total asset value** $V$, with the face value of debt $D$ as the strike price,
maturing at the debt's maturity $T$. The firm's asset value follows geometric Brownian motion:

$$
dV_t = \mu V_t\, dt + \sigma V_t\, dZ_t
$$

At debt maturity $T$: if $V_T > D$, shareholders get $V_T - D$ and the debt is repaid in full; if
$V_T \le D$, the firm defaults, shareholders get **zero**, and debtholders recover $V_T$ (less
than face value). This literally is the Black-Scholes call-option payoff structure applied to a
firm's capital structure. The key derived quantity, **Distance to Default**:

$$
DD = \frac{\ln(V/D) + \left(\mu - \tfrac{\sigma^2}{2}\right)T}{\sigma\sqrt{T}}
$$

— the number of standard deviations the (log) asset value sits above the default point. Lower
$DD$ means higher modeled default probability. This is the theoretical bedrock behind commercial
structural credit-risk products like Moody's KMV, and behind the general intuition that **rising
equity volatility signals rising credit risk** even before a rating agency acts — because in the
Merton framework, higher $\sigma$ mechanically compresses $DD$ ([Merton, 1974, summarized formally
in Zhiguo He, University of Chicago, "Credit Risk: Intro and Merton Model"](https://www.saif.sjtu.edu.cn/facultylist/zghe/CreditRisk_Intro&Merton.pdf); [MathWorks — Default Probability Using the Merton Model](https://www.mathworks.com/help/risk/default-probability-using-the-merton-model-for-structural-credit-risk.html)).

### 6.2 What an OAS actually computes

The `BAMLH0A0HYM2`/`BAMLC0A0CM` series this project pulls are not simple yield-minus-yield
spreads — they're **option-adjusted spreads**, computed via a calibrated interest-rate lattice
(binomial or trinomial tree):

1. Build a tree of possible future short-rate paths, calibrated so it exactly reprices the
   current benchmark Treasury curve (no-arbitrage condition).
2. For each path, project the bond's cash flows, **accounting for any embedded option's optimal
   exercise** along that path (e.g., a callable bond's issuer calling it away when rates fall
   enough to make refinancing attractive).
3. Find the single constant spread added to every node of the tree such that the
   probability-weighted average present value of cash flows across all paths equals the bond's
   observed market price.

That constant spread is the OAS — compensation purely for **credit and liquidity risk**, with the
optionality's effect on cash-flow timing mathematically stripped out ([overview of the binomial
lattice methodology](https://fastercapital.com/content/Understanding-Option-Adjusted-Spread--A-Key-Measure-of-Yield-Spread.html); technical treatment in [SFU Lecture 9, "Option Adjusted Spread Analysis"](https://www.sfu.ca/~poitras/411_lec9.pdf)).
This is why OAS is the cleaner series to track than a naive yield-to-maturity spread against
Treasuries — a naive spread on a callable corporate bond conflates genuine credit risk with the
value of the embedded call option, which has nothing to do with the issuer's creditworthiness.

### Sources — Section 6
- [Zhiguo He (University of Chicago) — Credit Risk: Intro and Merton Model](https://www.saif.sjtu.edu.cn/facultylist/zghe/CreditRisk_Intro&Merton.pdf)
- [MathWorks — Default Probability Using the Merton Model for Structural Credit Risk](https://www.mathworks.com/help/risk/default-probability-using-the-merton-model-for-structural-credit-risk.html)
- [SFU — Lecture 9: Option Adjusted Spread Analysis (OAS)](https://www.sfu.ca/~poitras/411_lec9.pdf)
- [ICE BofA US High Yield Index OAS — FRED series page and methodology notes](https://fred.stlouisfed.org/series/BAMLH0A0HYM2)

---

## 7. Financial conditions indices: dynamic factor models

### 7.1 The general dynamic factor model (DFM)

The statistical framework behind both the Chicago Fed's NFCI and (in spirit) the broader family
of coincident/leading activity indices traces to James Stock and Mark Watson's dynamic factor
model work. The model has two equations. A **factor (state) equation**, describing how a small
number of latent factors evolve:

$$
f_t = \Phi(L) f_{t-1} + H\varepsilon_t
$$

And an **observation equation**, describing how each of the many observed series loads onto the
latent factor(s):

$$
X_t = \Lambda f_t + v_t
$$

where $X_t$ is the (large) vector of observed series, $\Lambda$ is a matrix of factor loadings,
and $v_t$ is an idiosyncratic, series-specific residual. The latent factor $f_t$ is typically
extracted via the **Kalman filter**. The foundational insight (Stock & Watson, 1989, building a
coincident index from four monthly series) is that a handful of latent factors can explain most
of the *common* co-movement across dozens or hundreds of noisy individual series, letting you
distill them into one clean signal ([Stock & Watson, "Dynamic Factor Models," Chapter for the
Oxford Handbook of Economic Forecasting](https://www.princeton.edu/~mwatson/papers/Stock_Watson_DFM_HOM_030916.pdf)).

### 7.2 The NFCI specifically

The Chicago Fed's NFCI (Brave & Butters, "Diagnosing the Financial System: Financial Conditions
and Financial Stress," Chicago Fed Working Paper, with a 2014 technical update) extracts a
**single latent factor** from **105 weekly series**, organized into three conceptual families:

- **Risk indicators** — volatility and funding risk in the financial sector; tend to be
  *coincident* with financial stress.
- **Credit indicators** — credit conditions in the nonfinancial sector; tend to be *lagging*.
- **Leverage indicators** — debt/equity measures in both sectors; tend to be *leading*.

Each series' relative weight in the extracted factor is estimated by **maximum likelihood** and
is allowed to vary over time as a function of the instantaneous covariance structure among the
105 series — the weighting is not fixed by an analyst's judgment call, it's estimated
statistically and adapts as relationships between series shift. The resulting index is normalized
to **zero mean, unit standard deviation** over the full sample history back to 1971
([Federal Reserve Bank of Chicago — About the NFCI](https://www.chicagofed.org/research/data/nfci/about); [Chicago Fed — NFCI FAQs](https://www.chicagofed.org/-/media/publications/nfci/nfci-faqs-pdf.pdf)).

### 7.3 The Goldman Sachs FCI: a fundamentally different construction philosophy

Where NFCI is *purely statistical* (let the data determine the weights via a factor model), the
Goldman Sachs FCI is **structurally/economically weighted**: it combines just five variables —
policy rate, long-term government bond yield, corporate credit spread, an equity-valuation
measure, and the trade-weighted exchange rate — with weights chosen so that each variable's
contribution matches its **estimated causal effect on GDP growth**, derived from the Federal
Reserve Board's own FRB/US structural macro model combined with Goldman's modeling (Hatzius,
"Financial Conditions: A Unified Approach," Goldman Sachs Global Economics Analyst, Sept. 2016).
The key published calibration: **a one-point tightening in the FCI associates with roughly one
percentage point less GDP growth over the following year** — meaning the FCI's *level* is
directly interpretable as a growth headwind/tailwind estimate, not just an abstract z-score
([Goldman Sachs — Our New G10 Financial Conditions Indices](https://www.gspublishing.com/content/research/en/reports/2017/04/20/c10f888f-4faa-4ffc-b4c2-518cf5ffffe3.html)).
Over time GS has reduced the policy-rate weight and increased the weight on long-term rates and
corporate spreads, reflecting an updated read on which channels actually transmit into real
activity most strongly.

**Why this distinction matters for interpretation:** NFCI tells you "conditions are unusually
tight/loose relative to history" (a statistical statement); a GDP-weighted FCI like Goldman's
tells you "conditions are subtracting/adding roughly $X$ points of GDP growth" (a causal,
economically-scaled statement). They will often move together but are not the same kind of
number, and conflating them risks over-interpreting NFCI's z-score as if it had a GDP-point
scale, which it does not by construction.

### Sources — Section 7
- [Stock & Watson — Dynamic Factor Models (Oxford Handbook of Economic Forecasting chapter)](https://www.princeton.edu/~mwatson/papers/Stock_Watson_DFM_HOM_030916.pdf)
- [Federal Reserve Bank of Chicago — About the NFCI](https://www.chicagofed.org/research/data/nfci/about)
- [Federal Reserve Bank of Chicago — National Financial Conditions Index FAQs](https://www.chicagofed.org/-/media/publications/nfci/nfci-faqs-pdf.pdf)
- [Goldman Sachs — Our New G10 Financial Conditions Indices](https://www.gspublishing.com/content/research/en/reports/2017/04/20/c10f888f-4faa-4ffc-b4c2-518cf5ffffe3.html)
- [Princeton/NBER — Financial Conditions Indexes: A Fresh Look After the Financial Crisis (Hatzius, Hooper, Mishkin, Schoenholtz, Watson), NBER WP 16150](https://www.nber.org/system/files/working_papers/w16150/w16150.pdf)

---

## 8. FX: interest-rate parity and the forward premium puzzle

### 8.1 Covered interest parity (CIP) — a no-arbitrage identity

$$
F_t = S_t \cdot \frac{1 + i_{\text{domestic}}}{1 + i_{\text{foreign}}}
$$

where $S_t$ is the spot rate and $F_t$ is the forward rate for the same currency pair. This is a
**no-arbitrage condition**, not a behavioral theory: if it didn't hold, you could borrow in the
low-rate currency, convert spot, invest in the high-rate currency, and simultaneously lock in the
forward conversion back, for a riskless profit. CIP holds extremely tightly in normal times for
freely-convertible currencies, because it's enforced by pure arbitrage.

### 8.2 Uncovered interest parity (UIP) — the behavioral, and famously broken, cousin

UIP asks the harder question: does the interest-rate differential *predict the actual future
change* in the spot rate (not the forward, the realized future spot)? The hypothesis:

$$
\mathbb{E}_t[S_{t+1}] - S_t \approx i_{\text{domestic}} - i_{\text{foreign}}
$$

Testing this empirically means regressing realized depreciation on the interest differential and
checking for a slope of 1. Eugene Fama's 1984 paper found the opposite: **the estimated slope is
typically negative** — the higher-interest-rate currency tends to *appreciate* further, not
depreciate to offset the rate gap, which is the exact opposite of what naive UIP predicts. This
is the **"Fama puzzle"** / forward premium puzzle, one of the most robust anomalies in
international finance, and it's the academic foundation for the entire **FX carry trade**
strategy (borrow low-yield currency, hold high-yield currency, profit both from the rate
differential *and*, historically, from the currency's tendency to appreciate rather than
depreciate) ([Chinn, "The New Fama Puzzle" and "The Fama Puzzle at 40"](https://econbrowser.com/archives/2019/12/the-fama-puzzle-at-40); [CEPR VoxEU summary](https://cepr.org/voxeu/columns/new-fama-puzzle)).

**Why this matters for reading AUD/USD and USD/JPY as risk proxies in this project:** if UIP held
cleanly, interest-rate differentials alone would tell you the expected FX path and a currency's
FX moves wouldn't carry extra "risk sentiment" information beyond the rate differential itself.
Because UIP empirically fails and carry dynamics dominate instead, currency pairs *do* carry
independent risk-sentiment signal — a sharp AUD/USD selloff isn't just "the market repricing
Australian rates," it's often "the market unwinding carry positions under risk-off pressure,"
which is precisely the behavioral (not pure-parity) mechanism that makes AUD/USD a genuinely
useful risk-proxy tracker rather than a redundant restatement of the RBA-Fed rate differential.

### Sources — Section 8
- [Federal Reserve Board IFDP 752 — Uncovered Interest Parity: It Works, But Not For Long](https://www.federalreserve.gov/pubs/ifdp/2003/752/revision/ifdp752r.pdf)
- [Chinn — The Fama Puzzle at 40, *Econbrowser*](https://econbrowser.com/archives/2019/12/the-fama-puzzle-at-40)
- [Chinn — The New Fama Puzzle, CEPR VoxEU](https://cepr.org/voxeu/columns/new-fama-puzzle)

---

## 9. Volatility indices: exact construction of VIX and MOVE

### 9.1 VIX: model-free implied variance

The pre-2003 VIX used a Black-Scholes-model-dependent construction. The **current methodology**
(introduced 2003, in collaboration with Goldman Sachs) is explicitly **model-free**: it doesn't
assume Black-Scholes or any particular option-pricing model. It builds on the theoretical result
of **Britten-Jones & Neuberger (2000, *Journal of Finance*)**, who showed that under a pure
diffusion assumption (no jumps), the risk-neutral expected variance over a horizon can be
recovered *exactly* from a continuum of European option prices across all strikes, with no model
assumptions about the volatility process itself needed beyond "diffusion, no jumps" — building on
the earlier variance-swap replication insight of Demeterfi, Derman, Kamal & Zou (1999) and the
even earlier state-price density work of Breeden & Litzenberger (1978).

The practical CBOE formula aggregates a wide strip of out-of-the-money S&P 500 puts and calls
across many strikes, at both the near-term and next-term expirations, into a single **30-day
variance** estimate (then annualized and square-rooted to report as a volatility percentage). The
underlying "VIX integral" is the exact price of a *tradable* portfolio of these options and the
*approximate* price of an (largely untraded) variance swap, computed numerically via Simpson's
rule over the strike grid ([official CBOE Volatility Index Mathematics Methodology document](https://cdn.cboe.com/resources/indices/Cboe_Volatility_Index_Mathematics_Methodology.pdf); [official CBOE Volatility Index Methodology whitepaper](https://cdn.cboe.com/resources/indices/Volatility_Index_Methodology_Cboe_Volatility_Index.pdf); primary academic source: Britten-Jones & Neuberger, "Option Prices, Implied Price Processes,
and Stochastic Volatility," *Journal of Finance* 55(2), 2000).

**Why "model-free" matters practically:** because VIX doesn't assume a specific option-pricing
model, it isn't invalidated when the market's actual volatility dynamics violate Black-Scholes
assumptions (which they do — real markets have fat tails, jumps, and volatility clustering that
Black-Scholes ignores). This is a meaningfully more robust construction than a naive
Black-Scholes-implied-vol average would be.

### 9.2 MOVE: the Black (1976) analogue for rates

Where VIX prices options on a *spot* index (S&P 500), Treasury options are naturally options on
**futures/forward rates**, which calls for the **Black (1976) model** rather than Black-Scholes.
Black's formula for a European call:

$$
c = R \cdot \Phi(d_+) - K \cdot \Phi(d_-), \qquad d_\pm = \frac{\ln(R/K) \pm \tfrac{\sigma^2}{2}T}{\sigma\sqrt{T}}
$$

where $R$ is the forward/futures price (here, effectively the forward rate), $K$ the strike, and
the drift term vanishes because a forward price already embeds the cost of carry — that's the
whole point of the Black-76 modification relative to Black-Scholes ([Black, 1976, summarized
formally at GlynHolton.com's derivation notes](https://www.glynholton.com/notes/black_1976/); [Wikipedia — Black model](https://en.wikipedia.org/wiki/Black_model)).

The MOVE index applies this framework to a basket of **one-month at-the-money options on the
2-year, 5-year, 10-year, and 30-year Treasury**, weighted **20% / 20% / 40% / 20%** respectively
— deliberately overweighting the 10-year, the point on the curve most sensitive to both growth
and inflation expectations simultaneously (the "belly" convention). The index value is the
weighted average of the four points' implied normal (basis-point) yield volatility, annualized
([ICE Data Indices — MOVE Index official page](https://developer.ice.com/fixed-income-data-services/catalog/ice-data-indices-move-index); [weighting confirmed via independent explainer](https://www.cityindex.com/en-uk/news-and-analysis/move-index/)).

### Sources — Section 9
- [CBOE — Volatility Index Mathematics Methodology (official)](https://cdn.cboe.com/resources/indices/Cboe_Volatility_Index_Mathematics_Methodology.pdf)
- [CBOE — Volatility Index Methodology whitepaper (official)](https://cdn.cboe.com/resources/indices/Volatility_Index_Methodology_Cboe_Volatility_Index.pdf)
- Britten-Jones, M. & Neuberger, A. (2000). "Option Prices, Implied Price Processes, and Stochastic Volatility." *Journal of Finance*, 55(2), 839–866.
- [GlynHolton.com — Black (1976) Option Pricing Formula, derivation notes](https://www.glynholton.com/notes/black_1976/)
- [ICE Data Indices — MOVE Index, official product page](https://developer.ice.com/fixed-income-data-services/catalog/ice-data-indices-move-index)

---

## 10. Equity breadth: the Fama-French size factor

### 10.1 The three-factor model

Fama & French (1993) extended the CAPM by showing market beta alone leaves systematic return
patterns unexplained, adding two empirical factors:

$$
R_i - R_f = \alpha + \beta_m(R_m - R_f) + \beta_{smb}\cdot \text{SMB} + \beta_{hml}\cdot \text{HML} + \varepsilon_i
$$

**SMB** ("Small Minus Big") is constructed as the return spread between a portfolio of
small-market-cap stocks and a portfolio of large-market-cap stocks (typically formed by sorting
all stocks and splitting at the median). Historically, SMB has carried a premium of roughly
**1.5–3.5% annually** in long-run U.S. data since 1926, though this premium has been notably
weaker and less consistent in more recent decades — an important caveat, not a settled constant
([Fama & French, cited via Corporate Finance Institute summary and Medium technical walkthrough](https://corporatefinanceinstitute.com/resources/valuation/fama-french-three-factor-model/); primary paper: Fama, E.F. & French, K.R. (1993). "Common Risk Factors in the Returns on
Stocks and Bonds." *Journal of Financial Economics*, 33(1), 3–56).

### 10.2 Why this justifies tracking the Russell 2000 as a distinct signal

The economic mechanism behind SMB being a priced risk factor (rather than just noise) is that
small firms are genuinely riskier along dimensions the market compensates for: they typically
have **less access to public debt markets** (relying more on floating-rate bank credit, making
them more interest-rate-sensitive on the financing side), **less pricing power and
diversification** (more exposed to a single product line, region, or customer concentration), and
**thinner balance-sheet buffers**. This is precisely why a Russell-2000-vs-S&P-500 divergence is
informative in a macro report: if large caps rally while small caps lag, that's consistent with a
market pricing in *higher* financing costs or credit-availability stress specifically hitting the
more rate-sensitive, less-diversified cohort — a "quality/large-cap flight" signature — rather
than a broad-based, healthy risk-on move that would normally lift both cohorts together.

### Sources — Section 10
- Fama, E.F. & French, K.R. (1993). "Common Risk Factors in the Returns on Stocks and Bonds." *Journal of Financial Economics*, 33(1), 3–56.
- [Corporate Finance Institute — Fama-French Three-Factor Model, Components, Formula & Uses](https://corporatefinanceinstitute.com/resources/valuation/fama-french-three-factor-model/)
- [arXiv — The "Size Premium" in Equity Markets: Where Is the Risk? (survey of the weakened recent-decades SMB premium)](https://arxiv.org/pdf/1708.00644)

---

## 11. Commodities: theory of storage, gold's real-rate model, and copper

### 11.1 The theory of storage (why WTI and Brent can diverge)

Developed by Holbrook Working (1933, 1949) and extended by Nicholas Kaldor (1939), who introduced
the **convenience yield** concept. The core pricing relationship:

$$
F_{t,T} = S_t \, e^{(r + u - y)(T-t)}
$$

(continuous-compounding form; discretely: futures price = spot + storage costs − convenience
yield, compounded at the risk-free rate). Here $u$ is the storage cost rate and $y$ is the
**convenience yield** — the non-monetary benefit of holding the *physical* commodity rather than
a futures claim on it (the option value of being able to meet an unexpected demand spike, avoid a
production stoppage, or exploit a regional shortage immediately rather than waiting for futures
delivery). Convenience yield is **low when inventories are abundant** (little benefit to holding
extra physical barrels when supply is plentiful) and **rises sharply as inventories shrink**
(physical barrels become valuable precisely because they're scarce) ([Wikipedia summary of theory
of storage, citing Working and Kaldor's original contributions](https://en.wikipedia.org/wiki/Theory_of_storage); [NBER Working Paper 13249, "The Fundamentals of Commodity Futures Returns" (Gorton, Hayashi & Rouwenhorst)](https://www.nber.org/system/files/working_papers/w13249/w13249.pdf)).

Because WTI (Cushing, Oklahoma delivery) and Brent (North Sea, the reference for most
internationally-traded crude) sit in **different physical delivery/storage systems** with
different regional inventory levels and different convenience yields at any given moment, the
theory of storage directly predicts they need not move in lockstep — a regional inventory
disruption (a pipeline outage at Cushing, a Middle East shipping chokepoint threat affecting
Brent-referenced grades specifically) shows up as a **change in one region's convenience yield**
without necessarily affecting the other's, mechanically producing a WTI-Brent spread move. This
is the rigorous version of the "two oil benchmarks, not redundant" point from the companion guide.

### 11.2 Gold: the Barsky-Summers real-rate model

Barsky & Summers (1988) modeled gold not as a monetary asset directly but as a **non-monetary
durable good** providing an ongoing stream of "consumption services" (akin to jewelry, art, or a
store-of-value convenience) — and derived a theoretical inverse relationship between the *real*
interest rate and the (log) equilibrium relative price of gold. Intuition: gold pays no coupon or
dividend, so its opportunity cost of holding is the real yield foregone by not holding a
real-rate-bearing asset instead; when real rates rise, gold becomes relatively less attractive
and its equilibrium price falls, and vice versa. This framework was originally built to explain
the historical **"Gibson's Paradox"** — the puzzling positive correlation between the price level
and nominal interest rates observed under the pre-WWI gold standard — and it held up reasonably
well empirically over 1974–1984 in the original study
([Barsky & Summers (1988), "Gibson's Paradox and the Gold Standard," *Journal of Political
Economy*, 96(3)](https://www.journals.uchicago.edu/doi/abs/10.1086/261550)).

A complementary, more recent empirical treatment: Erb & Harvey's NBER working paper "The Golden
Dilemma" examines gold's relationship with inflation directly and documents a robust negative
correlation between TIPS real yields and gold prices over the past several decades — consistent
with, and a modern empirical update to, the Barsky-Summers real-rate mechanism
([Erb & Harvey, NBER Working Paper 18706, "The Golden Dilemma"](https://www.nber.org/system/files/working_papers/w18706/w18706.pdf)).
This is the rigorous foundation for the "gold as a real-rate proxy" framing in the companion
guide — it isn't loose financial-media pattern-matching, it's a specific, published, testable
economic mechanism.

### 11.3 Copper as a leading indicator — what the evidence actually supports

The empirical case for "Dr. Copper": copper prices have been found to correlate with global
industrial production with roughly a **1–3 month lead** in more recent LME data (1990–2024
samples), and copper's own real rate of return has been shown to be a significant leading
indicator of producer-price-index dynamics and broader economic activity in some studies ([CME
Group, "Copper: A Leading Indicator for Growth"](https://www.cmegroup.com/education/whitepapers/copper-a-leading-indicator-for-growth); [independent academic-adjacent summary of copper-industrial-production correlation studies](https://eco3min.fr/en/qa/copper-prices-economic-growth/)).
The mechanism cited: copper's short-run supply is relatively **inelastic** (new mine capacity
takes years to bring online), so short-run price swings are driven disproportionately by
**demand-side** shifts, making price a cleaner demand signal than for commodities with more
elastic supply response.

**The honest caveat, which a university-level treatment shouldn't skip:** the same research
explicitly flags that treating copper as a **precisely-timed** leading indicator is a common
error — it tends to *confirm* trends roughly in real time and only occasionally leads by the
cited 1-3 months, rather than reliably calling turning points in advance. Use it as one corroborating
data point in a broader growth read, not as a standalone timing signal.

### Sources — Section 11
- [Wikipedia — Theory of Storage (summarizing Working 1933/1949, Kaldor 1939)](https://en.wikipedia.org/wiki/Theory_of_storage)
- [NBER Working Paper 13249 — Gorton, Hayashi & Rouwenhorst, "The Fundamentals of Commodity Futures Returns"](https://www.nber.org/system/files/working_papers/w13249/w13249.pdf)
- Barsky, R.B. & Summers, L.H. (1988). "Gibson's Paradox and the Gold Standard." *Journal of Political Economy*, 96(3), 528–550.
- [NBER Working Paper 18706 — Erb & Harvey, "The Golden Dilemma"](https://www.nber.org/system/files/working_papers/w18706/w18706.pdf)
- [CME Group — Copper: A Leading Indicator for Growth](https://www.cmegroup.com/education/whitepapers/copper-a-leading-indicator-for-growth)

---

## Appendix — Formula Quick Reference

| Concept | Formula | Section |
|---|---|---|
| Laspeyres price index | $L_t = \dfrac{\sum_i p_{i,t}q_{i,0}}{\sum_i p_{i,0}q_{i,0}}$ | 1.1 |
| CPI geometric-mean (elementary level) | $I_t^{geo} = \prod_i (p_{i,t}/p_{i,0})^{w_{i,0}}$ | 1.1 |
| Fisher ideal index (PCE, chain-weighted GDP) | $F_t = \sqrt{L_t \times P_t}$ | 1.1, 2.2 |
| GDP expenditure identity | $Y = C + I + G + (X-M)$ | 2.1 |
| Okun's Law (original) | $\Delta u_t = -0.36(g_t - g^*)$ | 3.2 |
| Sahm Rule | $\overline{u}_{3m,t} - \min_{t-12\le s\le t}\overline{u}_{3m,s} \ge 0.50$ | 3.4 |
| Expectations Hypothesis | $y_t^{(n)} = \tfrac{1}{n}\sum_k \mathbb{E}_t[y_{t+k}^{(1)}] + \phi^{(n)}$ | 4.1 |
| Estrella-Mishkin recession probit | $P = \Phi(-0.5333 - 0.6629\cdot\text{spread}_{3m10y})$ | 4.2 |
| Nelson-Siegel curve | $R_t(\tau) \approx \beta_0 + \beta_1[\cdots] + \beta_2[\cdots]$ | 4.3 |
| Fisher equation | $i = r + \pi^e$ | 5.1 |
| TIPS breakeven decomposition | $\text{Breakeven} = \mathbb{E}[\pi] + \text{IRP} - \text{LP}$ | 5.2 |
| Merton distance-to-default | $DD = \dfrac{\ln(V/D) + (\mu - \sigma^2/2)T}{\sigma\sqrt{T}}$ | 6.1 |
| Covered interest parity | $F_t = S_t \cdot \dfrac{1+i_{dom}}{1+i_{for}}$ | 8.1 |
| Uncovered interest parity | $\mathbb{E}_t[S_{t+1}] - S_t \approx i_{dom} - i_{for}$ | 8.2 |
| Black (1976) call price | $c = R\Phi(d_+) - K\Phi(d_-)$ | 9.2 |
| Fama-French three-factor | $R_i - R_f = \alpha + \beta_m(R_m-R_f) + \beta_{smb}\text{SMB} + \beta_{hml}\text{HML}$ | 10.1 |
| Theory of storage | $F_{t,T} = S_t\,e^{(r+u-y)(T-t)}$ | 11.1 |
