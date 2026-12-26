import json
import time
from datetime import UTC, datetime
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Request

from app.audit.store import AuditRecord, write_audit_record
from app.core.config import Settings, get_settings
from app.core.exceptions import AppError, QuestionRejectedError
from app.llm.base import SQLGenerator
from app.llm.factory import build_sql_generator
from app.pipeline.text_to_sql import QueryTrace, TextToSQLResult, run_text_to_sql
from app.schemas.query import ErrorResponse, QueryRequest, QueryResponse

logger = structlog.get_logger()

router = APIRouter(prefix="/api/v1", tags=["query"])

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    code: {"model": ErrorResponse} for code in (400, 500, 502, 503, 504)
}


def get_sql_generator(settings: Annotated[Settings, Depends(get_settings)]) -> SQLGenerator:
    """The configured provider's client (LLM_PROVIDER). Tests override this dependency."""
    return build_sql_generator(settings)


def _to_response(outcome: TextToSQLResult) -> QueryResponse:
    return QueryResponse(
        question=outcome.question,
        sql=outcome.sql,
        explanation=outcome.explanation,
        assumptions=list(outcome.assumptions),
        columns=outcome.result.columns,
        rows=[list(row) for row in outcome.result.rows],
        row_count=len(outcome.result.rows),
        truncated=outcome.result.truncated,
        elapsed_ms=outcome.result.elapsed_ms,
    )


# Plain `def`: FastAPI runs it in a worker thread, so blocking SQLite calls are fine.
@router.post("/query", response_model=QueryResponse, responses=ERROR_RESPONSES)
def query(
    request: QueryRequest,
    http_request: Request,
    generator: Annotated[SQLGenerator, Depends(get_sql_generator)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> QueryResponse:
    trace = QueryTrace()
    started_at = datetime.now(UTC)
    started = time.perf_counter()
    status, error_code = "failed", "INTERNAL_ERROR"
    result: TextToSQLResult | None = None
    try:
        result = run_text_to_sql(request.question, generator, settings, trace=trace)
        status, error_code = "answered", ""
        return _to_response(result)
    except QuestionRejectedError as exc:
        status, error_code = "refused", exc.error_code
        raise
    except AppError as exc:
        error_code = exc.error_code
        raise
    finally:
        # Runs for answers and errors alike. If the write fails, AuditUnavailableError
        # replaces the answer: no audit record, no answer.
        total_ms = round((time.perf_counter() - started) * 1000, 1)
        row_count = len(result.result.rows) if result else None
        logger.info("query_completed", outcome=status, error_code=error_code or None,
                    row_count=row_count, total_ms=total_ms)
        write_audit_record(settings.audit_db_path, AuditRecord(
            request_id=getattr(http_request.state, "request_id", ""),
            ts=started_at.isoformat(timespec="milliseconds"),
            question=request.question,
            outcome=status,
            error_code=error_code or None,
            guardrail_rule=trace.guardrail_rule,
            periods=json.dumps(
                [{"text": p.text, "start": p.start.isoformat(), "end": p.end.isoformat()}
                 for p in trace.periods],
                ensure_ascii=False,
            ) if trace.periods else None,
            selected_tables=(json.dumps(trace.selected_tables)
                             if trace.selected_tables is not None else None),
            prompt_chars=trace.prompt_chars,
            llm_provider=settings.llm_provider if trace.llm_ms is not None else None,
            llm_model=settings.llm_model if trace.llm_ms is not None else None,
            draft_sql=trace.draft_sql,
            executed_sql=trace.executed_sql,
            row_count=row_count,
            truncated=result.result.truncated if result else None,
            llm_ms=trace.llm_ms,
            sql_ms=trace.sql_ms,
            total_ms=total_ms,
        ))
