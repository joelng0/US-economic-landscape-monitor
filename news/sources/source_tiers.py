"""Source-credibility config: domain normalization + `source_tiers.yaml` loaders.

A leaf, so consumers read the credibility config WITHOUT importing the BigQuery
stack. A SECURITY constraint, not tidiness: importing `gdelt.py` pulls in
google-cloud-bigquery and pandas and runs `load_dotenv` at module scope,
re-exporting every secret into os.environ. `article.py` reaches the PAID stage-3
process, so taking these helpers from `gdelt.py` would break both the
import-surface guard and `client.py`'s credential separation in one line.

STDLIB + yaml only. Keep it that way.

`gdelt.py` and `processing/scoring.py` both import from here, so there is one
definition of each helper and one notion of what a "domain" is.
"""

from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SOURCE_TIERS_PATH = PROJECT_ROOT / "news" / "config" / "source_tiers.yaml"


def _normalize_domain(source: str | None) -> str:
    """Lowercase a domain/SourceCommonName and strip a leading 'www.' prefix.

    A literal-prefix strip, NOT `str.lstrip("www.")` -- lstrip removes any
    leading run of the CHARACTERS {'w', '.'}, turning 'wallstreet.com' into
    'allstreet.com'. Every consumer must reuse this so domain forms agree.
    """
    if not source:
        return ""
    s = source.lower().strip()
    if s.startswith("www."):
        s = s[4:]
    return s


def domain_allowed(host: str | None, allowlist: set[str]) -> bool:
    """True if `host` is an allowlisted domain OR a subdomain of one.

    Exact membership is not enough: GDELT reports a SourceCommonName of
    `cnn.com` while the url is `edition.cnn.com`, so an exact check refuses
    articles that already passed the stage-2 credibility gate.

    The LEADING DOT is what makes the suffix match safe -- `cnn.com.evil.com`
    ends with `.evil.com`, not `.cnn.com`, and `evil-cnn.com` has no dot before
    `cnn`. A bare `endswith(d)` would admit both.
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
    Returns (weights, default_weight): every domain across ALL tiers mapped to
    its tier's `weight`, plus the config's fallback for anything unlisted."""
    cfg = _load_cfg(path)
    weights: dict[str, float] = {}
    for tier in cfg.get("tiers", {}).values():
        w = float(tier.get("weight", cfg.get("default_weight", 0.45)))
        for dom in tier.get("domains", []):
            weights[_normalize_domain(dom)] = w
    return weights, float(cfg.get("default_weight", 0.45))


def load_primary_domains(path: Path = SOURCE_TIERS_PATH) -> set[str]:
    """Normalized domains in `tier_primary` (central-bank/gov). scoring.py's
    has_primary check needs the tier IDENTITY, which the numeric weight cannot
    give -- tier_primary and tier_1 share a weight. Empty set if absent."""
    cfg = _load_cfg(path)
    primary = cfg.get("tiers", {}).get("tier_primary", {}).get("domains", [])
    return {_normalize_domain(d) for d in primary}


def _run_selftest() -> bool:
    """Offline. The two invariants here are both ones a plausible-looking wrong
    answer would hide: a domain form that silently disagrees with every other
    consumer's, and a suffix match that admits an attacker-controlled host."""
    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    # `str.lstrip("www.")` strips CHARACTERS, not the prefix. The classic case
    # is the one that looks like it works everywhere else.
    for raw, want in (("www.cnn.com", "cnn.com"),
                      ("WWW.CNN.COM", "cnn.com"),
                      ("  Reuters.com ", "reuters.com"),
                      ("wallstreet.com", "wallstreet.com"),
                      ("www.www.com", "www.com"),
                      (None, ""), ("", "")):
        got = _normalize_domain(raw)
        _check(got == want, f"_normalize_domain({raw!r}) -> {want!r}", f"got {got!r}")

    allow = {"cnn.com", "ft.com"}
    for host, want, why in (
        ("cnn.com", True, "the domain itself"),
        ("edition.cnn.com", True, "a subdomain -- GDELT reports the bare domain"),
        ("www.cnn.com", True, "the www form normalizes in"),
        ("cnn.com.evil.com", False, "ATTACKER SUFFIX: ends with .evil.com, not .cnn.com"),
        ("evil-cnn.com", False, "no dot before the domain"),
        ("notcnn.com", False, "an unrelated domain"),
        ("", False, "an empty host is never allowed"),
        (None, False, "a missing host is never allowed"),
    ):
        got = domain_allowed(host, allow)
        _check(got is want, f"domain_allowed({host!r}) is {want} -- {why}", f"got {got}")

    # The config must actually load, and the three loaders must agree on form.
    try:
        allowlist = load_source_allowlist()
        weights, default = load_source_weights()
        primary = load_primary_domains()
    except Exception as exc:  # noqa: BLE001 - reported as a failed check
        _check(False, "source_tiers.yaml loads", f"{type(exc).__name__}: {exc}")
        allowlist, weights, default, primary = set(), {}, 0.0, set()

    _check(bool(allowlist), f"the allowlist is non-empty ({len(allowlist)} domains)")
    _check(all(d == _normalize_domain(d) for d in allowlist),
           "every allowlisted domain is already in normalized form")
    _check(all(d == _normalize_domain(d) for d in weights),
           "every weighted domain is already in normalized form")
    _check(0.0 < default <= 1.0, f"default weight is a sane fraction", f"got {default}")
    # tier_primary and tier_1 share a weight, which is exactly why scoring.py
    # needs the tier IDENTITY rather than the number.
    _check(primary <= set(weights),
           "every primary domain also carries a weight")

    print(f"[source_tiers self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    if [a for a in sys.argv[1:] if a != "--self-test"]:
        print("usage: python -m news.sources.source_tiers [--self-test]",
              file=sys.stderr)
        sys.exit(2)
    sys.exit(0 if _run_selftest() else 1)
