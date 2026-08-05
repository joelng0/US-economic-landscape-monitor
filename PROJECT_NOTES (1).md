# Macro News Tracker — Project Notes

## What this project is

An agentic macroeconomic tracker that produces on-demand reports (run manually, not continuously polling) summarizing macro data, news, and market reaction. Built in the style of a buy-side desk morning note: top-line summary, data releases with context, policy/central bank tracking, geopolitics filtered by economic relevance, cross-asset reaction, and a forward watchlist.

**Design principle**: run only when triggered, to conserve compute/tokens. No background polling.

## Environment

- Windows, PowerShell, VS Code
- Single existing project repo/venv (no `src/` layout — flat, domain-organized folders)
- Activate venv: `.venv\Scripts\Activate.ps1`
- Run modules from project root: `python -m news.run` (not by right-clicking files, to keep package imports resolving correctly)

## Repo structure

```
project_root/
├── .venv/
├── .env
├── .gitignore
├── requirements.txt
├── news/                       # this portion — news analysis/discovery
│   ├── __init__.py
│   ├── config/
│   │   └── taxonomy.yaml       # topic buckets -> keywords (GDELT theme codes later)
│   ├── sources/
│   │   ├── __init__.py
│   │   ├── gdelt.py            # primary discovery source
│   │   └── wikipedia.py        # two roles: current-events discovery + encyclopedia lookup
│   ├── processing/
│   │   ├── __init__.py
│   │   ├── dedup.py            # clustering near-duplicate articles (not yet built)
│   │   └── scoring.py          # importance ranking (not yet built)
│   └── run.py                  # entry point, loops taxonomy buckets through sources
├── agent/                      # existing agent orchestration work (separate, earlier project)
└── data/
    ├── runs/                   # timestamped output JSON per run
    └── cache/                  # cached raw API responses, used during dev to avoid re-hitting APIs
```

## Overall architecture (target state)

1. **Orchestrator agent** — decides what matters today based on calendar + rolling "theme state" (not yet built)
2. **Retrieval layer** (this is the current focus) — dumb, parallel pulls: news discovery, FRED/economic data, market data (yfinance)
3. **Interpreter sub-agents** — LLM calls that explain *why* a data point / event matters (not yet built)
4. **Synthesis/editor agent** — combines sub-agent outputs into final report (not yet built)
5. **Persistent theme-state** — rolling memory of "active stories" so reports build narrative over time instead of resetting daily (not yet built)

Currently working on: **step 2, specifically the news discovery/retrieval layer.**

## Data sources chosen and why

| Source | Role | Status |
|---|---|---|
| GDELT DOC 2.0 API | Primary news discovery — free, no key, theme-tagged, tone-scored | Built, working, but rate-limit sensitive (see below) |
| Wikipedia Current Events Portal | Cross-check discovery layer — human-curated, categorized | **Built and validated against live data.** Fetches rolling 7-day portal page; parser correctly scopes per-day and strips sidebar contamination (see lessons below). |
| Wikipedia Action API (`action=parse` / `list=search`) | Background/context lookup for interpreter agents later (NOT discovery) | Built (`search_wikipedia`), working |
| FRED API (`fredapi`) | Hard macro data | Chosen, not yet built in `news/` (lives separately from this module) |
| yfinance | Market/cross-asset reaction data | Chosen, not yet built in `news/` |
| Central bank RSS (Fed/ECB) | Primary-source policy text, always included regardless of ranking | Not yet built |

Explicitly decided **against** for now: commercial news APIs (NewsAPI etc. — free tiers too restrictive), headless browser scraping (fragile, unnecessary given GDELT), generic wire RSS as discovery (GDELT already ingests these).

## Key technical lessons learned (don't re-discover these)

**GDELT rate limiting:**
- Hard limit ~1 request per 5 seconds per IP. Bursts (e.g. rapid interactive testing) trigger a 429.
- The block is IP-level and can outlast the trigger (~15-30 min observed elsewhere) — once blocked, stop sending requests entirely and wait; retrying faster makes it worse.
- Always set a `User-Agent` header — bare Python `requests` traffic without one has been reported to cause spurious 429s even at low volume.
- Use `sourcelang:english` as a query operator (not a post-filter) to get English-only results — this works fine on the free/only tier, there's no paid tier distinction for the DOC API.
- Mitigations implemented: retry loop respecting `Retry-After` header, disk caching (`data/cache/`) so iterative development doesn't repeatedly hit the live API.
- Consider swapping to the `gdeltdoc` Python wrapper package (cleaner `Filters` object, returns pandas DataFrame) once past raw-request prototyping.
- **Network-level failures need explicit handling, distinct from 429.** Original code only checked `response.status_code == 429`; it had no `timeout=` set on `requests.get()` and no handling for connection-level exceptions at all, so a `ConnectTimeout`/`ReadTimeout` would crash the whole call (and, once inside `run.py`'s loop, would've killed the rest of the taxonomy buckets too).
- **`ReadTimeout` right after a successful call is likely a *soft* rate-limit**, not an unrelated network blip — some APIs/proxies throttle by holding the connection open rather than returning a clean `429`. Current code (`query_gdelt()` in `gdelt.py`) now has separate `except` branches for `ConnectTimeout`, `ReadTimeout`, generic `ConnectionError`, and a catch-all `RequestException`, each tagged in its print output (`[connect_timeout]`, `[read_timeout]`, etc.) so failures are diagnosable instead of lumped together. `ReadTimeout` backs off harder (exponential: 5/10/20s) than a plain connection error (linear), and the function tracks `last_failure_reason` so the final "still failing" message says *why*.
- Explicit `timeout=(5, 15)` (connect, read) now set on every request — previously unset, meaning a hang could block far longer than intended before failing.
- **Status as of last session: fix just applied, not yet re-validated** — the IP was likely still inside GDELT's 15-30 min penalty window when this was written. Next chat should re-run `query_gdelt()` fresh, expecting it may still legitimately fail once more if not enough time has passed, then confirm a clean success once the window clears.

**Wikipedia API quirks:**
- Two different Wikipedia tools serve two different purposes — don't conflate them:
  - `action=query&list=search` → encyclopedia search (static, topic-based, same answer regardless of date). Use for **interpreter agent background lookups** later.
  - Current Events Portal → date-indexed, categorized daily events. Use for **discovery**.
- Current Events subpages are titled like `Portal:Current_events/2026_July_9` — full month name, no zero-padding on day, joined with underscores as a single subpage title.
- The old RESTBase endpoint (`/api/rest_v1/page/html/...`) is finicky with subpage slashes (needs percent-encoding, caused a 400). Switched to the classic **Action API** (`action=parse`, `prop=text`, title passed as a query param) instead — avoids path-encoding issues entirely since `requests` handles query param encoding automatically.
- `Portal:Current_events/Today` is a live redirect Wikipedia maintains to the actual current-date page — use this as the default-to-today mechanism (with `redirects=1` param) rather than computing today's date string yourself, to avoid UTC/local timezone edge cases near midnight.
- The Current Events HTML is structured (category headers + bullet lists), not plain prose — must parse with BeautifulSoup to preserve category grouping and extract linked entities, not use a plain-text extraction mode.
- **`Portal:Current_events/Today` is a *soft* redirect (template-based), not a MediaWiki `#REDIRECT`.** The API's `redirects=1` param only resolves hard redirects — it silently does nothing for `/Today`, so fetching it returns a near-empty redirect-notice page, not real content. Fixed by never fetching `/Today` at all.
- **Better fix than a per-day fetch: `Portal:Current_events` (no date suffix) auto-transcludes the last 7 UTC days onto one page.** One fetch gives a rolling week instead of one page that may be sparse (event volume builds through the UTC day, so hitting "today" early returns very little — confirmed live: today had 8 events vs. 30-60 on prior days).
- **Real day-by-day content lives in `div.current-events-main` containers, each with the date as its `id`** (format: `2026_July_9`). Parsing should be scoped *per this container*, not as one flat document-order walk — this also solves the nested-sub-bullet question for free (walking each day's subtree with `find_all(True)` naturally descends into nested `<ul>`s under a "larger event" `<li>`, extracting them as separate correctly-tagged events; `recursive=False` on the immediate `<ul>` prevents double-counting).
- **Bug found and fixed: sidebar content (e.g. an "Ongoing events" box, observed as FIFA World Cup fixtures) can bleed into the oldest day's data.** Root cause, confirmed via live HTML inspection: the per-day `{{Current events header}}` template leaves a table unclosed (documented Wikipedia template quirk), so `lxml`'s error-recovery merges trailing sidebar content into whichever day-container was still "open" — the last (oldest) one in the 7-day window. Symptom was a wildly inflated event count on the oldest date (750 vs. ~30-60 normal) concentrated almost entirely in "Sports"/"Arts and culture". Fix: `soup.find_all("div", class_="current-events-sidebar")` + `.decompose()` before parsing, removing the sidebar by its actual class rather than guessing at category names to exclude (which would've silently dropped legitimate same-category stories from real days too).
- **Wikipedia's category vocabulary for this page is fixed and documented** (from editor guidelines): Armed conflicts and attacks, Arts and culture, Business and economy, Disasters and accidents, Health and environment, International relations, Law and crime, Politics and elections, Science and technology, Sports. Worth mapping `taxonomy.yaml` buckets onto these directly for the Wikipedia cross-check signal, rather than free-text keyword matching.

## Current file states

- `news/sources/gdelt.py` — `query_gdelt()` has retry/backoff on 429, `User-Agent` header, `sourcelang:english` filter, explicit `timeout=(5,15)`, and now distinct handling for `ConnectTimeout`/`ReadTimeout`/`ConnectionError`/other request errors (each tagged separately in output, `ReadTimeout` treated as likely soft-rate-limit with harder backoff). **Fix applied but not yet re-validated live** — was mid-testing against a suspected 15-30 min GDELT penalty window when this session ended. Next session: re-run and confirm a clean success once enough time has passed since the last 429/ReadTimeout.
- `news/sources/wikipedia.py` — contains `search_wikipedia()` (encyclopedia search, working) and `get_current_events_html()` + `parse_current_events()` (discovery). **Discovery side now built, debugged, and validated against live data.** Fetches the 7-day `Portal:Current_events` page; parser scopes per-day via `div.current-events-main` and strips the sidebar via `div.current-events-sidebar` before parsing (see lessons above for the bug this fixes). Confirmed clean output: event counts per date consistent across all 7 days (16-57 range), no anomalous spikes, categories match Wikipedia's documented vocabulary.
- `news/config/taxonomy.yaml` — not yet created. Plan: 4-5 starter buckets (monetary_policy, inflation, geopolitical_conflict, trade_policy), each with a keyword list, expand later. New consideration: map buckets onto Wikipedia's fixed 10-category vocabulary (see lessons above) where they naturally overlap, so the Wikipedia cross-check signal in `scoring.py` can match on category directly rather than only free-text keywords.
- `news/run.py` — not yet built. Plan: loop over taxonomy buckets, call `query_gdelt()` per bucket, print/save results. This is the "dumb end-to-end loop" milestone — no clustering/scoring yet.
- `news/processing/dedup.py`, `scoring.py` — not started. Plan is to build/tune these against small hand-built fake datasets (known ground truth) rather than live noisy API data.

## Immediate next steps, in priority order

1. ~~Run `get_current_events_html()` for today, print the raw HTML, and verify/fix `parse_current_events()` against real structure~~ — **DONE.** Validated against live data; sidebar-bleed bug found and fixed (see lessons above).
2. **Re-validate `gdelt.py`'s new error handling against live data** — fix was applied but not yet confirmed working end-to-end (session ended mid-wait for GDELT's rate-limit penalty window to clear). Quick check: re-run the `if __name__ == "__main__":` block and confirm a clean article list comes back with no exceptions.
3. Build `taxonomy.yaml` with starter buckets (monetary_policy, inflation, geopolitical_conflict, trade_policy) — consider aligning bucket names/tags with Wikipedia's fixed category vocabulary where they overlap.
4. Build `run.py` — the dumb end-to-end loop across all taxonomy buckets through `query_gdelt()` (and optionally `get_current_events_html()`/`parse_current_events()` as a cross-check pull). Save raw output to `data/runs/` as JSON. **Important:** loop must include a deliberate `time.sleep(MIN_SECONDS_BETWEEN_REQUESTS)` (constant already defined in `gdelt.py`, = 5s) between every GDELT call — proactive throttling, not just reactive 429 handling, since a tight loop over 4-5 buckets will otherwise near-guarantee tripping the rate limit.
5. Once 2-3 clean runs are saved, build `dedup.py` against a small hand-crafted fake-duplicate dataset first (known right answer), then validate against real saved run data.
6. Build `scoring.py` (weighted: cluster size, tone, source diversity, taxonomy priority, Wikipedia cross-check boolean) — again test against fake data first.
7. Add full-text retrieval (`trafilatura` → `newspaper3k` → `readability-lxml` fallback chain) for top-ranked stories only.
8. Add central bank RSS as an always-included source (independent of ranking).
9. Only after the retrieval/processing layer is solid: move to orchestrator/interpreter/editor agent layer (separate phase, not started).

## How to resume in a new chat

Paste this file's contents (or upload it) and say: *"Continuing this project — see attached notes for architecture and status. I want to work on [specific next step from the list above]."* That's enough context to pick up exactly where this left off without re-explaining the architecture.
