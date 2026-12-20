# Product 1 — The Economic Landscape Monitor

**Status: ACTIVE.** This is the product being built.

**Reviewed 2026-10-21** against `themes.yaml` v4, `benchmarks.yaml` v15,
`SNAPSHOT_VERSION` 12, `INTERPRETATIONS_VERSION` 2, Record live with two
editions. Re-read this line before trusting a mechanism described below.

A weekly read of what the economy is doing. Every tracked measure stated against
its own history and an explicit benchmark, plus what no indicator has yet
registered. **Auditable, not accurate**: the narrative is not scoreable, but the
levels and transitions are, and what was claimed and when is a matter of record.

This file carries the full philosophy — `CLAUDE.md` holds only the compressed
version and points here. Citations defending each decision: `docs/evidence-base.md`.
Decision narrative: `DEVLOG.md` 2026-08-03, 2026-08-06, 2026-08-07. Task list:
`TODO.md`.

---

## 1. The philosophy

Thirteen statements. Each records a decision and the reason for it.

### 1.1 The object of analysis is the economy. Prices are instruments for measuring it.

Market prices enter in exactly two roles: as **measurements of expectations**
(breakevens are expected inflation, the curve is the expected policy path,
spreads are financing conditions), and as a **fast, noisy proxy for what others
learned from a release**. Never as a definition of importance.

Whether something is priced is Product 2's question and appears in no Product 1
field, prompt or brief.

### 1.2 The present is not observable, so the core task is inference about the current state.

GDP arrives a month after the quarter and is revised twice. Payrolls arrive a
week late and are revised for months. CPI is two weeks stale. Every number
describing "now" describes several weeks ago, provisionally.

So a landscape summary cannot be assembled by reporting the latest prints. The
current state has to be **inferred** from faster data that has arrived. That
inference is what nowcasting is, and it is the mechanism by which this product's
central claim gets made — not an optional sophistication. Without it the honest
weekly output is "the most recent data is from three weeks ago", which is a
data-availability report, not a landscape summary.

### 1.3 Importance is a property of the state, not of the surprise.

**Surprise filters the inbox. It does not judge the economy.**

Surprise is finance's definition of importance — only the unexpected component
moves prices — and it is correct *there*. It is wrong here. A fully anticipated
tariff still raises prices and cuts trade volumes. Six months of restrictive
policy generates no surprises and is the dominant fact about the economy over
that period. Anticipation changes a fact's news value; it does not change its
consequences.

Economic importance is **level, persistence and breadth**. Three questions, in
order: does this change a level we track; does it change our *confidence* in a
level; or neither — the picture is unchanged, which is a finding, not a failure.

### 1.4 Levels need benchmarks, changes need fixed windows, views need dates.

Every statement about magnitude or movement is relative to a reference point, and
there are three distinct kinds. Conflating them makes a record uninterpretable.

| Reference | Used for | Example |
|---|---|---|
| **Fixed window** | rates of change | core PCE 3m annualised and 12m — set by the measure's own convention, identical every run |
| **Benchmark** | levels | V/U against its pre-pandemic average; the real rate against r\* |
| **Read-change date** | our own view | "broad since 11 June" |

**A level without a benchmark says nothing.** Choosing one: **economic reference
first, percentile only as fallback.** Where the economics supplies a meaningful
reference, use it — PCE inflation against the 2% target, the real rate against a
published r\*, CFNAI and NFCI against their constructed zeros, capacity
utilisation against the Fed's published long-run average. Percentile is the fallback, and then the window must be stated, because the
choice is loaded: full history carries the Great Inflation, and any recent window
is dominated by the zero-lower-bound era, which distorts rate percentiles badly.

2% is a *target*, not the 40th percentile of anything. Reducing it to a
percentile discards the most meaningful benchmark in macro.

A read-change date is not arbitrary the way a run-to-run window would be: **a
read that changed on 11 June changed on 11 June regardless of how often we run.**
Cadence affects how quickly we notice — latency, not correctness.

**Windows and benchmarks are one-way doors**, alongside the controlled vocabulary
and the theme set. Change "3m and 12m" to "6m and 12m" later and every historical
inflation statement stops being comparable. Each measure's window and benchmark is
stated once, and versioned.

### 1.5 Triangulate four layers. Disagreement is reported, not averaged.

High-frequency data says what is happening this week, imprecisely. Surveys say
what businesses believe, ahead of measurement and prone to sentiment. Hard data
confirms or refutes, weeks later and revisably. Prices say what others expect.
No layer is trustworthy alone; the read is the bracket they jointly imply.

Where layers disagree, the disagreement is stated. Averaging destroys the
information that the evidence conflicted.

Hard data carries the most weight for a specific reason: **triangulation only
pays when errors are independent**, and news salience and market reaction are
driven by the same events read through the same model prior. Hard data's errors
are the only ones genuinely independent of the other two.

### 1.6 Use published instruments. Assemble raw components. Build almost nothing.

1. **A maintained published tool exists → use it, and name it.** GDPNow, the
   Cleveland Fed inflation nowcast, `SAHMREALTIME`, published r\* estimates, the
   NY Fed recession probability, the SF Fed supply/demand decomposition. These
   are maintained, documented, and carry public track records. An in-house
   composite has none of those — and for a product whose value proposition is
   honesty about what it knows, borrowing an externally validated instrument
   beats inventing an unvalidated one. It also keeps the numbers someone else's
   to defend.
2. **Nothing published → put the raw components in front of the agent.** A
   conventional shop builds a composite index because a human cannot hold six
   series in mind consistently across months. An agent reads six series every
   run. So the thing a traditional monitor must build is precisely the thing this
   one does not need — and building it would compress away the information the
   agent would otherwise reason over, hiding the judgment inside a weighting
   scheme nobody audits. The labour market is the case in point: no published
   nowcast exists, and none is needed.
3. **Build only what must be comparable over time.** Diffusion is the honest
   case — "share of components rising" must mean the same thing in March as in
   June. Then freeze and version the component set.

**Working rule: if a competent analyst would do it in a spreadsheet in ten
minutes, it is assembly and gets computed. If it needs estimation, fitting or a
choice of model, it is building — consume it if published, skip it if not.**

### 1.7 Two structures: buckets file the news, themes carry the judgment.

The seven original desks were a macro trading team's desks, organised by what
kind of headline arrives. They collapsed two jobs into one taxonomy, which is why
the news filing system kept becoming the economic framework.

- **Retrieval structure — news buckets.** A routing problem: a tariff story must
  land somewhere a reader will find it. Generous, overlapping, optimised for not
  missing.
- **Interpretation and state structure — themes.** Economic questions tracked
  over time. Each theme pulls the measures answering *its* question and the news
  from whichever buckets are relevant — many-to-many, via a routing table.

They need not correspond. Decoupling them fixes three things at once: the
supply-versus-demand judgment becomes answerable (it spans desks, so under the
bucket design nothing could ask it); geopolitics is cut as a peer desk while
surviving as a retrieval bucket; and data-heavy questions ("is policy
restrictive?") stop being forced into the same shape as news-heavy ones.

**Themes run in three tiers** (§3). Base themes run independently on evidence.
Derived themes run afterwards on the base themes' *reads*, which is how a
judgment spanning themes gets a named owner and its own tracked history instead
of being buried in an editor. A synthesiser runs last over all ten.

**One theme may carry a SECOND frozen state**, where a state is only meaningful
beside another: `trade_restriction` holds realised restriction beside announced
policy, `policy_stance` holds whether its call survives a different r\*.
Splitting such a pair across two base themes would put it in two desks that
cannot see each other, so nobody could state the gap — which is the only reason
to carry both. Same one-way door as the theme ids.

### 1.8 Textual evidence is graded by what kind of thing it is.

Not by outlet credibility alone. What matters is whether the text *is* the event
or a *report about the world*:

| Grade | What it is | Standing |
|---|---|---|
| **Primary policy text** — Fed/ECB own words | The text is the event | No gap between report and reality |
| **Reported discrete event** — tariff signed, shutdown begun | A verifiable action | Framing may be wrong; occurrence isn't |
| **Reported conditions** — "firms are worried about prices" | A claim about the world | Where the ~55% accuracy lives; competes with measurement and loses |

Grades 1 and 2 legitimately move reads — they describe things no measure has
registered yet, which is what the news leg is *for*. Grade 3 competes with
measurement on measurement's own ground. The agent judges; grading informs
rather than blocks.

### 1.9 The product is the weekly summary. The standing state is its audit trail.

Two histories, and only one has a cold-start problem:

- **Levels history backfills today.** Core PCE, the real rate, V/U, breadth,
  NFCI percentiles at every past date — arithmetic over decades of FRED data. No
  model, so no memorisation problem. Full historical context from run one.
- **Read history does not backfill honestly.** Asking a model what it would have
  concluded in March 2024 measures recall, not judgment.

So week one already says *"core PCE is 2.7%, between 2.5% and 2.9% for eight
months — the longest stretch above target since 2021; median CPI above core since
March, so the pressure is broad; real 2-year +1.4%, restrictive against any
published r\*."* All backfilled. What it cannot say is "we changed our read on 11
June", and that is the entire cost of starting empty.

What read-history buys: **accountability** (a durable record to check claims
against), **drift detection** (a read moving while its levels don't is model
variance or vocabulary slide), and **"what changed our mind"**. The first two are
quality control; the third is real but modest. Record the state from week one,
build no features on it yet, let it earn its place. Its shape and its migration
posture are §7.

### 1.10 Three honest outputs, not one.

- **Unchanged** — a finding about the economy. The majority case, reported with
  confidence rather than padded into a story.
- **Too thin to tell** — an admission about our knowledge, not about the world.
- **Conflicting** — a finding about the evidence, stated rather than averaged.

Collapsing these into one `unclear` — or worse into `low` importance, which
claims nothing happened — loses real information in the most common case.

**Only two of the three are the model's** (built 2026-08-10). `too_thin` and
`conflicting` are judgments about evidence in front of it. **Unchanged is a
comparison against a stored prior**, so the Record sets it and a desk never sees
last week's read — showing it would anchor this week's, which is the information
cascade the base tier's independence exists to prevent. Hence two enums:
`ModelStatus` is what stage 3 may emit, `RecordStatus` adds `unchanged`.

Defining `unchanged` therefore means **defining what counts as a material
change**, and strict field equality will not do: a breadth word moving
`mixed`→`broad` while everything else holds is not a changed read, but exact
comparison says it is and the summary's "what changed" section fills with noise.
That definition was settled against real reads and lives in §7.

### 1.11 Auditable, not accurate.

"Unfalsifiable by design" over-concedes. The Beige Book is unscoreable because
its input is *anecdote*; this product's input is data, so the analogy does not
carry.

- The **narrative** is not scoreable. There is no answer key for "was this a good
  read of the economy".
- The **levels and transitions** are. "Core PCE is 2.7% and broad" is checkable.
- **What was claimed and when is a matter of record** — a stronger guarantee than
  accuracy, and what the standing state exists to provide.

### 1.12 Recurring-report discipline in the write-up.

Three conventions, and only these three:

- a **controlled vocabulary**, so "moderate" means the same in March and June
- **contradictions stated, not reconciled**
- a **fixed cutoff date** on every summary, so two summaries are comparable

**Vocabulary structure: per-measure change bands, per-theme state words.**

| Axis | Scope | Values |
|---|---|---|
| Direction | shared words | rising · falling · flat · not distinguishable from zero |
| Magnitude | **per measure** | slight · modest · moderate · substantial |
| Level state | per theme | policy: restrictive/neutral/loose · inflation: broad/narrow · labour: tight/loosening |

The direction and magnitude *words* are shared; the **bands behind them are not**.
Each measure's edges are calibrated on its own |change| distribution at the
horizon it reads, because a shared scale made one word mean several things — a
unit family can hold both several scales and several horizons, and the output
looks identical either way. The comparability the vocabulary exists for is across
**time for one measure**, not across measures inside one edition: 0.75pp is not
the same event for unemployment and for a fiscal contribution. There is now **no
family fallback at all** — a measure with a change line and no bands of its own
fails the config self-test, and would render its number with no word rather than
borrow one. Method, sources and windows for every band:
`docs/measure-calibration.md`.

**The deadband and the ladder answer different questions.** *Can we tell it
moved?* is the publisher's own uncertainty where one is stated — BLS publishes a
90% interval for the payroll and unemployment-rate changes. A change inside it
gets its own word, never `flat`: flat is a **finding** (it did not move),
inside-the-interval is an **admission** (we cannot say). *Is it a big move?* is
percentiles of that measure's own history.

**Never a conditional-volatility band.** Volatility estimated off a decaying
window is regime-varying, so such a band would make "moderate" denote different
absolute magnitudes in calm and turbulent periods — the opposite of the
comparability the vocabulary exists for.
Magnitude also does **not** map to benchmark distance: the level line already
renders benchmark and signed distance, so putting that into a word table would
move a judgment out of the desk's hands and into config.

### 1.13 A direction is read off a measure, never recalled.

The model has memorised pre-cutoff macro data and the whole textbook of
transmission mechanisms, and **no instruction prevents recall**. So the control
cannot be an instruction. Every memorised macro claim has one shape — *a
mechanism asserted as an observation* ("tariffs are inflationary", "tight labour
means wages are coming") — and the design makes that shape inexpressible as a
structured field while leaving it fully sayable as prose.

The carrier is the **impulse pair**, `growth_impulse` and `inflation_impulse`,
and four decisions make it work:

- **A pair, not a direction.** Same-sign on both axes is a demand disturbance,
  opposite-sign a supply one, so `supply_vs_demand` receives a *computed* prior
  from its parents to confirm or dispute rather than being asked to assert the
  answer. A single direction field loses the only cross-theme inference the
  design makes.
- **A change, not a level.** Where a level sits is `state`; which way it moved is
  the impulse, read at the horizon the cited change lines name. Left unstated,
  the field was read as a level — a desk emitted `positive` in both recorded
  editions while every momentum number it cited was falling, duplicating `state`
  and contradicting the computed direction word, with nothing able to notice.
- **A number, on the axis being judged.** A non-abstaining impulse must cite a
  numeric measure (refused in the schema), and that measure must *measure the
  axis it is grounding* (flagged for review, off `benchmarks.yaml`'s per-measure
  `axis`). Quantities are the growth axis, realised prices the inflation axis,
  and financial prices, policy settings and **expectations** ground neither — a
  breakeven measures what someone will pay for protection, not the price level.
  There is deliberately no `both`: tight labour → wages → inflation is a
  mechanism, and mechanisms go in prose.
- **No per-measure sign table, in any spelling.** Checking that the cited number
  moved the *right* way needs a direction map, which has been deleted twice and
  is permanently closed: `BOPGIMP` has no correct entry (rising imports subtract
  from GDP arithmetically and signal domestic demand economically), and a map
  arriving implicitly — via "moves against the impulse", which presumes rising ⇒
  positive — is uniformly wrong where an explicit one would be occasionally
  wrong, and nothing names it.

**The stated limit.** This guarantees the cited number is of the right KIND,
never that it SUPPORTS the claim. A desk emitted `growth_impulse: negative`
citing goods imports up 13.7% y/y and the gate passed it; the synthesis caught it
one tier later. That is a known hole with n=1, not an oversight — see §9.

The complement is that transmission logic is not suppressed, only **relocated**:
it belongs in the free-text read, which is recorded and diffable but never
compared across weeks as a field.

---

## 2. What it borrows, and what it does not

### The Beige Book is retired as a model

Its distinguishing input is **testimony from a private contact network** —
interviews with business contacts, bank directors, community organisations. That
is the whole of its value: contacts feel demand soften before any series shows
it, and they explain *why*. It cannot be replicated from public news, which is
already processed, already public, and the same material everyone else reads.

What survives is §1.12's three formatting conventions. Those are good discipline
for any recurring report; they are not the Beige Book, and describing this
product as "an automated Beige Book" claims far more than is borrowed.

**Why this matters beyond tidiness:** the analogy was doing argumentative work.
It is what licensed "qualitative, essentially no statistics" and "unfalsifiable
by design", and it gave permission to skip the level layer entirely.

### What is borrowed

| Source | What we take | What we don't |
|---|---|---|
| **Nowcasting practice** (NY Fed Staff Nowcast, GDPNow) | Continuous current-state estimation, and — critically — attributing a change in the estimate to the release that caused it. | The factor model itself. We consume published nowcasts (§1.6). |
| **IMF WEO** | Desks working from shared, internationally consistent assumptions — conflict prevention upstream rather than resolution downstream. | The forecasting apparatus and the two-year horizon. |
| **NBER Business Cycle Dating Committee** | The refusal to use a single indicator or a mechanical rule; willingness to say "not yet determined" for a long time. | The authority, and the luxury of declaring things 12 months late. |
| **Beige Book** | Controlled vocabulary · contradictions stated · fixed cutoff date. Formatting only. | Its method. See above. |

---

## 3. The themes

**Three tiers: eight base → two derived → one synthesis.** Every base theme has a
real quantitative anchor — closing the gap where three of the seven original
desks (trade, geopolitics, commodities) had no hard data.

### Base tier — run independently on evidence

| Theme | The question | Anchor |
|---|---|---|
| **Growth** | Where is activity running, broad or narrow? | GDPNow, NY Fed Nowcast, `WEI`, `CFNAI`/`CFNAIDIFF`, published recession indicators |
| **Labour** | Tight or loosening — and if loosening, orderly? | `UNRATE`, V/U, `JTSQUR`, `ICSA`/`CCSA`, `SAHMREALTIME` |
| **Inflation** | Where is it, and is the pressure broad or narrow? | core/median/trimmed/sticky/supercore, Cleveland nowcast |
| **Expectations** | Are they anchored? | `T5YIE`/`T10YIE`, `T5YIFR`, `MICH`, SPF dispersion |
| **Policy stance** | Restrictive, neutral or loose? | real rate (`DFII5`/`DFII10`) vs published r\* |
| **Financial conditions** | Tight or loose? | `NFCI`/`ANFCI` percentiles, credit spreads, SLOOS |
| **Trade restriction** | How restrictive is trade policy — realised, and newly announced? | effective tariff rate, import prices |
| **Fiscal stance** | Adding to or subtracting from demand? | Hutchins Center Fiscal Impact Measure |

**`expectations` grounds no inflation impulse** — all four of its headline
instruments are `axis: neither` (§1.13). That is the theme's purpose, not a
deficiency: an expectations move grounds a claim about *expectations*, which is
its state slot. It can still read a realised impulse off `PCEPILFE`, `CPIAUCSL`
and `ECIALLCIV`, which it also holds. `policy_stance` and `financial_conditions`
hold **no** on-axis measure at all and are told in their briefs to abstain on
both impulses, so the axis check does not fire weekly on correct behaviour.

**`trade_restriction` carries two states, and the gap between them is the
product's headline claim.** `state` is REALISED restriction — a stock, built from
every duty already collected. `announced_policy` is a FLOW scoped to the evidence
window, because a desk holds one window of news and no memory of earlier weeks,
and may not read the Record (§7). So a desk is structurally incapable of
observing the announced *stock*, and asking it to was arithmetically incoherent:
realised restriction cannot exceed what was ever announced, yet `substantial`
realised sat beside `modest` and then `none` announced on the two recorded
editions. A flow reading also made a frozen state enum a function of the news
retrieval window — a BigQuery cost decision reaching into an economic judgment,
which is the failure §4's three-windows rule exists to prevent. **The
accumulated stock is therefore rebuilt in the render** (§8), where history lives.
A quiet window is not restriction being withdrawn and must never render as one.

### Derived tier — reads the base tier's reads

| Theme | Anchor | Reads |
|---|---|---|
| **Supply vs demand** | SF Fed (Shapiro) supply/demand PCE decomposition | growth, inflation, labour |
| **Soft–hard gap** | standardised survey composite minus standardised hard composite | growth, labour, financial conditions |

**Supply vs demand** is kept as a derived theme rather than reduced to a plain
measure because Shapiro covers inflation's *composition* specifically, while the
broader question also involves activity — weakening growth alongside rising
prices is a supply signature whatever the PCE split says.

**Soft–hard gap** asks whether sentiment and behaviour agree. Surveys move first
and overshoot; hard data moves late and is revised. A wide gap is itself the
finding, and it is not visible from inside any single theme, because each theme
holds both kinds of evidence and reconciles them silently.

**Admission to the derived tier requires a specific factual question with an
anchor.** Explicitly refused: *"is policy appropriate?"* — it looks cross-cutting
and it is the natural third candidate, but it is a normative judgment that edges
into forecasting, and it is the Fed's question, not ours. The policy stance theme
already reports the measurable part (real rate versus published r\*).

### Synthesis tier — one synthesiser over the ten reads

Institutions that publish recurring reads all synthesise: the Beige Book's
national summary, the WEO's global chapter, the FOMC staff briefing. Removing the
*ranking* judgment from this design does not mean removing *all* judgment — an
earlier draft made exactly that slide.

The synthesiser is specified tightly, because thinness is the discipline that
makes the Beige Book's national summary readable across editions:

| Does | Does not |
|---|---|
| State the overall picture in the themes' own controlled vocabulary | Add any claim no theme made |
| Name contradictions between themes, and leave them unresolved | Resolve a contradiction by averaging |
| Say whether the picture is coherent | Rank themes by importance |
| Trace every statement back to a theme read | Forecast |

### Deliberately NOT themes

- **Recession risk.** A recession probability is a **forecast**, and
  read-don't-forecast is the governing discipline. Reporting "the NY Fed model
  puts it at 15%" is a read — a fact about a third-party model. Forming our own
  recession view would be the largest violation of the central rule in the
  design. Published indicators enter as **measures inside growth and labour**,
  attributed.
- **Energy.** Its economic content flows into inflation (headline vs core) and
  growth (real income), and Shapiro's supply-driven contribution already tracks
  food and energy closely. Evidence, not a theme.
- **Geopolitics.** Cut as a peer desk — the only one with no objective anchor,
  reasoning from news salience, which is the exact failure the project exists to
  avoid. Survives as a **retrieval bucket**, reaching the trade and inflation
  themes through the channels that actually transmit it.

---

## 4. The flow

**Four stages. A stage boundary exists only where output persists or crosses a
cost boundary.** Anything failing that test is a function call, not a stage.

| | Persists as | Cost | Regenerable |
|---|---|---|---|
| Retrieve + Measure | snapshot file | free | yes, cheaply |
| Interpret | interpretations file | **paid** | yes, at cost |
| Record | **the database** | free | **no** |
| Render | a document | free | trivially |

1. **Retrieve** — news via GDELT into buckets, data via FRED, prices via
   yfinance, central-bank text via RSS, plus the new published-estimate sources.
   *Built; extending.*
2. **Measure** — each measure against its stated window and benchmark; the
   derived levels (real rate, V/U, the effective tariff rate, soft-minus-hard) computed; news
   deduped and clustered; each theme's evidence routed from its measures plus the
   buckets that inform it; one snapshot out. *Built; 67 measures placed.*
3. **Interpret** — eight base themes independently, then the two derived themes
   over the base *reads*, then the synthesiser over all ten. *Built and run on a
   real model, 11/11 themes.* **The paid stage.**
4. **Record** — append each read, its date and its evidence to the durable
   register. *Built 2026-09-07; two editions ingested and the week-over-week diff
   live-verified.* The only irregenerable artifact in the project — see §7.

**Soft-minus-hard is computed but unwired**: it takes already-standardised
inputs, and standardising needs deeper history than this layer holds.

**Render is a view over Interpret and the Record, not a stage.** The Friday
summary regenerates from the interpretations plus the record, so nothing is
lost by
deleting it. Likewise the old "orchestrator" stage is **struck** — under
run-when-triggered the trigger is a person or a cron line, and carrying it as an
unbuilt stage made the architecture look less complete than it is.

**Cadence: weekly, Friday.** Claims land Thursday, payrolls first Friday, most
monthly releases Tuesday to Friday — a Friday run closes the week. Daily brings
nothing but prices, the one input this design demotes, and latency is cheap once
surprise is demoted: noticing a CPI print four days late does not change what the
economy is doing.

### Three windows, never one constant

One constant (`DAYS_BACK`) used to answer three unrelated questions, which made
abstention behaviour depend silently on a BigQuery cost decision.

| Question | Governed by | Value |
|---|---|---|
| How far back did we crawl news? | BigQuery cost, coverage | run interval (7d) |
| Is this print new since we last looked? | run cadence | run interval (7d) |
| Did this event happen near the move? | market mechanics | **3d** |

The third must *not* be 7: at a seven-day window every release in the week
attaches to every move, which turns co-occurrence into noise.

---

## 5. Data inventory

This is the **design** inventory: what each source tells you, and the gotcha that
makes it easy to wire wrong. Build status is `TODO.md`'s job and the per-row
column it used to carry is gone — it rotted in both directions at once.

**Live today: 62 FRED series and 7 published estimates.** What is listed below
and is *not* wired, stated once so the gap is visible rather than implied:

| Not wired | Why |
|---|---|
| `STLFSI4`, `KCFSI` | only `NFCIRISK` is in, and it is an NFCI *subindex* — so the three-independent-constructions argument below is currently not implemented at all |
| `CUSR0000SASLE` (supercore) | needs annually re-based relative-importance weights |
| `USEPUINDXD`/`USEPUINDXM` (EPU) | also a named soft-hard-gap component |
| `FRBATLWGTUMHWGO`, `ECIWAG`, `DRTSCLCC` | no obstacle; simply not routed |
| SPF dispersion | no free machine-readable route found |
| Yale Budget Lab, import price indices | cross-check and pass-through legs of the trade anchor |
| Hutchins FIM | **deferred, failed verification** — see Fiscal stance |
| Wikipedia current events | parser built, **no caller**; only `search_encyclopedia` is live |

FRED identifiers verified against the metadata API on 2026-08-03. Where a series
is *not* on FRED, that is stated with the real source. **Verify every id before
wiring it** — ids get renamed and discontinued.

### Growth

| Source | What it tells you |
|---|---|
| `GDPC1` | The output record. Quarterly, ~1 month lagged, revised twice — history by the time it lands, which is why nowcasting exists. |
| `GDPNOW` | Atlanta Fed running current-quarter estimate, from bridge equations onto GDP subcomponents. The published nowcast we consume rather than model. |
| NY Fed Staff Nowcast (`.xlsx`, **every Friday**) | The second current-quarter estimate, from a dynamic factor model — **independently constructed from GDPNow, so their agreement is informative**, the same argument already used for holding three stress indices. Its report also publishes **the impact of each release on the nowcast**, which makes release attribution a thing we *consume*, not something we build. |
| `WEI` | NY Fed Weekly Economic Index — ten daily/weekly series scaled to GDP growth. Built for "what is happening now". |
| `CFNAI` · `CFNAIDIFF` | Chicago Fed activity index (85 components, mean zero = trend growth) and its published **diffusion** index. Broad-based growth and two-sector growth look identical in an aggregate and mean entirely different things — this is the breadth measure. **Replaced the IP-component plan 2026-08-09**: `IPMAN`/`IPMINE`/`IPUTIL` is the industry partition and `IPBUSEQ`/`IPCONGD` the market-group one, two cuts of the same total, so a diffusion over all five double-counts and either alone gives three components. Consume a frozen 85-component index instead. |
| `TCU` | Capacity utilization — the closest thing to an *observable* output gap, measured rather than modelled. |
| `PERMIT`→`HOUST`→`TOTALSA`→`NEWORDER` | The rate-transmission chain **in order**: housing, then autos, then business capex. Shows tightening working months before GDP registers it. |
| Cleveland Fed recession probability (`chart2_recession_probability_w_forecast.csv`) | Consumed and attributed, never re-fitted. **Not** a theme (§3). Clean CSV back to 1960, and it separates the model's forecast into its own column from realised output — the file schema enforces the distinction §1 requires. **The NY Fed's equivalent was dropped 2026-08-07**: it is a legacy `.xls` needing a second Excel parser, and both are yield-curve probits on the same term spread, so their agreement is near-mechanical. That is *not* the GDPNow-vs-NY-Fed-Nowcast case, where the two constructions genuinely differ. |

### Labour

| Source | What it tells you |
|---|---|
| `PAYEMS` · `UNRATE` | The labour record. Payrolls revised substantially — the first print is frequently not the number that survives, and BLS's own 90% interval on the monthly change (±122k) is wider than the whole 2026 breakeven range, so one month often cannot place payrolls against breakeven at all. |
| `JTSJOL` ÷ `UNEMPLOY` | Vacancy-to-unemployed ratio; position on the Beveridge curve. The entire substance of the 2022 soft-landing debate. |
| `JTSQUR` | Quits rate. How confident workers are of finding another job — the cleanest leading indicator of wage pressure. |
| `ICSA` · `CCSA` | Initial and continuing claims, weekly. Best high-frequency labour read available; the gap between them is informative on its own. |
| `ECIALLCIV` · `ECIWAG` | Employment Cost Index, the Fed's preferred wage measure — composition-controlled, unlike average hourly earnings. |
| `LNS12300060` | Prime-age employment-population ratio. Immune to retirement and participation distortions. |
| `FRBATLWGTUMHWGO` | Atlanta Fed Wage Growth Tracker — wage growth for *the same individuals* year over year. |
| `SAHMREALTIME` | Published, and computed on real-time vintage data. **Do not reimplement the Sahm rule.** |

### Inflation

| Source | What it tells you |
|---|---|
| `CPIAUCSL` · `CPILFESL` · `PCEPI` | The inflation record. Core strips food and energy mechanically; PCE is the Fed's actual target. |
| `MEDCPIM158SFRBCLE` (Cleveland) | The middle of the price-change distribution. Core drops food and energy *whatever they are doing*; the median drops whatever is extreme *this month*. |
| `TRMMEANCPIM158SFRBCLE` (Cleveland) | 16% trimmed mean on the CPI basis, so trimmed and median share an index. |
| `PCETRIM12M159SFRBDAL` (Dallas) | Trimmed-mean PCE. With the median, tells you whether a move is *broad* or one category shouting. |
| `CORESTICKM159SFRBATL` (Atlanta) | Prices that reset infrequently. Firms setting sticky prices must forecast, so sticky inflation carries expectations information flexible prices don't. |
| Supercore — from `CUSR0000SASLE` less shelter | Services ex-shelter. **Harder than it looks**: index levels cannot simply be subtracted, it needs CPI relative-importance weights, which are re-based annually. Also note the Fed's supercore is *PCE* services ex-housing — this is a CPI proxy for it. |
| Cleveland Fed inflation nowcast (`nowcast_month.json`, daily) | Daily CPI/PCE nowcasts, historically similar to the Greenbook, in real time. **The inflation twin of `GDPNOW`.** All four series (CPI, core CPI, PCE, core PCE) *and* the realised "Actual" values once released — which hands nowcast-surprise its inputs for free. Caveat: the file is a **7.5MB charting payload**, not a data export; the period lives in a `subcaption` field rather than the row labels, and the structure would change if the chart were restyled. |
| Energy prices (`CL=F`, `BZ=F`, `NG=F`, gasoline) | Evidence here and in growth, not a theme of its own. |

**Note on transforms:** the Cleveland median and trimmed-mean series are
**1-month annualised rates**, not index levels. `release_stats` computes MoM/YoY
off a level — feeding a rate series into it produces silently meaningless
numbers. They need a separate transform, not a new config row.

### Expectations

| Source | What it tells you |
|---|---|
| `T5YIE` · `T10YIE` | Inflation **compensation**, read as evidence on anchoring — not as a measure of inflation. It carries a risk premium and TIPS liquidity, so it is `axis: neither` and grounds a claim about expectations only (§1.13). |
| `T5YIFR` | 5y5y forward breakeven — inflation compensation beyond any current cycle. Carries a **descriptive** percentile, not an anchoring verdict: a level cannot identify anchoring, since expectations can sit above the goal and be perfectly anchored, or at it and reprice on every print. "Anchored" is a conclusion a theme agent reaches from this plus `T5YIE`, `T10YIE`, realised inflation, surveys and wages — **no single series hands out that word**. |
| `UMCSENT` · `MICH` | Michigan sentiment and *survey* inflation expectations — set beside market-implied breakevens; divergence is itself informative. |
| Survey of Professional Forecasters (Philadelphia Fed) | Professional consensus since 1968, with individual responses. **Dispersion is an uncertainty proxy** — and uncertainty about a level is distinct from the level. |

### Policy stance

| Source | What it tells you |
|---|---|
| `DGS2` · `DGS5` · `DGS10` · `DGS30` | The nominal curve: the 2y is the market's read of the policy path. **Reported as levels with NO benchmark** — a yield is (r\* + expected inflation) + term premium, all regime-varying, so a percentile over any window prices the regime mixture rather than the economy. The judgment lives in the three rows below. |
| `T10Y2Y` | The slope, **relational by construction** — a spread between two points on one curve is already differenced, so the level shifts that wreck a yield percentile cancel. Zero is the definitional inversion threshold, so it needs no window at all. |
| `THREEFYTP10` | What is left of a long yield once expected policy is removed — the part a nominal level cannot separate. **Model output, not an observable**: this is the Board's Kim–Wright estimate, and Adrian–Crump–Moench (NY Fed, not on FRED) disagrees materially, so the render names which. |
| `DFII5` · `DFII10` | **TIPS real yields — the single most important missing level.** Nominal minus breakeven answers "is policy restrictive", which the design could not previously ask at all. |
| Published r\* (Holston–Laubach–Williams; Lubik–Matthes) | The neutral reference the real rate is compared against. **Not on FRED**; NY Fed publishes HLW as a quarterly `.xlsx` (2026: 20 Mar, 29 May, 27 Aug, 27 Nov), Richmond Fed publishes Lubik–Matthes. Estimates disagree by meaningful amounts — **pick one, name it in the render**. HLW's file holds *real-time estimates*, so it is vintage-aware by construction. Publication has been suspended before; confirm current status before wiring. |
| `DFF` | The policy rate itself — which this framework simply did not have until the 2026-08-09 audit. Effective rather than the target range: it is what actually prevails, and reaches to 1954 where the range begins only in 2008. No benchmark, because an instrument is not high or low except against a neutral rate. |
| `FRONT_END_SPREAD` (`DGS2` − `DFF`) | What the market prices over two years relative to where policy sits now; `threshold` at zero. **Not** pure expectations — it also carries term premium, so read it beside `THREEFYTP10`. |
| Fed & ECB RSS | Primary policy text, unmediated. The only place the reaction function appears in the bank's own words. Grade-1 evidence (§1.8). |

### Financial conditions

| Source | What it tells you |
|---|---|
| `NFCI` | Aggregate conditions; constructed so zero is average — a benchmark built in. |
| `ANFCI` | Strips the part of financial conditions explained by the business cycle — the more informative version for judging whether policy is actually restrictive. |
| `BAMLH0A0HYM2` · `BAMLC0A0CM` | Credit spreads. Widening tightens real financing conditions before any survey shows it. |
| `DTWEXBGS` | The broad trade-weighted dollar. Judged on **percentage** appreciation, not index points, under an `fx` vocabulary — a dollar index is neither "tight" nor "loose", and it was being called both until the 2026-08-09 audit. Higher US yields do not reliably mean a stronger dollar; that varies by regime and is a theme agent's judgment, not a rule in config. |
| `MORTGAGE30US` | The housing-credit transmission channel. A **price**, not a stance, so its vocabulary is plain high/low. |
| `MORTGAGE_SPREAD` (`MORTGAGE30US` − `DGS10`) | Separates a mortgage move that is really a Treasury move from one about the mortgage market itself — prepayment risk, MBS demand, originator capacity. Commentary conflates the two in every rate cycle. No benchmark: nobody steers this spread. |
| `DRTSCILM` · `DRTSCIS` · `DRTSCLCC` | SLOOS lending standards. Captures a channel prices miss — a loan not made never shows up as a spread. |
| `STLFSI4` · `KCFSI` · `NFCIRISK` | Three independently constructed stress measures, whose *agreement* is more informative than any one. **Only `NFCIRISK` is wired, and it is an NFCI subindex** — so the independence argument is currently unimplemented, not merely untested. |

### Trade restriction

| Source | What it tells you |
|---|---|
| Effective tariff rate — **gross** customs duty receipts ÷ goods imports | **The mechanical measure, and the primary one.** Closes the hole where `trade_policy` had no hard data at all. **Use MTS table 4's `current_month_gross_rcpt_amt`, never table 9's net figure** — see the note below; this is not a stylistic preference, it is the difference between a correct rate and a negative one. |
| Yale Budget Lab tariff tracker | Cross-check only. A policy shop, not a statistical agency; its pre- vs post-substitution estimates differed by 1.4pp in April 2026. |
| Import price indices | The pass-through channel. |

**Note on gross versus net duties.** MTS table 9 reports customs duties *net of
refunds*, and that series went negative in May and June 2026 (−$0.04bn and
−$25.6bn) after the Supreme Court held on 2026-02-20 that IEEPA does not
authorise tariffs and CBP began refunding. Gross receipts never wavered — ~$22bn
and ~$24bn in those months — while refunds hit $22.0bn and $49.2bn.

A refund paid in June repays duties collected in an earlier period under an
authority since invalidated. Charging it against June's imports measures nothing
about June's trade policy; it is a timing error. So the **rate uses gross**.

The refunds are economically real — $81.3bn fiscal-YTD, a large transfer to
importers — but they are a **fiscal** fact, not a trade-policy one, and belong to
that theme. This is the whole two-structures argument in miniature: the number
was fine, the question it was being asked was wrong.

### Fiscal stance

| Source | What it tells you |
|---|---|
| Hutchins Center Fiscal Impact Measure (Brookings, quarterly) | Fiscal contribution to GDP growth in percentage points, federal and state/local split. Exactly the measure the fiscal desk never had — and **DEFERRED 2026-08-07, failed verification**: Brookings date-stamps the CSV path *and* filename quarterly, and the GitHub route is dead (`Hutchins-Center/Fiscal-Impact-Measure` last committed June 2021; the live `Hutchins-RAs/FIM` last committed July 2024, publishes date-stamped `results/` folders with variants like "AS PUBLISHED" and "CORRECTED CBO", and pulls from Haver, a paid vendor). No stable route exists that is not HTML scraping. |
| Customs duty **refunds** (MTS table 4, `current_month_refund_amt`) | $81.3bn fiscal-YTD through June 2026 — a large transfer to importers following the IEEPA ruling. Lands here, not in trade restriction: see the note under Trade restriction. |
| `DGS10` · `DGS30` · credit spreads | The market-observable transmission, shared with financial conditions. |

**The theme survives its anchor being deferred**, and states so. This is what
"too thin to tell" is for — a fiscal read resting only on transmission measures
is a weaker read, and saying that is more honest than scraping a page that will
break silently in a quarter.

### Supply vs demand (derived)

| Source | What it tells you |
|---|---|
| SF Fed supply/demand PCE decomposition (Shapiro) | Splits PCE inflation into supply- and demand-driven contributions by category: demand-driven where an unexpected price change moves *with* quantity, supply-driven where they move in opposite directions. **Monthly, PCE-only, not on FRED.** Take the **`.xlsx`** (`supply-demand-pce-inflation.xlsx`): the four chart CSVs are cleaner but cover only five years, which is too short for a percentile benchmark. `openpyxl` is required anyway for the Nowcast and HLW, so this costs no extra dependency. Anchors the standing read rather than any given week. |

### Soft–hard gap (derived)

No fetch of its own — it is computed from series already retrieved for other
themes, which is the point: nobody publishes it, and it is arithmetic.

| Side | Components |
|---|---|
| Soft | `UMCSENT`, `MICH`, ISM/PMI surveys, SLOOS, `USEPUINDXD` |
| Hard | `PAYEMS`, `INDPRO`, retail sales, `ICSA`, `TCU` |

Each side standardised over a common window, then differenced. The **window and
component set are frozen and versioned** like any other benchmark — a composite
whose membership drifts is not comparable across editions.

### News and primary text

| Source | What it tells you |
|---|---|
| GDELT via BigQuery | Discovery of what is being reported, bucketed. Measures *salience*. Published accuracy ~55% on key fields with ~20% redundancy — hence the credibility filter and clustering, and hence never promoting news to primary evidence. Grade 3 (§1.8). |
| Fed & ECB RSS | Grade 1 — the text is the event. |
| Wikipedia current events | Independent significance cross-check. **Parser built, no caller** — only `search_encyclopedia` (the `wikipedia_lookup` tool) is live. |
| `USEPUINDXD` · `USEPUINDXM` | Economic Policy Uncertainty (Baker–Bloom–Davis), daily. An objective counterweight to our own pipeline's salience bias. |

### Global — handle with care

FRED's OECD-mirrored international series are **stale while still listed active**
(euro-area HICP ends 2023, China CPI 2025). Source global data from the ECB and
national statistics offices directly, and check `observation_end` on anything
international before trusting it.

---

## 6. Tools

### Already built

| Tool | What it extracts |
|---|---|
| **Horizon ladder** (`market.py`) | 1d/1w/1m/YTD/1y change from one retained history. |
| **`release_stats`** (`fred.py`) | Period-over-period and year-over-year plus the last print. MoM carries momentum, YoY carries trend, and they routinely disagree. |
| **`fresh_prints`** (`scoring.py`) | Deterministic per-ref staleness gate, so a theme cannot narrate a monthly print on a week it did not arrive. |
| **Leader clustering over transformer NER** (`dedup.py`) | Twelve outlets covering one story count once. Leader, not single-linkage — single-linkage chains entity-disjoint stories. |
| **Credibility tiering + triage** (`source_tiers.py`, `scoring.py`) | Removes ~90% of GDELT junk before anything expensive runs. |
| **Sanitize / fence** (`sanitize.py`) | Two detectors because one reads the payload and the other the carrier. Flags, never drops. |
| **Two-pass interpretation** (`interpreters/`) | Cheap model runs the bounded tool loop; strong model produces the structured judgment with no tools. |
| **Deterministic output checks** (`evaluate_interpret.py`) | Zero-token verification that citations resolve, staleness rules held, confident language matches evidence strength. |

### Built, then retired

| Tool | Why it left |
|---|---|
| **EWMA conditional-vol z-score** (`market.py`, RiskMetrics λ=0.94) | Measured how far a price moved from what was already priced — a fact about the consensus, not the economy, where importance is level, persistence and breadth. It also filtered nothing: news triage sorts by credibility and `co_occurring_events` is a calendar join, so the "filters the inbox" role it was kept for was never implemented. Its `reaction_breadth` output was the sharpest problem, putting a number labelled *breadth* beside the desk's `measure_breadth` field. Prices now reach the desk only as benchmarked levels. The function stays **uncalled** in `market.py` for Product 2, whose question it actually answers. See DEVLOG 2026-08-18. |

### Built since this section was written

| Tool | What it extracts |
|---|---|
| **Level assembler + controlled-vocabulary mapper** (`levels.py`) | Each measure against its stated window and benchmark; benchmark distance to a state word, \|change\| to a magnitude word off **per-measure** bands. Deterministic, so the model never invents magnitude language. **Never a z-band** (§1.12). |
| **Benchmark cache** (`benchmarks.py`) | Per measure: its window, its benchmark, the version of both, and the computed statistic. Gated on **both** a benchmark version and the config version, so a yaml edit cannot leave a stale benchmark in force. See below — the shape matters. |
| **Theme routing table** (`themes.yaml`, `themes.py`) | Which measures and which buckets feed each theme, many-to-many, with every id and tier validated. |
| **Standing state register** (`record/`) | Theme-keyed reads with date, evidence and provisional flag. The audit trail — §7. |
| **Nowcast vintage store** | Point-in-time nowcast values. Collecting since 2026-08-17 and **deliberately consumed by nothing** — dormant code loses nothing, a dormant collector loses data permanently. |
| **The axis gate and the impulse controls** (`schema.py`, `evaluate_interpret.py`) | §1.13. The one set of controls that bites on memorised data. |

### Resolved the other way

| Tool | What happened |
|---|---|
| **Diffusion / breadth calculator** | **Not built, by decision: BREADTH IS CONSUMED, NOT COMPUTED.** Published breadth measures are routed and cited instead — `CFNAIDIFF`, the BLS employment diffusion, the NFCI subindexes, and the NY Fed MCT common-vs-sector-specific split. Computing one meant choosing a component set and a weighting nobody audits, and in 2026-09 a parser was found quietly summing a publisher's six split columns into a total that publisher does not publish. Freezing a component set is the easy half; the hard half is that the number stops being anyone else's to defend. |

#### The benchmark cache: fetch deep, store shallow

A percentile against fifty years of history needs fifty years of history to
compute — and the snapshot must not carry it. The resolution is that benchmark
statistics are **near-static**: the percentile of `NFCI` since 1971 does not move
meaningfully in a week. So deep history is fetched, used, and **discarded** —
never serialised into the snapshot — and the resulting statistic is cached and
recomputed infrequently.

Stability is a feature rather than staleness here, because the benchmark is a
one-way door (§1.4): a benchmark that shifted every run would make this week's
"elevated" incomparable with last week's.

### Explicitly not built

- **A dynamic factor model.** Consume published nowcasts (§1.6).
- **Release attribution.** Earlier drafts listed this as something to build. It is
  not: the NY Fed Staff Nowcast report publishes the impact of each release on
  the nowcast directly, which makes it a consume-and-attribute item like every
  other published estimate.
- **An Estrella–Mishkin recession probit.** Requires fitting, and the fitted
  object would need freezing and versioning or the probability series stops being
  comparable. Published equivalents exist.
- **A labour-market composite index.** No published version exists and none is
  needed — the agent reads the components (§1.6 step 2).

---

## 7. The record

The Record, and the only irregenerable artifact in the project. Everything else —
snapshots, caches, interpretations, the rendered summary — can be rebuilt from
its inputs. A judgment made on a particular date, on particular evidence, cannot.

### It is a database, specifically SQLite

Single file, no server, real SQL, transactional, and — the deciding property — it
handles **migration**. Volume is small: ten themes plus a synthesis, weekly, is
roughly 500 read-events a year.

| | Durable | Why |
|---|---|---|
| Read-events (theme, date, read, evidence, provisional flag) | **yes** | A judgment made at a time. Cannot be recreated. |
| Point-in-time nowcast values | **yes** | Cannot be reconstructed later, so collection must start early |
| Levels and benchmark history | cached | Regenerable from source |
| Snapshots, interpretations | no | Disposable by the existing rule |

### The record migrates; everything else invalidates

This **inverts** the project's standing rule. Saved runs and caches are frozen
dumps of that day's code, so a version mismatch simply regenerates them —
migration would be wasted work. The record accumulates something that cannot be
regenerated, so a shape change must migrate it in place.

Two consequences follow immediately. Queries against it are **parameterised
only**. And **the theme set must be fixed before the record ships** — a renamed
theme orphans its history, and orphaned history is exactly the thing the record
exists to prevent losing. **The state SLOTS are the same door**, which the first
real test confirmed: re-scoping `announced_policy` renamed four slots, and the
two rows already stored were deliberately **not migrated**, because the old words
meant something different and rewriting them would assert a read nobody made.
The ingest warns on a slot outside the frozen set, so the discontinuity is
visible rather than merely known. This is the argument for deciding one-way doors
in a single early sitting: at two editions the cost is two warnings.

### What counts as a MATERIAL change — and therefore what `unchanged` means

`unchanged` is a `RecordStatus` member the model can never emit. The Record sets
it, and it does so WITHOUT storing a status column: each read carries a
`material_key`, a digest of its material fields computed from that read alone,
and the status is derived in the query with `LAG() OVER (PARTITION BY product,
theme ORDER BY edition_as_of, edition_id)`. Two consequences, both load-bearing
— nothing derived is ever mutated, and ingesting an old edition after a newer one
is automatically correct rather than silently producing a wrong status.

**The sequence orders on the EDITION's `as_of`, never on the read's.**
`read_events.as_of` is written from the edition for every read in it, so it is a
denormalised copy with nothing constraining the two to agree — and ordering the
one derivation the Record exists for on an unpinned duplicate is how a backfill
or a corrected re-ingest would silently walk a different clock. The column is
kept and read by nobody; an invariant query asserts the two cannot diverge.
**Dropping it is not the fix** — that needs `ALTER TABLE ... DROP COLUMN`, which
the package's append-only guard forbids by design, so removing the redundancy
would mean weakening the guard protecting it.

Material: `state` and every `extra_state` bar one, `status`, the impulse pair,
and `importance`.

Immaterial, and this is the part that had to be decided rather than assumed:

- **`persistence` and `rstar_sensitivity`**, excluded on MEASURED grounds. Check
  B put both at 60% agreement on IDENTICAL input. A field that disagrees with
  itself 40% of the time cannot signal that something changed; including it would
  make roughly half of all weeks report a change that is model variance.
- **`measure_breadth`**, because `mixed` → `broad` while everything else holds is
  not a changed read.
- **Prose and the evidence set**, which are recorded and diffable but move every
  week by construction.

Strict field equality is far too brittle to serve here, which is why the
definition is one named constant with its reasoning attached rather than an
inline comparison.

### NO THEME PROMPT READS FROM THE RECORD

The query API serves the render's diff and a human. It does **not** feed a theme
prompt, and the earlier plan to do so is struck.

A desk shown its own prior read stops reading this week's evidence and starts
deciding whether to overturn a previous call — the information cascade the base
tier's independence exists to prevent (§B6), extended across time instead of
across desks. It would also destroy the drift detector, which is one of the two
things the Record is for: a read correlated with last week's read can no longer
distinguish a stable economy from a stubborn model.

The desk keeps every form of DATA history it has today — percentiles with their
windows, per-measure change bands, `level_from: mean_3m`, and the
`extended_history` tool. What it does not get is history of our own OPINION. The
week-over-week comparison still happens; the Record does it AFTER the read, and
the render displays it.

### Quarantine, reconciled with FLAG-NEVER-DROP

The two rules do not conflict once the audiences are separated. FLAG-NEVER-DROP
governs what a MODEL is shown — a silently cleaned page looks identical to a
clean one. The Record is a different audience: a durable store feeding a
human-facing render.

So it ingests everything and drops nothing; an `injection_flagged` read is stored
and marked, and the READERS differ by one default. `current_reads()` excludes
quarantined events, an audit call returns them, and a `review_cleared`
disposition lifts the mark with a reason through the same append-only table.

### The disposition-effect guard

The failure mode confirm/revert invites is retiring the reads that turned out
embarrassing while keeping the ones that looked good. Three structural guards,
none of them a matter of discipline: a revert is a new row and never edits or
hides the original; `reason` is CHECKed non-empty by the SCHEMA, so a second
caller cannot bypass it; and the confirm-vs-revert rate is itself a query that
prints in the CLI's `show` output. A mechanism used asymmetrically is visible in
the record it is keeping.

### What it buys, and when

Levels history backfills cleanly; read history does not, because asking a model
what it would have concluded in 2024 measures its recall, not its judgment
(§E1). So the product ships in week one on backfilled levels, while the read
record accumulates toward accountability and drift detection. **Record from week
one; build no features on it yet.**

### A future surface: a chat interface over the record

Not built, and noted here only because one constraint is cheap to fix now and
expensive later. The record is the natural thing to ask questions of, and it
needs no new pipeline — retrieval over the store. The constraint: **it retrieves
and cites; it does not judge.** A model handed a summary and asked "what's the
outlook" will forecast by default, carrying the summary's authority and none of
its discipline, and on a thin question will fill in from memorised pre-cutoff
priors. Nothing needs building to keep this door open — the record already stores
evidence refs alongside reads.

---

## 8. The Friday summary

A **view** over Interpret and the Record, not a stage of its own: it
regenerates from the interpretations plus the record, so nothing is lost by
deleting it.

Three sections, in this order — state first, change second:

1. **The picture** — one line per theme, current read. A reader returning after a
   month is oriented by this alone.
2. **What changed** — what moved this week and what moved it, including reads
   that went provisional.
3. **By theme** — the detail, the evidence each read rests on, the citations.

Every summary carries a **stated cutoff date** — a freshness range, not one date,
for the reason in §9.

**It loads no remote resources, and that is ASSERTED over rendered output rather
than observed.** A remote image or link in a rendered report is an exfiltration
channel that fires when the *human* opens it, and the requirement now has a
concrete carrier: the Record stores evidence urls and titles straight from GDELT
and article extraction, so attacker-influenced strings reach a file a person
opens. Escape every stored string, emit no fetching tag, check the rendered
output.

Two things the render owes that no desk can supply:

- **It rebuilds the announced-restriction STOCK** by accumulating
  `announced_policy` across editions, because the slot is a per-window flow and
  no desk may hold the memory to read a stock (§3). The transmission lag — a
  large announced stock beside little realised restriction — is stated here.
  **This is currently unsatisfiable and the render must say so rather than
  approximate it**: both stored editions carry the retired stock-semantics
  slots, which cannot be mapped onto the flow slots without asserting a read
  nobody made, so the accumulation needs two post-re-scoping editions before it
  can run at all. The product's headline claim is dark until the Record refills
  — the real cost of the §3 decision, and not a reason to reverse it, since a
  stock the desk cannot observe was incoherent either way.
- **It presents abstention as information.** `fiscal_stance` abstains on `state`
  every week until a total-impulse anchor is wired, and a page of `cant_tell`
  reads as a broken product unless the render says *why* each one abstained.

### The change rule

Every change to a read is recorded with its date and its evidence, and marked
**provisional** until a second run confirms it. Audit trails should not filter:
suppressing changes until confirmed dates real turning points late, and turning
points are when the product is most valuable. Marking rather than hiding keeps
the noise visible *as* noise.

---

## 9. Known limits

- **No causal identification.** Co-occurrence is never causation, and daily
  close-to-close data cannot prove what drove a move.
- **The surprise proxy is second-best**, where surprise is used at all. The
  literature standard is high-frequency identification (30-minute windows around
  FOMC on rate futures). Mitigation: surprise only filters the inbox here, and
  for scheduled releases nowcast-surprise needs no price reaction at all.
- **Model variance is MEASURED, and two fields failed.** Themes share an evidence
  set and a model, so some apparent cross-theme disagreement is output variance
  rather than conflicting evidence. The floor, on identical input: **90%
  categorical agreement, evidence Jaccard 0.75**, with `persistence` and
  `rstar_sensitivity` at **60%** — fields that disagree with themselves four
  times in ten. Both are consequently excluded from `material_key` (§7), so the
  measurement is load-bearing rather than diagnostic, and **any ablation result
  below that floor has measured nothing**. The mitigations worth having
  (multiple models, LLM-as-judge, repeat-and-majority) still presuppose a
  working product; the free reductions — pinned model, low temperature,
  constrained output — apply now.
- **The axis gate checks KIND, not SUPPORT** (§1.13). One on-axis citation
  satisfies it and the cited number's value, sign and direction are never read,
  so a correctly-typed number pointing the other way passes. Observed once;
  caught one tier later by the synthesis, not by a control. The cheap support
  check is blocked on the sign-table question being permanently closed, so what
  remains is a review flag that reasons about the cited measure's own computed
  direction without a per-measure sign map.
- **The cross-desk AD/AS signature has never been computed from more than one
  desk.** It counts a read only when both impulses are directional, so `steady`
  — a real finding — is discarded. Over the two recorded editions the prior
  handed to `supply_vs_demand` was **absent once and rested on a single desk
  once**. A defect in the prior, not in the impulse.
- **A derived desk can be left with no measure of its own.**
  `supply_vs_demand` holds exactly one on-axis input, so a failed or stale fetch
  forces abstention on a headline claim. No supply-chain index, import price
  index, unit labour cost or delivery/backlog series is wired anywhere, so the
  nearest substitutes are owned by base desks and arrive as someone else's read.
- **A run's stated cutoff is not yet honest.** `data_as_of` is the OLDEST cited
  date, which is right for "a read is only as current as its stalest binding
  input" and wrong as a headline: on the 09-07 edition the span is **~4 months**
  with 9 of 11 themes dated, so the render must show a freshness range rather
  than one date (§8). The two derived-and-synthesis themes carry **no date at
  all** — they cite only upstream reads, so a range does not help them either
  and the cutoff has to propagate across cited parents.
- **The week-over-week story rests on the impulse pair.** Of the seven material
  moves between the two recorded editions, `growth_impulse` carried five and
  `state` only two — so the change section of the product leans hardest on the
  field whose scope was undefined until 2026-09-26 (§1.13). Two independent
  desks also moved the same way in the same week off one shared measure, and
  nothing in the design distinguishes corroboration from common-mode variance
  at the CHANGE layer, where the obligation to name shared sources does not yet
  reach.
- **Backfill uses latest-revision data**, deliberately, and **this is expected to
  change**. Historical-context statements ("longest stretch above target since
  2021") are claims about what happened and are best served by revised data. But
  "what was knowable at the time" needs as-of vintages, and revisions to
  `PAYEMS`/`GDPC1`/JOLTS are enormous. Revisit when accountability claims start
  depending on what was knowable when.
- **Evaluation on historical snapshots is compromised** by LLM memorisation of
  pre-cutoff macro data. Live runs are safe from lookahead on the *data* but not
  from memorised priors colouring a thin-evidence read — the quiet-week case, and
  therefore the common one. See `docs/evidence-base.md` §E1.
- **Buckets remain a filing system.** They correlate with shock types; they do
  not model the economy. The two-structure split (§1.7) is what keeps that true.
