# Product 2 — The Market Monitor

> **STATUS: DEFERRED, REDEFINED 2026-11-27 — DRAFT FOR REVIEW.** Product 2 was
> previously specified as a paper-trading "shadow book" (positions, P&L,
> attribution). That design is set aside, summarised in the Appendix, and
> kept in full in git history (`80f9ceb`). Build only after Product 1's trust
> work (figure checking, brief-compliance check) is done.

A weekly summary of **what the markets did and why**, explained from hard
figures and credible news. Product 1 reads the economy; Product 2 reads the
market. They are related, but they behave differently: the economy moves
slowly and is observed late, while markets move daily on how news compares
with what was already expected.

---

## 0. How it differs from Product 1

| | Product 1 — the economy | Product 2 — the market |
|---|---|---|
| Question | Where is the economy, against its benchmarks? | What did markets do, and what drove it? |
| Object | Growth, jobs, inflation, policy, trade, fiscal | Rates, the dollar, equities, credit, commodities, volatility |
| Role of prices | Instruments that measure the economy | **The subject** |
| Role of surprise | Filters the inbox, never judges importance | **The core mechanism** — markets move on the gap between news and expectations |
| Role of news | Weakest leg, measures salience | **A main leg**, alongside hard figures |
| Importance | Level, persistence, breadth | Size of the move against that market's normal range, and how widely it spread |
| Honest "don't know" | Too thin to tell | **No identifiable cause** |

Shared: the whole Retrieve and Measure pipeline, one snapshot, one news cache,
one security boundary, and the Record's append-only discipline. **Fork the
consumer, never the repo** (`CLAUDE.md`): Product 2 is new desks, briefs,
schemas and a summary page over the same snapshot.

---

## 1. Governing rules

### 1.1 The object is the market; the economy is one of its inputs.
A strong economy can sell off bonds and stocks at once; a weak payroll print
can lift equities if it brings rate cuts closer. Product 2 explains the price,
not the economy behind it. Where it uses Product 1's read, it cites it as an
input, never restates it as its own finding.

### 1.2 A market moves on news *relative to what was expected*.
A rate cut that was fully expected moves nothing; a small surprise can move a
lot. So every explanation should say what was expected and what arrived. This
is exactly the reasoning Product 1 forbids itself, and it belongs here.

### 1.3 An explanation must be dated, sized and sourced — or it says "no identifiable cause".
This is Product 2's equivalent of Product 1's "a judgment must cite a number".
A model asked "why did yields rise?" will always produce a plausible story, so
the discipline is structural:
- **Dated:** the cited release or news item is dated on or before the move,
  never after it.
- **Sized:** the move is stated in that market's own units and against its own
  normal range (a 10bp move in the 2-year is large in a calm month and noise in
  a volatile one).
- **Sourced:** the cause cites a release, a central-bank statement or a credible
  news item by id, the same way Product 1 cites measures.
- **"No identifiable cause" is a valid answer**, and on many days the honest one.
  A desk that always finds a cause is fitting stories, not explaining.

Co-occurrence is not causation (`.claude/rules/scoring.md`): a release and a
move on the same day is a candidate link, never a proven one. Where two causes
compete, say so rather than picking one.

### 1.4 Hard figures first, credible news second — and not all news is evidence.
News is graded by what kind of thing it is:
- **Primary:** the release itself, a central-bank statement, an official
  announcement. Strongest.
- **Reporting of an event:** a credible outlet reporting what happened. Good.
- **Market-wrap commentary** ("stocks fell on growth fears"): a journalist's
  after-the-fact story for the same move we are explaining. **Weakest** — it is
  a narrative, not a cause, and citing it is circular.

Triangulation only pays when errors are independent. Market reaction and news
salience are driven by the same events read through the same prior, so a wrap
article agreeing with the price move is not corroboration.

### 1.5 Read, don't forecast. No recommendations.
Product 2 explains what happened. It does not say where markets go next, and it
makes no trade or allocation recommendation. A published forecast (a nowcast, a
survey) can be reported as a fact about its publisher, as in Product 1.

---

## 2. Desks (draft)

One desk per market, each reading the moves in its instruments over the week.

| Desk | Reads | Already fetched |
|---|---|---|
| **Rates** | The Treasury curve, real yields, breakevens, Fed path | FRED curve (`DGS2/5/10/30`), TIPS, breakevens |
| **Dollar and FX** | Broad dollar, major and commodity crosses | DXY, EUR, JPY, GBP, CNY, AUD |
| **Equities** | Broad US, rate-sensitive, small-cap, global | S&P 500, Nasdaq, Russell 2000, Euro Stoxx, Nikkei, EM |
| **Credit** | Investment-grade and high-yield spreads | FRED spread series |
| **Commodities** | Oil, gas, gold, copper | WTI, Brent, natural gas, gold, copper |
| **Volatility and cross-asset** | Equity and bond volatility; whether markets moved together | VIX, MOVE |
| **Synthesis** | One picture: what drove markets this week, across desks | — |

Each desk's output (sketch): what moved and by how much against normal; the
cause or causes with dated citations; the cause type (data surprise, policy
signal, news event, no identifiable cause); whether its markets moved together
or split; and a one-sentence `plain_summary`, as in Product 1.

---

## 3. Data: what exists, what is missing

**Already in the snapshot:** daily prices on 19 instruments with history, the
Treasury curve and spreads, central-bank text, credible-source news with
release-day co-occurrence (the ~3-day event window), the release calendar, and
published nowcasts.

**Gaps, in order of importance:**
1. **What was expected.** Release surprises need a consensus forecast, which is
   mostly behind paid feeds. Free substitutes: published nowcasts (GDPNow, the
   Cleveland inflation nowcast) as the expectation for GDP and inflation, and
   **forward rates from the curve** for the priced policy path. An honest gap
   for payrolls and CPI consensus.
2. **Better news.** Today's news leg is GDELT filtered to credible outlets, at
   roughly 55% key-field accuracy, and is deliberately the weakest leg. Product 2
   needs more primary text (central banks, official releases) and more full
   article reads.
3. **Timing within the day.** Daily closes cannot separate an 8:30 release from
   a 14:00 Fed speech on the same day. Accept it and say so, or add intraday
   data later.
4. **Optional:** sector equity ETFs, the NY Fed's term-premium estimate, CFTC
   positioning.

---

## 4. Checks

Product 2 inherits Check A's machinery and adds its own:
- **Timing check:** every cited cause is dated on or before the move it explains.
- **Size check:** a stated move matches the price data.
- **Source-grade check:** an explanation resting only on market-wrap commentary
  is flagged.
- **Quiet-week placebo** (as Product 1's Check C): on a week with no news,
  does the desk still invent a cause?
- **"No identifiable cause" rate,** tracked over editions: zero is a warning sign.

---

## 5. Open questions for review

1. **Cadence.** Weekly on Product 1's Friday run (cheapest, one paid run feeds
   both), or more often?
2. **Coverage.** Are the desks above the right markets? Add sectors?
3. **Link to Product 1.** Should market desks see Product 1's economic read
   ("the economy is at trend, yet yields rose because…")? Powerful, but it
   couples the products.
4. **News sources.** Which additional credible sources are worth adding?
5. **Consensus data.** Accept the free substitutes, or consider a paid feed?

---

## 6. Open risks

- **Story-fitting.** The central risk: a fluent cause for every move. §1.3 and
  the placebo exist for this.
- **News quality.** Product 2 leans on the leg Product 1 trusts least.
- **Daily granularity.** Same-day causes cannot be separated.
- **Memorised market history.** Models recall how markets reacted to past
  events and may fill thin weeks from memory, as Product 1's desks can.

---

## Appendix — the paper portfolio (set aside 2026-11-27)

The earlier design: a paper-trading "shadow book" that formed a thesis against
what markets had priced, translated it into sector positions through estimated
macro sensitivities, sized positions by volatility under a risk model, recorded
P&L after costs, attributed it (market, sector, selection), scored each claim
with a Brier score, and benchmarked against 60/40 and carry/momentum/value. Its
own conclusion: at realistic skill it would never be statistically conclusive,
so the lasting value was the written, scored record. Possible later extension
on top of the market monitor. Full text: `git show 80f9ceb:docs/product-2-shadow-book.md`.
