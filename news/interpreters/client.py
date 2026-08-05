"""Model client bootstrap for the stage-3 interpreters (pydantic-ai).

Builds the two model tiers the two-pass interpret in interpret.py uses:
  * RESEARCH / loop-driver tier -- cheap, reliable tool-calling; runs the
    bounded tool loop and gathers evidence.
  * JUDGMENT tier -- heavy analytical reasoning at low cost, run once per
    bucket per report; turns the gathered evidence into the final structured
    judgment (no tools).

Model ids are pinned constants, never a "latest" alias, so a provider-side
model swap can't silently change behavior. `anthropic_model`/`deepseek_model`
are generic per-provider builders (any model id); `get_research_model`/
`get_judgment_model` are the pinned defaults these tiers actually use. See
model_sandbox.py to compare alternative model/provider candidates for either
tier against real evidence before changing a pinned default.

Keys are passed only to the provider, never logged -- same discipline as
news/sources/fred.py. Construction is lazy so a missing key fails only when a
live run is actually attempted (offline self-tests inject mock models and never
touch these).

LEAST PRIVILEGE: only the two model keys below are read, via `dotenv_values`
into a module-local mapping. `load_dotenv` was deliberately dropped -- it copies
the WHOLE .env (FRED_API_KEY, and anything added later) into os.environ, so the
paid stage-3 process ended up holding every project secret just to obtain two.
Stage 2 does its own retrieval in its own process and keeps its own keys.

Every value actually handed to a provider is registered in KNOWN_SECRET_VALUES,
which `redact` (also here) applies before an error string is persisted. Loader
and scrubber live together on purpose: the module that holds a secret owns the
code that hides it. They were split across two files, and that is exactly how a
change to key loading silently blinded redaction once (DEVLOG 2026-07-30) -- the
registry is what lets the keys leave os.environ safely, since redaction used to
discover secrets by scanning env var NAMES.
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

# Pinned model ids (see module docstring for the fallback ladder).
RESEARCH_MODEL_NAME = "claude-haiku-4-5-20251001"
# v4-flash in its default NON-thinking mode. Moving to v4-pro or a thinking mode
# is an eval-sweep decision (model_sandbox.py, TODO 4), and not a config edit --
# a thinking model needs PromptedOutput(schema). See DEVLOG 2026-08-02.
JUDGMENT_MODEL_NAME = "deepseek-v4-flash"

# Low temperature: buy-side wants run-to-run stability, not a note that
# flip-flops day to day on the same facts.
DEFAULT_TEMPERATURE = 0.0


def default_model_settings() -> ModelSettings:
    return ModelSettings(temperature=DEFAULT_TEMPERATURE)


def _require(env_var: str) -> str:
    """The one place a stage-3 secret is read. Refuses any var outside
    INTERPRETER_ENV_KEYS, and registers the value for redaction. os.environ wins
    over .env (an externally exported key still overrides the file, matching the
    load_dotenv semantics this replaced)."""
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
    """Blank out any known secret value (API key/token) before a string is
    persisted or shown -- defense-in-depth against a lower-level library
    embedding a key in an exception message, which interpret.py's _safe_call
    would otherwise write into the saved run file. Also truncates over-long
    messages. Length>=8 guard avoids over-redacting a trivially short value.

    Lives HERE, beside the loader that populates KNOWN_SECRET_VALUES: the module
    that holds a secret owns the code that hides it. Splitting the two is how a
    change to key loading silently blinded redaction once already (DEVLOG
    2026-07-30).

    Two sources, in order:
      1. KNOWN_SECRET_VALUES -- every key actually handed to a provider this
         session. AUTHORITATIVE: stage-3 keys deliberately no longer live in
         os.environ, so the name-scan below cannot see them.
      2. env vars whose NAME looks secret-ish -- a fallback for a key exported
         into the environment from outside the process."""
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
