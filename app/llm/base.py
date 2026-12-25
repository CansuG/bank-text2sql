"""The boundary between the pipeline and any LLM provider.

The pipeline depends only on the SQLGenerator protocol, so tests can swap in a fake
and provider clients (see app/llm/factory.py) are added without touching pipeline code.
Whatever a provider returns is parsed into SQLDraft before anyone uses it.
"""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from string import Template
from typing import Annotated, Literal, Protocol, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from app.core.exceptions import LLMOutputError

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "text_to_sql.md"

RefusalReason = Literal["restricted_data", "write_request", "off_topic"]
Assumption = Annotated[str, StringConstraints(min_length=1, max_length=300)]


class SQLDraft(BaseModel):
    """An LLM's decision for one question: a proposed SQL query, or a refusal.

    The SQL is untrusted until it passes the SQL validator. A refusal is a user-experience
    signal, not a safety control: the validator and the authorizer block unsafe SQL anyway.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: Literal["answer", "refuse"]
    sql: str | None = Field(default=None, min_length=1, max_length=5000)
    refusal_reason: RefusalReason | None = None
    explanation: str = Field(default="", max_length=1000)
    assumptions: list[Assumption] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _decision_matches_fields(self) -> Self:
        if self.decision == "answer" and (self.sql is None or self.refusal_reason is not None):
            raise ValueError("an answer needs sql and no refusal_reason")
        if self.decision == "refuse" and (self.refusal_reason is None or self.sql is not None):
            raise ValueError("a refusal needs refusal_reason and no sql")
        return self


@dataclass(frozen=True)
class PromptContext:
    """Everything besides the question that the prompt needs."""

    schema: str  # PII-free schema text
    semantic: str  # semantic-layer notes: business terms, value meanings, rules, examples
    today: date
    data_start: date  # first and last day covered by the data
    data_end: date
    # Date ranges resolved in code from the question's time expressions, one per line,
    # or "none". See app/pipeline/steps/time_parser.py.
    time_ranges: str = "none"


class SQLGenerator(Protocol):
    def generate(self, question: str, context: PromptContext) -> SQLDraft: ...


def render_text_to_sql_prompt(question: str, context: PromptContext) -> str:
    """Fill the provider-agnostic prompt template. `$`-placeholders avoid clashing with JSON."""
    template = Template(PROMPT_PATH.read_text(encoding="utf-8"))
    return template.substitute(
        schema=context.schema,
        semantic=context.semantic,
        today=context.today.isoformat(),
        data_start=context.data_start.isoformat(),
        data_end=context.data_end.isoformat(),
        time_ranges=context.time_ranges,
        question=question,
    )


def parse_sql_draft(raw: str) -> SQLDraft:
    """Parse a provider's raw JSON text into a SQLDraft, or raise LLMOutputError."""
    try:
        return SQLDraft.model_validate_json(raw)
    except ValidationError as exc:
        raise LLMOutputError(f"LLM output failed validation: {exc}") from exc
