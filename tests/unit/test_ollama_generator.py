"""OllamaSQLGenerator against a mock transport: no network, no Ollama install needed."""

import json
from collections.abc import Callable
from datetime import date
from typing import Any

import httpx2
import pytest

from app.core.exceptions import LLMNotConfiguredError, LLMOutputError, LLMUnavailableError
from app.llm.base import PromptContext, SQLDraft
from app.llm.ollama import NUM_CTX, OllamaSQLGenerator, build_ollama_generator

MODEL = "local-test-model"
BASE_URL = "http://localhost:11434"
SCHEMA = "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, city TEXT);"
CONTEXT = PromptContext(
    schema=SCHEMA,
    semantic="### customers\nOne row per customer.",
    today=date(2026, 12, 5), data_start=date(2023, 1, 2), data_end=date(2026, 9, 30)
)
ANSWER = '{"decision": "answer", "sql": "SELECT city FROM customers", "explanation": "Şehirler"}'


def make_generator(
    respond: Callable[[httpx2.Request], httpx2.Response], *, think: bool = False
) -> tuple[OllamaSQLGenerator, list[dict[str, Any]]]:
    """A generator whose HTTP client answers with `respond`; request bodies are recorded."""
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert (request.method, request.url.path) == ("POST", "/api/chat")
        bodies.append(json.loads(request.content))
        return respond(request)

    client = httpx2.Client(base_url=BASE_URL, transport=httpx2.MockTransport(handler))
    return OllamaSQLGenerator(client, MODEL, think=think), bodies


def chat_response(content: str | None, done_reason: str = "stop") -> httpx2.Response:
    return httpx2.Response(200, json={
        "model": MODEL, "message": {"role": "assistant", "content": content},
        "done": True, "done_reason": done_reason,
    })


def test_valid_json_answer_becomes_sql_draft() -> None:
    generator, bodies = make_generator(lambda _: chat_response(ANSWER))

    draft = generator.generate("Müşteriler hangi şehirlerde?", CONTEXT)

    assert draft == SQLDraft(
        decision="answer", sql="SELECT city FROM customers", explanation="Şehirler"
    )
    (body,) = bodies
    assert body["model"] == MODEL
    assert body["stream"] is False
    assert body["think"] is False  # sent explicitly, not left to the model
    assert body["format"] == SQLDraft.model_json_schema()
    assert body["options"] == {"num_ctx": NUM_CTX}
    (message,) = body["messages"]
    assert message["role"] == "user"
    assert "Müşteriler hangi şehirlerde?" in message["content"]
    assert SCHEMA in message["content"]
    assert "Today is 2026-12-05" in message["content"]


@pytest.mark.parametrize("response", [
    chat_response("not json"),
    chat_response('{"decision": "answer", "sql": "SELECT 1", "extra": "field"}'),
    chat_response(ANSWER[:30], done_reason="length"),  # cut off at the token limit
    chat_response(""),
    chat_response(None),
    httpx2.Response(200, text="not json at all"),
    httpx2.Response(200, json={"done": True}),  # no message
])
def test_unusable_answer_is_an_output_error(response: httpx2.Response) -> None:
    generator, _ = make_generator(lambda _: response)
    with pytest.raises(LLMOutputError):
        generator.generate("x", CONTEXT)


def test_missing_model_is_not_configured() -> None:
    generator, _ = make_generator(
        lambda _: httpx2.Response(404, json={"error": f"model '{MODEL}' not found"})
    )
    with pytest.raises(LLMNotConfiguredError) as excinfo:
        generator.generate("x", CONTEXT)
    assert f"ollama pull {MODEL}" in excinfo.value.detail


def test_server_error_is_unavailable() -> None:
    generator, _ = make_generator(lambda _: httpx2.Response(500, json={"error": "out of memory"}))
    with pytest.raises(LLMUnavailableError, match="HTTP 500"):
        generator.generate("x", CONTEXT)


@pytest.mark.parametrize("error_type", [httpx2.ConnectError, httpx2.ReadTimeout])
def test_unreachable_ollama_is_unavailable(error_type: type[httpx2.TransportError]) -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        raise error_type("no answer", request=request)

    generator, _ = make_generator(fail)
    with pytest.raises(LLMUnavailableError) as excinfo:
        generator.generate("x", CONTEXT)
    assert isinstance(excinfo.value.__cause__, error_type)
    assert BASE_URL in excinfo.value.detail  # tells the operator where it looked


def test_thinking_can_be_switched_on() -> None:
    generator, bodies = make_generator(lambda _: chat_response(ANSWER), think=True)
    generator.generate("x", CONTEXT)
    assert bodies[0]["think"] is True


def test_builder_reuses_one_client_per_configuration() -> None:
    first = build_ollama_generator(BASE_URL, MODEL, 120.0)
    assert build_ollama_generator(BASE_URL, MODEL, 120.0) is first
    assert build_ollama_generator(BASE_URL, "other-model", 120.0) is not first
    assert build_ollama_generator(BASE_URL, MODEL, 120.0, think=True) is not first
