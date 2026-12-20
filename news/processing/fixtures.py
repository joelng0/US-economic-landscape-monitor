"""Hand-built fake articles with known ground truth, for validating dedup.py and
scoring.py before real data.

Article dicts use the real GDELT field shape, with `date` in GKG's
YYYYMMDDHHMMSS format and an optional `title` (exercised by Case 9). Each also
carries an `id`: Case 6 deliberately reuses one `url` across two articles to
test the exact-URL shortcut, so `url` cannot serve as a unique test key.
"""

# The stdlib-only leaf, so this stays importable without the stage-2 stack.
from news.interpreters.paths import SNAPSHOT_VERSION

FAKE_ARTICLES = [
    # --- Case 1: exact duplicate title, different source ---
    {
        "id": "fed_hike_reuters",
        "title": "Fed Raises Rates by 25 Basis Points",
        "url": "https://reuters.com/fed-hike-1",
        "source": "reuters.com",
        "tone": -1.2,
        "date": "20260710090000",
        "matched_themes": ["ECON_CENTRALBANK"],
    },
    {
        "id": "fed_hike_ap",
        "title": "Fed Raises Rates by 25 Basis Points",
        "url": "https://apnews.com/fed-hike-1",
        "source": "apnews.com",
        "tone": -0.8,
        "date": "20260710093000",
        "matched_themes": ["ECON_CENTRALBANK"],
    },

    # --- Case 2: heavily paraphrased, same event, close date ---
    {
        "id": "fed_hike_bloomberg_paraphrase",
        "title": "Federal Reserve Hikes Borrowing Costs a Quarter Point",
        "url": "https://bloomberg.com/fed-hike-paraphrase",
        "source": "bloomberg.com",
        "tone": -1.5,
        "date": "20260710100000",
        "matched_themes": ["ECON_CENTRALBANK"],
    },

    # --- Case 3: same story, different bucket tag/title formatting, close date ---
    {
        "id": "fed_hike_ft_inflation_angle",
        "title": "FOMC Lifts Interest Rates 25bps Amid Inflation Fight",
        "url": "https://ft.com/fomc-inflation-angle",
        "source": "ft.com",
        "tone": -2.0,
        "date": "20260710110000",
        "matched_themes": ["ECON_CENTRALBANK", "ECON_INFLATION"],
    },

    # --- Case 4: same near-identical wording, date far apart -> different event ---
    {
        "id": "fed_hike_march_different_event",
        "title": "Fed Raises Rates by 25 Basis Points",
        "url": "https://reuters.com/fed-hike-march",
        "source": "reuters.com",
        "tone": -1.0,
        "date": "20260315090000",
        "matched_themes": ["ECON_CENTRALBANK"],
    },

    # --- Case 5: same topic, different entity, close in time -> different cluster ---
    {
        "id": "ecb_hike",
        "title": "ECB Raises Rates by 25 Basis Points",
        "url": "https://reuters.com/ecb-hike-1",
        "source": "reuters.com",
        "tone": -1.1,
        "date": "20260710120000",
        "matched_themes": ["ECON_CENTRALBANK"],
    },

    # --- Case 6: identical URL, differently-edited title -> forced same cluster ---
    {
        "id": "fed_pause_v1",
        "title": "Fed signals rate pause amid inflation data",
        "url": "https://cnbc.com/fed-pause-signal",
        "source": "cnbc.com",
        "tone": 0.3,
        "date": "20260710080000",
        "matched_themes": ["ECON_CENTRALBANK"],
    },
    {
        "id": "fed_pause_v2_edited",
        "title": "BREAKING: Federal Reserve Chair Hints At Pause In Tightening Cycle",
        "url": "https://cnbc.com/fed-pause-signal",
        "source": "cnbc.com",
        "tone": 0.1,
        "date": "20260710081500",
        "matched_themes": ["ECON_CENTRALBANK"],
    },

    # --- Case 7: entity-swap outside the ENTITY_ALIASES list (companies) --
    # proves the general NER gate covers entities we never hand-curated,
    # not just central banks.
    {
        "id": "apple_earnings",
        "title": "Apple Reports Record Q2 Earnings",
        "url": "https://reuters.com/apple-earnings",
        "source": "reuters.com",
        "tone": 3.5,
        "date": "20260710130000",
        "matched_themes": ["ECON_EARNINGSREPORT"],
    },
    {
        "id": "samsung_earnings",
        "title": "Samsung Reports Record Q2 Earnings",
        "url": "https://reuters.com/samsung-earnings",
        "source": "reuters.com",
        "tone": 3.2,
        "date": "20260710133000",
        "matched_themes": ["ECON_EARNINGSREPORT"],
    },

    # --- Case 8: unrelated singleton stories ---
    {
        "id": "typhoon",
        "title": "Typhoon Makes Landfall in the Philippines",
        "url": "https://reuters.com/typhoon-philippines",
        "source": "reuters.com",
        "tone": -4.1,
        "date": "20260710060000",
        "matched_themes": ["NATURAL_DISASTER"],
    },
    {
        "id": "football",
        "title": "Local Football Team Wins Championship",
        "url": "https://espn.com/football-championship",
        "source": "espn.com",
        "tone": 5.0,
        "date": "20260710140000",
        "matched_themes": [],
    },
    {
        "id": "sleep_study",
        "title": "New Study Links Sleep Quality to Memory Retention",
        "url": "https://sciencedaily.com/sleep-memory-study",
        "source": "sciencedaily.com",
        "tone": 0.5,
        "date": "20260710070000",
        "matched_themes": [],
    },

    # --- Case 9: missing title (PAGE_TITLE not populated for this row) ---
    # Same URL as fed_hike_reuters (Case 1) -> exact-URL gate must still
    # force the merge even though there's nothing to embed. A second,
    # unrelated title-less row proves two title-less articles never merge
    # with each other via embedding similarity on "".
    {
        "id": "fed_hike_reuters_no_title",
        "title": None,
        "url": "https://reuters.com/fed-hike-1",
        "source": "reuters.com",
        "tone": -1.3,
        "date": "20260710091000",
        "matched_themes": ["ECON_CENTRALBANK"],
    },
    {
        "id": "unrelated_no_title",
        "title": None,
        "url": "https://example.com/unrelated-no-title",
        "source": "example.com",
        "tone": 0.0,
        "date": "20260710091500",
        "matched_themes": [],
    },
]

# Ground truth: sets of article "id"s that should end up in the same
# cluster. Every id not listed in a multi-member set here is expected to be
# its own singleton cluster.
EXPECTED_CLUSTERS = [
    {
        "fed_hike_reuters",
        "fed_hike_ap",
        "fed_hike_bloomberg_paraphrase",
        "fed_hike_ft_inflation_angle",
        "fed_hike_reuters_no_title",
    },
    {"fed_pause_v1", "fed_pause_v2_edited"},
    {"fed_hike_march_different_event"},
    {"ecb_hike"},
    {"apple_earnings"},
    {"samsung_earnings"},
    {"typhoon"},
    {"football"},
    {"sleep_study"},
    {"unrelated_no_title"},
]

# --- join.py fixtures -------------------------------------------------
# Small inputs for join.py's self-test. "monetary_policy" has an exact-URL
# duplicate pair (must collapse to a size-2 cluster) + a singleton;
# "inflation" is a lone singleton; "empty_bucket" exercises the empty case.
# The FRED/market fixtures below carry `bucket`/`buckets` tags matching these
# names to exercise the cross-reference wiring.

JOIN_FAKE_TAXONOMY = {
    "monetary_policy": {"gkg_themes": ["ECON_CENTRALBANK"]},
    "inflation": {"gkg_themes": ["ECON_INFLATION"]},
}

# Shape matches news.run.run_all_buckets()'s output exactly.
JOIN_FAKE_BUCKET_RESULTS = {
    "monetary_policy": {
        "article_count": 3,
        "articles": [
            {"url": "https://reuters.com/fed-hike-1", "title": "Fed Raises Rates by 25 Basis Points",
             "source": "reuters.com", "tone": -1.2, "date": "20260710090000",
             "matched_themes": ["ECON_CENTRALBANK"]},
            {"url": "https://reuters.com/fed-hike-1", "title": "Fed Hikes Rates a Quarter Point",
             "source": "reuters.com", "tone": -1.0, "date": "20260710091500",
             "matched_themes": ["ECON_CENTRALBANK"]},
            {"url": "https://reuters.com/ecb-hike-1", "title": "ECB Raises Rates by 25 Basis Points",
             "source": "reuters.com", "tone": -1.1, "date": "20260710120000",
             "matched_themes": ["ECON_CENTRALBANK"]},
        ],
    },
    "inflation": {
        "article_count": 1,
        "articles": [
            {"url": "https://bloomberg.com/cpi-print", "title": "CPI Rises Less Than Expected",
             "source": "bloomberg.com", "tone": 1.0, "date": "20260710100000",
             "matched_themes": ["ECON_INFLATION"]},
        ],
    },
    "empty_bucket": {
        "article_count": 0,
        "articles": [],  # empty bucket must survive the join with clusters: []
    },
}

# fetch_fred_snapshot() shape. Covers: a single-bucket-tagged entry (-> one
# data_ref), a MULTI-bucket-tagged entry (-> a ref under each tagged bucket, the
# list-`buckets` parity), an "error" entry (must pass through), an untagged
# entry (no `buckets` -> skipped, global-context series), and a scalar
# top-level key the cross-ref scan must skip rather than raise on.
JOIN_FAKE_FRED_SNAPSHOT = {
    "releases": [
        {"id": "CPIAUCSL", "label": "CPI (headline, index)",
         "buckets": ["inflation", "monetary_policy"],
         "transform": "release_stats", "latest_value": 320.5, "latest_date": "2026-06-01",
         "last_updated": "2026-07-10", "units": "Index"},
        {"id": "PAYEMS", "label": "Nonfarm payrolls", "buckets": ["growth_and_labor"],
         "transform": "release_stats", "error": "ValueError: no data"},
    ],
    "rates": [
        {"id": "DGS2", "label": "2Y Treasury yield", "buckets": ["monetary_policy"],
         "transform": "ladder",
         "latest_value": 4.16, "latest_date": "2026-07-18", "last_updated": "2026-07-19"},
    ],
    "conditions": [
        {"id": "NFCI", "label": "Chicago Fed NFCI", "transform": "ladder",
         "latest_value": -0.3, "latest_date": "2026-07-18", "last_updated": "2026-07-19"},
    ],
    "a_scalar_top_level_key": 41.0,
}

# fetch_market_snapshot() shape. Covers: a buckets-tagged entry (-> price_ref),
# an untagged entry (skipped), and an "error" entry (must pass through).
JOIN_FAKE_MARKET_SNAPSHOT = [
    {"ticker": "DX-Y.NYB", "label": "US Dollar Index (DXY)", "asset_class": "fx",
     "buckets": ["monetary_policy"], "latest_value": 104.2, "latest_date": "2026-07-18",
     "changes": {}},
    {"ticker": "^GSPC", "label": "S&P 500", "asset_class": "equity",
     "latest_value": 5500.0, "latest_date": "2026-07-18", "changes": {}},
    {"ticker": "CL=F", "label": "WTI Crude Oil", "asset_class": "commodity",
     "buckets": ["commodities_energy"], "error": "no data returned"},
]


# --- scoring.py fixtures -------------------------------------------------------
# A hand-built annotated-snapshot input exercising the window split and the
# co-occurrence gate:
#   monetary_policy      -- an in-window FOMC statement + a primary-source cluster.
#   inflation            -- an in-window CPI release, a PAYEMS print that is fresh
#                           but outside the event window, and a GDPNow update that
#                           must fire no release event.
#   geopolitical_conflict-- neither a release nor a statement in window.
# The price/rate histories below are no longer read by `scoring.py` -- it emits no
# market-reaction magnitude -- but stay as realistic shape for the other consumers
# of this snapshot.
_SC_DGS2_HIST   = [["2026-07-14", 10.0], ["2026-07-15", 11.0], ["2026-07-16", 12.0],
                   ["2026-07-17", 13.0], ["2026-07-18", 14.0], ["2026-07-21", 15.0],
                   ["2026-07-22", 18.0]]   # diffs end in +3 -> z=3.0
_SC_BE_HIST     = [["2026-07-14", 10.0], ["2026-07-15", 11.0], ["2026-07-16", 12.0],
                   ["2026-07-17", 13.0], ["2026-07-18", 14.0], ["2026-07-21", 15.0],
                   ["2026-07-22", 15.3]]   # diffs end in +0.3 -> z=0.3 (no surprise)
_SC_DXY_HIST    = [["2026-07-14", 100.0], ["2026-07-15", 101.0], ["2026-07-16", 102.0],
                   ["2026-07-17", 103.0], ["2026-07-18", 104.0], ["2026-07-21", 105.0],
                   ["2026-07-22", 106.5]]  # ret jump -> z~1.4 (counts toward breadth)
_SC_CL_HIST     = [["2026-07-14", 100.0], ["2026-07-15", 101.0], ["2026-07-16", 102.0],
                   ["2026-07-17", 103.0], ["2026-07-18", 104.0], ["2026-07-21", 105.0],
                   ["2026-07-22", 107.06]] # ret jump -> z~2.0 (big, unscheduled)

SCORING_FAKE_WEIGHTS = ({"reuters.com": 1.0, "livemint.com": 0.55,
                         "federalreserve.gov": 1.0}, 0.45)
SCORING_FAKE_PRIMARY = {"federalreserve.gov"}


def _sc_article(source, tone=0.0):
    return {"url": f"https://{source}/x", "title": f"story from {source}",
            "source": source, "tone": tone, "date": "20260722120000", "matched_themes": None}


SCORING_FAKE_SNAPSHOT = {
    # Stamped like a real snapshot, because that is what this fixture claims
    # to be. Without it every consumer that honours the version gate has to
    # be given a bypass, and a bypass is how the gate stops meaning anything.
    "snapshot_version": SNAPSHOT_VERSION,
    "as_of": "2026-07-22T12:00:00Z",
    # Three windows, deliberately DIFFERENT values so a regression that collapses
    # them back into one cannot pass. `days_back` is gone, not aliased.
    "news_window_days": 7,
    "freshness_window_days": 7,
    "event_window_days": 3,
    "data": {
        "rates": [
            {"id": "DGS2", "label": "2Y Treasury yield", "buckets": ["monetary_policy"],
             "transform": "ladder", "history": _SC_DGS2_HIST, "latest_value": 18.0,
             "latest_date": "2026-07-22", "last_updated": "2026-07-22 15:00:00-05"},
        ],
        "releases": [
            {"id": "CPIAUCSL", "label": "CPI (headline, index)",
             "buckets": ["inflation", "monetary_policy"], "transform": "release_stats",
             "latest_value": 320.0, "latest_date": "2026-06-01",
             "last_updated": "2026-07-21 08:00:00-05"},  # as_of - 1d: inside BOTH windows
            # THE WINDOW-SPLIT CASE. Landed as_of - 5d: inside the 7-day freshness
            # window, outside the 3-day event window. Must be fresh: True with NO
            # co-occurring release event. Under the old single window this row
            # was impossible to express, which is exactly how the defect hid.
            {"id": "PAYEMS", "label": "Nonfarm payrolls",
             "buckets": ["inflation"], "transform": "release_stats",
             "latest_value": 159_400.0, "latest_date": "2026-06-01",
             "last_updated": "2026-07-17 08:30:00-05"},
        ],
        "expectations": [
            {"id": "T10YIE", "label": "10Y breakeven inflation",
             "buckets": ["inflation", "monetary_policy"], "transform": "ladder",
             "history": _SC_BE_HIST, "latest_value": 15.3, "latest_date": "2026-07-22",
             "last_updated": "2026-07-22 15:00:00-05"},
            # A nowcast: release_stats MATH but NOT a discrete scheduled release,
            # and freshly updated (in-window). Must NOT fire a co-occurring event
            # -- it lives in `expectations`, not `releases`. (GDPNOW-shaped.)
            {"id": "GDPNOW", "label": "Atlanta Fed GDPNow (nowcast)",
             "buckets": ["inflation"], "transform": "release_stats",
             "latest_value": 2.8, "latest_date": "2026-07-21",
             "last_updated": "2026-07-21 10:00:00-05"},
        ],
    },
    "price": [
        {"ticker": "DX-Y.NYB", "label": "US Dollar Index", "asset_class": "fx",
         "buckets": ["monetary_policy", "trade_policy"], "history": _SC_DXY_HIST,
         "latest_value": 106.5, "latest_date": "2026-07-22"},
        {"ticker": "CL=F", "label": "WTI Crude Oil", "asset_class": "commodity",
         "buckets": ["commodities_energy", "geopolitical_conflict"], "history": _SC_CL_HIST,
         "latest_value": 107.06, "latest_date": "2026-07-22"},
    ],
    "buckets": {
        "monetary_policy": {
            "article_count": 6,
            "data_refs": [{"group": "rates", "id": "DGS2"},
                          {"group": "releases", "id": "CPIAUCSL"},
                          {"group": "expectations", "id": "T10YIE"}],
            "price_refs": ["DX-Y.NYB"],
            "clusters": [
                # C (tier_3 singleton) placed FIRST in input to prove re-sorting.
                {"size": 1, "articles": [_sc_article("livemint.com", tone=5.0)]},
                # A: primary-source present -> must surface first.
                {"size": 2, "articles": [_sc_article("federalreserve.gov"),
                                         _sc_article("reuters.com")]},
                # B: wire-tier, larger, but no primary.
                {"size": 3, "articles": [_sc_article("reuters.com"),
                                         _sc_article("reuters.com", tone=-9.0),
                                         _sc_article("reuters.com")]},
            ],
        },
        "inflation": {
            "article_count": 1,
            "data_refs": [{"group": "releases", "id": "CPIAUCSL"},
                          {"group": "releases", "id": "PAYEMS"},       # fresh but not co-occurring
                          {"group": "expectations", "id": "T10YIE"},
                          {"group": "expectations", "id": "GDPNOW"}],  # nowcast: must NOT fire an event
            "price_refs": [],
            "clusters": [{"size": 1, "articles": [_sc_article("reuters.com")]}],
        },
        "geopolitical_conflict": {
            "article_count": 1,
            "data_refs": [],
            "price_refs": ["CL=F"],
            "clusters": [{"size": 1, "articles": [_sc_article("reuters.com")]}],
        },
    },
    "central_bank": [
        {"bank": "fed", "feed": "press_monetary", "category": "monetary_policy",
         "title": "Federal Reserve issues FOMC statement", "url": "https://federalreserve.gov/a",
         "published": "2026-07-21T18:00:00Z", "summary": None},
    ],
    "errors": {"fred": None, "market": None, "gdelt": None, "central_bank": None},
}
