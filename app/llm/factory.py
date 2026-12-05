"""Pick the SQLGenerator implementation for the configured LLM provider.

Adding a provider: write a module with a `build_<provider>_generator(api_key, model,
timeout_seconds)` function and register it in `_BUILDERS`.
"""

from collections.abc import Callable

from app.core.config import Settings
from app.core.exceptions import LLMNotConfiguredError
from app.llm.base import SQLGenerator
from app.llm.gemini import build_gemini_generator

GeneratorBuilder = Callable[[str, str, float], SQLGenerator]

_BUILDERS: dict[str, GeneratorBuilder] = {
    "gemini": build_gemini_generator,
}

SUPPORTED_PROVIDERS = tuple(_BUILDERS)


def build_sql_generator(settings: Settings) -> SQLGenerator:
    provider = settings.llm_provider.strip().lower()
    builder = _BUILDERS.get(provider)
    if builder is None:
        raise LLMNotConfiguredError(
            f"Unknown LLM_PROVIDER {settings.llm_provider!r}; supported: {SUPPORTED_PROVIDERS}"
        )
    api_key = settings.llm_api_key.get_secret_value().strip()
    if not api_key:
        raise LLMNotConfiguredError("LLM_API_KEY is empty")
    model = settings.llm_model.strip()
    if not model:
        raise LLMNotConfiguredError("LLM_MODEL is empty")
    return builder(api_key, model, settings.llm_timeout_seconds)
