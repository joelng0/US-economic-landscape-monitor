"""Central-bank primary-source RSS — Fed + ECB (feedparser).

Tier-1 retrieval: policy text straight from the bank, unfiltered by media
interpretation. Always included regardless of ranking, never dedup'd or scored —
GDELT says how the world reacted, this says what the bank said.

Feeds are listed in `config/cbank_sources.yaml`. Raw bytes go to `feedparser`
AS-IS; it does its own encoding recovery, so a manual decode is redundant.
Fetch and `_parse_feed` stay separate so the parse is fixture-testable offline.
"""

import calendar
from datetime import datetime, timezone
from pathlib import Path

import feedparser
import requests
import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
FEEDS_PATH = PROJECT_ROOT / "news" / "config" / "cbank_sources.yaml"

HEADERS = {"User-Agent": "NewsPipeline/1.0 (contact-removed)"}
# (connect, read) timeout -- an unset timeout can hang a whole run on one feed.
TIMEOUT = (5, 15)


def load_feeds(path: Path = FEEDS_PATH) -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)["feeds"]


def _to_iso(published_parsed) -> str | None:
    """UTC time.struct_time -> ISO 'YYYY-MM-DDTHH:MM:SSZ', None if unparseable."""
    if not published_parsed:
        return None
    ts = calendar.timegm(published_parsed)  # struct_time is already UTC
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_feed(raw: bytes, bank: str, feed: str, category: str) -> list[dict]:
    """Pure parse: raw RSS bytes + feed metadata -> normalized item dicts of
    {bank, feed, category, title, url, published, summary}.

    Entries missing a title or link are skipped -- there is nothing to reference.
    A missing summary or date is kept as None. Bytes are handed to feedparser
    undecoded on purpose; see DEVLOG 2026-07-22.
    """
    parsed = feedparser.parse(raw)
    items = []
    for entry in parsed.entries:
        title = (entry.get("title") or "").strip()
        url = (entry.get("link") or "").strip()
        if not title or not url:
            continue
        items.append({
            "bank": bank,
            "feed": feed,
            "category": category,
            "title": title,
            "url": url,
            "published": _to_iso(entry.get("published_parsed")),
            "summary": (entry.get("summary") or "").strip() or None,
        })
    return items


def _dedup_and_sort(items: list[dict]) -> list[dict]:
    """Drop cross-feed URL duplicates (a Fed release appears in several feeds),
    keeping the first seen; sort newest-first. Undated items sort last."""
    seen: set[str] = set()
    unique = []
    for item in items:
        if item["url"] in seen:
            continue
        seen.add(item["url"])
        unique.append(item)
    unique.sort(key=lambda i: i["published"] or "", reverse=True)
    return unique


def fetch_cbank_updates(feeds: list[dict] | None = None) -> list[dict]:
    """Live fetch -> deduped, newest-first items across all configured feeds.

    Best-effort per feed: one failure is printed and skipped so the report still
    gets the banks that responded. Smoke-tested only; `_parse_feed` carries the
    fixture tests.
    """
    if feeds is None:
        feeds = load_feeds()

    all_items = []
    for f in feeds:
        try:
            resp = requests.get(f["url"], headers=HEADERS, timeout=TIMEOUT)
            resp.raise_for_status()
            all_items.extend(_parse_feed(resp.content, f["bank"], f["feed"], f["category"]))
        except Exception as exc:  # noqa: BLE001 - one feed's failure must not sink the rest
            print(f"[cbank_rss] feed '{f['bank']}/{f['feed']}' failed "
                  f"({type(exc).__name__}: {exc}) -- skipped")
    return _dedup_and_sort(all_items)


def _live_smoke_test() -> None:
    """Live check against the real feeds. Not run by `__main__`, which runs the
    offline fixture test; call it by hand."""
    from collections import Counter

    items = fetch_cbank_updates()
    print(f"[cbank_rss] {len(items)} primary-source items")
    print("by bank/feed:", dict(Counter((i["bank"], i["feed"]) for i in items)))
    for i in items[:8]:
        print(f"  [{i['published']}] {i['bank']}/{i['category']:<15} {i['title'][:80]}")


if __name__ == "__main__":
    from news.sources.fixtures import (
        CBANK_FED_RSS, CBANK_ECB_RSS, CBANK_EXPECTED_FED, CBANK_EXPECTED_ECB,
    )

    all_passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        global all_passed
        all_passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    # Fed fixture carries a UTF-8 BOM (bozo=True) -- must still parse.
    fed = _parse_feed(CBANK_FED_RSS, "fed", "press_monetary", "monetary_policy")
    _check(fed == CBANK_EXPECTED_FED,
           "Fed feed parses through the BOM to the expected normalized items",
           f"got {fed}")

    ecb = _parse_feed(CBANK_ECB_RSS, "ecb", "press", "press")
    _check(ecb == CBANK_EXPECTED_ECB,
           "ECB feed parses (incl. an entry with no summary -> None)",
           f"got {ecb}")

    # published_parsed -> UTC ISO 'Z' regardless of the feed's source offset.
    _check(fed[0]["published"] == "2026-07-14T18:00:00Z",
           "Fed GMT date -> UTC ISO Z", f"got {fed[0]['published']}")
    _check(ecb[0]["published"] == "2026-07-21T14:00:00Z",
           "ECB +0200 date -> UTC ISO Z (offset applied)", f"got {ecb[0]['published']}")

    # Dedup by URL (same release in two feeds) + newest-first sort.
    dup = _parse_feed(CBANK_FED_RSS, "fed", "press_all", "press")  # re-parse = duplicate URLs
    merged = _dedup_and_sort(fed + dup + ecb)
    _check(len(merged) == len(fed) + len(ecb),
           "cross-feed URL duplicates are dropped", f"got {len(merged)}")
    dates = [m["published"] for m in merged if m["published"]]
    _check(dates == sorted(dates, reverse=True), "merged items are sorted newest-first")

    # An entry missing title/link is skipped, not emitted.
    _check(all(m["title"] and m["url"] for m in merged),
           "no item is emitted without both a title and a url")

    print(f"\n{'ALL PASSED' if all_passed else 'SOME FAILED'}")
    import sys
    sys.exit(0 if all_passed else 1)
