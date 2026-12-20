"""Wikipedia: the Current Events portal (the last 7 days of news, one fetch)
and an encyclopedia search the interpreters use as a tool."""

import re
import requests
from datetime import date, datetime, timezone
from bs4 import BeautifulSoup

from news.sources.contact import HEADERS

API_URL = "https://en.wikipedia.org/w/api.php"

# Wikipedia's per-day anchors look like "2026_July_9".
_DATE_ANCHOR_RE = re.compile(r"^(\d{4})_([A-Za-z]+)_(\d{1,2})$")


def _format_title(d: date) -> str:
    """One day's Current Events page title."""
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
        "redirects": 1,
    }
    response = requests.get(API_URL, params=params, headers=HEADERS)
    response.raise_for_status()
    data = response.json()

    if "error" in data:
        raise ValueError(f"Wikipedia API error: {data['error']}")

    return data["parse"]["text"]["*"]


def get_current_events_html() -> str:
    """The portal page: the last 7 UTC days."""
    return _fetch_parsed_html("Portal:Current_events")


def get_current_events_html_for_date(target_date: date) -> str:
    """One day's page, for dates older than the portal's window."""
    return _fetch_parsed_html(_format_title(target_date))


def parse_current_events(html: str) -> list[dict]:
    """Current Events HTML -> [{date, category, text, links}].

    The sidebar is removed first: an unclosed table in Wikipedia's template
    otherwise merges it into the last day. Each day is parsed in its own
    container so dates and categories cannot leak across days.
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


# --- Encyclopedia search: background lookup, wrapped as a tool in interpreters/tools.py

_SEARCH_TIMEOUT = (5, 15)


def _parse_search_json(data: dict, max_chars: int = 500) -> list[dict]:
    """Search JSON -> [{title, snippet, pageid}], highlight markup stripped."""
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
    """Up to `limit` Wikipedia search hits for `query`."""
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
    """Live check against real Wikipedia; run by hand."""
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

