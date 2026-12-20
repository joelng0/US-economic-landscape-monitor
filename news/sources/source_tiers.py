"""Domain normalisation and loaders for source_tiers.yaml.

Stdlib + yaml only, for security: `article.py` runs in the paid process, and
getting these from `gdelt.py` would load every secret into it.
"""

from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SOURCE_TIERS_PATH = PROJECT_ROOT / "news" / "config" / "source_tiers.yaml"


def _normalize_domain(source: str | None) -> str:
    """Lowercase and strip a leading 'www.'. Not `str.lstrip("www.")`, which
    strips characters: 'wallstreet.com' -> 'allstreet.com'."""
    if not source:
        return ""
    s = source.lower().strip()
    if s.startswith("www."):
        s = s[4:]
    return s


def domain_allowed(host: str | None, allowlist: set[str]) -> bool:
    """True if `host` is an allowlisted domain or a subdomain of one. Matching
    on '.' + domain keeps out 'cnn.com.evil.com' and 'evil-cnn.com'."""
    h = _normalize_domain(host)
    if not h:
        return False
    return any(h == d or h.endswith("." + d) for d in allowlist)


def _load_cfg(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_source_allowlist(path: Path = SOURCE_TIERS_PATH) -> set[str]:
    """Domains in the tiers listed under `allowlist_tiers`."""
    cfg = _load_cfg(path)
    tiers = cfg.get("tiers", {})
    allowlist: set[str] = set()
    for tier_name in cfg.get("allowlist_tiers", []):
        for dom in tiers.get(tier_name, {}).get("domains", []):
            allowlist.add(_normalize_domain(dom))
    return allowlist


def load_source_weights(path: Path = SOURCE_TIERS_PATH) -> tuple[dict[str, float], float]:
    """(domain -> credibility weight, default weight for unlisted domains)."""
    cfg = _load_cfg(path)
    weights: dict[str, float] = {}
    for tier in cfg.get("tiers", {}).values():
        w = float(tier.get("weight", cfg.get("default_weight", 0.45)))
        for dom in tier.get("domains", []):
            weights[_normalize_domain(dom)] = w
    return weights, float(cfg.get("default_weight", 0.45))


def load_primary_domains(path: Path = SOURCE_TIERS_PATH) -> set[str]:
    """Domains in tier_primary. Needed separately because tier_primary and
    tier_1 share a weight."""
    cfg = _load_cfg(path)
    primary = cfg.get("tiers", {}).get("tier_primary", {}).get("domains", [])
    return {_normalize_domain(d) for d in primary}


def _run_selftest() -> bool:
    """Offline checks of domain normalisation and suffix matching."""
    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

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
