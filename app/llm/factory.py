"""Pick the SQLGenerator implementation for the configured LLM provider.

Adding a provider: write a module with a builder that takes an `LLMConfig` and a `cache`
flag, register it in `_BUILDERS`, and add the provider to `_NEEDS_API_KEY` if it is a hosted
API. `cache=False` is used for an API key sent with a request: its client is not kept.
"""

from collections.abc import Callable
from dataclasses import dataclass

from app.core.config import Settings
from app.core.exceptions import LLMNotConfiguredError
from app.llm.base import SQLGenerator
from app.llm.gemini import build_gemini_generator, make_gemini_generator
from app.llm.ollama import build_ollama_generator


@dataclass(frozen=True)
class LLMConfig:
    """What a builder needs. `api_key` is empty for a local provider."""

    provider: str
    model: str
    api_key: str
    base_url: str
    timeout_seconds: float
    ollama_think: bool = False


GeneratorBuilder = Callable[[LLMConfig, bool], SQLGenerator]

_BUILDERS: dict[str, GeneratorBuilder] = {
    "gemini": lambda c, cache: (build_gemini_generator if cache else make_gemini_generator)(
        c.api_key, c.model, c.timeout_seconds
    ),
    # Local: no API key, so nothing secret to keep; the address comes from LLM_BASE_URL only.
    "ollama": lambda c, cache: build_ollama_generator(
        c.base_url, c.model, c.timeout_seconds, think=c.ollama_think
    ),
}

# Hosted APIs identify the caller with a key. A local server on this machine does not.
_NEEDS_API_KEY = frozenset({"gemini"})

SUPPORTED_PROVIDERS = tuple(_BUILDERS)


def build_sql_generator(settings: Settings) -> SQLGenerator:
    return build_from_config(LLMConfig(
        provider=settings.llm_provider,
        model=settings.llm_model,
        api_key=settings.llm_api_key.get_secret_value(),
        base_url=settings.llm_base_url,
        timeout_seconds=settings.llm_timeout_seconds,
        ollama_think=settings.ollama_think,
    ))


def build_from_config(config: LLMConfig, *, cache: bool = True) -> SQLGenerator:
    provider = config.provider.strip().lower()
    builder = _BUILDERS.get(provider)
    if builder is None:
        raise LLMNotConfiguredError(
            f"Unknown LLM_PROVIDER {config.provider!r}; supported: {SUPPORTED_PROVIDERS}"
        )
    api_key = config.api_key.strip()
    if provider in _NEEDS_API_KEY and not api_key:
        raise LLMNotConfiguredError("LLM_API_KEY is empty")
    model = config.model.strip()
    if not model:
        raise LLMNotConfiguredError("LLM_MODEL is empty")
    return builder(LLMConfig(provider=provider, model=model, api_key=api_key,
                             base_url=config.base_url.strip(),
                             timeout_seconds=config.timeout_seconds,
                             ollama_think=config.ollama_think), cache)
