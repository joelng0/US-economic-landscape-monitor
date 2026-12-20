"""News discovery from GDELT via BigQuery (gkg_partitioned).

Each query is dry-run first to check its cost, then run with a byte cap. Always
filter on _PARTITIONTIME: DATE is not the partition column, so filtering on it
scans the whole table.
"""

import html
import os
import re
import time
from pathlib import Path

import yaml
from dotenv import load_dotenv
from google.api_core import exceptions as gcp_exceptions
from google.auth import exceptions as auth_exceptions
from google.cloud import bigquery

from news.sources.bq_ledger import record_query
# Only what this module uses. Other modules import source_tiers directly, since
# this one runs load_dotenv.
from news.sources.source_tiers import (_normalize_domain, load_source_allowlist,
                                       load_source_weights)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
TAXONOMY_PATH = PROJECT_ROOT / "news" / "config" / "taxonomy.yaml"

GKG_TABLE = "gdelt-bq.gdeltv2.gkg_partitioned"

# Transient failures worth retrying (not the cost-cap error).
RETRYABLE_EXCEPTIONS = (
    gcp_exceptions.GoogleAPICallError,
    gcp_exceptions.RetryError,
    auth_exceptions.RefreshError,
    ConnectionError,
    TimeoutError,
)
MAX_QUERY_RETRIES = 3

load_dotenv(PROJECT_ROOT / ".env")


def load_taxonomy(path: Path = TAXONOMY_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)




def filter_by_credible_sources(
    articles_by_bucket: dict[str, list[dict]],
    allowlist: set[str] | None = None,
) -> dict[str, list[dict]]:
    """Keep only articles from allowlisted sources."""
    if allowlist is None:
        allowlist = load_source_allowlist()
    return {
        bucket: [a for a in articles if _normalize_domain(a.get("source")) in allowlist]
        for bucket, articles in articles_by_bucket.items()
    }


# Theme codes go into the SQL, so anything but A-Z, 0-9 and _ is refused.
_GKG_THEME_CODE = re.compile(r"[A-Z0-9_]+")


def _build_theme_filter(taxonomy: dict) -> tuple[str, dict[str, set[str]]]:
    """One SQL filter over every bucket's themes (one query costs about the same
    as one per bucket), plus a bucket -> themes map."""
    bucket_themes: dict[str, set[str]] = {}
    all_themes: set[str] = set()

    for bucket_name, bucket_def in taxonomy.items():
        themes = set(bucket_def.get("gkg_themes", []))
        bucket_themes[bucket_name] = themes
        all_themes |= themes

    bad = sorted(t for t in all_themes
                 if not isinstance(t, str) or not _GKG_THEME_CODE.fullmatch(t))
    if bad:
        raise ValueError(f"gkg_themes: not a GKG theme code: {bad!r}")

    like_clauses = [f"V2Themes LIKE '%{theme}%'" for theme in sorted(all_themes)]
    where_clause = " OR ".join(like_clauses)

    return where_clause, bucket_themes


def _parse_themes(v2themes: str) -> set[str]:
    """Theme codes from V2Themes ("A,12;B,40;...")."""
    if not v2themes:
        return set()
    themes = set()
    for entry in v2themes.split(";"):
        if not entry:
            continue
        code = entry.split(",", 1)[0]
        if code:
            themes.add(code)
    return themes


_PAGE_TITLE_RE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.DOTALL)


def _parse_page_title(extras: str) -> str | None:
    """The PAGE_TITLE tag from Extras, or None."""
    if not extras:
        return None
    match = _PAGE_TITLE_RE.search(extras)
    if not match:
        return None
    return html.unescape(match.group(1).strip())


def _parse_tone(v2tone: str) -> float | None:
    """Overall document tone (first V2Tone value). Sentiment, not economic
    direction."""
    if not v2tone:
        return None
    try:
        return float(v2tone.split(",", 1)[0])
    except ValueError:
        return None


def _run_query(client: bigquery.Client, sql: str, query_params: list,
                maximum_bytes_billed: int) -> "bigquery.table.RowIterator":
    """Dry run, then the real query, retrying transient failures."""
    dry_run_config = bigquery.QueryJobConfig(
        query_parameters=query_params, dry_run=True, use_query_cache=False,
    )

    last_error = None
    estimated_bytes = None
    for attempt in range(MAX_QUERY_RETRIES):
        try:
            dry_run_job = client.query(sql, job_config=dry_run_config)
            estimated_bytes = dry_run_job.total_bytes_processed
            break
        except RETRYABLE_EXCEPTIONS as exc:
            last_error = exc
            wait = attempt + 1
            print(f"[gdelt] dry run failed ({type(exc).__name__}: {exc}) -- "
                  f"retrying in {wait}s (attempt {attempt + 1}/{MAX_QUERY_RETRIES})...")
            time.sleep(wait)
    else:
        raise RuntimeError(
            f"[gdelt] dry run failed after {MAX_QUERY_RETRIES} attempts: {last_error}"
        )

    print(f"[gdelt] dry run estimate: {estimated_bytes / 1e6:.1f} MB "
          f"(cap: {maximum_bytes_billed / 1e6:.1f} MB)")

    # Abort before submitting a job if the free dry run already exceeds the cap.
    if estimated_bytes > maximum_bytes_billed:
        raise RuntimeError(
            f"[gdelt] aborting: dry run estimate ({estimated_bytes / 1e6:.1f} MB) "
            f"exceeds maximum_bytes_billed ({maximum_bytes_billed / 1e6:.1f} MB). "
            f"Refine the query filters or raise maximum_bytes_billed if this is expected."
        )

    real_config = bigquery.QueryJobConfig(
        query_parameters=query_params,
        maximum_bytes_billed=maximum_bytes_billed,
    )

    last_error = None
    for attempt in range(MAX_QUERY_RETRIES):
        try:
            job = client.query(sql, job_config=real_config)
            rows = job.result()
            # After result(): total_bytes_billed is only set once the job ends.
            record_query(job.total_bytes_billed, bytes_estimated=estimated_bytes)
            return rows
        except RETRYABLE_EXCEPTIONS as exc:
            last_error = exc
            wait = attempt + 1
            print(f"[gdelt] real query failed ({type(exc).__name__}: {exc}) -- "
                  f"retrying in {wait}s (attempt {attempt + 1}/{MAX_QUERY_RETRIES})...")
            time.sleep(wait)
    raise RuntimeError(
        f"[gdelt] real query failed after {MAX_QUERY_RETRIES} attempts: {last_error}"
    )


def fetch_gdelt_articles(
    taxonomy: dict,
    days_back: int = 2,
    maximum_bytes_billed: int = 500_000_000,
    english_only: bool = True,
    credible_only: bool = True,
) -> dict[str, list[dict]]:
    """One query across all buckets. Returns {bucket: [{url, title, source,
    tone, date, matched_themes}]}; an article goes into every bucket whose
    themes it matches. `credible_only` filters after the query."""
    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    if not project:
        raise RuntimeError(
            "GOOGLE_CLOUD_PROJECT is not set -- add it to .env (see comment "
            "there) before querying BigQuery."
        )

    where_clause, bucket_themes = _build_theme_filter(taxonomy)

    language_filter = ""
    if english_only:
        language_filter = "AND (TranslationInfo IS NULL OR TranslationInfo = '')"

    sql = f"""
        SELECT DocumentIdentifier, V2Themes, V2Tone, DATE, SourceCommonName, Extras
        FROM `{GKG_TABLE}`
        WHERE _PARTITIONTIME >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @days_back DAY)
          AND ({where_clause})
          {language_filter}
    """
    query_params = [bigquery.ScalarQueryParameter("days_back", "INT64", days_back)]

    client = bigquery.Client(project=project)
    rows = _run_query(client, sql, query_params, maximum_bytes_billed)

    results: dict[str, list[dict]] = {bucket: [] for bucket in taxonomy}

    for row in rows:
        row_themes = _parse_themes(row.V2Themes)
        if not row_themes:
            continue

        article = {
            "url": row.DocumentIdentifier,
            "title": _parse_page_title(row.Extras),
            "source": row.SourceCommonName,
            "tone": _parse_tone(row.V2Tone),
            "date": str(row.DATE),
            "matched_themes": None,
        }

        for bucket_name, themes in bucket_themes.items():
            matched = row_themes & themes
            if matched:
                results[bucket_name].append({**article, "matched_themes": sorted(matched)})

    if credible_only:
        before = sum(len(v) for v in results.values())
        results = filter_by_credible_sources(results)
        after = sum(len(v) for v in results.values())
        pct = f"{after / before * 100:.1f}%" if before else "n/a"
        print(f"[gdelt] credible-source filter: kept {after}/{before} article-rows ({pct})")

    return results


def _live_smoke_test() -> None:
    """Live check against BigQuery; run by hand."""
    taxonomy = load_taxonomy()
    results = fetch_gdelt_articles(taxonomy, days_back=2, maximum_bytes_billed=1_000_000_000)

    for bucket_name, articles in results.items():
        print(f"\n[{bucket_name}] {len(articles)} articles")
        for article in articles[:3]:
            print(f"  title={article['title']!r} tone={article['tone']} "
                  f"source={article['source']} themes={article['matched_themes']} "
                  f"{article['url']}")


def _run_source_filter_check() -> bool:
    """Offline test of the source filter and source_tiers.yaml."""
    from news.sources.fixtures import (
        NORMALIZE_DOMAIN_CASES, FILTER_FAKE_ALLOWLIST,
        FILTER_FAKE_ARTICLES_BY_BUCKET, EXPECTED_FILTER_KEPT,
    )

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    for source, expected in NORMALIZE_DOMAIN_CASES:
        actual = _normalize_domain(source)
        _check(actual == expected, f"_normalize_domain({source!r}) -> {actual!r}",
               f"expected {expected!r}")

    filtered = filter_by_credible_sources(
        FILTER_FAKE_ARTICLES_BY_BUCKET, allowlist=FILTER_FAKE_ALLOWLIST
    )
    _check(set(filtered) == set(FILTER_FAKE_ARTICLES_BY_BUCKET),
           "all buckets preserved (incl. empty)", f"got {set(filtered)}")
    for bucket, expected_urls in EXPECTED_FILTER_KEPT.items():
        actual_urls = [a["url"] for a in filtered[bucket]]
        _check(actual_urls == expected_urls, f"filter[{bucket}] -> {actual_urls}",
               f"expected {expected_urls}")

    # Real config wiring: allowlist built from source_tiers.yaml's allowlist_tiers.
    real_allow = load_source_allowlist()
    _check("reuters.com" in real_allow, "tier_1 domain present in real allowlist")
    _check("cnbc.com" in real_allow, "tier_2 domain present in real allowlist")
    _check("livemint.com" in real_allow, "tier_3 curated-India domain present")
    _check("shanghainews.net" not in real_allow, "tier_low denylist domain excluded")
    _check("indiatimes.com" not in real_allow, "dropped India portal excluded")

    # Source weights for scoring.py.
    weights, default = load_source_weights()
    _check(weights.get("federalreserve.gov") == 1.0, "tier_primary domain -> weight 1.0")
    _check(weights.get("cnbc.com") == 0.70, "tier_2 domain -> weight 0.70")
    _check(weights.get("shanghainews.net") == 0.20, "tier_low domain still weighted (0.20)")
    _check(weights.get("unlisted-blog.com", default) == default, "unlisted domain -> default_weight")

    print(f"[source filter] {'ALL PASSED' if passed else 'SOME FAILED'}\n")
    return passed


def _run_fetch_integration_check() -> bool:
    """Offline test of fetch_gdelt_articles with BigQuery stubbed out."""
    from news.sources.fixtures import (
        FAKE_THEME_TAXONOMY, FETCH_FAKE_ROWS,
        EXPECTED_FETCH_ATTRIBUTION, EXPECTED_FETCH_DROPPED_URLS,
    )

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    captured: dict = {}

    def _fake_run_query(client, sql, query_params, maximum_bytes_billed):
        captured["sql"] = sql
        captured["max_bytes"] = maximum_bytes_billed
        captured["params"] = query_params
        return FETCH_FAKE_ROWS

    class _FakeClient:
        def __init__(self, **kwargs):
            pass

    real_run_query = globals()["_run_query"]
    real_client = bigquery.Client
    real_project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    globals()["_run_query"] = _fake_run_query
    bigquery.Client = _FakeClient
    os.environ["GOOGLE_CLOUD_PROJECT"] = "test-project"

    try:
        result = fetch_gdelt_articles(
            FAKE_THEME_TAXONOMY, days_back=3,
            maximum_bytes_billed=123_456, english_only=True, credible_only=False,
        )

        def _project(articles):
            return [(a["url"], a["title"], a["matched_themes"]) for a in articles]

        for bucket, expected in EXPECTED_FETCH_ATTRIBUTION.items():
            actual = _project(result.get(bucket, []))
            _check(actual == expected, f"attribution[{bucket}]",
                   f"got {actual}, expected {expected}")

        all_urls = {a["url"] for arts in result.values() for a in arts}
        leaked = EXPECTED_FETCH_DROPPED_URLS & all_urls
        _check(not leaked, "dropped rows absent from all buckets",
               f"leaked {leaked}")

        # english_only=True -> SQL carries the TranslationInfo exclusion.
        _check("TranslationInfo" in captured["sql"],
               "english_only=True includes TranslationInfo filter")
        # Cost cap + days_back are threaded through to _run_query untouched.
        _check(captured["max_bytes"] == 123_456, "maximum_bytes_billed threaded through")
        _check(len(captured["params"]) == 1 and captured["params"][0].value == 3,
               "days_back threaded through as query param")

        # english_only=False -> the filter clause is absent.
        fetch_gdelt_articles(FAKE_THEME_TAXONOMY, days_back=3,
                             maximum_bytes_billed=123_456, english_only=False,
                             credible_only=False)
        _check("TranslationInfo" not in captured["sql"],
               "english_only=False omits TranslationInfo filter")
    finally:
        globals()["_run_query"] = real_run_query
        bigquery.Client = real_client
        if real_project is None:
            os.environ.pop("GOOGLE_CLOUD_PROJECT", None)
        else:
            os.environ["GOOGLE_CLOUD_PROJECT"] = real_project

    print(f"[fetch integration] {'ALL PASSED' if passed else 'SOME FAILED'}\n")
    return passed


if __name__ == "__main__":
    from news.sources.fixtures import (
        PARSE_THEMES_CASES, PARSE_TONE_CASES, PARSE_PAGE_TITLE_CASES,
        FAKE_THEME_TAXONOMY, EXPECTED_WHERE_CLAUSE, EXPECTED_BUCKET_THEMES,
    )

    all_passed = True

    for v2themes, expected in PARSE_THEMES_CASES:
        actual = _parse_themes(v2themes)
        ok = actual == expected
        all_passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] _parse_themes({v2themes!r}) "
              f"-> {actual} (expected {expected})")

    for v2tone, expected in PARSE_TONE_CASES:
        actual = _parse_tone(v2tone)
        ok = actual == expected
        all_passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] _parse_tone({v2tone!r}) "
              f"-> {actual} (expected {expected})")

    for extras, expected in PARSE_PAGE_TITLE_CASES:
        actual = _parse_page_title(extras)
        ok = actual == expected
        all_passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] _parse_page_title({extras!r}) "
              f"-> {actual!r} (expected {expected!r})")

    where_clause, bucket_themes = _build_theme_filter(FAKE_THEME_TAXONOMY)
    ok = where_clause == EXPECTED_WHERE_CLAUSE
    all_passed &= bool(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] _build_theme_filter() where_clause "
          f"-> {where_clause!r}")

    ok = bucket_themes == EXPECTED_BUCKET_THEMES
    all_passed &= bool(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] _build_theme_filter() bucket_themes "
          f"-> {bucket_themes} (expected {EXPECTED_BUCKET_THEMES})")

    # A code that is not a GKG theme code is refused before any SQL is built.
    for bad_code in ("O'BRIEN", "ECON_%", "econ_inflation"):
        try:
            _build_theme_filter({"probe": {"gkg_themes": [bad_code]}})
            ok = False
        except ValueError:
            ok = True
        all_passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] _build_theme_filter() refuses "
              f"{bad_code!r}")

    print()
    all_passed &= bool(_run_source_filter_check())
    all_passed &= bool(_run_fetch_integration_check())

    print(f"{'ALL PASSED' if all_passed else 'SOME FAILED'}")
