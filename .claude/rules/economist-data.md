---
paths:
  - "news/sources/fred.py"
  - "news/config/**"
  - "news/processing/scoring.py"
  - "news/processing/join.py"
---

# Product 1 — economic data mechanics

Loads when touching the data layer or config. The governing *philosophy*
(economist, not market participant) stays in root `CLAUDE.md`. All items below
were measured or sourced on 2026-08-03 — see `DEVLOG.md`.

- **Revisions are huge for PAYEMS/GDPC1 and negligible for CPI/UNRATE.** Since
  2024: 26 of 30 payroll months revised >50k, largest **1,246k**, with the 2024
  months each cut 570-756k; GDP quarters revised up to **+368bn**. CPI's largest
  was 0.2 index points. So a vintage layer is NOT an all-or-nothing decision —
  scope it to payrolls/GDP (and the JOLTS family) first. Every series in
  `fred_series.yaml` has ALFRED vintages; coverage is not the constraint.
- **Vintage COUNT is not revision risk.** `DGS2` shows 5,081 vintages — ~one per
  business day, because daily series get a new vintage when data is *appended*,
  not revised. Reading that as "heavily revised" sends the work the wrong way.
- **Seasonal-adjustment factors are re-estimated annually**, so past values move
  even when the underlying collection didn't. Compounds with vintages.
- **The present is never observed.** GDP lands ~1 month after the quarter and is
  revised twice; payrolls a week; CPI two weeks. "What is the economy doing now"
  is always an inference — the formal name is **nowcasting**, and it is a solved
  literature with public reference implementations. `GDPNOW` is one.
- **Mixed frequency = a ragged edge.** Weekly (`ICSA`/`WEI`/`NFCI`), monthly,
  and quarterly (`GDPC1`/ECI/SLOOS) series in one snapshot under one `as_of`
  need an explicit alignment decision. Deciding it implicitly yields a snapshot
  nobody can reason about.
- **The controlled vocabulary is a ONE-WAY DOOR.** Once a word maps to a z-band,
  changing the mapping breaks comparability across history — which is the only
  reason to have one. Fix it before the first real run, not after.
- **Diffusion indices need a FROZEN component set.** Change the components and
  the index stops being comparable over time. Version it.
- **The z-score surprise proxy is SECOND-BEST.** The literature standard is
  high-frequency identification (30-minute windows around FOMC on rate futures);
  daily close-to-close cannot isolate an announcement. For *scheduled releases*
  the better measure is **nowcast-surprise** — actual minus GDPNow or the
  Cleveland Fed's daily CPI/PCE nowcast — which needs no price reaction at all.
- **FRED's OECD-mirrored international series are stale** while still listed
  active (euro-area HICP ends 2023, China CPI 2025). Check `observation_end` on
  anything international; source global data from the ECB and national
  statistics offices directly.
- **Verify every FRED series id before wiring it.** Ids get renamed and
  discontinued. `SAHMREALTIME`/`SAHMCURRENT` already exist — do not reimplement
  the Sahm rule. `T10Y3M` and `USREC` are both single series, so the
  Estrella-Mishkin recession probit needs no data assembly.
