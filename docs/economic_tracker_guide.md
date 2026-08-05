# A Field Guide to the Trackers: What They Are, Why Desks Watch Them, and What the Research Actually Says

*Personal learning document — companion to `news/sources/market.py` and `news/sources/fred.py`.
Written for someone with a basic grounding in economics. Every claim below is backed by a cited
source — central bank research, index-provider methodology documents, or peer-reviewed /
practitioner literature — not just financial-media folklore. Sources are linked inline and
collected again at the end of each part.*

---

## Part 0 — The Frame: Why "Data + Price + News," Not News Alone

Before the individual trackers, it's worth being explicit about the theory holding the whole
system together, because every choice below follows from it.

A macro report's job is to separate **salience** (how loud a story is) from **importance**
(does it change the path of risk). News volume is a *salience* signal — a story can be loud
purely from wire syndication without being important. The antidote professionals actually use
is **surprise**: how far did the outcome diverge from what was already priced in? You cannot
observe "what was priced in" directly (that requires a paid consensus survey), but you can
observe its *consequence*: how sharply the market moved when the data hit. This is the logic
behind the Citigroup Economic Surprise Index (CESI), a widely cited desk tool that aggregates
actual-vs-consensus surprises into a single index, reweighted by how much each data series
historically moves FX on a one-standard-deviation surprise, with a time-decay factor so stale
surprises fade out of the number ([Citigroup Economic Surprise Index — FP Markets](https://www.fpmarkets.com/education/trading-guides/what-is-the-citigroup-economic-surprise-index/)).

This project can't license the CESI or a paid consensus feed, so it substitutes free
proxies for the same idea: nowcasts (GDPNow) and market-implied expectations (breakevens)
stand in for "what was expected," and price reaction across the risk-asset set stands in for
"how surprising was the outcome." That's the whole reason `market.py` and `fred.py` are split
the way they are — one module is the *expectation/print* side, the other is the *reaction* side.

---

## Part 1 — `fred.py`: The Data & Rates Leg

### 1.1 Scheduled releases (`releases` group)

**CPI (`CPIAUCSL`) and Core CPI (`CPILFESL`)**

The Consumer Price Index measures the average change in prices urban consumers pay for a
fixed basket of goods and services. "Core" strips out food and energy, which are volatile for
reasons that are often temporary and non-monetary (a bad harvest, an OPEC decision) — the Fed
and desks watch core because it's a cleaner read on the sticky, demand-driven inflation
component monetary policy can actually influence. This is why the tracker pulls *both*: the
headline number is what dominates media coverage and household inflation psychology, but core
is what actually moves the reaction function.

**PCE price index (`PCEPI`)**

This is the Fed's *statutorily preferred* inflation gauge, not CPI — the FOMC's 2% target is
explicitly defined in terms of PCE inflation, not CPI. The two diverge because PCE uses a
different basket-weighting formula (chain-weighted, updated more frequently, so it captures
consumers substituting away from goods that got relatively more expensive) and because PCE
includes spending paid on a household's behalf (e.g., employer-provided health insurance) that
CPI excludes. If CPI and PCE tell different inflation stories in a given month, PCE is the one
that determines what the Fed does next — which is precisely why it's in the tracker as its own
series rather than assumed redundant with CPI.

**Nonfarm payrolls (`PAYEMS`) and unemployment rate (`UNRATE`)**

The employment mandate is the other half of the Fed's dual mandate (alongside price stability).
Payrolls (the month-over-month net job change) and the unemployment rate are the two headline
numbers from the same monthly BLS release (the "jobs report"), and together they're one of the
most market-moving releases on the calendar, because they speak directly to both mandate legs
at once.

**Real GDP (`GDPC1`)**

The single broadest measure of economic output, adjusted for inflation ("real," "chained").
It's released quarterly with a substantial lag, which is exactly why the project also pulls
GDPNow (§1.3) as an interim, higher-frequency nowcast of the same underlying quantity.

### 1.2 The rates curve (`rates` group: `DGS2`, `DGS5`, `DGS10`, `DGS30`, and `curve_2s10s_bp`)

**Why the curve, not just one yield.** Different maturities price different things. The 2-year
yield is dominated by the market's expectation of the *average Fed policy rate* over the next
two years — it moves on FOMC-meeting-to-FOMC-meeting repricing. The 10-year and 30-year embed
that same near-term policy expectation *plus* a term premium reflecting long-run growth and
inflation expectations and the compensation investors demand for duration risk. Because the 2Y
and 10Y are driven by different forces, the *spread between them* (2s10s) carries information
neither yield carries alone.

**The 2s10s spread as a recession signal.** This is one of the most rigorously tested
indicators in macroeconomics, not folklore. Arturo Estrella and Frederic Mishkin's research
(later formalized by the New York Fed) found the Treasury term spread outperformed the
Commerce Department's own index of leading indicators and the stock market as a recession
predictor, with an inverted curve (short rates above long rates) historically preceding
recession by roughly 6–24 months. The New York Fed's own probit model derived from this
research — `P(recession) = Φ(-0.5333 - 0.6629 × spread)` — is still published as an official
Fed research tool ([Estrella & Mishkin, NY Fed](https://www.newyorkfed.org/medialibrary/media/research/current_issues/ci2-7.pdf); [Fed Notes, 2018](https://www.federalreserve.gov/econres/notes/feds-notes/predicting-recession-probabilities-using-the-slope-of-the-yield-curve-20180301.html)).
The project's own model uses 2s10s (not 3m10y, the Fed's preferred variant) — both are used on
desks; 2s10s is more sensitive to *rate-path* expectations specifically, which matters more for
a report tracking Fed policy day to day, while 3m10y is the more historically-tested pure
recession-timing signal. Worth knowing that distinction if you ever compare this project's
curve read against a Fed publication and the numbers disagree.

### 1.3 Consensus substitutes (`expectations` group)

**GDPNow (`GDPNOW`)**

A model-based, continuously-updated *nowcast* of current-quarter GDP growth published by the
Atlanta Fed, built by feeding incoming data releases into the same accounting identity the
BEA itself uses to compute GDP, rather than a subjective forecast. Because it updates every
time a relevant release lands, it gives a same-day read on "is growth tracking better or worse
than we thought" — months before the actual GDP print, which is exactly the free-consensus role
described in Part 0.

**Breakeven inflation (`T10YIE`, `T5YIE`)**

The breakeven rate is the difference between a nominal Treasury yield and the yield on a
Treasury Inflation-Protected Security (TIPS) of the same maturity. Because TIPS pay a return
indexed to realized inflation while nominal Treasuries don't, the spread between them is the
rate of inflation at which an investor would be indifferent between holding either — i.e., the
bond market's *implied* inflation forecast. It's imperfect (it also embeds a liquidity premium,
since TIPS trade less than nominal Treasuries, and an inflation-risk premium), but it's a real,
continuously priced, market-based number — free, unlike a survey — and it's exactly the
Federal Reserve's own published methodology for reading inflation expectations off the yield
curve ([Fed Board — TIPS Yield Curve and Inflation Compensation](https://www.federalreserve.gov/data/tips-yield-curve-and-inflation-compensation.htm)).

### 1.4 Credit spreads (`credit` group: `BAMLH0A0HYM2`, `BAMLC0A0CM`)

An Option-Adjusted Spread (OAS) is the extra yield a corporate bond pays over a benchmark
Treasury curve, after mathematically stripping out the effect of embedded options (like a
callable bond's call feature) so what's left is compensation purely for credit and liquidity
risk. ICE BofA constructs these as market-cap-weighted indices across all bonds in a rating
bucket ([ICE BofA US High Yield OAS — FRED](https://fred.stlouisfed.org/series/BAMLH0A0HYM2)).
High-yield (below investment grade) spreads are the more sensitive, higher-beta read: they
widen sharply when the market prices in higher default risk or a liquidity crunch (this is
precisely the series that spiked in 2008 and March 2020), while investment-grade spreads move
more slowly and reflect broader risk-premium conditions. Watching the *gap* between HY and IG
is itself a standard signal — a widening gap means the market is demanding disproportionately
more compensation for the riskiest credit specifically, a classic early risk-off tell.

### 1.5 Financial conditions (`conditions` group: `NFCI`, `DTWEXBGS`, `MORTGAGE30US`)

**NFCI.** The Chicago Fed's National Financial Conditions Index isn't a single price — it's a
weighted composite of 105 measures of financial activity across money markets, debt and equity
markets, and both traditional and "shadow" banking, extracted via a dynamic factor model into
one latent index. Positive values mean financial conditions are tighter than historical
average; negative means looser. It's explicitly published as a summary gauge, which is why
`fred.py` pulling `NFCI` directly acts as a built-in sanity check against the project's own
hand-picked instrument set — if your 20 instruments broadly agree with what NFCI says, that's
corroboration; if they diverge sharply, that's worth investigating
([Chicago Fed — About the NFCI](https://www.chicagofed.org/research/data/nfci/about)).

**Broad dollar index (`DTWEXBGS`) vs. DXY.** This matters because it's *not* the same
instrument as the popular DXY index tracked by market.py's `DX-Y.NYB`. DXY is a fixed,
euro-heavy basket set in 1973 (about 58% weighted to EUR alone) that hasn't been updated to
reflect current trade patterns. `DTWEXBGS` is the Fed's own broad trade-weighted dollar index
against a much wider, periodically-updated basket of currencies weighted by actual U.S. trade
flows — which is the version the major Financial Conditions Indices themselves use as their FX
component, precisely because it better reflects the dollar's real transmission effect on the
U.S. economy versus a stale, Europe-centric benchmark.

**Mortgage rate (`MORTGAGE30US`).** The 30-year fixed mortgage rate is the primary channel
through which the rate curve transmits into the real economy via housing — the single largest
purchase most households make. It's included in FCI frameworks as the "credit transmission"
proxy, not just a housing curiosity.

**How this connects to the broader FCI research.** Goldman Sachs's own Financial Conditions
Index is built from five variables — policy rate, long-term government yields, credit spreads,
equity valuations, and the trade-weighted exchange rate — with weights derived from each
variable's estimated contribution to GDP growth using the Fed's own FRB/US macro model. Their
published finding: a one-point tightening in the FCI is associated with roughly one percentage
point less GDP growth over the following year
([Goldman Sachs G10 FCI](https://www.gspublishing.com/content/research/en/reports/2017/04/20/c10f888f-4faa-4ffc-b4c2-518cf5ffffe3.html)).
That is the theoretical backbone the `market_instruments.yaml`/`fred_series.yaml` docstrings
explicitly cite as the cross-check for the instrument set — it's not decorative language, it's
a real, load-bearing methodology reference.

### Part 1 sources

- [Citigroup Economic Surprise Index — FP Markets](https://www.fpmarkets.com/education/trading-guides/what-is-the-citigroup-economic-surprise-index/)
- [Estrella & Mishkin — The Yield Curve as a Predictor of U.S. Recessions (NY Fed)](https://www.newyorkfed.org/medialibrary/media/research/current_issues/ci2-7.pdf)
- [Predicting Recession Probabilities Using the Slope of the Yield Curve — Fed Notes 2018](https://www.federalreserve.gov/econres/notes/feds-notes/predicting-recession-probabilities-using-the-slope-of-the-yield-curve-20180301.html)
- [Fed Board — TIPS Yield Curve and Inflation Compensation](https://www.federalreserve.gov/data/tips-yield-curve-and-inflation-compensation.htm)
- [ICE BofA US High Yield Index OAS — FRED](https://fred.stlouisfed.org/series/BAMLH0A0HYM2)
- [Chicago Fed — About the NFCI](https://www.chicagofed.org/research/data/nfci/about)
- [Goldman Sachs — Our New G10 Financial Conditions Indices](https://www.gspublishing.com/content/research/en/reports/2017/04/20/c10f888f-4faa-4ffc-b4c2-518cf5ffffe3.html)

---

## Part 2 — `market.py`: The Price & Reaction Leg

### 2.1 FX (`DX-Y.NYB`, `EURUSD=X`, `USDJPY=X`, `GBPUSD=X`, `USDCNY=X`, `AUDUSD=X`)

FX is where cross-country policy divergence shows up first and most liquidly. If the Fed is
hawkish relative to the ECB or BOJ, the interest-rate differential pulls capital toward the
higher-yielding currency, and USD/EUR or USD/JPY move before slower-moving asset classes
catch up. USD/CNY is included specifically as a trade-policy and China-risk proxy (tagged
`buckets: [trade_policy]` in the config) — the PBOC manages the yuan within a band, so
meaningful CNY moves are themselves a policy signal, not pure market noise. AUD/USD is a
standard "commodity/risk" cross: the Australian dollar is highly correlated with global
commodity demand and China growth expectations, making it a liquid proxy for broad
risk-appetite/China-growth sentiment that doesn't require pulling Chinese assets directly.

### 2.2 Equities (`^GSPC`, `^IXIC`, `^RUT`, `^STOXX50E`, `^N225`, `EEM`)

S&P 500 and Nasdaq are the standard large-cap and tech-heavy-growth US benchmarks. The Russell
2000 (small-cap) is included specifically for **breadth** — small caps are disproportionately
domestically financed and rate-sensitive (they carry more floating-rate and refinancing-heavy
debt, and have less pricing power/global diversification than large caps), so a divergence
where the S&P 500 rallies but the Russell lags is a classic "narrow, rate-fragile rally"
tell that a large-cap-only view would miss entirely. Euro Stoxx 50 and Nikkei 225 extend the
same equity-reaction read to the other two major developed-market central banks (ECB, BOJ) the
project explicitly wants to track. EEM (an MSCI Emerging Markets ETF) gives one broad EM
equity read without pulling dozens of individual EM indices.

### 2.3 Volatility complex (`^VIX`, `^MOVE`)

**VIX.** The Cboe Volatility Index measures the market's 30-day forward-looking expectation of
S&P 500 volatility, derived model-free (not assuming Black-Scholes) directly from a weighted
cross-section of S&P 500 option prices across a wide range of strikes
([Cboe VIX Methodology](https://cdn.cboe.com/resources/indices/Volatility_Index_Methodology_Cboe_Volatility_Index.pdf)).
It's the standard equity fear gauge — but critically, it only measures *equity* volatility
expectations.

**MOVE.** This is why bond volatility needs its own separate series. MOVE is ICE BofA's
equivalent gauge for the Treasury market: a yield-curve-weighted average of one-month
at-the-money implied volatility across the 2Y, 5Y, 10Y, and 30Y points (roughly 20/20/40/20%
weighted, leaning toward the belly of the curve), estimated from Treasury options using the
Black (1976) model, quoted in basis points of annualized yield volatility
([MOVE Index methodology — Ken Macro](https://kenmacro.com/move-index-trading-definition/)).
Since 2022–23 (SVB, the UK gilt crisis, repeated JGB stress events), rate-vol regime shifts
have repeatedly been the trigger for cross-asset stress *before* equity vol reacted — so
tracking both, not just VIX, reflects current practice, not a dated convention.

### 2.4 Commodities (`CL=F`, `BZ=F`, `NG=F`, `GC=F`, `HG=F`)

**WTI and Brent — why two oil benchmarks, not one.** WTI is the US domestic benchmark (priced
at Cushing, Oklahoma); Brent is the international seaborne benchmark (North Sea, but the
reference price for most of the world's physically-traded crude, especially Middle East and
African grades). They usually track closely but can diverge sharply on regional
supply/logistics shocks (US shale supply surges, Middle East shipping disruption through the
Strait of Hormuz, OPEC+ decisions that hit international more than domestic supply) — which is
exactly why both are tagged to the `geopolitical_conflict` taxonomy bucket in the config: a
WTI-Brent divergence is itself a geopolitical tell, not redundant data.

**Natural gas.** A more regionally-fragmented, less globally-arbitraged commodity than oil —
included as its own energy-price signal (tagged to `commodities_energy` only, not conflict,
since it's a somewhat different transmission channel, notably in European energy-security
stories).

**Gold.** The classic safe-haven asset. It has an unusual dual character economically: it's a
real-rate proxy (gold pays no yield, so it becomes relatively more attractive when real
[inflation-adjusted] interest rates fall) and simultaneously a geopolitical/crisis hedge
(demand rises in genuine tail-risk or conflict scenarios largely independent of the rate
backdrop) — which is why it's tagged to `geopolitical_conflict` in the config rather than a
pure rates bucket.

**Copper ("Dr. Copper").** Copper has earned its "PhD in economics" nickname because, unlike
many commodities, its supply is relatively inelastic in the short run, so price changes are
driven disproportionately by shifts in *demand* — and because it's a critical industrial input
across construction, electronics, and (increasingly) the energy transition, that demand signal
tracks real global growth conditions closely. Empirically, copper prices have been observed to
lead turning points in GDP and PMI data by roughly 6–12 months
([CME Group — Copper: A Leading Indicator for Growth](https://www.cmegroup.com/education/whitepapers/copper-a-leading-indicator-for-growth)).
It's tagged to the `growth_and_labor` bucket for exactly this reason — it's the project's
highest-frequency, market-priced proxy for real global growth sentiment.

### Part 2 sources

- [Cboe Volatility Index Methodology (official)](https://cdn.cboe.com/resources/indices/Volatility_Index_Methodology_Cboe_Volatility_Index.pdf)
- [MOVE Index methodology explainer](https://kenmacro.com/move-index-trading-definition/)
- [ICE Data Indices — MOVE Index (ICE Developer Portal)](https://developer.ice.com/fixed-income-data-services/catalog/ice-data-indices-move-index)
- [CME Group — Copper: A Leading Indicator for Growth](https://www.cmegroup.com/education/whitepapers/copper-a-leading-indicator-for-growth)

---

## Part 3 — Verified Gaps and How to Close Them

These were identified as missing in a prior review and confirmed live against the project's
own FRED API key (not guessed) before being written here.

### 3.1 The one gap that *cannot* be closed for free: ISM Manufacturing/Services PMI

Confirmed by direct query: no ISM series exists on FRED under any plausible ID (`NAPM` fails
outright; searching FRED's own catalog for "ISM Manufacturing" returns nothing relevant). This
matches how ISM operates commercially — the Institute for Supply Management licenses its PMI
data rather than releasing it for free redistribution, which is exactly why FRED, a free
government-hosted data mirror, doesn't carry it. This is a real, structural constraint, not an
integration oversight, and it's worth stating in `CLAUDE.md` as such.

**Why this specific gap matters more than most.** ISM Manufacturing PMI releases on the first
business day of each month — earlier than almost any other major indicator — and its 50-line
diffusion-index design (the % of survey respondents reporting improvement, plus half of those
reporting no change) makes it a uniquely clean expansion/contraction signal
([ISM methodology](https://www.stonex.com/en/business/financial-glossary/ism-manufacturing-index/)).
Missing it means the tracker's first monthly read on manufacturing activity currently comes
from GDPNow or payrolls, both of which land later.

**The free substitute:** the regional Federal Reserve manufacturing surveys use the *same*
diffusion-index concept and are published on FRED, typically ahead of the national ISM print
in the survey cycle. Verified live:

| Series ID | What it is |
|---|---|
| `GACDFSA066MSFRBPHI` | Philadelphia Fed — Current General Activity Index (seasonally adjusted) |
| `GACDISA066MSFRBNY` | New York Fed (Empire State) — Current General Business Conditions Index |

These aren't a perfect substitute (each is a single-district survey, not a national one), but
together they're the standard desk workaround when a national PMI isn't available, and they
follow the exact same interpretive logic (>0 roughly maps to expansion, <0 to contraction, on
these particular diffusion scales).

### 3.2 Consumer sentiment and inflation expectations

| Series ID | What it is |
|---|---|
| `UMCSENT` | University of Michigan Consumer Sentiment Index (monthly) |
| `MICH` | University of Michigan Inflation Expectations (monthly, %) |

This is the Fed's other primary read on *consumer* (as opposed to market-implied) inflation
expectations — a genuinely different signal from the breakevens already in `fred.py`, because
breakevens reflect sophisticated bond-market positioning while Michigan reflects household
psychology, and the two can and do diverge (households are typically slower to react to
falling inflation than bond markets are).

### 3.3 Labor demand, consumption, production, and housing

| Series ID | What it is |
|---|---|
| `JTSJOL` | JOLTS — Job Openings, Total Nonfarm |
| `RSAFS` | Advance Retail Sales |
| `INDPRO` | Industrial Production, Total Index |
| `HOUST` | Housing Starts |

JOLTS in particular has become one of the Fed's most frequently cited labor-market series in
recent policy communication, because job openings (labor *demand*) moving independently of the
unemployment rate (labor *supply/slack*) tells a different story about the tightness of the
labor market than unemployment alone.

### 3.4 Foreign sovereign yields — a partial fix with a real trade-off

| Series ID | What it is |
|---|---|
| `IRLTLT01DEM156N` | Germany — 10-Year Government Bond Yield (OECD series, monthly) |
| `IRLTLT01JPM156N` | Japan — 10-Year Government Bond Yield (OECD series, monthly) |
| `IRLTLT01GBM156N` | UK — 10-Year Government Bond Yield (OECD series, monthly) |

This closes the biggest structural gap for a project that explicitly wants to track ECB and
BOJ policy — you cannot assess relative policy divergence with only one side of the trade (US
yields). But note the honest limitation: these are **monthly**, not daily, series, unlike the
`DGS*` UST series. That's fine for tracking *trend and level* (is the Bund-UST spread widening
over months) but it cannot show *reaction to a specific ECB/BOJ decision day* the way the daily
US curve can. yfinance was checked and has no clean free daily alternative either — this is a
genuine "best available for free" ceiling, not a missed integration.

### 3.5 EM credit and a bonus recession heuristic

| Series ID | What it is |
|---|---|
| `BAMLEMCBPIOAS` | ICE BofA Emerging Markets Corporate Plus Index OAS |
| `SAHMREALTIME` | Real-Time Sahm Rule Recession Indicator |

The Sahm Rule is worth adding even though it wasn't in the original gap list, because the
tracker already pulls its only input (`UNRATE`) — it's a free derived signal, not a new data
source. Developed by economist Claudia Sahm, the rule triggers when the three-month moving
average of the unemployment rate rises half a percentage point or more above its low over the
prior twelve months, and it's specifically designed to flag recession *onset* in real time,
using only data that was actually available at the time (not revised data) — deliberately
built for the kind of live, no-hindsight use this project needs. Its track record: it has
triggered during every one of the eleven US recessions since 1950, typically about three
months into the recession — meaningfully earlier than the NBER's own official recession
dating, and before GDP data for that period is even available
([Sahm Rule — Wikipedia, citing Sahm's own published methodology](https://en.wikipedia.org/wiki/Sahm_rule); [FRED — Real-time Sahm Rule Recession Indicator](https://fred.stlouisfed.org/series/SAHMREALTIME)).
Its known failure mode is worth carrying alongside it: it can false-positive when unemployment
rises due to a *labor-supply surge* (more people entering/re-entering the job market) rather
than genuine demand-side job losses — a nuance any interpreter agent using this signal should
be told about, not just the raw trigger/no-trigger flag.

### Part 3 sources

- [ISM manufacturing index — StoneX](https://www.stonex.com/en/business/financial-glossary/ism-manufacturing-index/)
- [FRED search — regional Fed manufacturing surveys](https://fred.stlouisfed.org/) (verified live via `fredapi` search, not web search)
- [Sahm Rule — Wikipedia](https://en.wikipedia.org/wiki/Sahm_rule)
- [Real-time Sahm Rule Recession Indicator — FRED](https://fred.stlouisfed.org/series/SAHMREALTIME)
- [ICE BofA Emerging Markets Corporate Plus Index OAS — FRED](https://fred.stlouisfed.org/series/BAMLEMCBPIOAS)

---

## Appendix — Quick Reference Table

| Bucket | Series/Ticker | Source | Cadence | What it tells you |
|---|---|---|---|---|
| Inflation | `CPIAUCSL`, `CPILFESL`, `PCEPI` | FRED | Monthly | Headline vs. core vs. Fed's actual target measure |
| Labor | `PAYEMS`, `UNRATE`, `JTSJOL`* | FRED | Monthly | Job creation, slack, labor demand |
| Growth | `GDPC1`, `GDPNOW` | FRED | Qtrly / continuous | Realized vs. nowcast output |
| Rates | `DGS2/5/10/30`, 2s10s | FRED | Daily | Policy-path pricing + recession signal |
| Expectations | `T10YIE`, `T5YIE`, `MICH`* | FRED | Daily / Monthly | Market vs. household inflation expectations |
| Credit | `BAMLH0A0HYM2`, `BAMLC0A0CM`, `BAMLEMCBPIOAS`* | FRED | Daily | Risk-premium / default-risk pricing |
| Conditions | `NFCI`, `DTWEXBGS`, `MORTGAGE30US` | FRED | Weekly/Daily | Aggregate tightness + transmission channels |
| Survey/leading | `GACDFSA066MSFRBPHI`*, `GACDISA066MSFRBNY`*, `UMCSENT`* | FRED | Monthly | ISM-PMI substitutes, sentiment |
| FX | DXY, EUR, JPY, GBP, CNY, AUD | yfinance | Daily | Policy divergence, China/commodity risk |
| Equities | S&P, Nasdaq, Russell, Stoxx, Nikkei, EEM | yfinance | Daily | Breadth, regional central-bank exposure |
| Vol | VIX, MOVE | yfinance | Daily | Equity vs. rate volatility regime |
| Commodities | WTI, Brent, NatGas, Gold, Copper | yfinance | Daily | Energy shock, haven demand, growth barometer |
| Consumption/production | `RSAFS`*, `INDPRO`*, `HOUST`* | FRED | Monthly | Real-economy activity breadth |
| Foreign rates | `IRLTLT01DEM156N`*, `IRLTLT01JPM156N`*, `IRLTLT01GBM156N`* | FRED | Monthly | ECB/BOJ/BOE relative policy stance |
| Recession heuristic | `SAHMREALTIME`* | FRED | Monthly | Real-time recession-onset trigger |

*\* = verified as available but not yet wired into `fred_series.yaml`, per Part 3.*
