# Reading list — the literature behind (and against) specific design choices

**What this file is.** Real, verified published sources for the economics this
project asserts — for learning, and for knowing where the design is standing on
solid ground versus on a convenient simplification. It is deliberately *not*
`evidence-base.md`: that file organises sources by the *engineering* decision
each defends. This one goes the other way — it takes one substantive economic
claim at a time, gives the literature that supports it, then the literature that
attacks it, then states honestly which side the project's implementation lands
on.

**How to read it.** Every entry was checked to exist at the cited venue before
being written down (titles, journals, volumes and URLs verified 2026-08-17). A
`—` under *Verified* means the abstract was read; a source whose abstract could
not be retrieved directly is marked as such. Nothing here is quoted from memory.

**Rule for this file, like every other `docs/` file:** if you add a source, read
at least its abstract first, and record what it says *against* the design as
carefully as what it says for it. A reading list of confirmations is worthless.

---

## 1. The claim under examination

`news/interpreters/prompt.py::_impulse_signature` says:

> Same sign on growth and inflation is a demand disturbance; opposite signs a
> supply one, since a constraint raises prices while cutting output.

Mechanically, it reads each base theme's `growth_impulse` and
`inflation_impulse` (each ∈ {positive, negative, cant_tell, …}), keeps only the
desks where *both* are signed, labels each such desk `demand` if the signs match
and `supply` if they differ, and reports the vote — unanimous or `MIXED` — to the
`supply_vs_demand` desk as a **prior to confirm or dispute**, never as an answer.

So there are actually **three** claims stacked, and the literature treats them
very differently:

- **(A)** The sign convention itself — same-sign ⇒ demand, opposite-sign ⇒
  supply.
- **(B)** That *growth* and *inflation* are the right two axes to read it off.
- **(C)** That counting desk-level votes aggregates into an economy-level
  signature.

(A) is textbook and well supported. (B) is defensible but is not the only
choice, and the alternatives are not equivalent. **(C) is the weakest link and
has a paper pointing almost directly at it** (RBA RDP 2024-05, §3.3).

---

## 2. Sources that DEFEND the sign convention (A)

### 2.1 Blanchard & Quah (1989) — the canonical identification
*The Dynamic Effects of Aggregate Demand and Supply Disturbances*, American
Economic Review 79(4), 655–673. NBER WP 2737.
<https://www.nber.org/papers/w2737>

The founding paper for splitting a macro time series into demand and supply
disturbances. Its identifying assumption is that **demand shocks have no
permanent effect on the level of output while supply shocks do**. That is a
*long-run* restriction rather than a contemporaneous sign restriction, but it is
the ancestor of the whole literature, and its two-variable system (output growth
and unemployment) is the direct precedent for reading a demand/supply signature
off a *pair* of series rather than off one.

**Relevance:** the project's `_impulse_signature` is a heuristic cousin, not an
implementation, of this. Blanchard–Quah estimates a VAR; the project reads two
signs. Cite it as intellectual lineage, never as a claim the project implements
it.

### 2.2 The sign-restriction tradition — same-sign vs opposite-sign
The literature that followed replaced the long-run restriction with
contemporaneous **sign restrictions**: a positive demand shock raises both
quantity and price; a negative supply shock raises price while cutting quantity.
This is exactly the project's convention. The clearest modern statement of the
rule (and its limits) is Fry & Pagan and the RBA paper in §3 below — both of
which *state* the convention precisely while criticising what can be recovered
from it.

### 2.3 Baqaee & Farhi (2022) — the convention survives disaggregation, mostly
*Supply and Demand in Disaggregated Keynesian Economies with an Application to
the COVID-19 Crisis*, American Economic Review 112(5), 1397–1436.
<https://www.aeaweb.org/articles?id=10.1257/aer.20201229> (NBER WP 27152)

A multi-sector model with input–output linkages, downward nominal wage rigidity,
credit constraints and the ZLB. Their headline result is the sign convention
restated in a rich model: **negative sectoral supply shocks are stagflationary,
negative demand shocks are deflationary** — opposite signs and same signs
respectively — *even though both can produce Keynesian unemployment*.

**Relevance:** this is the strongest "the simple rule holds where it matters"
citation available. Note the caveat it carries: because unemployment was
concentrated in particular markets, aggregate demand stimulus was ~a quarter as
effective as in an ordinary recession. The *signature* survived aggregation; the
*policy inference* did not.

### 2.4 Shapiro (2022 / JMCB) — the same rule, applied at category level
*Decomposing Supply- and Demand-Driven Inflation*, FRBSF Working Paper 2022-18;
published in the Journal of Money, Credit and Banking (2026).
Working paper: <https://www.frbsf.org/research-and-insights/publications/working-papers/2022/10/decomposing-supply-and-demand-driven-inflation/>
Economic Letter 2022-15: <https://www.frbsf.org/wp-content/uploads/el2022-15.pdf>
Live data: <https://www.frbsf.org/research-and-insights/data-and-indicators/supply-and-demand-driven-pce-inflation/>
JMCB: <https://onlinelibrary.wiley.com/doi/abs/10.1111/jmcb.13209>

Splits PCE categories monthly: a category is **demand-driven** when the
unexpected price change and the unexpected *quantity* change move in the **same
direction**, and **supply-driven** when they move in **opposite** directions.
Finds supply factors explained roughly half the gap between then-current
12-month PCE inflation and its pre-pandemic level.

**Relevance — and a correction worth internalising:** this project already
consumes Shapiro's output through `sources/published.py`, and it is the closest
published analogue to `_impulse_signature`. But **Shapiro's pair is price ×
quantity within a category**, not aggregate inflation × aggregate growth. The
project's axes are a *different, coarser* pair (see §4). Do not describe
`_impulse_signature` as "Shapiro's rule" — it is the same sign logic on a
different pair, at a different level of aggregation, with the identification
correspondingly weaker.

### 2.5 IMF WP 2023/205 — the decomposition travels across countries
*Demand vs. Supply Decomposition of Inflation: Cross-Country Evidence with
Applications*.
<https://www.imf.org/-/media/Files/Publications/WP/2023/English/wpiea2023205-print-pdf.ashx>

Applies the Shapiro-style decomposition across many countries. Useful evidence
that the convention is operationally usable outside a single US dataset — and it
also surfaces a real fragility: results can hinge on the classification of one
or two sectors where the expenditure breakdown is coarse.

### 2.6 Bernanke & Blanchard (2023) — the empirical case that supply dominated
*What Caused the U.S. Pandemic-Era Inflation?*, Hutchins Center WP 86 / PIIE WP
23-4. <https://www.brookings.edu/wp-content/uploads/2023/06/WP86-Bernanke-Blanchard_6.13.pdf>

Concludes most of the 2021 inflation surge came from **shocks to prices given
wages** (commodities, sectoral spikes) rather than an overheated labour market —
but that labour-market effects are the more *persistent* channel.

**Relevance:** two things at once. It supports keeping supply and demand
separately identified rather than collapsing them into one "overheating" story;
and its persistence asymmetry is a direct argument for why this project's
`persistence` field is a separate judgment from the impulse pair.

---

## 3. Sources that ATTACK the convention (A) — read these carefully

### 3.1 Guerrieri, Lorenzoni, Straub & Werning (2022) — the rule can invert
*Macroeconomic Implications of COVID-19: Can Negative Supply Shocks Cause Demand
Shortages?*, American Economic Review 112(5), 1437–1474.
<https://www.aeaweb.org/articles?id=10.1257/aer.20201063> (NBER WP 26918)

**The single most damaging citation for `_impulse_signature`.** They construct
*Keynesian supply shocks*: a shock that reduces potential output in one sector
but, by cutting demand in others, pushes aggregate activity below potential —
and can be **deflationary**. A negative supply shock producing *falling output
and falling prices* reads as same-sign, i.e. the code would label it **demand**.

The conditions are stated: low elasticity of substitution across sectors, high
intertemporal elasticity of substitution, incomplete markets. Those are not
exotic — they describe a pandemic, a targeted sanctions regime, a supply-chain
rupture, arguably a sharp tariff shock. **The failure is silent**: the output is
a confident, wrong label, not an abstention.

### 3.2 Fry & Pagan (2011) — sign restrictions are set-identified, not identified
*Sign Restrictions in Structural Vector Autoregressions: A Critical Review*,
Journal of Economic Literature 49(4), 938–960.
<https://www.aeaweb.org/articles?id=10.1257/jel.49.4.938>

Sign restrictions solve the *parametric* identification problem but leave the
*model* identification problem open: many structural models satisfy the same
signs, so what you recover is a **set** of admissible decompositions, not one.
Their "median target" method exists precisely because the median of the
admissible set is not itself an admissible model.

**Relevance:** a formal statement of why "opposite signs ⇒ supply" is a
*classification*, not a measurement. It cannot tell you *how much* of the move
was supply, and the project must never let it drift toward implying a share.

### 3.3 RBA RDP 2024-05 — aggregate decompositions are uninformative
*Sign Restrictions and Supply-demand Decompositions of Inflation*, Reserve Bank
of Australia Research Discussion Paper 2024-05, August 2024.
<https://www.rba.gov.au/publications/rdp/2024/2024-05.html>
(Abstract retrieved via search index; rba.gov.au returns 403 to automated
fetches, so the full text has not been read here — flag before leaning on
details beyond the abstract. **Author name not verified** and deliberately left
blank: Benjamin Beckers appears in the acknowledgements, not the by-line. Read
the paper's own title page before citing an author.)

Characterises when sign-restricted sets are actually informative. Two findings
land squarely on this project:

1. The restrictions "yield sharp conclusions about the drivers of inflation in
   **some expenditure categories**, but tend to yield **uninformative
   decompositions of aggregate inflation**."
2. A **'bottom-up' decomposition of aggregate inflation is *less* informative
   than a decomposition using the aggregate data directly.**

**Relevance — this is the critique aimed at claim (C).** `_impulse_signature` is
a bottom-up aggregation: it classifies per desk and counts votes. The paper's
result says that is the *weaker* of the two routes, and that the aggregate answer
is where the sets go uninformative anyway. The project's mitigations are real but
partial: it emits `MIXED` with counts rather than a majority verdict, it labels
the output a *prior*, and it instructs the desk to dispute it. What it does not
do — and per this paper probably cannot — is claim the vote is a decomposition.

### 3.4 Faust & Leeper (1997) — the long-run route is fragile too
*When Do Long-Run Identifying Restrictions Give Reliable Results?*, Journal of
Business & Economic Statistics 15(3), 345–353.
<https://uva.theopenscholar.com/files/eric-leeper/files/faustleeper_jbes1997.pdf>

Blanchard–Quah-style long-run restrictions are unreliable unless the economy
satisfies strong conditions; small-sample bias and measurement error can produce
substantial distortion.

**Relevance:** closes the obvious escape route. "Use the proper VAR instead" is
not a free upgrade — the rigorous alternative has its own well-documented
fragility, which is part of why a *stated heuristic offered as a prior* is a
defensible design choice rather than laziness.

### 3.5 Hazell, Herreño, Nakamura & Steinsson (2022) — the demand signal is faint
*The Slope of the Phillips Curve: Evidence from U.S. States*, Quarterly Journal
of Economics 137(3), 1299–1344.
<https://academic.oup.com/qje/article/137/3/1299/6529257> (NBER WP 28005)

The Phillips curve is **very flat**, and was flat even in the early 1980s; the
stability of inflation since the 1990s is mostly **anchored long-run
expectations**, not a steep curve.

**Relevance:** the sign rule needs a demand disturbance to move *both* series
visibly. With a flat curve and anchored expectations, a genuine demand shock may
move growth clearly and inflation barely at all — landing on `cant_tell` for
inflation, which drops the desk from the vote entirely. So the mechanism is
**biased toward the supply reading in exactly the low-inflation regime where
demand shocks are common**, because supply shocks (which move prices sharply by
construction) are the ones that keep both signs. This is a selection effect in
the vote, not a modelling error, and nothing in the current code detects it.

---

## 4. On the CHOICE of growth × inflation as the axes (claim B)

### For
- **It is the AS/AD pair the sign convention is stated on.** Baqaee & Farhi's
  result (§2.3) is literally about output and prices; the textbook diagram is
  output and the price level.
- **Blanchard & Quah's precedent is a two-variable real/nominal pair** (output
  growth and unemployment) — establishing that two series suffice to carry the
  signature, and that the real leg may be a quantity *or* a slack measure.
- **It matches what the project can actually observe.** Every base desk already
  emits exactly these two impulses, benchmarked, with the axis tag enforced by
  `benchmarks.yaml`. No new measurement is required, so the prior costs nothing.
- **The project's own rule that "the labour market is `growth`, not both"**
  (`.claude/rules/interpreters.md`) is the correct call under this literature:
  tight labour → wages → prices is a *transmission mechanism*, and letting a
  labour measure ground an inflation impulse would manufacture same-sign
  readings from a mechanism rather than from a measurement. Bernanke–Blanchard
  (§2.6) is the evidence — they find the wage channel real but slower and more
  persistent, i.e. **not contemporaneous**, which is precisely the timing the
  sign rule assumes.

### Against
- **Shapiro uses price × QUANTITY at category level, not inflation × growth at
  aggregate level** (§2.4). Category-level price/quantity comovement is much
  closer to a genuine supply/demand curve intersection. Aggregate inflation ×
  aggregate growth is a far coarser proxy, and RDP 2024-05 (§3.3) is the direct
  evidence that the coarser version is where the sets stop being informative.
- **The growth leg is the *least observable* series in the project.** GDP is
  a month stale and revised twice; payroll revisions since 2024 run to 1,246k
  (`.claude/rules/economist-data.md`). The inflation leg is far more precisely
  measured. So the pair is asymmetric in reliability, and the sign rule treats
  both legs as equally informative.
- **Two axes cannot represent a shock that is neither.** A pure financial or
  risk-premium disturbance, or a policy-credibility shift, has no natural home in
  a two-axis AS/AD signature, and will be forced into one of the two labels by
  whatever incidental signs the desks report.
- **Anchoring breaks the mapping from the inflation axis to a shock** (§3.5).
  Under anchored expectations the inflation impulse is attenuated
  state-dependently, so the *same* underlying shock produces a different
  signature in a high- and a low-inflation regime — destroying exactly the
  cross-period comparability this project is otherwise built around.

---

## 5. Where this leaves the design (my assessment, not a citation)

The implementation is more defensible than the underlying heuristic, because of
three choices already in the code:

1. It is **offered as a prior to confirm or dispute**, never as an answer, and
   the prompt says so in those words.
2. It emits **`MIXED` with counts**, so disagreement across desks reaches the
   reader instead of being resolved by majority.
3. It is **computed, not asserted by a model** — so it is auditable, and it is a
   fixed function of published reads rather than a recalled macro prior.

The honest limitations, in order of severity:

- **Keynesian supply shocks invert it silently** (§3.1) and nothing detects the
  case. Worth considering: a note in the `supply_vs_demand` brief naming the
  falling-output-and-falling-prices case as one where the same-sign reading is
  *not* automatically demand.
- **Vote-counting is the bottom-up route RDP 2024-05 finds less informative** (§3.3).
  The mitigation is honesty about what the output is, not a better aggregator.
- **The vote silently selects for supply signatures under a flat Phillips
  curve** (§3.5), because supply shocks are the ones that reliably sign both
  legs. This is the most subtle of the three and the least discussed.
- **The two legs differ greatly in measurement reliability**, and the rule
  weights them equally.

None of these argue for deleting `_impulse_signature`. They argue for keeping it
labelled as a prior, keeping `MIXED` visible, and never letting it acquire a
magnitude or a share — the moment it says "60% supply", every objection in §3
becomes fatal.

---

## Source table

| # | Source | Venue / year | Stance | Verified |
|---|---|---|---|---|
| 2.1 | Blanchard & Quah, *Dynamic Effects of AD and AS Disturbances* | AER 79(4) 1989; NBER WP 2737 | Lineage / for | abstract |
| 2.3 | Baqaee & Farhi, *Supply and Demand in Disaggregated Keynesian Economies* | AER 112(5) 2022 | For | abstract |
| 2.4 | Shapiro, *Decomposing Supply- and Demand-Driven Inflation* | FRBSF WP 2022-18; JMCB 2026 | For (different pair) | abstract + EL + data page |
| 2.5 | IMF, *Demand vs. Supply Decomposition of Inflation* | IMF WP 2023/205 | For, with fragility | abstract |
| 2.6 | Bernanke & Blanchard, *What Caused the U.S. Pandemic-Era Inflation?* | Hutchins WP 86 / PIIE 23-4, 2023 | For (separation + persistence) | abstract |
| 3.1 | Guerrieri, Lorenzoni, Straub & Werning, *Keynesian supply shocks* | AER 112(5) 2022 | **Against** | abstract |
| 3.2 | Fry & Pagan, *Sign Restrictions in SVARs: A Critical Review* | JEL 49(4) 2011 | **Against** | abstract |
| 3.3 | *Sign Restrictions and Supply-demand Decompositions of Inflation* (author unverified) | RBA RDP 2024-05, Aug 2024 | **Against** | abstract only (403 on full text) |
| 3.4 | Faust & Leeper, *When Do Long-Run Identifying Restrictions Give Reliable Results?* | JBES 15(3) 1997 | Against the alternative | abstract |
| 3.5 | Hazell, Herreño, Nakamura & Steinsson, *The Slope of the Phillips Curve* | QJE 137(3) 2022 | **Against (indirect)** | abstract |
