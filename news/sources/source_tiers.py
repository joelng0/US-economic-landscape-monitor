"""Source-credibility config: domain normalization + `source_tiers.yaml` loaders.

Extracted from `gdelt.py` (2026-07-31) so consumers can read the credibility
config WITHOUT importing the BigQuery stack. This is a security constraint, not
tidiness: `import news.sources.gdelt` pulls in google-cloud-bigquery AND pandas,
and runs `load_dotenv` at module scope -- which re-exports the whole `.env`
(including FRED_API_KEY) into os.environ.

`news/sources/article.py` is imported by `interpreters/tools.py`, which runs in
the PAID stage-3 process. Importing these helpers from `gdelt.py` there would
break BOTH phase-1 properties in one line: the import-surface guard in
`interpreters/run.py --self-test`, and the credential separation in `client.py`.

So this module is STDLIB + yaml only. Keep it that way.

`gdelt.py` and `processing/scoring.py` re-export/import from here, so there is
exactly one definition of each helper and one notion of what a "domain" is.
"""

from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SOURCE_TIERS_PATH = PROJECT_ROOT / "news" / "config" / "source_tiers.yaml"


def _normalize_domain(source: str | None) -> str:
    """Lowercase a domain/SourceCommonName and strip a leading 'www.' prefix.

    A literal-prefix strip, NOT str.lstrip("www.") -- lstrip removes any leading
    run of the *characters* {'w', '.'}, so 'wallstreet.com' would wrongly become
    'allstreet.com'. Every consumer of source_tiers.yaml must reuse this helper
    so their domain forms agree.
    """
    if not source:
        return ""
    s = source.lower().strip()
    if s.startswith("www."):
        s = s[4:]
    return s


def domain_allowed(host: str | None, allowlist: set[str]) -> bool:
    """True if `host` is an allowlisted domain OR a subdomain of one.

    Exact-set membership is not enough, and a live measurement proved it
    (2026-07-31): GDELT reports a SourceCommonName of `cnn.com` while the article
    url is `edition.cnn.com`, so an exact check refused legitimate articles from
    outlets that had already passed the stage-2 credibility gate. Same for
    `asia.nikkei.com` vs `nikkei.com`.

    Suffix match written the SAFE way -- `host == d or host.endswith("." + d)`.
    The leading dot is what makes it safe: `cnn.com.evil.com` ends with
    `.evil.com`, not `.cnn.com`, and `evil-cnn.com` has no dot before `cnn`.
    A bare `endswith(d)` would admit both.
    """
    h = _normalize_domain(host)
    if not h:
        return False
    return any(h == d or h.endswith("." + d) for d in allowlist)


def _load_cfg(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_source_allowlist(path: Path = SOURCE_TIERS_PATH) -> set[str]:
    """Allowlist = union of domains across the tiers named in `allowlist_tiers`
    (tier_low excluded), normalized via _normalize_domain.
    """
    cfg = _load_cfg(path)
    tiers = cfg.get("tiers", {})
    allowlist: set[str] = set()
    for tier_name in cfg.get("allowlist_tiers", []):
        for dom in tiers.get(tier_name, {}).get("domains", []):
            allowlist.add(_normalize_domain(dom))
    return allowlist


def load_source_weights(path: Path = SOURCE_TIERS_PATH) -> tuple[dict[str, float], float]:
    """Domain -> tier credibility weight, for scoring.py's cluster triage.
    Returns (weights, default_weight): every domain across ALL tiers (incl.
    tier_low and tier_primary) mapped to its tier's `weight`, plus the config's
    `default_weight` fallback for any domain not listed. tier_primary
    (central-bank/gov) carries the top weight -- the primary-source-origin signal.
    """
    cfg = _load_cfg(path)
    weights: dict[str, float] = {}
    for tier in cfg.get("tiers", {}).values():
        w = float(tier.get("weight", cfg.get("default_weight", 0.45)))
        for dom in tier.get("domains", []):
            weights[_normalize_domain(dom)] = w
    return weights, float(cfg.get("default_weight", 0.45))


def load_primary_domains(path: Path = SOURCE_TIERS_PATH) -> set[str]:
    """Normalized domain set for the `tier_primary` tier (central-bank/gov).
    scoring.py's has_primary check needs the tier *identity*, which the numeric
    weight can't give (tier_primary and tier_1 both weight 1.0). Empty set if
    the tier is absent.
    """
    cfg = _load_cfg(path)
    primary = cfg.get("tiers", {}).get("tier_primary", {}).get("domains", [])
    return {_normalize_domain(d) for d in primary}
