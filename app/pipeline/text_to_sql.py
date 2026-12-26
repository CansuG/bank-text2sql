"""Text-to-SQL pipeline: guardrail -> resolve periods -> pick tables -> draft (LLM) ->
validate -> execute.

Only the draft step is non-deterministic. Everything after it is plain code, and a
failure at any step raises an AppError subclass that the API turns into a response.
"""

import time
from dataclasses import dataclass, field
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
from app.llm.base import PromptContext, RefusalReason, SQLGenerator, render_text_to_sql_prompt
from app.llm.schema_context import load_schema_context
from app.llm.semantic_layer import load_semantic_context
from app.llm.table_selector import select_tables
from app.pipeline.steps.guardrail import check_question
from app.pipeline.steps.period_check import check_periods_are_used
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


@dataclass
class QueryTrace:
    """What the pipeline did, filled in step by step for the audit trail.

    Filled even when a step raises, so a failed request is recorded up to that step.
    """

    guardrail_rule: str | None = None
    periods: list[ResolvedPeriod] = field(default_factory=list)
    selected_tables: list[str] | None = None  # None: retrieval off, every table in the prompt
    prompt_chars: int | None = None
    draft_sql: str | None = None  # raw LLM SQL, before validation
    executed_sql: str | None = None  # validated SQL sent to the database
    llm_ms: float | None = None
    sql_ms: float | None = None


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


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


def run_text_to_sql(
    question: str,
    generator: SQLGenerator,
    settings: Settings,
    *,
    today: date | None = None,
    trace: QueryTrace | None = None,
) -> TextToSQLResult:
    trace = trace if trace is not None else QueryTrace()
    # Obvious refusals end here: no database read, no LLM call. Same errors as an LLM refusal.
    hit = check_question(question)
    if hit is not None:
        trace.guardrail_rule = hit.rule
        raise REFUSAL_ERRORS[hit.reason](f"guardrail: {hit.reason} ({hit.rule})")

    today = today or date.today()
    data_start, data_end = load_data_period(settings.bank_db_path)
    periods = resolve_time_expressions(question, today)
    trace.periods = periods
    only: frozenset[str] | None = None
    if settings.schema_retrieval == "lexical":
        selection = select_tables(question)
        trace.selected_tables = list(selection.tables)
        only = None if selection.fallback else frozenset(selection.tables)
    context = PromptContext(
        schema=load_schema_context(only),
        semantic=load_semantic_context(only),
        today=today,
        data_start=data_start,
        data_end=data_end,
        time_ranges=format_time_ranges(periods),
    )
    trace.prompt_chars = len(render_text_to_sql_prompt(question, context))
    started = time.perf_counter()
    try:
        draft = generator.generate(question, context)
    finally:
        trace.llm_ms = _elapsed_ms(started)

    if draft.decision == "refuse":
        assert draft.refusal_reason is not None  # guaranteed by SQLDraft's validator
        error = REFUSAL_ERRORS[draft.refusal_reason]
        raise error(f"LLM refused ({draft.refusal_reason}): {draft.explanation}")
    if draft.sql is None:  # unreachable: SQLDraft requires sql for answers
        raise LLMOutputError("Answer without SQL")

    trace.draft_sql = draft.sql
    sql = validate_sql(draft.sql)
    check_periods_are_used(sql, periods)
    trace.executed_sql = sql
    started = time.perf_counter()
    try:
        result = execute_readonly_query(
            settings.bank_db_path,
            sql,
            timeout_seconds=settings.sql_timeout_seconds,
            max_rows=settings.sql_max_rows,
        )
    finally:
        trace.sql_ms = _elapsed_ms(started)
    return TextToSQLResult(
        question=question,
        sql=sql,
        explanation=draft.explanation,
        assumptions=(*period_assumptions(periods, data_start, data_end, today),
                     *draft.assumptions),
        result=result,
    )
