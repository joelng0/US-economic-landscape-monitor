# Evidence base — defending the design

Organised by **the design decision each source defends**, not alphabetically, so
a challenge to a specific choice maps straight to a citation.

**Section E collects evidence that cuts AGAINST the design.** That section
matters most: a design whose author has already found its strongest objections
survives review; one whose critic finds them first does not. Cite E yourself.

Companion documents: `docs/product-1-landscape-monitor.md`,
`docs/product-2-shadow-book.md`. Decision narrative: `DEVLOG.md` 2026-08-03.

---

## A · Foundations of the whole approach

### A1 — "News measures salience, not importance"

**Defends:** the three-legs architecture; not ranking on news volume; the
credibility filter and dedup.

- Gentzkow, Kelly & Taddy, *Text as Data*, **Journal of Economic Literature**
  57(3), 2019 — <https://www.nber.org/system/files/working_papers/w23276/w23276.pdf>
  The standard methodological reference for text as an economic input, and for
  why text needs heavy processing before it carries signal.
- *Research on the Development and Application of the GDELT Event Database*,
  **Data** 10(10), 2025 — <https://www.mdpi.com/2306-5729/10/10/158>
  **The number that justifies the filter:** comprehensive global coverage but
  key-field accuracy only ~55%, redundancy up to ~20%. Deduplication and
  correction explicitly recommended before research or industrial use.
- *Lifting the Veil on the Use of Big Data News Repositories*, **Communication
  Methods and Measures**, 2022 —
  <https://www.tandfonline.com/doi/full/10.1080/19312458.2022.2128099>
  News repositories carry in-built biases; the data are "never raw but always
  cooked".

**Use it:** the ~90% junk estimate in our own docs is consistent with published
evaluation. The allowlist and leader clustering are the documented *minimum* for
using this source at all.

### A2 — "Price reaction is a surprise detector" — and its limits

**Defends** the use of cross-asset moves to gauge importance. **Also bounds it.**

- Kuttner, *Monetary Policy Surprises and Interest Rates: Evidence from the Fed
  Funds Futures Market*, **JME** 47(3), 2001 — the founding use of
  futures-implied surprises to separate expected from unexpected policy.
- Gürkaynak, Sack & Swanson, *Do Actions Speak Louder Than Words?*, **IJCB**
  1(1), 2005 — composite measures across the first year of the term structure;
  establishes that policy news has more than one dimension.
- Nakamura & Steinsson, *High-Frequency Identification of Monetary
  Non-Neutrality: The Information Effect*, **QJE** 133(3), 2018 —
  <https://eml.berkeley.edu/~enakamura/papers/realrate.pdf>
  The modern standard: a **30-minute window**, 10 minutes before an FOMC
  announcement to 20 after, across five interest-rate futures.
- Bauer & Swanson, *A Reassessment of Monetary Policy Surprises and
  High-Frequency Identification*, **NBER Macro Annual** 37, 2023 —
  <https://www.nber.org/system/files/working_papers/w29939/w29939.pdf>
  Useful for showing you know the method's own contested edges.

**Be honest about this one.** Daily close-to-close cannot separate an
announcement from everything else that day. Our proxy is genuinely weaker than
the standard, and we should say so first. Mitigation: for *scheduled releases*,
nowcast-surprise is a direct measure independent of price reaction, so the
weakness is confined to policy communication and unscheduled events.

### A3 — Real-time data and vintages

**Defends:** the vintage resolver; treating revisions as news; the longitudinal
claim.

- Orphanides, *Monetary Policy Rules Based on Real-Time Data*, **AER** 91(4),
  2001 — the canonical demonstration that real-time output-gap mismeasurement,
  not policymaker error, drove the policy mistakes behind the Great Inflation.
  The single most persuasive argument for vintages available.
- Croushore & Stark, *A Real-Time Data Set for Macroeconomists*, **Journal of
  Econometrics** 105(1), 2001 — establishes real-time datasets as standard
  practice.
- **ALFRED** — <https://alfred.stlouisfed.org/> — the vintage archive itself.
- McCracken & Ng, *FRED-MD: A Monthly Database for Macroeconomic Research*,
  **JBES** 34(4), 2016 —
  <https://files.stlouisfed.org/files/htdocs/fred-databases/fredmd.pdf>
  A curated, transformation-coded panel with monthly vintages.

---

## B · Product 1 — the economist's design

### B1 — Nowcasting: why "the present" needs inference

- Giannone, Reichlin & Small, *Nowcasting: The Real-Time Informational Content of
  Macroeconomic Data*, **JME** 55(4), 2008 — the founding paper.
- Bok, Caratelli, Giannone, Sbordone & Tambalotti, *Macroeconomic Nowcasting and
  Forecasting with Big Data*, NY Fed Staff Report 830 —
  <https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr830.pdf>
  Includes attribution of forecast changes to individual releases.
- NY Fed Staff Nowcast methodology —
  <https://www.newyorkfed.org/research/policy/nowcast/methodology.html> ·
  reference code — <https://github.com/FRBNY-TimeSeriesAnalysis/Nowcasting>
- Lewis, Mertens, Stock & Trivedi — the **Weekly Economic Index** (FRED: `WEI`),
  built precisely because monthly and quarterly data cannot answer "what is
  happening now".

**Use it:** Product 1 is not an invented category. It is a small automated
nowcasting-plus-narrative system, and both halves have published precedent.

### B2 — Why trimmed-mean and median inflation, not just core

- Bryan & Cecchetti, *Measuring Core Inflation*, NBER 1994 —
  <https://www.nber.org/system/files/chapters/c8333/c8333.pdf>
  **A theoretical result, not a heuristic.** Under asymmetric supply disturbances
  with costly price adjustment, skewness in the cross-sectional distribution of
  price changes injects substantial noise into the aggregate at high frequencies.
  Limited-influence estimators — median, trimmed means — are therefore superior
  short-run core measures. The median CPI also correlates better with money
  growth and forecasts better than CPI ex-food-and-energy.
- Bryan & Cecchetti, *Efficient Inflation Estimation*, NBER WP 6183, 1997 —
  <https://www.nber.org/system/files/working_papers/w6183/w6183.pdf>
- Bryan & Meyer, *Are Some Prices in the CPI More Forward Looking Than Others? We
  Think So*, Cleveland Fed Economic Commentary, 2010 —
  <https://www.atlantafed.org/research/inflationproject/stickyprice>
  Infrequently-adjusted prices must embed expectations of future inflation to a
  greater degree than frequently-reset ones.
- *Trimmed-Mean Inflation Statistics: Just Hit the One in the Middle*, Cleveland
  Fed WP 12-17R.
- Clark, *Comparing Measures of Core Inflation*, KC Fed, 2001 —
  <https://www.kansascityfed.org/documents/1417/2001-Comparing%20Measures%20of%20Core%20Inflation.pdf>

**In one line:** core CPI drops food and energy *whatever they are doing*; the
median drops whatever happens to be extreme *this month*. The second is the
statistically principled version of the first.

### B3 — Why the labour additions, and the V/U ratio specifically

- Blanchard, Domash & Summers, *Bad News for the Fed from the Beveridge Space*,
  PIIE Policy Brief 22-7, 2022 — argued a soft landing was essentially
  impossible: vacancies have never historically fallen substantially without a
  significant rise in unemployment. **V/U stood at a record 2.0 in July 2022** and
  was the centre of the argument.
- Figura & Waller, *What does the Beveridge curve tell us about the likelihood of
  a soft landing?*, FEDS Notes, July 2022 —
  <https://www.federalreserve.gov/econres/notes/feds-notes/what-does-the-beveridge-curve-tell-us-about-the-likelihood-of-a-soft-landing-20220729.htm>
  The counter-argument: from an unusually high V/U, vacancies can fall with a
  much smaller hiring impact; 7% → 4.6% implies ~1pp or less of unemployment.
- FEDS 2024-073 —
  <https://www.federalreserve.gov/econres/feds/files/2024073pap.pdf>
- *Finding a Soft Landing along the Beveridge Curve*, SF Fed Economic Letter
  2022-24 — <https://www.frbsf.org/wp-content/uploads/el2022-24.pdf>

**Use it:** the most consequential macro debate of recent years was conducted
*entirely in V/U's terms*, between a former IMF chief economist, a former
Treasury Secretary, and a sitting Fed Governor. A monitor that cannot see V/U
cannot see that debate.

### B4 — Diffusion indices, breadth, and factor structure

- Stock & Watson, *Macroeconomic Forecasting Using Diffusion Indexes*, **JBES**
  20(2), 2002 — the foundational treatment; direct ancestor of every index below.
- Brave & Butters, *Diagnosing the Financial System*, Chicago Fed — the NFCI
  methodology: a weighted common factor from **105 weekly series** across three
  families (risk, credit, leverage), normalised since 1971.
- *Introducing the Chicago Fed's New Adjusted National Financial Conditions
  Index*, Chicago Fed Letter 386, 2017 —
  <https://www.chicagofed.org/publications/chicago-fed-letter/2017/386>
  **Defends the `ANFCI` recommendation directly:** it isolates the component of
  financial conditions *unrelated to economic conditions*.
- Monin, *The OFR Financial Stress Index*, **Risks** 7(1), 2019 —
  <https://www.financialresearch.gov/working-papers/files/OFRwp-17-04_The-OFR-Financial-Stress-Index.pdf>
  33 variables, five categories, dynamic factor model whose single latent factor
  ≈ the first principal component; decomposable by category and region.
- Holló, Kremer & Lo Duca, *CISS — A Composite Indicator of Systemic Stress*, ECB
  WP 1426, 2012 — <https://www.ecb.europa.eu/pub/pdf/scpwps/ecbwp1426.pdf>
  Aggregation weighted by *time-varying cross-correlation*, so simultaneous
  stress counts for more; plus empirical-CDF homogenisation and recursive
  real-time computation.

### B5 — Recession indicators

- Estrella & Mishkin, *The Yield Curve as a Predictor of U.S. Recessions*, NY Fed
  **Current Issues** 2(7), 1996 —
  <https://www.newyorkfed.org/medialibrary/media/research/current_issues/ci2-7.pdf>
- *Predicting Recession Probabilities Using the Slope of the Yield Curve*, FEDS
  Notes, 2018 —
  <https://www.federalreserve.gov/econres/notes/feds-notes/predicting-recession-probabilities-using-the-slope-of-the-yield-curve-20180301.html>
- Sahm, *Direct Stimulus Payments to Individuals*, Hamilton Project, 2019 — origin
  of the Sahm rule, now FRED `SAHMREALTIME` / `SAHMCURRENT`.
- NBER Business Cycle Dating Committee procedures — on why no single indicator
  and no mechanical two-quarter rule is used.

### B6 — Institutional practice for the synthesis step

- **Beige Book** —
  <https://www.federalreserve.gov/monetarypolicy/publications/beige-book-default.htm>
  · FAQs — <https://www.chicagofed.org/research/data/beige-book/beige-book-faqs>
  Twelve districts write their own chapter; **one Reserve Bank writes the
  national summary on a rotating basis**. Essentially no statistics. Contradiction
  between districts is *stated*, not reconciled.
- **PIMCO investment process** — <https://www.pimco.com/us/en/about-us/our-process>
  Annual Secular Forum plus three Cyclical Forums feeding an Investment Committee
  that distils views into risk targets. **Macro disagreement resolves on a
  quarterly clock**, which is why a daily editor cannot be asked to do it.
- Bank of England MPC dissent — <https://ideas.repec.org/p/pra/mprapa/9100.html>
  ~15% of votes were dissents in the MPC's first decade. Contrast the ECB, which
  publishes neither votes nor detailed minutes —
  <https://www.bruegel.org/blog-post/evolution-ecb-governing-councils-decision-making>
  A live institutional fork on whether to expose disagreement.
- **IMF World Economic Outlook** — <https://www.imf.org/en/publications/weo>
  Country desks work from *internationally consistent assumptions* — conflict
  prevention upstream rather than resolution downstream.
- Credit rating committees — *The Uses and Abuses of Sovereign Credit Ratings*,
  IMF GFSR Ch.3 —
  <https://www.elibrary.imf.org/display/book/9781589069480/ch003.xml>
  **"The actual rating is not a mechanical weighting of these factors."** An
  industry under regulatory supervision that publishes a scorecard and then says
  the committee is not bound by it — the scorecard exists to make departures
  visible, not to decide.
- Scherer on IC group biases —
  <https://www.top1000funds.com/organisational-design/governance/why-traditional-investment-committees-can-amplify-group-biases/>
  Information cascades ("someone speaks first — usually the CIO"), group
  polarization, disposition effect. The recommended fix — independent assessment
  *before* group discussion — is what our seven parallel desks achieve by
  construction.
- **BIS Quarterly Review** — <https://www.bis.org/quarterlyreviews/index.htm>
  The best free example of the target artifact: quantitative cross-market data
  plus written narrative.

---

## C · Product 2 — the market participant's design

### C1 — "What's priced" as the object of analysis

- Adrian, Crump & Moench, *Pricing the Term Structure with Linear Regressions*,
  **JFE** 110(1), 2013 —
  <https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr340.pdf>
  The five-factor no-arbitrage model behind the NY Fed's daily term-premium
  series.
- *Treasury Term Premia: 1961–Present*, Liberty Street Economics —
  <https://libertystreeteconomics.newyorkfed.org/2014/05/treasury-term-premia-1961-present/>
  The accessible version, with the data.
- Kuttner (2001), as A2 — the original demonstration that only the *unexpected*
  component of policy moves markets.

**In one line:** being right about the economy earns nothing if the curve already
prices it. Not a stylistic preference — the reason the surprise literature exists.

### C2 — Carry, momentum, value as the benchmark

- Moskowitz, Ooi & Pedersen, *Time Series Momentum*, **JFE** 104(2), 2012 —
  <https://w4.stern.nyu.edu/facdir/lpederse/papers/TimeSeriesMomentum.pdf>
  Documented across **58 liquid instruments** in equity index, currency,
  commodity and bond futures. Persistence at 1–12 months, partially reversing
  thereafter; a diversified portfolio delivers substantial abnormal returns with
  little exposure to standard factors.
- Asness, Moskowitz & Pedersen, *Value and Momentum Everywhere*, **Journal of
  Finance** 68(3), 2013 —
  <https://pages.stern.nyu.edu/~lpederse/papers/ValMomEverywhere.pdf>
  Consistent premia across eight markets with strong common factor structure.
- Koijen, Moskowitz, Pedersen & Vrugt, *Carry*, **JFE** 127(2), 2018.

**Use it:** these are documented, replicated, low-cost return sources in exactly
the instruments we would trade. Any claim that an LLM macro pipeline adds value
must be measured *against* them, not in isolation.

### C3 — Joint cross-asset measurement

- Kritzman & Li, *Skulls, Financial Turbulence, and Risk Management*, **FAJ**
  66(5), 2010 — the Mahalanobis turbulence index, capturing uncharacteristically
  large moves *and* violations of the correlation structure: correlated assets
  decoupling, uncorrelated assets converging.
- Kritzman, Li, Page & Rigobon, *Principal Components as a Measure of Systemic
  Risk* (absorption ratio), **JPM** 37(4), 2011.
- Ledoit & Wolf, *A Well-Conditioned Estimator for Large-Dimensional Covariance
  Matrices*, **JMVA** 88(2), 2004 — **why shrinkage is mandatory**, not optional.

### C4 — Position sizing

- Moreira & Muir, *Volatility-Managed Portfolios*, **Journal of Finance** 72(4),
  2017 — <https://www.nber.org/system/files/working_papers/w22208/w22208.pdf>
  Scaling exposure inversely with volatility improves Sharpe across market,
  value, momentum, profitability, investment factors and currency carry.
- Harvey, Hoyle, Korgaonkar, Rattray, Sargaison & van Hemert, *The Impact of
  Volatility Targeting*, **JPM** 45(1), 2018 — the practitioner treatment,
  focused on drawdown control.
- Cederburg, O'Doherty, Wang & Yan, *On the performance of volatility-managed
  portfolios*, **JFE** 138(1), 2020 —
  <https://www.sciencedirect.com/science/article/abs/pii/S0304405X2030132X>
  **The rebuttal — cite it yourself.** Across 103 equity strategies, no
  systematic evidence that volatility management raises Sharpe ratios.
- MacLean, Thorp & Ziemba on fractional Kelly — why full Kelly is fragile to
  estimation error.

**Honest position:** volatility targeting is defensible as *risk control* —
stabilising exposure, bounding drawdown, making sizes comparable. It is **not**
defensible as a claimed source of return.

### C5 — Backtest discipline

- Bailey & López de Prado, *The Deflated Sharpe Ratio*, **JPM** 40(5), 2014 —
  <https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2460551>
- Bailey, Borwein, López de Prado & Zhu, *Pseudo-Mathematics and Financial
  Charlatanism / Backtest Overfitting*, **Notices of the AMS** 61(5), 2014 —
  <https://www.davidhbailey.com/dhbpapers/overfit-tools-at.pdf>
  Minimum Backtest Length, and the result that out-of-sample disappointment
  becomes a *predictable outcome* once enough strategies have been searched.
- Harvey, Liu & Zhu, *… and the Cross-Section of Expected Returns*, **RFS**
  29(1), 2016 — the multiple-testing correction.
- Brinson, Hood & Beebower, *Determinants of Portfolio Performance*, **FAJ**
  42(4), 1986; Brinson & Fachler, 1985 — allocation-vs-selection attribution.

### C6 — Calibration as the actual product

- Tetlock & Gardner, *Superforecasting*, 2015; the **Good Judgment Project**
  (2011–2015) — <https://en.wikipedia.org/wiki/The_Good_Judgment_Project>
  Superforecasters averaged Brier ≈ 0.166 vs ≈ 0.259; outperformed professional
  analysts with classified access by ~30%; skill persisted (~70% retention,
  cross-year correlation ~0.65). ~1.5% of ~14,300 participants reached that tier.
- Mellers, Ungar, Baron et al., *Psychological Strategies for Winning a
  Geopolitical Forecasting Tournament*, **Psychological Science** 25(5), 2014 —
  training, teaming and tracking measurably improve accuracy.
- Brier, *Verification of Forecasts Expressed in Terms of Probability*, **Monthly
  Weather Review** 78(1), 1950; Murphy (1973) for the
  calibration/resolution/uncertainty decomposition.

---

## D · The LLM layer

- Lopez-Lira & Tang, *Can ChatGPT Forecast Stock Price Movements? Return
  Predictability and Large Language Models*, **JFE**, 2026 —
  <https://arxiv.org/abs/2304.07619>
  LLMs predict market reactions from headlines without financial training;
  forecasting ability increases with model size, suggesting financial reasoning
  is an emergent capacity.
- Bybee, *Surveying Generative AI's Economic Expectations*, 2023 — LLM-elicited
  expectations reproduce features of human survey expectations.

**Two caveats to carry alongside.** First, **the edge decays**: in Lopez-Lira &
Tang's own results the strategy's annualised Sharpe falls from 6.54 in 2021Q4 to
3.68 in 2022, 2.33 in 2023, and 1.22 over Jan–May 2024, consistent with improving
price efficiency as adoption spreads. Second, see E1.

---

## E · Where the evidence cuts against the design

### E1 — LLM memorisation breaks evaluation on history

- Lopez-Lira, Tang & Zhu, *The Memorization Problem: Can We Trust LLMs' Economic
  Forecasts?*, 2025 — <https://arxiv.org/html/2504.14765>
  LLMs have memorised economic and financial data and recall exact pre-cutoff
  values. **Instructions to respect historical boundaries fail to prevent
  recall-level accuracy, and masking fails because the model reconstructs
  entities and dates from minimal context.** Under black-box access, forecasting
  ability is *non-identified* once the model has seen the outcome.
- Gao, Jiang & Yan, *Detecting Lookahead Bias in LLM Forecasts*, 2025 —
  <https://arxiv.org/pdf/2512.23847>
- *Total Recall? Evaluating the Macroeconomic Knowledge of LLMs*, Federal Reserve
  FEDS 2025-044 —
  <https://www.federalreserve.gov/econres/feds/files/2025044pap.pdf>

**Direct impact.** Eval check D as originally specified — scoring
`hawkish_dovish` against Trillion Dollar Words — uses a public, pre-cutoff,
widely-circulated FOMC dataset. It plausibly measures recall, not judgment, and
there is no prompt-level fix. Check C on historical snapshots has the same
exposure.

**The defence:** "run only when triggered, no background polling" means live
operation is always on post-cutoff data, so contamination is confined to
*evaluation on history*. Mitigations: restrict C and D to post-cutoff snapshots;
treat any pre-cutoff score as a ceiling; prefer forward-scored calibration over
retrospective benchmarking.

### E2 — Macro is a weak predictor of returns

- Welch & Goyal, *A Comprehensive Look at the Empirical Performance of Equity
  Premium Prediction*, **RFS** 21(4), 2008 — most predictors that look strong
  in-sample fail out-of-sample against a simple historical-mean benchmark. The
  reference sceptical result for anyone claiming macro predicts returns.
- Plus the volatility-targeting rebuttal (C4) and the multiple-testing
  literature (C5).

Combined with the base rate for discretionary global macro as a category, this is
why Product 2's stated goal is calibration rather than alpha. That framing is not
modesty — it is what the evidence supports.

### E3 — Our surprise proxy is second-best

See A2. Daily close-to-close cannot isolate an announcement; the standard is a
30-minute window on interest-rate futures, unreachable with free daily data.
State it before a critic does, and note the mitigation: for scheduled releases,
nowcast-surprise is direct.

### E4 — GDELT's underlying accuracy

See A1. Key-field accuracy ~55% and redundancy ~20% mean the news leg is
materially weaker evidence than the data and price legs. The architecture already
treats it that way — tier-2 discovery, credibility-filtered, clustered, never
reported as fact without corroboration. **Resist any change that promotes news to
primary evidence.**

### E5 — The buckets are a news taxonomy, not an economic framework

No citation needed — a structural observation. The seven buckets do not decompose
the economy the way an economist's framework would: no aggregate demand/supply
split, no flow-of-funds, no reaction function as a first-class object. They are a
generous pre-sort over news themes that *correlates* with shock types.

`CLAUDE.md` already says this — "buckets are a generous pre-sort, not routing" —
which is the correct defence. The failure mode to guard against is quietly
starting to treat them as an economic model. **They are a filing system.**

### E6 — Regime classification is weakly supported

Widely used by practitioners, weak as a real-time tool: identifiable cleanly only
in hindsight, least reliable exactly at transitions where it matters most,
arbitrary boundaries. Build it last, trust it least, and never let it drive other
conclusions.

---

## Still genuinely uncertain

Not resolvable by citation — flagged so they are not mistaken for settled:

- **Whether a cross-asset joint layer (turbulence, absorption) earns its place.**
  It is computed from the same instruments the desks already read, so it may add
  real information about *joint structure* or be an elaborate restatement. Cheap
  to test before it is expensive to build.
- **Whether an LLM editor beats a deterministic renderer** over the seven
  structured outputs.
- **Transmission-beta stability** — sector sensitivities are genuinely unstable;
  how badly that degrades the equity version is unknown.
- **How much vintage data changes conclusions** — the discipline is correct and
  standard; the magnitude for our series at our horizons is measured only for
  payrolls, GDP, CPI and unemployment (`DEVLOG.md` 2026-08-03).
