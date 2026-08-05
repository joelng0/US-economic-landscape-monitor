# Product 1 — The Economic Landscape Monitor

**Status: ACTIVE.** This is the product being built.

An economist's read of what the economy is doing. Unfalsifiable by design — there
is no answer key for "was this a good read of the economy" — so evaluation grades
honesty and consistency rather than accuracy. The value is explanatory.

Reasoning behind the design: `DEVLOG.md` 2026-08-03. Citations defending each
decision: `docs/evidence-base.md`. Current task list: `TODO.md`.

---

## 1. What it emulates

No single institution maps cleanly. It is a composite of four, and it matters
which part comes from where.

| Institution | What we borrow | What we don't |
|---|---|---|
| **Fed Beige Book** | The structure: N independent district reports plus one rotating national summary. Qualitative, anecdotal, essentially no statistics. A controlled vocabulary — "modest", "moderate", "slight" — used consistently enough that readers track meaning across editions. | The contact network. Their inputs are interviews; ours are data and news. |
| **IMF World Economic Outlook** | Country desks feeding a global view under *internationally consistent assumptions* — desks are forced onto shared global inputs before they start, so contradictions are rarer and the survivors are real. | The forecasting apparatus and the two-year horizon. |
| **NY Fed Staff Nowcast / Atlanta Fed GDPNow** | Continuous current-quarter tracking that updates as data arrives, and — critically — *attributing the change in the estimate to the specific release that caused it*. | The dynamic factor model itself, at least initially. |
| **NBER Business Cycle Dating Committee** | The refusal to use a single indicator or a mechanical rule; willingness to say "not yet determined" for a long time. | The authority, and the luxury of declaring things 12 months late. |

**In one line:** a small, automated, continuously-updating Beige Book with a
nowcasting layer underneath. Both halves have published precedent; the
combination under one roof does not.

### What it is NOT

Not a buy-side morning note. That framing was tried and abandoned — see
`DEVLOG.md` 2026-08-03. The daily meeting it was modelled on turns out to be
information transfer, not decision-making, and real institutions resolve macro
disagreement on a quarterly clock (forums, investment committees) that we have no
analogue for. Emulating the form without the function was the source of every
unresolvable design question.

---

## 2. The flow

1. **Retrieve** — news via GDELT, data via FRED, prices via yfinance,
   central-bank text via RSS. *Built.*
2. **Vintage-resolve** — *new.* Each data point fetched as-of the snapshot date,
   not at current revision. This is what makes step 7 honest.
3. **Cluster and join** — dedup news into stories; assemble one snapshot
   cross-linking buckets to their data and prices. *Built.*
4. **Measure** — z-scores, breadth, fresh prints, plus *new* economist-native
   measures: diffusion indices, revision magnitude, recession probability,
   nowcast-surprise.
5. **Interpret per bucket** — the seven desk agents, unchanged in architecture,
   re-pointed in philosophy: importance means "does this change the economic
   picture", not "did it move markets". *Built.*
6. **Synthesize** — the editor fuses seven reads into one landscape assessment,
   in a controlled vocabulary, with contradictions between desks *stated* rather
   than resolved.
7. **Update state** — **the actual product.** The assessment is a diff against
   the standing picture: what changed, what didn't, where the read moved and why.

Step 7 is the point. Any single day's note is mostly noise; the value is the
accumulated record — *"we believed disinflation was intact; on 12 March the
breadth measure broke down while the headline still looked fine; we changed our
read; here is what we were looking at when we did."* No individual reading the
news produces that. A system with memory can.

**Design consequence:** make step 6's output the state-update record step 7
consumes, and step 7 is a diff. Get it wrong and step 7 is a rewrite.

---

## 3. What must be built

### Essential

- **Vintage-aware data layer.** ALFRED-backed fetch so a snapshot contains what
  was knowable. Everything longitudinal depends on it. **Scope it to
  `PAYEMS`/`GDPC1` and the JOLTS family first** — revisions there are enormous
  and at rounding level elsewhere (§4).
- **The standing state object.** A persistent register of active economic themes
  with their current read, when it last changed, and what changed it. This is
  stage 5, promoted to core.
- **A controlled vocabulary.** Beige Book style: fixed terms for magnitude and
  direction, reused across runs so a reader can track drift. Gives consistency
  without a probability framework. **A one-way door** — fix it before the first
  real run.
- **Revision tracking.** When a series is revised, that *is* economic news, often
  more important than the fresh print. Nothing currently notices.

### High value, moderate effort

- **Diffusion / breadth measures.** "How many indicators are improving" is a
  distinct and more robust signal than "how much did the headline move".
- **Recession probability.** Estrella–Mishkin is one probit on `T10Y3M` with
  `USREC` as the target — both single FRED series, so no data assembly. The Sahm
  rule needs no implementation at all: `SAHMREALTIME` is published, and it is
  computed on *real-time vintage data*.
- **Release attribution.** When the picture changes, which release changed it.

### Optional / later

- **A real dynamic factor model.** Genuine nowcasting; FRBNY publishes reference
  code. Only worth it once vintages exist — without them a DFM fits revised data
  and lies to you.
- **Growth × inflation regime classification.** Widely used, but fragile:
  identifiable cleanly only in hindsight, least reliable exactly at transitions,
  arbitrary boundaries. Use as a summary a reader can override, never as an input
  driving other conclusions. Build last, trust least.

---

## 4. Data inventory

Status: **built** = live today · **extend** = existing machinery, new input ·
**new** = new component.

All FRED identifiers verified against the metadata API on 2026-08-03 (title,
frequency, units, last observation). Where a series is *not* on FRED, that is
stated with the real source.

### Scheduled releases — the official record

| Source | What it tells you | Status |
|---|---|---|
| `CPIAUCSL` · `CPILFESL` · `PCEPI` | The inflation record. Core strips food and energy mechanically; PCE is the Fed's actual target. ~2 weeks lagged, lightly revised. | built |
| `PAYEMS` · `UNRATE` | The labour record, half the dual mandate. Payrolls revised substantially — the first print is frequently not the number that survives. | built |
| `GDPC1` | The output record. Quarterly, ~1 month lagged, revised twice. History by the time it lands — which is why nowcasting exists. | built |

### Inflation detail — the largest single upgrade

| Source | What it tells you | Status |
|---|---|---|
| `MEDCPIM158SFRBCLE` (Cleveland) | The middle of the price-change distribution. Immune to one category spiking: core drops food and energy *whatever they are doing*; the median drops whatever is extreme *this month*. | extend |
| `TRMMEANCPIM158SFRBCLE` (Cleveland) | 16% trimmed mean on the CPI basis, so trimmed and median share an index rather than mixing CPI and PCE. | extend |
| `PCETRIM12M159SFRBDAL` (Dallas) | Trimmed-mean PCE. With the median, tells you whether a move is *broad* or one category shouting. | extend |
| `CORESTICKM159SFRBATL` (Atlanta) | Prices that reset infrequently. Firms setting sticky prices must forecast, so sticky inflation carries expectations information flexible prices don't. | extend |
| Supercore — derive from `CUSR0000SASLE` minus shelter | Services ex-shelter: what the Fed actually watches. No single series exists; the building block does. | new |

Not cosmetic: the `inflation` desk currently reasons about headline and core
only, which is a 1970s-era distinction answering "was it energy?". These four
answer the question that drives policy — *is this broad or narrow, and is it in
the slow-moving part?*

### Labour detail

| Source | What it tells you | Status |
|---|---|---|
| `JTSQUR` | Quits rate. How confident workers are of finding another job — the cleanest leading indicator of wage pressure. | extend |
| `JTSJOL` ÷ `UNEMPLOY` | Vacancy-to-unemployed ratio; position on the Beveridge curve. The entire substance of the 2022 soft-landing debate. | new |
| `ECIALLCIV` · `ECIWAG` | Employment Cost Index, the Fed's preferred wage measure. Quarterly and slow, but composition-controlled unlike average hourly earnings. | extend |
| `LNS12300060` | Prime-age employment-population ratio. Immune to retirement and participation distortions. | extend |
| `FRBATLWGTUMHWGO` | Atlanta Fed Wage Growth Tracker — wage growth for *the same individuals* year over year. On FRED. | extend |

### Surveys and high-frequency — seeing the present

| Source | What it tells you | Status |
|---|---|---|
| `ICSA` · `CCSA` | Initial and continuing claims, weekly. Best high-frequency labour read available; the gap between them is informative on its own. | extend |
| `WEI` | NY Fed Weekly Economic Index — ten daily/weekly series scaled to GDP growth. Built for exactly "what is happening now". | extend |
| `GACDISA066MSFRBNY` · `GACDFSA066MSFRBPHI` | Empire State and Philadelphia Fed. Publish *before* ISM and can nowcast it; already diffusion indices by construction. | extend |
| `UMCSENT` · `MICH` | Michigan sentiment and *survey* inflation expectations — set beside market-implied breakevens; divergence is itself informative. | extend |
| ISM manufacturing & services | **NOT on FRED — confirmed.** Licensed. Regional Fed surveys are the free substitute; they cover manufacturing well and services poorly. | blocked |

### Expectations — what is already believed

| Source | What it tells you | Status |
|---|---|---|
| `GDPNOW` | Running current-quarter GDP estimate. Already in the `expectations` group, correctly framed as a free consensus substitute. | built |
| Cleveland Fed inflation nowcast (clevelandfed.org, daily) | Daily CPI/PCE nowcasts from oil, gasoline and monthly prices; historically similar to the Greenbook, in real time. **The inflation twin of `GDPNOW`** — and the reason the parked "no free consensus" item is narrower than it looked. | new |
| `T5YIE` · `T10YIE` | Market-implied inflation expectations, read as an *economic* variable: is the anchor holding. | built |
| `T5YIFR` | 5y5y forward breakeven — expected inflation beyond any current cycle. The canonical anchoring test. | extend |
| Survey of Professional Forecasters (Philadelphia Fed) | Professional consensus for growth, inflation, unemployment since 1968, with individual responses. *Dispersion* across forecasters is itself an uncertainty proxy. | new |

### Financial conditions, credit, uncertainty

| Source | What it tells you | Status |
|---|---|---|
| `DGS2` · `DGS5` · `DGS10` · `DGS30` | Read as economics: the 2y is the market's read of the policy path; the 10y–3m slope is the best-documented recession indicator. | built |
| `BAMLH0A0HYM2` · `BAMLC0A0CM` | Credit spreads. Widening tightens real financing conditions before any survey shows it. | built |
| `NFCI` · `DTWEXBGS` · `MORTGAGE30US` | Aggregate conditions plus two transmission channels. Correctly untagged as global context. | built |
| `ANFCI` | **We hold `NFCI` but not this.** Strips the part of financial conditions explained by the business cycle — the more informative version for judging whether policy is actually restrictive. | extend |
| `DRTSCILM` · `DRTSCIS` · `DRTSCLCC` | SLOOS lending standards. Leads activity weakness; captures a channel prices miss — a loan not made never shows up as a spread. | new |
| `USEPUINDXD` · `USEPUINDXM` | Economic Policy Uncertainty (Baker–Bloom–Davis). On FRED, daily. An objective counterweight to our own pipeline's salience bias. | new |
| Geopolitical Risk index — **NOT on FRED**; matteoiacoviello.com, monthly | **Fills a structural hole.** `geopolitical_conflict` has no objective anchor beyond oil and gold — the one desk reasoning purely from news salience. Caveat: monthly, so it anchors the standing view rather than any single day. | new |
| `STLFSI4` · `KCFSI` · `NFCIRISK` | Three independently constructed stress measures. Their *agreement* is more informative than any one. | extend |

### Sector activity

| Source | What it tells you | Status |
|---|---|---|
| `IPMAN` · `IPMINE` · `IPUTIL` · `IPBUSEQ` · `IPCONGD` · `INDPRO` | Industrial production by industry → diffusion. Broad-based growth and two-sector growth look identical in the aggregate and mean entirely different things. | new |
| `TCU` | Capacity utilization — the closest thing to an *observable* output gap, measured rather than modelled. | new |
| `PERMIT` → `HOUST` → `TOTALSA` → `NEWORDER` | The rate-transmission chain **in order**: housing first, then autos, then business capex. Shows tightening working months before GDP registers it. | new |

**On sector analysis generally:** valuation multiples are a market object. An
economist wants *activity* — for semiconductors that means shipments,
book-to-bill, orders, inventories, capex, not the P/E. The four jobs sector data
does here are breadth/diffusion, transmission channels, leading sectors, and
input-output propagation. One legitimate use of equity sector data on this side:
cyclicals-vs-defensives relative performance as a real-time growth proxy — that
is price-as-information, not a valuation call.

### News and primary text

| Source | What it tells you | Status |
|---|---|---|
| GDELT via BigQuery | Discovery of what is being reported, thematically bucketed. Measures *salience*, a weak proxy for importance. Published accuracy ~55% on key fields with ~20% redundancy — hence the credibility filter and clustering, and hence never promoting news to primary evidence. | built |
| Fed & ECB RSS | Primary policy text, unmediated. The only place the reaction function appears in the bank's own words. | built |
| Wikipedia current events | Independent significance cross-check. | built |

### Global — handle with care

FRED's OECD-mirrored international series are **stale while still listed active**
(euro-area HICP ends 2023, China CPI 2025). Source global data from the ECB and
national statistics offices directly, and check `observation_end` on anything
international before trusting it.

---

## 5. Tools

### Already built

| Tool | What it extracts |
|---|---|
| **EWMA conditional-vol z-score** (`scoring.py`, RiskMetrics λ=0.94) | Divides today's move by a recency-weighted estimate of its normal size. Turns "the 2y moved 8bp" into "that is a 2.4σ move" — comparable across instruments and time. `kind="ret"` for prices, `kind="diff"` for daily levels; confusing them scrambles the units. |
| **Horizon ladder** (`market.py`) | 1d/1w/1m/YTD/1y change from one retained history. Defers the choice of horizon to the reader. |
| **`release_stats`** (`fred.py`) | Period-over-period and year-over-year plus the last print. MoM carries momentum, YoY carries trend, and they routinely disagree — which is itself the story. |
| **`fresh_prints`** (`scoring.py`) | Deterministic per-ref staleness gate. Grounds the abstention rule so a desk cannot narrate a monthly print on a day it did not arrive. |
| **Leader clustering over transformer NER** (`dedup.py`, spaCy `en_core_web_trf`) | A transformer extracts entities per headline; articles cluster so twelve outlets covering one story count once. Leader, not single-linkage — single-linkage chains entity-disjoint stories. |
| **Credibility tiering + triage** (`source_tiers.py`, `scoring.py`) | Suffix-matched allowlist plus a sort on primary-source presence and distinct sources. Removes ~90% of GDELT junk before anything expensive runs. |
| **Sanitize / fence** (`sanitize.py`) | Strips invisible characters, scans for instruction-shaped text, wraps bodies in a nonce boundary. Two detectors because one reads the payload and the other the carrier. Flags, never drops. |
| **Two-pass interpretation** (`interpreters/`) | Cheap model runs the bounded tool loop; strong model produces the structured judgment with no tools. Separates "gather what's missing" from "decide what it means". |
| **Deterministic output checks** (`evaluate_interpret.py`) | Zero-token verification that citations resolve, staleness rules held, confident language matches evidence strength. Grades honesty, since accuracy is unmeasurable. |

### To build

| Tool | What it extracts |
|---|---|
| **Vintage resolver** | Fetches each series as it stood on the snapshot date. Turns every historical statement from "what we know now" into "what was knowable then". |
| **Revision tracker** | Diffs consecutive vintages and flags material revisions. A large downward payrolls revision is frequently bigger news than the fresh print. |
| **Diffusion / breadth calculator** | Share of components rising over a window. Arithmetic, but it answers "is this broad" — which aggregates structurally cannot. |
| **Nowcast surprise** | Actual minus the Cleveland or GDPNow estimate at release. A *direct* surprise measure rather than a price-reaction proxy. |
| **Soft–hard gap** | Standardised survey composite minus standardised hard-data composite. The divergence is a recognised pattern, not a contradiction to resolve. |
| **Recession probit** | Estrella–Mishkin on `T10Y3M`, target `USREC`. One `statsmodels` call, no data assembly. |
| **Controlled-vocabulary mapper** | Maps a computed percentile or z-band to a fixed word. Deterministic, so the model never invents magnitude language and the vocabulary stays stable across months. |
| **Standing state register** | Persistent themes with current read, last change, and cause. **The actual product.** |
| **Growth × inflation regime classifier** | Two composites → a quadrant label. Build last; see the caution in §3. |

---

## 6. How it all comes together

*Written as the economist would explain the design.*

Start from the constraint that defines the job: **the present is not
observable.** GDP arrives a month after the quarter and is revised twice.
Payrolls arrive a week late and are revised for months. CPI is two weeks stale.
Every number describing "now" is actually describing several weeks ago, and
describing it provisionally.

So the work is triangulation, and each data layer exists to cover another's
weakness. **High-frequency data** — claims, the WEI — tells me what is happening
this week, imprecisely. **Surveys** tell me what businesses believe is happening,
ahead of measurement but prone to sentiment. **Hard data** confirms or refutes
both, weeks later and revisably. **Market prices** tell me what everyone else
expects, continuously and with money behind it. No layer is trustworthy alone.
Read together they bracket the truth.

The pipeline mirrors that structure. Retrieval gathers all four layers plus news,
*as of a date* — and the vintage resolver is what makes "as of" mean something,
because without it I am silently using tomorrow's revisions to explain
yesterday's decisions. Measurement converts each layer into comparable form:
z-scores for whether a move is abnormal relative to its own recent volatility,
diffusion for whether a change is broad or narrow, revision magnitude for how
much to trust a print, nowcast-surprise for whether it differed from expectation.

The seven desks then read their slice. This is the division of labour a research
department has — each analyst deep on a domain, none seeing the whole.
Critically, they run *independently*, so no desk anchors on another. That is a
real methodological advantage over a live committee, where the first speaker sets
the frame and later dissent is polite and ineffective.

The editor fuses seven reads into one landscape assessment, in the controlled
vocabulary, so "moderate" means the same thing in March as in June. Where desks
disagree, the disagreement is *stated* rather than averaged away — an economist
confronting genuinely conflicting evidence reports the conflict, because
averaging destroys the information that the evidence was conflicting.

Then the assessment updates the standing state. **This is where the product
actually lives.** Any single day's note is nearly worthless. What is valuable is
the accumulated record.

What makes it work: **vintages**, so the history is honest. **Breadth**, so a
headline cannot fool me about whether something is widespread. **The standing
state**, so "what changed" is answerable at all. And **abstention**, so that on
the many quiet days the honest output is "nothing moved", delivered with
confidence rather than padded into a story.

What it cannot do, and should never pretend to: establish causation; identify
turning points in real time with any reliability — the whole profession fails at
this consistently; forecast. And it cannot be scored on correctness, because
there is no answer key for "was this a good read of the economy". The evaluation
grades honesty and consistency instead — the same compromise the intelligence
community made, for the same reason.

---

## 7. Known limits

- **No causal identification.** `co_occurring_events` is co-occurrence, never
  causation, and daily close-to-close data cannot prove what drove a move.
- **The surprise proxy is second-best.** The literature standard is
  high-frequency identification (30-minute windows around FOMC on rate futures).
  Mitigation: for scheduled releases, nowcast-surprise needs no price reaction.
- **The seven buckets are a filing system, not an economic framework.** No
  aggregate demand/supply split, no flow-of-funds, no reaction function as an
  object. They correlate with shock types; they do not model the economy.
- **Evaluation on historical snapshots is compromised** by LLM memorisation of
  pre-cutoff macro data. Live operation is safe by construction; see
  `docs/evidence-base.md` §E1.
