"""
news/sources/fixtures.py — hand-built fake Wikipedia Current Events Portal
HTML with known ground truth, used to validate parse_current_events() in
wikipedia.py without depending on live network access. Same convention as
news/processing/fixtures.py: test against small hand-built data with a
known right answer first, per CLAUDE.md's process convention.

Deliberately reproduces the real structural quirks documented in
wikipedia.py's parse_current_events() docstring:
  - div.current-events-sidebar content that must never leak into results.
  - An unclosed <table> inside a day container (the real per-day template
    quirk) that can cause lxml's error-recovery to merge trailing content
    into the wrong place -- this fixture exercises exactly that case.
  - Multiple div.current-events-main day containers, each with its own
    category/date scope, to prove state doesn't leak across day boundaries.
"""

FAKE_CURRENT_EVENTS_HTML = """
<div class="current-events-sidebar">
<table><tr><td>
<p><b>Ongoing events</b></p>
<ul><li>Sidebar content that must never appear in parsed output.</li></ul>
</table>
</div>

<div class="current-events-main" id="2026_July_9">
<p><b>Armed conflicts and attacks</b></p>
<ul>
<li>Fake conflict event with a <a href="/wiki/Fake_Place">link</a> to a place.</li>
<li>Fake conflict event two, no links.</li>
</ul>
<p><b>Business and economy</b></p>
<ul>
<li>The <a href="/wiki/Federal_Reserve">Federal Reserve</a> announces a fake rate decision.</li>
</ul>
</div>

<div class="current-events-main" id="2026_July_10">
<table><tr><td>unclosed table simulating the real per-day template quirk
<p><b>Politics and elections</b></p>
<ul>
<li>Fake election event with <a href="/wiki/Fake_Country">two</a> <a href="/wiki/Fake_Candidate">links</a>.</li>
</ul>
</div>
"""

# Ground truth: exact (date, category, text, links) tuples expected from
# parse_current_events(FAKE_CURRENT_EVENTS_HTML), in order. Verified against
# actual parser output before being locked in here -- not asserted blind.
EXPECTED_EVENTS = [
    {
        "date": "2026-07-09",
        "category": "Armed conflicts and attacks",
        "text": "Fake conflict event with a link to a place.",
        "links": ["/wiki/Fake_Place"],
    },
    {
        "date": "2026-07-09",
        "category": "Armed conflicts and attacks",
        "text": "Fake conflict event two, no links.",
        "links": [],
    },
    {
        "date": "2026-07-09",
        "category": "Business and economy",
        "text": "The Federal Reserve announces a fake rate decision.",
        "links": ["/wiki/Federal_Reserve"],
    },
    {
        "date": "2026-07-10",
        "category": "Politics and elections",
        "text": "Fake election event with two links .",
        "links": ["/wiki/Fake_Country", "/wiki/Fake_Candidate"],
    },
]

# --- GDELT BigQuery module fixtures (news/sources/gdelt.py) ---
# Ground truth verified against actual function output before being locked
# in here -- not asserted blind, same convention as the Wikipedia fixtures
# above. Only covers the pure, network-independent parsing/query-building
# functions -- the real BigQuery round-trip has no offline equivalent and
# stays a manual live smoke test (see gdelt.py's __main__).

# (input V2Themes string, expected parsed theme set)
PARSE_THEMES_CASES = [
    ("ECON_INFLATION,123;ECON_CENTRALBANK,456;",
     {"ECON_INFLATION", "ECON_CENTRALBANK"}),
    ("", set()),
    ("MARITIME,5;", {"MARITIME"}),
]

# (input V2Tone string, expected parsed tone float or None)
PARSE_TONE_CASES = [
    ("-2.1,3.4,5.5,8.9,1.2,0.0,120", -2.1),
    ("", None),
    ("abc,1,2", None),
]

# (input Extras string, expected parsed title or None). See gdelt.py's
# _parse_page_title docstring for the field's guarantees; PAGE_TITLE
# coverage on real rows: DEVLOG.md 2026-07-16. Includes an HTML-entity case
# (real rows carry unescaped entities like &#x2013;) and a no-tag case
# (field coverage isn't guaranteed universal).
PARSE_PAGE_TITLE_CASES = [
    ("<PAGE_TITLE>Fed Raises Rates by 25bps</PAGE_TITLE>", "Fed Raises Rates by 25bps"),
    ("<PAGE_TITLE>Downstream Risks &#x2013; Example</PAGE_TITLE>", "Downstream Risks – Example"),
    ("<PAGE_LINKS>foo</PAGE_LINKS>", None),
    ("", None),
]

# Small fake taxonomy exercising theme overlap across buckets (THEME_TWO is
# shared by both), used to validate _build_theme_filter()'s dedup + bucket
# attribution map.
FAKE_THEME_TAXONOMY = {
    "bucket_a": {"gkg_themes": ["THEME_ONE", "THEME_TWO"]},
    "bucket_b": {"gkg_themes": ["THEME_TWO", "THEME_THREE"]},
}

EXPECTED_WHERE_CLAUSE = (
    "V2Themes LIKE '%THEME_ONE%' OR V2Themes LIKE '%THEME_THREE%' "
    "OR V2Themes LIKE '%THEME_TWO%'"
)

EXPECTED_BUCKET_THEMES = {
    "bucket_a": {"THEME_ONE", "THEME_TWO"},
    "bucket_b": {"THEME_TWO", "THEME_THREE"},
}

# --- fetch_gdelt_articles() integration fixtures (news/sources/gdelt.py) ---
# The pure parse/query-build helpers above are unit-tested individually; these
# exercise the assembly logic *around* them -- the per-row attribution loop
# that unit tests never touch, because it only runs after a live BigQuery
# round-trip. gdelt.py's __main__ stubs _run_query (so no query fires) and
# feeds these fake rows through the real fetch_gdelt_articles() with
# FAKE_THEME_TAXONOMY above (bucket_a={THEME_ONE,THEME_TWO},
# bucket_b={THEME_TWO,THEME_THREE}).
#
# Fake rows are plain attribute bags matching the columns fetch reads off a
# BigQuery Row: DocumentIdentifier, V2Themes, V2Tone, DATE, SourceCommonName,
# Extras. Each row targets one behavior of the attribution loop:
#   r1  single-bucket match (THEME_ONE -> bucket_a only)
#   r2  shared-theme match (THEME_TWO -> BOTH buckets, same URL duplicated)
#   r3  single-bucket match (THEME_THREE -> bucket_b only)
#   r4  themes present but matching no bucket -> dropped everywhere
#   r5  no themes at all -> dropped by the `if not row_themes` guard
#   r6  substring-collision (THEME_ONE_EXTENDED): the SQL LIKE '%THEME_ONE%'
#       *would* return this row, but exact set-intersection drops it -- this
#       is the untested safety net that keeps the over-broad SQL correct
#   r7  multi-theme, multi-bucket, and NO PAGE_TITLE -> title None must
#       survive, and per-bucket matched_themes must differ (bucket_a sees
#       only THEME_TWO; bucket_b sees THEME_THREE+THEME_TWO)
from types import SimpleNamespace as _Row

FETCH_FAKE_ROWS = [
    _Row(DocumentIdentifier="https://ex.com/r1", V2Themes="THEME_ONE,10;",
         V2Tone="-1.5,2,3,4,5,6,7", DATE=20260710090000, SourceCommonName="reuters.com",
         Extras="<PAGE_TITLE>Row One</PAGE_TITLE>"),
    _Row(DocumentIdentifier="https://ex.com/r2", V2Themes="THEME_TWO,5;",
         V2Tone="0.4,2,3,4,5,6,7", DATE=20260710093000, SourceCommonName="apnews.com",
         Extras="<PAGE_TITLE>Row Two</PAGE_TITLE>"),
    _Row(DocumentIdentifier="https://ex.com/r3", V2Themes="THEME_THREE,7;",
         V2Tone="1.1,2,3,4,5,6,7", DATE=20260710100000, SourceCommonName="ft.com",
         Extras="<PAGE_TITLE>Row Three</PAGE_TITLE>"),
    _Row(DocumentIdentifier="https://ex.com/r4", V2Themes="UNRELATED_THEME,1;",
         V2Tone="0.0,2,3,4,5,6,7", DATE=20260710110000, SourceCommonName="cnbc.com",
         Extras="<PAGE_TITLE>Row Four</PAGE_TITLE>"),
    _Row(DocumentIdentifier="https://ex.com/r5", V2Themes="",
         V2Tone="0.0,2,3,4,5,6,7", DATE=20260710120000, SourceCommonName="bbc.com",
         Extras="<PAGE_TITLE>Row Five</PAGE_TITLE>"),
    _Row(DocumentIdentifier="https://ex.com/r6", V2Themes="THEME_ONE_EXTENDED,2;",
         V2Tone="0.0,2,3,4,5,6,7", DATE=20260710130000, SourceCommonName="bloomberg.com",
         Extras="<PAGE_TITLE>Row Six</PAGE_TITLE>"),
    _Row(DocumentIdentifier="https://ex.com/r7", V2Themes="THEME_TWO,3;THEME_THREE,4;",
         V2Tone="", DATE=20260710140000, SourceCommonName="wsj.com",
         Extras="<PAGE_LINKS>no-title-here</PAGE_LINKS>"),
]

# Expected per-bucket attribution as (url, title, matched_themes) tuples in
# the order fetch appends them (row order). matched_themes is the sorted list
# fetch stores. Dropped rows (r4/r5/r6) appear in neither bucket.
EXPECTED_FETCH_ATTRIBUTION = {
    "bucket_a": [
        ("https://ex.com/r1", "Row One", ["THEME_ONE"]),
        ("https://ex.com/r2", "Row Two", ["THEME_TWO"]),
        ("https://ex.com/r7", None, ["THEME_TWO"]),
    ],
    "bucket_b": [
        ("https://ex.com/r2", "Row Two", ["THEME_TWO"]),
        ("https://ex.com/r3", "Row Three", ["THEME_THREE"]),
        ("https://ex.com/r7", None, ["THEME_THREE", "THEME_TWO"]),
    ],
}

# URLs that must never appear in any bucket (dropped by the attribution loop).
EXPECTED_FETCH_DROPPED_URLS = {
    "https://ex.com/r4", "https://ex.com/r5", "https://ex.com/r6",
}

# --- source-filter fixtures (news/sources/gdelt.py) ---
# For _normalize_domain + filter_by_credible_sources. Ground truth verified
# against actual output before locking in, same convention as above.

# (input SourceCommonName, expected normalized domain). The 'wallstreet.com'
# and 'wwwtest.com' cases are the point: they prove _normalize_domain strips a
# literal 'www.' PREFIX, not the characters {w,.} -- str.lstrip('www.') would
# wrongly turn 'wallstreet.com' into 'allstreet.com' (leading 'w' stripped).
NORMALIZE_DOMAIN_CASES = [
    ("Reuters.com", "reuters.com"),
    ("www.cnbc.com", "cnbc.com"),
    ("WWW.FT.COM", "ft.com"),
    ("wallstreet.com", "wallstreet.com"),   # lstrip('www.') trap -> NOT 'allstreet.com'
    ("wwwtest.com", "wwwtest.com"),         # no dot after www -> not a prefix, unchanged
    (None, ""),
    ("", ""),
]

# Small allowlist + per-bucket articles for filter_by_credible_sources. Covers:
# tier keep, www./uppercase normalization keep, content-farm drop, unlisted
# (lstrip-trap) drop, None-source drop, and empty-bucket survival.
FILTER_FAKE_ALLOWLIST = {"reuters.com", "cnbc.com", "livemint.com"}

FILTER_FAKE_ARTICLES_BY_BUCKET = {
    "bucket_a": [
        {"url": "u1", "source": "reuters.com",        "title": "keep tier-1"},
        {"url": "u2", "source": "WWW.CNBC.COM",       "title": "keep after normalize"},
        {"url": "u3", "source": "middleeaststar.com", "title": "drop content farm"},
        {"url": "u4", "source": "wallstreet.com",     "title": "drop unlisted (lstrip trap)"},
    ],
    "bucket_b": [
        {"url": "u5", "source": None,          "title": "drop None source"},
        {"url": "u6", "source": "livemint.com", "title": "keep tier-3"},
    ],
    "empty_bucket": [],
}

# Expected surviving URLs per bucket, in order.
EXPECTED_FILTER_KEPT = {
    "bucket_a": ["u1", "u2"],
    "bucket_b": ["u6"],
    "empty_bucket": [],
}


# --- market.py horizon-ladder fixtures (news/sources/market.py) ---
# Hand-built close series with deliberately sparse, dated points so each
# horizon's as-of base is unambiguous (the last point at/before the target
# date). Latest = 2025-07-04 @ 125.0. Ground truth computed by hand:
#   1d  base 2025-07-03 (124)  -> +1  / +0.8065%
#   1w  base 2025-06-27 (122)  -> +3  / +2.4590%   (07-04 minus 7d = 06-27)
#   1m  base 2025-06-01 (110)  -> +15 / +13.6364%  (07-04 minus 30d = 06-04,
#                                                    as-of falls back to 06-01)
#   ytd base 2024-12-31 (100)  -> +25 / +25%       (last close of prior year)
#   1y  base 2024-07-04 (90)   -> +35 / +38.8889%  (07-04 minus 365d)
MARKET_LADDER_SERIES = [
    ("2024-07-04", 90.0),
    ("2024-12-31", 100.0),
    ("2025-01-02", 101.0),
    ("2025-06-01", 110.0),
    ("2025-06-20", 120.0),
    ("2025-06-27", 122.0),
    ("2025-07-03", 124.0),
    ("2025-07-04", 125.0),
]

EXPECTED_HORIZON_LADDER = {
    "latest_value": 125.0,
    "latest_date": "2025-07-04",
    "changes": {
        "1d":  {"from_date": "2025-07-03", "abs": 1.0,  "pct": 100.0 / 124},
        "1w":  {"from_date": "2025-06-27", "abs": 3.0,  "pct": 300.0 / 122},
        "1m":  {"from_date": "2025-06-01", "abs": 15.0, "pct": 1500.0 / 110},
        "ytd": {"from_date": "2024-12-31", "abs": 25.0, "pct": 25.0},
        "1y":  {"from_date": "2024-07-04", "abs": 35.0, "pct": 3500.0 / 90},
    },
}

# (target date, expected [as_of_date_or_None, value_or_None]) against the
# series above -- exercises exact hit, gap fallback, before-start, after-end.
AS_OF_CASES = [
    ("2025-07-04", ["2025-07-04", 125.0]),   # exact latest
    ("2025-07-01", ["2025-06-27", 122.0]),   # gap -> falls back to prior point
    ("2024-07-04", ["2024-07-04", 90.0]),    # exact earliest
    ("2024-01-01", [None, None]),            # before the series starts
    ("2030-01-01", ["2025-07-04", 125.0]),   # after the series ends -> latest
]

# --- compute_move_zscore fixtures (news/sources/market.py) ---
# kind="diff": daily diffs are [+1,+1,+1,+1,+1,+2]. The prior 5 moves are all
# 1.0 -> EWMA vol = 1.0 (every squared move is 1); today's move = 2.0 -> z=2.0.
# (6 moves means len(prior)=5 == MIN_MOVES_FOR_EWMA, so the EWMA path is used.)
MOVE_ZSCORE_DIFF_SERIES = [
    ["2026-07-01", 10.0], ["2026-07-02", 11.0], ["2026-07-03", 12.0],
    ["2026-07-04", 13.0], ["2026-07-05", 14.0], ["2026-07-06", 15.0],
    ["2026-07-07", 17.0],
]
EXPECTED_MOVE_ZSCORE_DIFF = {"move": 2.0, "sigma": 1.0, "z": 2.0, "n": 5}

# A flat series -> no movement, no abnormality: sigma=0, today=0 -> z=0.0.
MOVE_ZSCORE_FLAT_SERIES = [["2026-07-01", 5.0], ["2026-07-02", 5.0],
                          ["2026-07-03", 5.0], ["2026-07-04", 5.0]]

# Too short to estimate vol (one move, no prior) -> z=None.
MOVE_ZSCORE_SHORT_SERIES = [["2026-07-01", 100.0], ["2026-07-02", 110.0]]


# --- fred.py release-stats fixtures (news/sources/fred.py) ---
# Hand-built monthly release series (first-of-month observations). Latest =
# 2025-06-01 @ 318.0. Ground truth:
#   prior  = 2025-05-01 (315)  -> MoM +3 / +0.9524%
#   yoy    = 2024-06-01 (309)  -> +9  / +2.9126%  (2025-06-01 minus 365d lands
#                                                  on 2024-06-02, as-of -> 06-01)
RELEASE_STATS_SERIES = [
    ("2024-06-01", 309.0),
    ("2024-12-01", 312.0),
    ("2025-05-01", 315.0),
    ("2025-06-01", 318.0),
]

EXPECTED_RELEASE_STATS = {
    "latest_value": 318.0,
    "latest_date": "2025-06-01",
    "prior_value": 315.0,
    "change": {"abs": 3.0, "pct": 300.0 / 315},
    "yoy": {"from_date": "2024-06-01", "abs": 9.0, "pct": 900.0 / 309},
}


# --- cbank_rss.py fixtures -----------------------------------------------------
# Hand-built RSS mirroring the real Fed + ECB feeds, with the two documented
# quirks exercised: the Fed fixture is encoded utf-8-SIG (a real UTF-8 BOM,
# which sets feedparser bozo=True), and the ECB fixture has one entry with NO
# <description> (summary -> None) plus a +0200 offset that must convert to UTC.
# HTML entities (&#39;) are included so entity-decoding is covered too.

_CBANK_FED_XML = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
<title>FRB: Press Release - Monetary Policy</title>
<link>https://www.federalreserve.gov/</link>
<description>Recent monetary policy press releases</description>
<item>
<title>Minutes of the Board&#39;s discount rate meetings on June 8 and June 17, 2026</title>
<link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20260714a.htm</link>
<pubDate>Tue, 14 Jul 2026 18:00:00 GMT</pubDate>
<description>Minutes of the Board&#39;s discount rate meetings on June 8 and June 17, 2026</description>
<guid>https://www.federalreserve.gov/newsevents/pressreleases/monetary20260714a.htm</guid>
</item>
<item>
<title>Federal Reserve issues FOMC statement</title>
<link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20260617a.htm</link>
<pubDate>Wed, 17 Jun 2026 18:00:00 GMT</pubDate>
<description>The Federal Open Market Committee decided to maintain the target range for the federal funds rate.</description>
<guid>https://www.federalreserve.gov/newsevents/pressreleases/monetary20260617a.htm</guid>
</item>
</channel></rss>
"""

# utf-8-sig prepends the real BOM -> mirrors the live Fed feed (bozo=True).
CBANK_FED_RSS = _CBANK_FED_XML.encode("utf-8-sig")

CBANK_EXPECTED_FED = [
    {"bank": "fed", "feed": "press_monetary", "category": "monetary_policy",
     "title": "Minutes of the Board's discount rate meetings on June 8 and June 17, 2026",
     "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260714a.htm",
     "published": "2026-07-14T18:00:00Z",
     "summary": "Minutes of the Board's discount rate meetings on June 8 and June 17, 2026"},
    {"bank": "fed", "feed": "press_monetary", "category": "monetary_policy",
     "title": "Federal Reserve issues FOMC statement",
     "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260617a.htm",
     "published": "2026-06-17T18:00:00Z",
     "summary": "The Federal Open Market Committee decided to maintain the target range for the federal funds rate."},
]

_CBANK_ECB_XML = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>
<title>ECB - European Central Bank</title>
<link>https://www.ecb.europa.eu/</link>
<description>Latest releases</description>
<item>
<title>ECB appoints Boris Kisselevsky as Director General Secretariat</title>
<link>https://www.ecb.europa.eu//press/pr/date/2026/html/ecb.pr260721_1~8c6ba4c5fb.en.html</link>
<pubDate>Tue, 21 Jul 2026 16:00:00 +0200</pubDate>
</item>
<item>
<title>Monetary policy decisions</title>
<link>https://www.ecb.europa.eu//press/pr/date/2026/html/ecb.mp260710~abcdef.en.html</link>
<pubDate>Thu, 10 Jul 2026 13:45:00 +0200</pubDate>
<description>The Governing Council decided to keep the three key ECB interest rates unchanged.</description>
</item>
</channel></rss>
"""

CBANK_ECB_RSS = _CBANK_ECB_XML.encode("utf-8")

CBANK_EXPECTED_ECB = [
    {"bank": "ecb", "feed": "press", "category": "press",
     "title": "ECB appoints Boris Kisselevsky as Director General Secretariat",
     "url": "https://www.ecb.europa.eu//press/pr/date/2026/html/ecb.pr260721_1~8c6ba4c5fb.en.html",
     "published": "2026-07-21T14:00:00Z",  # 16:00 +0200 -> 14:00 UTC
     "summary": None},                      # no <description> in this entry
    {"bank": "ecb", "feed": "press", "category": "press",
     "title": "Monetary policy decisions",
     "url": "https://www.ecb.europa.eu//press/pr/date/2026/html/ecb.mp260710~abcdef.en.html",
     "published": "2026-07-10T11:45:00Z",  # 13:45 +0200 -> 11:45 UTC
     "summary": "The Governing Council decided to keep the three key ECB interest rates unchanged."},
]
