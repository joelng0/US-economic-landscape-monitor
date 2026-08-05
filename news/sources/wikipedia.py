"""Wikipedia Current Events Portal — discovery source for daily/weekly news.

Fetches Portal:Current_events (no date suffix). Wikipedia automatically
transcludes the previous six days plus the current UTC day onto this page,
so a single fetch gives a rolling 7-day window instead of one potentially-
sparse day (event volume on "today" builds through the UTC day, so hitting
it early gets you almost nothing).

Each day's content repeats the same category structure ("Armed conflicts
and attacks", "Politics and elections", etc.), so the parser tracks both
the current date and current category as it walks the page in document
order, and tags every event with the date it was published under.
"""

import re
import requests
from datetime import date, datetime, timezone
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "NewsPipeline/1.0 (contact-removed)"}
API_URL = "https://en.wikipedia.org/w/api.php"

# Anchors Wikipedia generates per day look like "2026_July_9" (via the
# {{Current events}} template — see Template:Current_events docs).
_DATE_ANCHOR_RE = re.compile(r"^(\d{4})_([A-Za-z]+)_(\d{1,2})$")


def _format_title(d: date) -> str:
    """Builds a single dated Current Events page title, e.g.
    'Portal:Current_events/2026 July 9'. Kept for debugging/fetching one
    specific day directly; normal use goes through get_current_events_html().
    """
    return f"Portal:Current_events/{d.strftime('%Y %B')} {d.day}"


def _parse_anchor_date(anchor_id: str) -> date | None:
    m = _DATE_ANCHOR_RE.match(anchor_id)
    if not m:
        return None
    year, month_name, day = m.groups()
    try:
        return datetime.strptime(f"{year} {month_name} {day}", "%Y %B %d").date()
    except ValueError:
        return None


def _fetch_parsed_html(title: str) -> str:
    params = {
        "action": "parse",
        "page": title,
        "format": "json",
        "prop": "text",
        "redirects": 1,  # harmless no-op here; kept in case of unrelated hard redirects
    }
    response = requests.get(API_URL, params=params, headers=HEADERS)
    response.raise_for_status()
    data = response.json()

    if "error" in data:
        raise ValueError(f"Wikipedia API error: {data['error']}")

    return data["parse"]["text"]["*"]


def get_current_events_html() -> str:
    """Fetches the main Current Events portal page, which Wikipedia keeps
    populated with a rolling window of the last 7 UTC days.
    """
    return _fetch_parsed_html("Portal:Current_events")


def get_current_events_html_for_date(target_date: date) -> str:
    """Fetches a single specific day's page directly. Useful for debugging
    or backfilling a date older than the portal's 7-day window, but normal
    runs should use get_current_events_html() instead.
    """
    return _fetch_parsed_html(_format_title(target_date))


def parse_current_events(html: str) -> list[dict]:
    """Extracts (date, category, text, links) events from Current Events
    HTML (works for both the single-day page and the 7-day portal page).

    Sidebar boxes (Ongoing events, Recent deaths, etc.) are laid out
    separately from day-by-day content, but the per-day template leaves an
    unclosed table (documented Wikipedia template quirk), which causes
    lxml's error-recovery to merge trailing sidebar content into the last
    day's container. We remove the sidebar by its own class before parsing
    so this can't happen regardless of where it gets nested.

    Each real day lives in its own div.current-events-main container, with
    the date as its id -- parsing is scoped per-day-container rather than
    one flat document-order walk, so category/date state can't leak across
    day boundaries at all.
    """
    soup = BeautifulSoup(html, "lxml")

    for sidebar in soup.find_all("div", class_="current-events-sidebar"):
        sidebar.decompose()

    events = []
    day_containers = soup.find_all("div", class_="current-events-main")

    for day_div in day_containers:
        current_date = _parse_anchor_date(day_div.get("id", ""))
        current_category = None

        for tag in day_div.find_all(True):
            if tag.name == "p" and tag.find("b"):
                current_category = tag.get_text(strip=True)
            elif tag.name == "ul" and current_category:
                for li in tag.find_all("li", recursive=False):
                    text = li.get_text(" ", strip=True)
                    links = [a.get("href") for a in li.find_all("a") if a.get("href")]
                    events.append({
                        "date": current_date.isoformat() if current_date else None,
                        "category": current_category,
                        "text": text,
                        "links": links,
                    })
    return events


# --- Encyclopedia search (Action API list=search) -------------------------
# A SECOND, distinct Wikipedia job from the Current Events discovery above:
# static background/reference lookup for the stage-3 interpreter agents (see
# CLAUDE.md Tier 3). Point-in-time-safe enough to be a v1 interpreter tool --
# encyclopedic definitions/background don't carry the lookahead risk live web
# search does. Kept here (the source module owns Wikipedia access); the
# interpreter wraps it as a bounded tool in news/interpreters/tools.py.

# The default request timeout; explicit per CLAUDE.md's "always set a timeout"
# gotcha so a single hung call can't stall an interpreter run.
_SEARCH_TIMEOUT = (5, 15)


def _parse_search_json(data: dict, max_chars: int = 500) -> list[dict]:
    """Pure transform: Action-API search JSON -> a list of
    {title, snippet, pageid}. Snippets are HTML-tagged (<span> highlight
    markup) in the raw response; strip tags to plain text. Offline-testable."""
    results = []
    for hit in data.get("query", {}).get("search", []):
        raw_snippet = hit.get("snippet", "") or ""
        snippet = BeautifulSoup(raw_snippet, "html.parser").get_text()
        results.append({
            "title": hit.get("title", ""),
            "snippet": snippet[:max_chars],
            "pageid": hit.get("pageid"),
        })
    return results


def search_encyclopedia(query: str, limit: int = 3) -> list[dict]:
    """Search Wikipedia articles for `query`, returning up to `limit`
    {title, snippet, pageid} background hits. Networked; the pure parsing is
    in _parse_search_json for offline tests."""
    params = {
        "action": "query",
        "list": "search",
        "srsearch": query,
        "srlimit": limit,
        "format": "json",
    }
    response = requests.get(API_URL, params=params, headers=HEADERS, timeout=_SEARCH_TIMEOUT)
    response.raise_for_status()
    data = response.json()
    if "error" in data:
        raise ValueError(f"Wikipedia API error: {data['error']}")
    return _parse_search_json(data)


def _print_live_summary() -> None:
    """Ad hoc live check against real Wikipedia data -- not run by default
    (see __main__ below, which runs the network-independent fixture
    regression test instead). Call this manually when you specifically want
    to eyeball current real-world output, e.g.
    `python -c "from news.sources.wikipedia import _print_live_summary as f; f()"`.
    """
    from collections import Counter

    html = get_current_events_html()
    events = parse_current_events(html)

    date_counts = Counter(e["date"] for e in events)
    print("Events per date:", dict(date_counts))

    cat_counts = Counter(e["category"] for e in events)
    print("Events per category:", dict(cat_counts))

    for e in events[:5]:
        print(f"[{e['date']} | {e['category']}] {e['text'][:100]}")


if __name__ == "__main__":
    from news.sources.fixtures import EXPECTED_EVENTS, FAKE_CURRENT_EVENTS_HTML

    actual_events = parse_current_events(FAKE_CURRENT_EVENTS_HTML)

    print(f"[wikipedia] parsed {len(actual_events)} events from fixture HTML "
          f"(expected {len(EXPECTED_EVENTS)})\n")

    all_passed = True
    for i, expected in enumerate(EXPECTED_EVENTS):
        actual = actual_events[i] if i < len(actual_events) else None
        found = actual == expected
        status = "PASS" if found else "FAIL"
        if not found:
            all_passed = False
        print(f"[{status}] event {i}: {expected['date']} | {expected['category']} | "
              f"{expected['text'][:60]}")
        if not found:
            print(f"         expected: {expected}")
            print(f"         actual:   {actual}")

    if len(actual_events) != len(EXPECTED_EVENTS):
        all_passed = False
        print(f"\n[FAIL] event count mismatch: expected {len(EXPECTED_EVENTS)}, "
              f"got {len(actual_events)}")

    print(f"\n{'ALL PASSED' if all_passed else 'SOME FAILED'}")

