"""Secret scrubbing for any string about to be printed or persisted.

A STDLIB-ONLY LEAF, deliberately: every stage may import it, so it must drag no
dependency and read no credential of its own. It only hides values that are
already in the environment.

WHY THIS IS NOT IN `interpreters/client.py`. That module holds the two model
keys and owns `redact` for them -- loader and scrubber in one place, because
splitting them once silently blinded redaction. But stage 2 needs scrubbing too
(`fred.py` puts `FRED_API_KEY` in a query string, so `requests` embeds it in
every connection and timeout exception), and importing `client.py` into stage 2
would copy both model keys into the process that fetches untrusted web content
-- the exact separation `source_tiers.py` exists to keep. So the generic
env-name scan lives here and `client.redact` delegates to it, keeping its own
authoritative KNOWN_SECRET_VALUES loop beside its loader. One implementation,
both rules intact.

The scan is by NAME, not by value: anything named like a credential is hidden
wherever it appears. That over-redacts a variable holding a non-secret and
named like one, which is the right way for this to fail.
"""

import os

# A value shorter than this is too likely to occur by chance in ordinary text;
# blanking it would corrupt the message without hiding anything worth hiding.
MIN_SECRET_LEN = 8

SECRET_NAME_TOKENS = ("KEY", "TOKEN", "SECRET", "PASSWORD")

PLACEHOLDER = "[REDACTED]"


def env_secret_values() -> list[str]:
    """Every environment value whose NAME looks like a credential's, longest
    first so a key that contains another key is replaced whole."""
    values = [v for n, v in os.environ.items()
              if v and len(v) >= MIN_SECRET_LEN
              and any(tok in n.upper() for tok in SECRET_NAME_TOKENS)]
    return sorted(set(values), key=len, reverse=True)


def redact(text: str, max_len: int = 500) -> str:
    """Hide every environment secret in `text`, then bound its length.

    Truncation comes LAST: cutting first could leave a partial key visible, and
    a partial key is still a disclosure.
    """
    out = str(text)
    for value in env_secret_values():
        out = out.replace(value, PLACEHOLDER)
    if len(out) > max_len:
        out = out[:max_len] + "...(truncated)"
    return out


def _run_selftest() -> bool:
    passed = True

    def _check(ok: bool, label: str) -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}")

    saved = {k: os.environ.get(k) for k in
             ("SELFTEST_API_KEY", "SELFTEST_PLAIN", "SELFTEST_SHORT_KEY")}
    os.environ["SELFTEST_API_KEY"] = "abcd1234efgh5678"
    os.environ["SELFTEST_PLAIN"] = "not-a-credential-value"
    os.environ["SELFTEST_SHORT_KEY"] = "abc"
    try:
        msg = ("ConnectionError: Max retries exceeded with url: "
               "/fred/series/release?series_id=X&api_key=abcd1234efgh5678&file_type=json")
        out = redact(msg)
        _check("abcd1234efgh5678" not in out, "a secret-named value is removed")
        _check(PLACEHOLDER in out, "the placeholder marks where it was")
        _check("series_id=X" in out, "the rest of the message survives")
        _check("not-a-credential-value" in redact("x not-a-credential-value y"),
               "a value whose name is not secret-ish is left alone")
        _check(redact("abc abc") == "abc abc",
               f"a value under {MIN_SECRET_LEN} chars is not redacted")

        # Truncation must not be able to expose half a key.
        long_msg = "p" * 495 + "abcd1234efgh5678" + "q" * 50
        _check("abcd1234" not in redact(long_msg),
               "redaction runs BEFORE truncation, so no partial key survives")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    print(f"[redaction self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    if [a for a in sys.argv[1:] if a != "--self-test"]:
        print(f"usage: python -m news.redaction [--self-test]", file=sys.stderr)
        sys.exit(2)
    sys.exit(0 if _run_selftest() else 1)
