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
in ONE module: the code that holds a secret owns the code that hides it.
"""

import os

from dotenv import dotenv_values
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.deepseek import DeepSeekProvider
from pydantic_ai.settings import ModelSettings

from news.interpreters.paths import ENV_PATH

# The ONLY secrets stage 3 may read. _require refuses anything else, so a later
# edit can't quietly widen the process's credential surface.
INTERPRETER_ENV_KEYS = ("ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY")

# Parsed, NOT exported into os.environ.
_DOTENV = dotenv_values(ENV_PATH)

# Secret VALUES handed to a provider this session, for _redact. Values only --
# never written out, never logged.
KNOWN_SECRET_VALUES: set[str] = set()

RESEARCH_MODEL_NAME = "claude-haiku-4-5-20251001"
# v4-flash in its default NON-thinking mode. Moving to v4-pro or a thinking mode
# is an eval-sweep decision, not a config edit -- a thinking model needs
# PromptedOutput(schema). See DEVLOG 2026-08-02.
JUDGMENT_MODEL_NAME = "deepseek-v4-flash"

# Low temperature: run-to-run stability, not a note that flip-flops day to day
# on the same facts.
DEFAULT_TEMPERATURE = 0.0


def default_model_settings() -> ModelSettings:
    return ModelSettings(temperature=DEFAULT_TEMPERATURE)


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
    `_safe_call` would otherwise write into the saved run file. The length>=8
    guard avoids over-redacting a trivially short value.

    Lives HERE, beside the loader that populates KNOWN_SECRET_VALUES: the module
    holding a secret owns the code that hides it, and splitting them is how a
    change to key loading silently blinds redaction.

    Two sources, in order:
      1. KNOWN_SECRET_VALUES -- every key handed to a provider this session.
         AUTHORITATIVE, since stage-3 keys never enter os.environ.
      2. env vars whose NAME looks secret-ish -- a fallback for a key exported
         from outside the process."""
    redacted = text
    for value in KNOWN_SECRET_VALUES:
        if value and len(value) >= 8:
            redacted = redacted.replace(value, "[REDACTED]")
    for name, value in os.environ.items():
        if value and len(value) >= 8 and any(
            tok in name.upper() for tok in ("KEY", "TOKEN", "SECRET", "PASSWORD")
        ):
            redacted = redacted.replace(value, "[REDACTED]")
    if len(redacted) > max_len:
        redacted = redacted[:max_len] + "...(truncated)"
    return redacted


def anthropic_model(model_name: str) -> AnthropicModel:
    """Build any Claude model by id. Generic builder behind get_research_model
    and model_sandbox.py's candidate list, so key-loading stays in one place."""
    provider = AnthropicProvider(api_key=_require("ANTHROPIC_API_KEY"))
    return AnthropicModel(model_name, provider=provider)


def deepseek_model(model_name: str) -> OpenAIChatModel:
    """Build any DeepSeek model by id (deepseek-v4-flash, deepseek-v4-pro).
    Generic builder behind get_judgment_model and model_sandbox.py."""
    provider = DeepSeekProvider(api_key=_require("DEEPSEEK_API_KEY"))
    return OpenAIChatModel(model_name, provider=provider)


def get_research_model() -> AnthropicModel:
    """The cheap tool-loop / evidence-gathering model (Claude Haiku 4.5)."""
    return anthropic_model(RESEARCH_MODEL_NAME)


def get_judgment_model() -> OpenAIChatModel:
    """The strong final-judgment model (DeepSeek V4 Flash, non-thinking)."""
    return deepseek_model(JUDGMENT_MODEL_NAME)
