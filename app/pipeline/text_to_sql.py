"""Minimal text-to-SQL pipeline: draft (LLM) -> validate (AST) -> execute (read-only).

Only the draft step is non-deterministic. Everything after it is plain code, and a
failure at any step raises an AppError subclass that the API turns into a response.
"""

from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from app.core.config import Settings
from app.core.exceptions import (
    DatabaseUnavailableError,
    LLMOutputError,
    OffTopicQuestionError,
    QuestionRejectedError,
    RestrictedDataRequestError,
    WriteRequestError,
)
from app.db.connection import QueryResult, execute_readonly_query
from app.llm.base import PromptContext, RefusalReason, SQLGenerator
from app.llm.schema_context import load_schema_context
from app.llm.semantic_layer import load_semantic_context
from app.pipeline.steps.sql_validator import validate_sql

REFUSAL_ERRORS: dict[RefusalReason, type[QuestionRejectedError]] = {
    "restricted_data": RestrictedDataRequestError,
    "write_request": WriteRequestError,
    "off_topic": OffTopicQuestionError,
}


@dataclass(frozen=True)
class TextToSQLResult:
    question: str
    sql: str  # the validated SQL that was actually executed
    explanation: str
    assumptions: tuple[str, ...]
    result: QueryResult


def load_data_period(db_path: Path) -> tuple[date, date]:
    """First and last day covered by the data (daily balances span the whole history)."""
    # The modification time is part of the cache key, so a regenerated database is re-read.
    # A missing file is left to execute_readonly_query, which reports it properly.
    mtime = db_path.stat().st_mtime_ns if db_path.is_file() else 0
    return _data_period(db_path, mtime)


@lru_cache(maxsize=8)
def _data_period(db_path: Path, mtime_ns: int) -> tuple[date, date]:
    result = execute_readonly_query(
        db_path, "SELECT MIN(balance_date), MAX(balance_date) FROM account_daily_balances"
    )
    first, last = result.rows[0]
    if not isinstance(first, str) or not isinstance(last, str):
        raise DatabaseUnavailableError(f"No balance data in {db_path}; cannot tell data period")
    return date.fromisoformat(first), date.fromisoformat(last)


def run_text_to_sql(
    question: str, generator: SQLGenerator, settings: Settings, *, today: date | None = None
) -> TextToSQLResult:
    data_start, data_end = load_data_period(settings.bank_db_path)
    context = PromptContext(
        schema=load_schema_context(),
        semantic=load_semantic_context(),
        today=today or date.today(),
        data_start=data_start,
        data_end=data_end,
    )
    draft = generator.generate(question, context)

    if draft.decision == "refuse":
        assert draft.refusal_reason is not None  # guaranteed by SQLDraft's validator
        error = REFUSAL_ERRORS[draft.refusal_reason]
        raise error(f"LLM refused ({draft.refusal_reason}): {draft.explanation}")
    if draft.sql is None:  # unreachable: SQLDraft requires sql for answers
        raise LLMOutputError("Answer without SQL")

    sql = validate_sql(draft.sql)
    result = execute_readonly_query(
        settings.bank_db_path,
        sql,
        timeout_seconds=settings.sql_timeout_seconds,
        max_rows=settings.sql_max_rows,
    )
    return TextToSQLResult(
        question=question,
        sql=sql,
        explanation=draft.explanation,
        assumptions=tuple(draft.assumptions),
        result=result,
    )
