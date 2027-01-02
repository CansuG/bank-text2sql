"""Gemini implementation of SQLGenerator, using the Google Gen AI SDK (`google-genai`).

Uses `models.generate_content`: its errors (`google.genai.errors.APIError`) and its config
(`GenerateContentConfig`) are public and typed, and it keeps no conversation on the server.
Transport failures are not wrapped by the SDK and arrive as `httpx2.HTTPError`.
"""

from functools import lru_cache

import httpx2
from google import genai
from google.genai import errors, types

from app.core.exceptions import LLMAuthError, LLMOutputError, LLMUnavailableError
from app.llm.base import PromptContext, SQLDraft, parse_sql_draft, render_text_to_sql_prompt


class GeminiSQLGenerator:
    def __init__(self, client: genai.Client, model: str) -> None:
        self._client = client
        self._model = model
        # Structured output: Gemini must answer with JSON matching SQLDraft.
        # Temperature stays at the model default, as Google recommends for Gemini 3 models;
        # the JSON schema and the SQL validator keep the output in shape.
        self._config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=SQLDraft.model_json_schema(),
        )

    def generate(self, question: str, context: PromptContext) -> SQLDraft:
        prompt = render_text_to_sql_prompt(question, context)
        try:
            response = self._client.models.generate_content(
                model=self._model, contents=prompt, config=self._config
            )
        except errors.APIError as exc:
            if _is_key_rejected(exc):
                raise LLMAuthError(f"Gemini rejected the API key: {exc.code} {exc.status}") from exc
            raise LLMUnavailableError(
                f"Gemini request failed: {type(exc).__name__}: {exc}"
            ) from exc
        except httpx2.HTTPError as exc:
            raise LLMUnavailableError(
                f"Gemini request failed: {type(exc).__name__}: {exc}"
            ) from exc

        text = response.text
        if not text:
            # Usually a safety block or an empty candidate; keep the reason for the logs.
            finish = [c.finish_reason for c in response.candidates or []]
            raise LLMOutputError(
                f"Gemini returned no text (finish_reasons={finish}, "
                f"prompt_feedback={response.prompt_feedback})"
            )
        return parse_sql_draft(text)


def _is_key_rejected(exc: errors.APIError) -> bool:
    """401/403, or 400 with reason API_KEY_INVALID (what Google returns for a wrong key)."""
    return exc.code in (401, 403) or (exc.code == 400 and "API_KEY_INVALID" in str(exc.details))


def make_gemini_generator(api_key: str, model: str, timeout_seconds: float) -> GeminiSQLGenerator:
    """A new client. Used as is for a key sent with a request, so that key is not kept."""
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),  # milliseconds
    )
    return GeminiSQLGenerator(client, model)


@lru_cache(maxsize=4)
def build_gemini_generator(api_key: str, model: str, timeout_seconds: float) -> GeminiSQLGenerator:
    """One client per server configuration, reused across requests so connections are pooled."""
    return make_gemini_generator(api_key, model, timeout_seconds)
