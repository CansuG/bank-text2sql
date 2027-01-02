"""Ollama implementation of SQLGenerator: a model running on this machine, no API key.

Talks to Ollama's REST API (`POST /api/chat`) with `httpx2`, so it needs no SDK. The
question and the schema context never leave the machine. Ollama listens on 127.0.0.1 by
default; the address comes from LLM_BASE_URL only (see app/core/config.py).
"""

from functools import lru_cache
from typing import Any

import httpx2

from app.core.exceptions import LLMNotConfiguredError, LLMOutputError, LLMUnavailableError
from app.llm.base import PromptContext, SQLDraft, parse_sql_draft, render_text_to_sql_prompt

# Context window in tokens. Ollama's default can be smaller than our prompt (about 8,000
# characters of mostly Turkish text with the full schema even more), and a prompt that does
# not fit is cut without an error: the model would write SQL without seeing the schema.
NUM_CTX = 16384


class OllamaSQLGenerator:
    def __init__(self, client: httpx2.Client, model: str, *, think: bool = False) -> None:
        self._client = client
        self._model = model
        # Thinking is always sent explicitly (OLLAMA_THINK). Left to the model, gemma4:12b
        # wrote about 3,300 tokens of reasoning before a short answer: minutes per question.
        self._think = think
        # Structured output: Ollama turns the JSON schema into a grammar that the model's
        # tokens must follow. Temperature stays at the model's default.
        self._schema = SQLDraft.model_json_schema()

    def generate(self, question: str, context: PromptContext) -> SQLDraft:
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "user", "content": render_text_to_sql_prompt(question, context)}
            ],
            "stream": False,
            "think": self._think,
            "format": self._schema,
            "options": {"num_ctx": NUM_CTX},
        }
        try:
            response = self._client.post("/api/chat", json=body)
        except httpx2.HTTPError as exc:
            raise LLMUnavailableError(
                f"Ollama request failed ({type(exc).__name__}: {exc}); "
                f"is Ollama running at {self._client.base_url}?"
            ) from exc

        if response.status_code == 404:
            # Ollama answers 404 for a model that has not been pulled.
            raise LLMNotConfiguredError(
                f"Ollama has no model {self._model!r} ({response.text.strip()}); "
                f"run `ollama pull {self._model}`"
            )
        if response.is_error:
            raise LLMUnavailableError(
                f"Ollama returned HTTP {response.status_code}: {response.text.strip()[:500]}"
            )

        try:
            data = response.json()
            text = data["message"]["content"]
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMOutputError(f"Ollama sent an unexpected response: {exc}") from exc
        if data.get("done_reason") == "length":
            raise LLMOutputError("Ollama's answer was cut off at the token limit")
        if not text:
            raise LLMOutputError(f"Ollama returned no text (done_reason={data.get('done_reason')})")
        return parse_sql_draft(text)


@lru_cache(maxsize=4)
def build_ollama_generator(
    base_url: str, model: str, timeout_seconds: float, *, think: bool = False
) -> OllamaSQLGenerator:
    """One client per configuration, reused across requests so connections are pooled."""
    client = httpx2.Client(base_url=base_url, timeout=timeout_seconds)
    return OllamaSQLGenerator(client, model, think=think)
