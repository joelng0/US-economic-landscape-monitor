"""The two model tiers: RESEARCH (cheap tool-calling) and JUDGMENT (structured
output, no tools). Model ids are pinned, never a "latest" alias.

Reads ONLY the two model keys, via `dotenv_values` (never `load_dotenv`, which
would export every project secret into this process). Every key handed to a
provider is registered so `redact` can hide it in errors.
"""

import json
import os

from dotenv import dotenv_values
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.deepseek import DeepSeekProvider
from pydantic_ai.settings import ModelSettings

from news.redaction import MIN_SECRET_LEN, PLACEHOLDER
from news.redaction import redact as _env_redact
from news.interpreters.paths import ENV_PATH

# The only secrets this process may read; _require refuses any other.
INTERPRETER_ENV_KEYS = ("ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY")

# Parsed, NOT exported into os.environ.
_DOTENV = dotenv_values(ENV_PATH)

# Keys handed to a provider this session, for redact(). Never written out.
KNOWN_SECRET_VALUES: set[str] = set()

# Model choice and the measurements behind it: DEVLOG 2026-11-17.
RESEARCH_MODEL_NAME = "claude-haiku-5-5"
# DeepSeek has no dated snapshots to pin, so the model actually served is
# recorded per call (`usage.<pass>.served_models`).
JUDGMENT_MODEL_NAME = "deepseek-v4-pro"

# For run-to-run stability.
DEFAULT_TEMPERATURE = 0.0


def default_model_settings() -> ModelSettings:
    return ModelSettings(temperature=DEFAULT_TEMPERATURE)


# Claude 5 models reject any sampling parameter, and the installed pydantic-ai
# does not know to strip it.
_NO_SAMPLING_PREFIXES = ("claude-haiku-5", "claude-sonnet-5", "claude-opus-5",
                         "claude-fable-5", "claude-mythos-5")


def model_settings_for(model_name: str) -> ModelSettings:
    """Temperature 0 where the model accepts it, nothing where it does not."""
    if model_name.startswith(_NO_SAMPLING_PREFIXES):
        return ModelSettings()
    return default_model_settings()


def _require(env_var: str) -> str:
    """Read one allowed key (os.environ first, then .env) and register it for
    redaction."""
    if env_var not in INTERPRETER_ENV_KEYS:
        raise RuntimeError(
            f"{env_var} is not a stage-3 credential -- the interpreter may only "
            f"read {', '.join(INTERPRETER_ENV_KEYS)}."
        )
    key = os.environ.get(env_var) or _DOTENV.get(env_var)
    if not key:
        raise RuntimeError(
            f"{env_var} is not set -- add it to .env before running a live "
            f"interpreter pass."
        )
    KNOWN_SECRET_VALUES.add(key)
    return key


def redact(text: str, max_len: int = 500) -> str:
    """Hide secrets before a string is saved or shown (a library may put a key
    in an exception message). First the keys loaded here, then
    `news.redaction`'s environment scan, which also truncates."""
    redacted = text
    for value in KNOWN_SECRET_VALUES:
        if value and len(value) >= MIN_SECRET_LEN:
            redacted = redacted.replace(value, PLACEHOLDER)
    return _env_redact(redacted, max_len=max_len)


def anthropic_model(model_name: str) -> AnthropicModel:
    """Any Claude model by id."""
    provider = AnthropicProvider(api_key=_require("ANTHROPIC_API_KEY"))
    return AnthropicModel(model_name, provider=provider)


def deepseek_model(model_name: str) -> OpenAIChatModel:
    """Any DeepSeek model by id."""
    provider = DeepSeekProvider(api_key=_require("DEEPSEEK_API_KEY"))
    # Force the V4 profile, or structured calls fail on names without the
    # `deepseek-v4-` prefix.
    profile = (provider.model_profile("deepseek-v4-flash")
               if model_name == "deepseek-flash" else None)
    return OpenAIChatModel(model_name, provider=provider, profile=profile)


def get_research_model() -> AnthropicModel:
    """The cheap tool-loop / evidence-gathering model (Claude Haiku 5.5)."""
    return anthropic_model(RESEARCH_MODEL_NAME)


def get_judgment_model() -> OpenAIChatModel:
    """The final-judgment model (DeepSeek V4 Pro, thinking by default)."""
    return deepseek_model(JUDGMENT_MODEL_NAME)


def _run_selftest() -> bool:
    """Offline checks of the credential boundary: refused keys, no export to
    os.environ, and redaction."""
    import subprocess
    import sys

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    _check(set(INTERPRETER_ENV_KEYS) == {"ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY"},
           "stage 3 may read exactly the two MODEL keys",
           f"got {INTERPRETER_ENV_KEYS}")

    for denied in ("FRED_API_KEY", "GOOGLE_CLOUD_PROJECT", "PATH"):
        refused = False
        try:
            _require(denied)
        except RuntimeError as exc:
            refused = "not a stage-3 credential" in str(exc)
        _check(refused, f"_require REFUSES {denied} -- not a stage-3 credential")

    probe = "sk-selftest-0123456789abcdef"
    KNOWN_SECRET_VALUES.add(probe)
    try:
        out = redact(f"APIError: bad key {probe} at provider")
        _check(probe not in out and "[REDACTED]" in out,
               "a registered provider key is redacted out of an error string", out)
        _check("APIError" in out and "at provider" in out,
               "...without destroying the rest of the message", out)
        _check(len(redact("x" * 900)) < 900,
               "an overlong string is truncated, so one exception cannot flood a file")
    finally:
        KNOWN_SECRET_VALUES.discard(probe)

    # Checked in a fresh interpreter: in this one, load_dotenv may already have run.
    src = (
        "import os, sys, json;"
        "before = set(os.environ);"
        "import news.interpreters.client as c;"
        "print(json.dumps({"
        "  'exported': sorted(set(os.environ) - before),"
        "  'dotenv_keys': sorted(k for k in c._DOTENV if k)}))"
    )
    proc = subprocess.run([sys.executable, "-c", src], capture_output=True, text=True)
    if proc.returncode != 0:
        _check(False, "credential-surface probe runs", proc.stderr[-300:])
    else:
        surface = json.loads(proc.stdout.strip().splitlines()[-1])
        _check(not surface["exported"],
               "importing client.py exports NOTHING into os.environ",
               f"exported {surface['exported']}")
        # .env was parsed AND none of its other keys reached os.environ.
        _check(bool(surface["dotenv_keys"]) and not surface["exported"],
               f"the .env mapping stays module-local -- "
               f"{len(surface['dotenv_keys'])} keys parsed, 0 exported",
               f"parsed {surface['dotenv_keys']}, exported {surface['exported']}")

    print(f"[client self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    if [a for a in sys.argv[1:] if a != "--self-test"]:
        print("usage: python -m news.interpreters.client [--self-test]",
              file=sys.stderr)
        sys.exit(2)
    sys.exit(0 if _run_selftest() else 1)
