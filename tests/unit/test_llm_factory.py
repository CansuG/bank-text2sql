"""Provider selection from settings."""

import pytest

from app.core.config import Settings
from app.core.exceptions import LLMNotConfiguredError
from app.llm.factory import build_sql_generator
from app.llm.gemini import GeminiSQLGenerator


def make_settings(**overrides: str) -> Settings:
    values = {"llm_provider": "gemini", "llm_model": "gemini-test-model", "llm_api_key": "k"}
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


@pytest.mark.parametrize("provider", ["gemini", " Gemini "])
def test_gemini_is_selected(provider: str) -> None:
    assert isinstance(build_sql_generator(make_settings(llm_provider=provider)), GeminiSQLGenerator)


@pytest.mark.parametrize(("overrides", "reason"), [
    ({"llm_provider": "nope"}, "Unknown LLM_PROVIDER"),
    ({"llm_api_key": ""}, "LLM_API_KEY is empty"),
    ({"llm_api_key": "   "}, "LLM_API_KEY is empty"),
    ({"llm_model": ""}, "LLM_MODEL is empty"),
])
def test_incomplete_configuration_is_not_configured(
    overrides: dict[str, str], reason: str
) -> None:
    with pytest.raises(LLMNotConfiguredError) as excinfo:
        build_sql_generator(make_settings(**overrides))
    assert reason in excinfo.value.detail
