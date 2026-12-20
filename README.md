# US Economic Landscape Monitor

**A weekly, AI-assisted read of the US economy that can be audited.** Every
Friday it places 67 economic measures against explicit benchmarks (the Fed's 2%
inflation target, published estimates of the neutral interest rate, definitional
thresholds), has eleven AI "desks" write structured judgments that must cite
those numbers, and records every judgment with its date, so what was claimed and
when is a matter of record.

**The central idea: news measures how loud a story is, not how important it
is.** Markets treat *surprise* as importance, because only the unexpected moves
prices. For understanding the economy that is the wrong test. Here importance
means **level, persistence and breadth**: where a measure sits against its
benchmark, how long it has been there, and how much of the economy shares it.

![The weekly summary page: a plain-language headline, then one tile per theme](docs/images/Summary.png)

**[See the full example page (edition of 11 December 2026) →](https://joelng0.github.io/US-economic-landscape-monitor/examples/summary-2026-12-11.html)**

## What it does

Each weekly run produces a one-page summary in three layers: *this week* (a
plain-language headline and one tile per theme), *why* (each desk's reasoning
and the numbers it cites) and *check this* (automated warnings about the
judgments themselves).

- **Measures levels, not just changes.** Every measure gets a benchmark, or a
  stated reason it cannot have one. Nearly half decline to place themselves:
  a nominal bond yield, for example, has no fixed "normal" level.
- **Eleven economic questions, three tiers.** Eight base desks (growth, labour,
  inflation, expectations, policy stance, financial conditions, trade
  restriction, fiscal stance) read the evidence independently. Two derived desks
  (supply versus demand, the gap between surveys and hard data) read the base
  desks' conclusions. One synthesis desk restates the whole picture and may add
  no claim of its own.
- **Abstains openly.** "Too thin to tell" and "the evidence conflicts" are
  first-class answers rather than failures.
- **Keeps a permanent record.** Each read is stored with its evidence and date
  in an append-only database, so changes from week to week can be audited.

## How it works

```mermaid
flowchart LR
    A["Retrieve<br/>FRED, market prices,<br/>Fed and ECB releases,<br/>published estimates, news"] --> B["Measure<br/>levels against<br/>benchmarks"]
    B --> C["Interpret<br/>11 AI desks<br/>(the only paid step)"]
    C --> D[("Record<br/>dated, append-only")]
    C --> E["Summary page"]
    D --> E
```

1. **Retrieve.** Pulls five kinds of evidence: official data (FRED), market
   prices, central-bank releases, other institutions' published model output
   (Fed nowcasts, estimates of the neutral rate, recession probabilities) and
   news (GDELT, via BigQuery). They are trusted in that order: hard data most,
   news least.
2. **Measure.** Places each measure against its benchmark and describes it in a
   fixed vocabulary ("above target", "not distinguishable from zero"), so this
   week's word means the same as last week's. Routes the evidence to the
   economic questions it answers.
3. **Interpret.** Each desk runs two passes. A cheap research pass gathers
   evidence: it may open articles and look up history, from a fixed list of
   allowed sources only. A judgment pass then writes a structured read. Spending
   is capped in code, per desk and per run.
4. **Record and render.** Judgments go into the permanent record, and the
   summary page is generated from the judgments plus the record.

## Technical highlights

**Agent design**
- **Two passes per desk.** A cheap model (Claude Haiku) researches with tools;
  a stronger model (DeepSeek V4 Pro) writes the judgment as structured output
  and has no tools at all.
- **Three tiers, run in order.** Eight base desks work independently, so no
  desk can anchor on another's conclusion. Two desks then read the base desks'
  conclusions, and a synthesis restates the picture without adding claims.
- **Typed outputs.** Each desk's answer is validated against a schema generated
  for its theme (Pydantic AI), so a judgment that skips a required citation is
  rejected, not trusted.
- **Spending caps per tier**, enforced on the token counts the providers
  report, so the synthesis, which runs last, can never be starved by the desks
  before it.

**News processing**
- About 150,000 news rows a week from GDELT are cut to around 5% by a list of
  credible sources.
- Coverage of the same event is grouped into one story. Headlines are embedded
  with a sentence-transformer model (`all-MiniLM-L12-v2`), and merges are
  blocked when the named entities disagree (spaCy's transformer NER), so "Fed
  raises rates" and "ECB raises rates" stay apart.
- **The clustering method was chosen on hand-verified labels**: 200 articles
  checked by hand into 122 stories, confirmed on a second labelled set and
  scored with the adjusted Rand index. Model weights are pinned so the clusters
  cannot drift silently.

## Design decisions

These are the choices that shape the project, with the reasoning for each. The
full history is in [`DEVLOG.md`](DEVLOG.md).

- **Every judgment must cite a number, on the axis it judges.** AI models have
  memorised years of economic data and theory. Without this rule, "tariffs are
  inflationary" arrives from textbook theory wearing a citation. Requiring a
  supplied number that actually measures the thing being judged is the one
  check that bites.
- **The desks never see last week's read.** If they did, each week would anchor
  on the last, and a gradual shift in the economy would never show up as a
  change. Whether a read is "unchanged" is worked out afterwards, by comparing
  against the record.
- **Read, don't forecast.** Every structured field describes the supplied
  evidence. A recession *probability* is a forecast, so the project reports a
  published model's number as a fact about that model and never forms its own.
- **Hard data outweighs news and prices.** Combining sources only helps when
  their errors are independent. News coverage and market reactions are driven
  by the same events, read through the same lens, so they do not confirm each
  other the way they appear to.
- **Use published tools; build almost nothing.** Where an institution publishes
  a nowcast, a neutral-rate estimate or a breadth index, the project consumes
  and credits it rather than fitting its own. A home-made model would need
  freezing to stay comparable week to week, and would be less trustworthy.

## Testing the judgments

There is no answer key for "good economic judgment", so the checks test
honesty and stability instead of accuracy:

- **Check A (free, every run)** verifies each judgment's citations against the
  evidence actually supplied and flags numbers that appear nowhere in it, as
  well as forecast language and overclaiming.
- **Check B (paid, occasional)** re-runs one desk on the same evidence to measure
  how much its answers vary. The judgment model agreed with itself on 92% of
  categorical fields across 15 repeats, so any change smaller than that is
  noise, not a finding.
- **A placebo check** tests whether thin evidence gets filled in from the
  model's memory, which no instruction can prevent.

## Security

The AI desks read text from the open web, which could contain instructions
aimed at the model (prompt injection). An injected instruction only does real
damage if the agent can also reach private data and send data out. Reading web
text is the job, so the design removes the other two, in code rather than in
the prompt:

- **Nothing private to steal.** The paid AI step can read only the two model
  keys, never the data-source credentials, and anything shaped like a secret is
  scrubbed from logs and saved output.
- **No way to send data out.** The model chooses an article by its number in a
  list built before it ran; it never supplies a URL. The one exception, an
  encyclopedia search whose query text does leave the process, is named and
  asserted in code rather than hidden. The summary page loads nothing from the
  internet, checked on every page: a remote image would leak data the moment a
  person opened the report.
- **Tools are fixed in code.** Every tool and every parameter is on an
  allowlist checked at startup, spending caps live in code, and the model that
  writes the judgment has no tools at all.
- **Web text is cleaned and fenced before a model sees it.** Hidden characters
  are stripped before scanning (a zero-width space inside "ignore" defeats a
  scan that runs first). Two detectors look for instruction-like wording and
  for hidden-character smuggling. The text is wrapped in a randomly named
  boundary that marks it as data, including model notes that relay it.
- **Suspicious text is flagged, never silently removed.** A cleaned page would
  look identical to a clean one. A flagged tool result marks that week's read as
  quarantined in the record.
- **The article fetcher refuses by default:** https only, public addresses only
  (never the local network), every redirect re-checked against the
  credible-source list, and size and time caps.

Known gaps are documented rather than hidden. One is DNS rebinding, deferred
because every redirect is allowlisted. Another is the encyclopedia query above.
And no injection flag has yet fired on a live run, so those paths are verified
by tests only.

## How it was built

I designed this project and directed its implementation using
[Claude Code](https://claude.com/claude-code). I made the decisions in three
areas: **the economics** (what to measure and against which benchmarks), **the
agent architecture** (how the AI desks are tiered, what they may do, how
spending is capped) and **the evaluation** (how judgments are checked, and how
the news-clustering method was chosen against hand-verified data). Claude Code
wrote most of the code. Every decision and the evidence behind it is recorded
in [`DEVLOG.md`](DEVLOG.md).

## Running it

Requires Python 3.12 on Windows (PowerShell). Other platforms are untested.

```powershell
python -m venv agent.venv
agent.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Try it for free first.** Every stage has an offline self-test that needs no
API keys, no network and no money:

```powershell
python -m news.run --self-test
python -m news.interpreters.run --self-test
python -m news.record --self-test
python -m news.render --self-test
```

**A full weekly run** needs API keys. Copy `.env.example` to `.env` and fill it
in; the file explains where each key comes from. Then:

```powershell
gcloud auth application-default login                # Google BigQuery, for news
python -m news.run                                   # 1. Retrieve + Measure (free, ~20 min)
python -m news.interpreters.run                      # 2. Interpret (PAID, ~13 min; asks to confirm)
python -m news.interpreters.evaluate_interpret       # 3. Check A (free)
python -m news.record backup                         # 4. Back up the record,
python -m news.record ingest data\runs\run_<timestamp>_interpretations.json  #    then add this run
python -m news.render                                # 5. Write the summary page
```

Step 2 is the only one that costs money. It shows the plan and waits for
confirmation; a typical run uses 320,000 to 400,000 tokens against a hard cap
of 480,000. News retrieval uses BigQuery's free tier, and a run uses about 1–2%
of the monthly allowance.

## Status and limits

- **Seven weekly editions recorded** (August to December 2026), with all eleven
  desks producing a read each time.
- **US economy only.** International data on FRED is often stale, so global
  coverage needs other sources.
- **Judgments cannot be scored against a right answer**, which is why the
  design aims at auditability rather than accuracy. The real test is the first
  turning point in the economy: whether the record shows the shift at the time,
  with the evidence cited.
- **Evaluation is limited by the model's memory.** Testing judgment on past
  data mostly measures what the model remembers, so only editions after its
  training cutoff count.


## Documentation

| File | What it is |
|---|---|
| [`DEVLOG.md`](DEVLOG.md) | Append-only history of every decision and finding |
| [`CLAUDE.md`](CLAUDE.md), [`.claude/rules/`](.claude/rules/) | The standing instructions used to direct Claude Code |
