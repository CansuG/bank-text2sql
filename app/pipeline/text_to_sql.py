"""Minimal text-to-SQL pipeline: draft (LLM) -> validate (AST) -> execute (read-only).

Only the first step is non-deterministic. Everything after it is plain code, and a
failure at any step raises an AppError subclass that the API turns into a response.
"""

from dataclasses import dataclass

from app.core.config import Settings
from app.db.connection import QueryResult, execute_readonly_query
from app.llm.base import SQLGenerator
from app.llm.schema_context import load_schema_context
from app.pipeline.steps.sql_validator import validate_sql


@dataclass(frozen=True)
class TextToSQLResult:
    question: str
    sql: str  # the validated SQL that was actually executed
    explanation: str
    result: QueryResult


def run_text_to_sql(question: str, generator: SQLGenerator, settings: Settings) -> TextToSQLResult:
    draft = generator.generate(question, load_schema_context())
    sql = validate_sql(draft.sql)
    result = execute_readonly_query(
        settings.bank_db_path,
        sql,
        timeout_seconds=settings.sql_timeout_seconds,
        max_rows=settings.sql_max_rows,
    )
    return TextToSQLResult(
        question=question, sql=sql, explanation=draft.explanation, result=result
    )
