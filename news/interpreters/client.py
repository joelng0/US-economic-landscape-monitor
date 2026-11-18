"""Model client bootstrap for the stage-3 interpreters (pydantic-ai).

Builds the two model tiers `interpret.py`'s two-pass loop uses: a RESEARCH tier
(cheap, reliable tool-calling) and a JUDGMENT tier (structured output, no
tools). `anthropic_model`/`deepseek_model` build any model id; the
`get_*_model` pair are the pinned defaults. Ids are pinned constants, never a
"latest" alias, so a provider-side swap cannot silently change behaviour.
`model_sandbox.py` is where a candidate is compared before a default moves.

Construction is lazy, so a missing key fails only on a live run — offline
self-tests inject mocks and never reach here.

LEAST PRIVILEGE: only the two model keys are read, via `dotenv_values` into a
module-local mapping, never `load_dotenv` — that would copy every project secret
into the paid process to obtain two.

Every value handed to a provider is registered in `KNOWN_SECRET_VALUES`, which
`redact` applies before any error string is persisted. Loader and scrubber stay
in ONE module: the code that holds a secret owns the code that hides it. The
GENERIC env scan is delegated to `news.redaction`, a stdlib leaf stage 2 shares
-- stage 2 cannot import this module without gaining both model keys.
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

# The ONLY secrets stage 3 may read. _require refuses anything else, so a later
# edit can't quietly widen the process's credential surface.
INTERPRETER_ENV_KEYS = ("ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY")

# Parsed, NOT exported into os.environ.
_DOTENV = dotenv_values(ENV_PATH)

# Secret VALUES handed to a provider this session, for _redact. Values only --
# never written out, never logged.
KNOWN_SECRET_VALUES: set[str] = set()

# Chosen on the 2026-11-17 sweep (DEVLOG): Haiku 5.5 carried article ids into
# the digest that Haiku 4.5 dropped, at ~1/10 the price; v4-pro held every
# material field identical across 15 repeats where Sonnet 5.5 split 6-4.
RESEARCH_MODEL_NAME = "claude-haiku-5-5"
# DeepSeek serves FLOATING names only -- there is no dated snapshot to pin, and
# `deepseek-v4-flash` was silently re-pointed at V4.1. So the model the provider
# reports serving is recorded per call (`usage.<pass>.served_models`). Thinking
# is ON by default; pydantic-ai keys its tool_choice rules on the `deepseek-v4-`
# prefix, which this name carries.
JUDGMENT_MODEL_NAME = "deepseek-v4-pro"

# Low temperature: run-to-run stability, not a note that flip-flops day to day
# on the same facts.
DEFAULT_TEMPERATURE = 0.0


def default_model_settings() -> ModelSettings:
    return ModelSettings(temperature=DEFAULT_TEMPERATURE)


# Claude 5-generation models reject ANY non-default sampling value with a 400,
# and the installed pydantic-ai's profiles predate Haiku 5.5 and Opus 5.5, so it
# cannot strip `temperature` for them itself.
_NO_SAMPLING_PREFIXES = ("claude-haiku-5", "claude-sonnet-5", "claude-opus-5",
                         "claude-fable-5", "claude-mythos-5")


def model_settings_for(model_name: str) -> ModelSettings:
    """The settings a given model accepts: low temperature where it is allowed,
    none at all where sampling parameters are rejected."""
    if model_name.startswith(_NO_SAMPLING_PREFIXES):
        return ModelSettings()
    return default_model_settings()


def _require(env_var: str) -> str:
    """The one place a stage-3 secret is read. Refuses any var outside
    INTERPRETER_ENV_KEYS and registers the value for redaction. os.environ wins
    over .env, matching the load_dotenv semantics this replaced."""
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
    """Blank out any known secret value before a string is persisted or shown --
    defence against a library embedding a key in an exception message, which
    `_safe_call` would otherwise write into the saved run file. `MIN_SECRET_LEN`
    avoids over-redacting a trivially short value.

    Lives HERE, beside the loader that populates KNOWN_SECRET_VALUES: the module
    holding a secret owns the code that hides it, and splitting them is how a
    change to key loading silently blinds redaction.

    Two sources, in order:
      1. KNOWN_SECRET_VALUES -- every key handed to a provider this session.
         AUTHORITATIVE and LOCAL, since stage-3 keys never enter os.environ.
      2. `news.redaction`, the stdlib leaf stage 2 shares, which scans os.environ
         by variable NAME. Delegated rather than duplicated: two copies of a
         scrubber is two places for one to fall behind. It also owns truncation,
         which must stay last so a cut cannot leave half a key visible."""
    redacted = text
    for value in KNOWN_SECRET_VALUES:
        if value and len(value) >= MIN_SECRET_LEN:
            redacted = redacted.replace(value, PLACEHOLDER)
    return _env_redact(redacted, max_len=max_len)


def anthropic_model(model_name: str) -> AnthropicModel:
    """Build any Claude model by id. Generic builder behind get_research_model
    and model_sandbox.py's candidate list, so key-loading stays in one place."""
    provider = AnthropicProvider(api_key=_require("ANTHROPIC_API_KEY"))
    return AnthropicModel(model_name, provider=provider)


def deepseek_model(model_name: str) -> OpenAIChatModel:
    """Build any DeepSeek model by id (deepseek-v4-flash, deepseek-v4-pro).
    Generic builder behind get_judgment_model and model_sandbox.py."""
    provider = DeepSeekProvider(api_key=_require("DEEPSEEK_API_KEY"))
    # pydantic-ai keys DeepSeek's thinking rules (no forced tool_choice) on the
    # `deepseek-v4-` prefix. `deepseek-flash` is DeepSeek's floating Flash name,
    # thinking by default, so without the V4 profile every structured call 400s.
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
    """Offline: no key is required and no model is constructed.

    What is asserted here is the CREDENTIAL BOUNDARY, which is a property of
    this module specifically -- `_require`'s refusal list, the fact that reading
    a key does not export it to os.environ, and that a key handed to a provider
    is scrubbed from any string that gets persisted."""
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

    # The refusal is the boundary: widening it has to be a deliberate edit here,
    # not a side effect of someone calling _require with a new name.
    for denied in ("FRED_API_KEY", "GOOGLE_CLOUD_PROJECT", "PATH"):
        refused = False
        try:
            _require(denied)
        except RuntimeError as exc:
            refused = "not a stage-3 credential" in str(exc)
        _check(refused, f"_require REFUSES {denied} -- not a stage-3 credential")

    # A registered secret must not survive into a persisted string. This is the
    # path `interpret.py`'s _safe_call writes into the saved run file.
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

    # LEAST PRIVILEGE, checked in a FRESH interpreter: dotenv_values parses into
    # a module-local mapping and must never export into os.environ the way
    # load_dotenv does. In this process something else has usually run
    # load_dotenv already, so an in-process check would pass while proving
    # nothing.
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
        # The conjunction is the point, and neither half alone says anything:
        # .env legitimately holds MORE than the two keys (FRED's among them), so
        # what matters is that the file really was parsed here AND that none of
        # the extras reached the environment of the paid process.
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
