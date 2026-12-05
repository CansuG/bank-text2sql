"""GeminiSQLGenerator against a stubbed SDK call: no network, no real API key."""

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from google import genai
from google.genai import errors

from app.core.exceptions import LLMOutputError, LLMUnavailableError
from app.llm.base import SQLDraft
from app.llm.gemini import GeminiSQLGenerator, build_gemini_generator

MODEL = "gemini-test-model"
SCHEMA = "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, city TEXT);"


def make_generator(
    monkeypatch: pytest.MonkeyPatch, respond: Callable[..., Any]
) -> tuple[GeminiSQLGenerator, list[dict[str, Any]]]:
    """A real client whose generate_content is replaced by `respond`; calls are recorded."""
    client = genai.Client(api_key="test-key")
    calls: list[dict[str, Any]] = []

    def fake_generate_content(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return respond()

    monkeypatch.setattr(client.models, "generate_content", fake_generate_content)
    return GeminiSQLGenerator(client, MODEL), calls


def text_response(text: str | None) -> SimpleNamespace:
    return SimpleNamespace(text=text, candidates=[], prompt_feedback=None)


def test_valid_json_answer_becomes_sql_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = '{"sql": "SELECT city FROM customers", "explanation": "Şehirler"}'
    generator, calls = make_generator(monkeypatch, lambda: text_response(raw))

    draft = generator.generate("Müşteriler hangi şehirlerde?", SCHEMA)

    assert draft == SQLDraft(sql="SELECT city FROM customers", explanation="Şehirler")
    (call,) = calls
    assert call["model"] == MODEL
    assert "Müşteriler hangi şehirlerde?" in call["contents"]
    assert SCHEMA in call["contents"]
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_json_schema == SQLDraft.model_json_schema()


@pytest.mark.parametrize("raw", [
    "not json",
    '{"sql": ""}',
    '{"sql": "SELECT 1", "extra": "field"}',
])
def test_invalid_answer_is_an_output_error(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    generator, _ = make_generator(monkeypatch, lambda: text_response(raw))
    with pytest.raises(LLMOutputError):
        generator.generate("x", SCHEMA)


def test_empty_answer_is_an_output_error(monkeypatch: pytest.MonkeyPatch) -> None:
    generator, _ = make_generator(monkeypatch, lambda: text_response(None))
    with pytest.raises(LLMOutputError, match="no text"):
        generator.generate("x", SCHEMA)


@pytest.mark.parametrize("error", [
    errors.ClientError(429, {"error": {"message": "quota", "status": "RESOURCE_EXHAUSTED"}}),
    errors.ClientError(403, {"error": {"message": "bad key", "status": "PERMISSION_DENIED"}}),
    errors.ServerError(503, {"error": {"message": "overloaded", "status": "UNAVAILABLE"}}),
    httpx2.ConnectError("connection refused"),
    httpx2.ReadTimeout("timed out"),
])
def test_provider_failures_become_unavailable(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def fail() -> Any:
        raise error

    generator, _ = make_generator(monkeypatch, fail)
    with pytest.raises(LLMUnavailableError) as excinfo:
        generator.generate("x", SCHEMA)
    assert excinfo.value.__cause__ is error


def test_builder_reuses_one_client_per_configuration() -> None:
    first = build_gemini_generator("key-a", MODEL, 30.0)
    assert build_gemini_generator("key-a", MODEL, 30.0) is first
    assert build_gemini_generator("key-b", MODEL, 30.0) is not first
