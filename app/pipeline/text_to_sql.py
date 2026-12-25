"""Text-to-SQL pipeline: guardrail -> resolve periods -> draft (LLM) -> validate -> execute.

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
from app.pipeline.steps.guardrail import check_question
from app.pipeline.steps.sql_validator import validate_sql
from app.pipeline.steps.time_parser import (
    ResolvedPeriod,
    coverage_note,
    resolve_time_expressions,
)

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


def format_time_ranges(periods: list[ResolvedPeriod]) -> str:
    """The prompt's list of resolved periods, or "none"."""
    if not periods:
        return "  (none)"
    return "\n".join(
        f'  - "{p.text}": start \'{p.start.isoformat()}\', '
        f"end_exclusive '{p.end_exclusive.isoformat()}'"
        for p in periods
    )


def period_assumptions(
    periods: list[ResolvedPeriod], data_start: date, data_end: date, today: date
) -> list[str]:
    """Assumption sentences written by code: one per period, then a coverage note if any."""
    sentences = [p.assumption for p in periods]
    note = coverage_note(periods, data_start, data_end, today)
    return [*sentences, note] if note else sentences


def check_periods_are_used(sql: str, periods: list[ResolvedPeriod]) -> None:
    """Reject SQL that does not filter on every resolved period's exact bounds.

    A query over the wrong period would return a plausible but wrong number, which is
    worse than no answer.
    """
    for p in periods:
        bounds = (f"'{p.start.isoformat()}'", f"'{p.end_exclusive.isoformat()}'")
        if not all(bound in sql for bound in bounds):
            raise LLMOutputError(
                f"SQL does not use the resolved period for {p.text!r}: {' and '.join(bounds)}"
            )


def run_text_to_sql(
    question: str, generator: SQLGenerator, settings: Settings, *, today: date | None = None
) -> TextToSQLResult:
    # Obvious refusals end here: no database read, no LLM call. Same errors as an LLM refusal.
    hit = check_question(question)
    if hit is not None:
        raise REFUSAL_ERRORS[hit.reason](f"guardrail: {hit.reason} ({hit.rule})")

    today = today or date.today()
    data_start, data_end = load_data_period(settings.bank_db_path)
    periods = resolve_time_expressions(question, today)
    context = PromptContext(
        schema=load_schema_context(),
        semantic=load_semantic_context(),
        today=today,
        data_start=data_start,
        data_end=data_end,
        time_ranges=format_time_ranges(periods),
    )
    draft = generator.generate(question, context)

    if draft.decision == "refuse":
        assert draft.refusal_reason is not None  # guaranteed by SQLDraft's validator
        error = REFUSAL_ERRORS[draft.refusal_reason]
        raise error(f"LLM refused ({draft.refusal_reason}): {draft.explanation}")
    if draft.sql is None:  # unreachable: SQLDraft requires sql for answers
        raise LLMOutputError("Answer without SQL")

    sql = validate_sql(draft.sql)
    check_periods_are_used(sql, periods)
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
        assumptions=(*period_assumptions(periods, data_start, data_end, today),
                     *draft.assumptions),
        result=result,
    )
