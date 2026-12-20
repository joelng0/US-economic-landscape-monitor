"""Hides secrets in any string about to be printed or saved.

Stdlib only and reads no credential, so every stage can import it. It lives here
rather than in `interpreters/client.py` because importing client.py elsewhere
would copy the model keys into the process that fetches web content.

Values are found by variable NAME (KEY, TOKEN, ...), so it errs on the side of
over-redacting.
"""

import os

# Shorter values occur by chance in ordinary text.
MIN_SECRET_LEN = 8

SECRET_NAME_TOKENS = ("KEY", "TOKEN", "SECRET", "PASSWORD")

PLACEHOLDER = "[REDACTED]"


def env_secret_values() -> list[str]:
    """Environment values whose name looks like a credential's, longest first."""
    values = [v for n, v in os.environ.items()
              if v and len(v) >= MIN_SECRET_LEN
              and any(tok in n.upper() for tok in SECRET_NAME_TOKENS)]
    return sorted(set(values), key=len, reverse=True)


def redact(text: str, max_len: int = 500) -> str:
    """Hide every environment secret, then truncate (in that order, so no
    partial key survives)."""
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
