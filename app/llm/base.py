"""The boundary between the pipeline and any LLM provider.

The pipeline depends only on the SQLGenerator protocol, so tests can swap in a fake
and provider clients (see app/llm/factory.py) are added without touching pipeline code.
Whatever a provider returns is parsed into SQLDraft before anyone uses it.
"""

from pathlib import Path
from string import Template
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.exceptions import LLMOutputError

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "text_to_sql.md"


class SQLDraft(BaseModel):
    """An LLM's proposed SQL. Untrusted until it passes the SQL validator."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sql: str = Field(min_length=1, max_length=5000)
    explanation: str = Field(default="", max_length=1000)


class SQLGenerator(Protocol):
    def generate(self, question: str, schema_context: str) -> SQLDraft: ...


def render_text_to_sql_prompt(question: str, schema_context: str) -> str:
    """Fill the provider-agnostic prompt template. `$`-placeholders avoid clashing with JSON."""
    template = Template(PROMPT_PATH.read_text(encoding="utf-8"))
    return template.substitute(schema=schema_context, question=question)


def parse_sql_draft(raw: str) -> SQLDraft:
    """Parse a provider's raw JSON text into a SQLDraft, or raise LLMOutputError."""
    try:
        return SQLDraft.model_validate_json(raw)
    except ValidationError as exc:
        raise LLMOutputError(f"LLM output failed validation: {exc}") from exc
