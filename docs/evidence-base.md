# Evidence base — defending the design

Organised by **the design decision each source defends**, not alphabetically, so
a challenge to a specific choice maps straight to a citation.

**Section E collects evidence that cuts AGAINST the design.** That section
matters most: a design whose author has already found its strongest objections
survives review; one whose critic finds them first does not. Cite E yourself.

Companion documents: `docs/product-1-landscape-monitor.md`,
`docs/product-2-shadow-book.md`. Decision narrative: `DEVLOG.md` 2026-08-03,
2026-08-06.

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

**And consume it.** The NY Fed Staff Nowcast is not only a methodological
precedent — it is a **consumed source**, published as a direct `.xlsx` every
Friday, which happens to be this product's own cadence. Two things follow:

- **Take both GDP nowcasts.** GDPNow uses bridge equations onto GDP
  subcomponents; the NY Fed uses a dynamic factor model. They are independently
  constructed, so their *agreement* carries information — the same argument
  already used for holding three financial-stress indices (§B and §1.5).
- **Release attribution is consumed, not built.** Staff Report 830's attribution
  of forecast changes to individual releases is published in the weekly report
  itself. This is the single feature the design most wanted from nowcasting
  practice, and it requires building nothing.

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
- NY Fed yield-curve recession probability, published monthly (confirmed live
  2026-06, reading ~15% on data through May 2026) · Cleveland Fed *Yield Curve
  and Predicted GDP Growth* — <https://www.clevelandfed.org/indicators-and-data/yield-curve-and-predicted-gdp-growth>

**CONSUME, DO NOT FIT.** These are published and maintained. Fitting our own
probit would require freezing and versioning the fitted object or the probability
series stops being comparable over time — and, decisively, **a recession
probability is a forecast.** Reporting a published model's output is a read (a
fact about that model); forming our own view would violate read-don't-forecast,
which is the governing discipline. Hence recession risk is deliberately **not a
theme** — see `docs/product-1-landscape-monitor.md` §3.

### B7 — The supply/demand decomposition of inflation

**Defends** the one derived theme, and closes what was the design's largest
structural gap: whether an impulse is a supply or a demand shock could not be
asked at all under the old bucket structure.

- Shapiro, *Decomposing Supply and Demand Driven Inflation*, FRBSF Working Paper
  2022-18 — <https://www.frbsf.org/wp-content/uploads/wp2022-18.pdf>
  Categories are **demand-driven** where an unexpected price change moves in the
  *same* direction as the quantity change, **supply-driven** where price and
  quantity move in *opposite* directions. The demand-driven contribution declines
  during recessions; the supply-driven contribution tracks food and energy.
  Monetary tightening reduces the demand-driven contribution; oil-supply shocks
  raise the supply-driven one and reduce the demand-driven one.
- **The live series** — *Supply- and Demand-Driven PCE Inflation*, FRBSF —
  <https://www.frbsf.org/research-and-insights/data-and-indicators/supply-and-demand-driven-pce-inflation/>
  Confirmed maintained 2026-07-30. Updated monthly a few days after the BEA
  Personal Income and Outlays release. Excel plus per-chart CSV. **Not on FRED**,
  so it needs its own small fetch path.
- Shapiro, *Is Demand or Supply More Important for Inflation?*, FRBSF Economic
  Letter 2025-06.

**Use it:** this is the strongest single case for consume-don't-build. The
hardest judgment in the design turns out to have a maintained, peer-reviewed,
published measure behind it for the inflation half. It is monthly and PCE-only,
so it anchors the standing read rather than any given week; the broader question
also involves activity, which is why the theme stays derived rather than becoming
a plain measure.

### B8 — The policy stance, and why a real rate is not optional

**Defends** the policy-stance theme and the `DFII5`/`DFII10` + r\* additions.

The design previously tracked the *expected path* (the curve, breakevens) and
never asked whether policy was **tight or loose**. For a product whose flagship
theme is central-bank tracking, that was the central omission — and the fix is a
subtraction, not a model.

- Holston, Laubach & Williams — the NY Fed's r\* estimates; Lubik & Matthes —
  the Richmond Fed's. **Neither is on FRED.** They disagree by meaningful
  amounts, so the design must pick one and name it rather than referring to
  "r\*" as though it were a single number.
- Orphanides (2001), as A3 — the reason this matters historically: real-time
  mismeasurement of the gap between the policy rate and its neutral level, not
  policymaker error, drove the Great Inflation.

### B9 — Measuring the trade and fiscal impulses

**Defends** two base themes that previously had no hard data at all.

- **Hutchins Center Fiscal Impact Measure**, Brookings, quarterly —
  <https://www.brookings.edu/articles/hutchins-center-fiscal-impact-measure/>
  Fiscal contribution to GDP growth in percentage points, split federal and
  state/local. Confirmed live 2026: fiscal policy subtracted 0.2pp from Q2 2026
  growth, federal purchases −0.4pp, state and local −0.1pp. **Carries a forward
  projection** — consume the current and historical contribution as a read; if
  the projection is shown at all it must be labelled a third-party forecast.
- **Effective tariff rate.** The mechanical construction — customs duty revenue
  from the Monthly Treasury Statement over goods imports — is primary. The Yale
  Budget Lab tracker (<https://budgetlab.yale.edu/research/state-us-tariffs-april-2-2026>)
  is a **cross-check only**: it is a policy shop, not a statistical agency, and
  its April 2026 estimates differed by 1.4pp depending on whether substitution
  was assumed (11.0% pre, 9.6% post). Preferring the mechanical measure is the
  source tiering applied consistently.

**Use it:** three of the seven original desks — trade, geopolitics, commodities —
had zero hard data between them, reasoning from news salience and other desks'
price reactions. B7 through B9 close that for trade and fiscal; geopolitics was
cut as a peer desk instead.

### B6 — Institutional practice for the synthesis step

- **Beige Book** —
  <https://www.federalreserve.gov/monetarypolicy/publications/beige-book-default.htm>
  · FAQs — <https://www.chicagofed.org/research/data/beige-book/beige-book-faqs>
  Twelve districts write their own chapter; **one Reserve Bank writes the
  national summary on a rotating basis**. Essentially no statistics. Contradiction
  between districts is *stated*, not reconciled.
  **RETIRED as an institutional model, 2026-08-06.** Its distinguishing input is
  a *private contact network* — interviews with business contacts, bank
  directors, community organisations — and that is the whole of its value:
  contacts feel demand soften before any series shows it, and they explain why.
  It cannot be replicated from public news, which is already processed, already
  public, and the same material everyone else reads. **What survives is three
  formatting conventions** — controlled vocabulary, contradictions stated, fixed
  cutoff date — which are good discipline for any recurring report and are not
  the Beige Book. The analogy had been doing argumentative work it could not
  support: it licensed "qualitative, essentially no statistics" and
  "unfalsifiable by design" for a product whose input is *data*, and it gave
  permission to skip the level layer entirely.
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
  *before* group discussion — is what the eight base themes achieve by
  construction, and it is the reason the tiers must run in order: a base theme
  that could see another base theme's read would be the cascade this warns about.
- **BIS Quarterly Review** — <https://www.bis.org/quarterlyreviews/index.htm>
  The best free example of the target artifact: quantitative cross-market data
  plus written narrative.

**The synthesis step is real, and it is thin.** Every institution above that
publishes a recurring multi-part read also publishes a synthesis over the parts:
the Beige Book's national summary, the WEO's global chapter, the FOMC staff
briefing. This is the evidence against an earlier draft of this design, which
having correctly removed the *ranking* judgment let that slide into removing all
judgment above the theme level.

What the same sources show is how *little* the synthesis does. The Beige Book's
national summary is a page, in the districts' own vocabulary, naming
disagreement without resolving it — and that restraint is exactly what makes it
readable across editions and comparable over time. The rating-committee entry
above is the same lesson from the other direction: the scorecard exists to make
departures visible, not to decide. Hence the synthesiser's specification in
`docs/product-1-landscape-monitor.md` §3 is written mostly as a list of things it
does **not** do.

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
exposure. (`hawkish_dovish` itself was deleted with the per-bucket specialist
schemas on 2026-08-10, so check D now has no field to score and must be
respecified against the shared base or dropped — `TODO.md` item 6.)

**The one control that does bite** is structural rather than instructional: a
structured judgment must cite a NUMBER, and one on the axis it judges
(`benchmarks.yaml`'s per-measure `axis`). That does not stop recall; it makes
recall VISIBLE, which is the most a design can do here. `uncited_number` extends
the same idea to free text — a figure matching nothing supplied is either
arithmetic we cannot reproduce or a memory.

**The defence, and its limit.** "Run only when triggered" means live operation is
always on post-cutoff *data*, so lookahead contamination is confined to
*evaluation on history*. Mitigations: restrict C and D to post-cutoff snapshots;
treat any pre-cutoff score as a ceiling; prefer forward-scored calibration over
retrospective benchmarking.

**But "live runs are safe by construction" is too strong**, and the docs used to
say so. Fresh data prevents lookahead on the inputs; it does nothing about
memorised pre-cutoff *priors* — "inflation has been decelerating", "the Fed is
cutting" — colouring a read where the snapshot is thin. That is the quiet-week
case, and therefore the common one. Check C's **placebo half** (a dead-quiet
snapshot must not produce a manufactured story) tests exactly this, and it
therefore bounds *operation*, not only evaluation. That raises C's priority above
where it previously sat.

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

### E3 — Our surprise proxy is second-best — and surprise was the wrong question

See A2. Daily close-to-close cannot isolate an announcement; the standard is a
30-minute window on interest-rate futures, unreachable with free daily data.
State it before a critic does, and note the mitigation: for scheduled releases,
nowcast-surprise is direct.

**The deeper correction, 2026-08-06.** The old conclusion — "our proxy is weaker
than the standard" — was too narrow. Even a *perfect* surprise measure answers
"did this differ from consensus", which is a question about the consensus, not
about the economy. Surprise is finance's definition of importance, correct where
only innovations move prices, and wrong for a product whose object is the
economy: a fully anticipated tariff still raises prices, and six months of
restrictive policy generates no surprises while being the dominant fact of the
period. **Surprise now filters the inbox; it does not judge the economy.**
`scoring.py` remains correct at what it computes — it was being asked the wrong
question one stage later.

### E4 — GDELT's underlying accuracy

See A1. Key-field accuracy ~55% and redundancy ~20% mean the news leg is
materially weaker evidence than the data and price legs. The architecture already
treats it that way — tier-2 discovery, credibility-filtered, clustered, never
reported as fact without corroboration. **Resist any change that promotes news to
primary evidence.**

### E5 — The buckets are a news taxonomy, not an economic framework — RESOLVED

No citation needed — a structural observation. The seven buckets do not decompose
the economy the way an economist's framework would: no aggregate demand/supply
split, no flow-of-funds, no reaction function as a first-class object. They are a
generous pre-sort over news themes that *correlates* with shock types.

**Resolved 2026-08-06 by the two-structure split.** The objection was correct but
its consequence had not been drawn: because one taxonomy did both filing *and*
judgment, the supply/demand decomposition — the single most consequential
judgment in applied macro — was not merely absent but *structurally unreachable*,
since it requires reading inflation, growth and commodities jointly and desk
isolation forbade exactly that. Buckets now file news; **themes** carry judgment;
a routing table connects them many-to-many. Supply-vs-demand is a named derived
theme with a published anchor (B7).

**The failure mode still to guard against:** if a theme starts being defined by
which bucket feeds it, the news taxonomy has quietly become the model of the
economy again. Buckets are a filing system. That is now enforced by structure
rather than by resolve.

### E7 — Model variance is unmeasured, and some reported disagreement is noise

No citation — an acknowledged property of the setup. Themes share an evidence set
and a single judgment model, so they are diverse in *attention*, not in
*evidence*. Two consequences follow, and neither is currently quantified:

- Apparent cross-theme disagreement may be output variance rather than
  conflicting evidence. The two are indistinguishable in the output file and mean
  entirely different things, which bears directly on the "conflicting" output
  (§1.10 of the product doc).
- Some recorded read changes in the standing state will not be real.

The measurement — run one theme repeatedly on identical evidence and record the
field-level disagreement rate — was **deliberately deferred**: the result would
not change the setup, and the mitigations worth having (multiple models,
LLM-as-judge, repeat-and-majority) all presuppose a working product. Free
variance reduction — pinned model, low temperature, constrained output — applies
now. Revisit once the product runs end to end.

This also weakens a claim the design used to make: that parallel independent
desks are *a real methodological advantage over a live committee*. Beige Book
districts are independent because they hold different information; ours are not.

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
