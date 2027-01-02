"""GeminiSQLGenerator against a stubbed SDK call: no network, no real API key."""

from collections.abc import Callable
from datetime import date
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from google import genai
from google.genai import errors

from app.core.exceptions import LLMAuthError, LLMOutputError, LLMUnavailableError
from app.llm.base import PromptContext, SQLDraft
from app.llm.gemini import GeminiSQLGenerator, build_gemini_generator, make_gemini_generator

MODEL = "gemini-test-model"
SCHEMA = "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, city TEXT);"
CONTEXT = PromptContext(
    schema=SCHEMA,
    semantic="### customers\nOne row per customer.",
    today=date(2026, 12, 5), data_start=date(2023, 1, 2), data_end=date(2026, 9, 30)
)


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
    raw = '{"decision": "answer", "sql": "SELECT city FROM customers", "explanation": "Şehirler"}'
    generator, calls = make_generator(monkeypatch, lambda: text_response(raw))

    draft = generator.generate("Müşteriler hangi şehirlerde?", CONTEXT)

    assert draft == SQLDraft(
        decision="answer", sql="SELECT city FROM customers", explanation="Şehirler"
    )
    (call,) = calls
    assert call["model"] == MODEL
    assert "Müşteriler hangi şehirlerde?" in call["contents"]
    assert SCHEMA in call["contents"]
    assert "Today is 2026-12-05" in call["contents"]
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_json_schema == SQLDraft.model_json_schema()


@pytest.mark.parametrize("raw", [
    "not json",
    '{"sql": ""}',
    '{"decision": "answer", "sql": "SELECT 1", "extra": "field"}',
])
def test_invalid_answer_is_an_output_error(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    generator, _ = make_generator(monkeypatch, lambda: text_response(raw))
    with pytest.raises(LLMOutputError):
        generator.generate("x", CONTEXT)


def test_empty_answer_is_an_output_error(monkeypatch: pytest.MonkeyPatch) -> None:
    generator, _ = make_generator(monkeypatch, lambda: text_response(None))
    with pytest.raises(LLMOutputError, match="no text"):
        generator.generate("x", CONTEXT)


@pytest.mark.parametrize("error", [
    errors.ClientError(429, {"error": {"message": "quota", "status": "RESOURCE_EXHAUSTED"}}),
    errors.ClientError(400, {"error": {"message": "bad request", "status": "INVALID_ARGUMENT"}}),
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
        generator.generate("x", CONTEXT)
    assert excinfo.value.__cause__ is error


@pytest.mark.parametrize("error", [
    errors.ClientError(403, {"error": {"message": "denied", "status": "PERMISSION_DENIED"}}),
    errors.ClientError(401, {"error": {"message": "no auth", "status": "UNAUTHENTICATED"}}),
    errors.ClientError(400, {"error": {
        "message": "API key not valid. Please pass a valid API key.",
        "status": "INVALID_ARGUMENT",
        "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo",
                     "reason": "API_KEY_INVALID"}],
    }}),
])
def test_rejected_key_becomes_auth_failed(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def fail() -> Any:
        raise error

    generator, _ = make_generator(monkeypatch, fail)
    with pytest.raises(LLMAuthError) as excinfo:
        generator.generate("x", CONTEXT)
    assert excinfo.value.__cause__ is error


def test_uncached_builder_makes_a_new_client_each_time() -> None:
    assert make_gemini_generator("key-a", MODEL, 30.0) is not make_gemini_generator(
        "key-a", MODEL, 30.0
    )


def test_builder_reuses_one_client_per_configuration() -> None:
    first = build_gemini_generator("key-a", MODEL, 30.0)
    assert build_gemini_generator("key-a", MODEL, 30.0) is first
    assert build_gemini_generator("key-b", MODEL, 30.0) is not first
