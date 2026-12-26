from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from app.core.config import Settings, get_settings
from app.llm.base import SQLGenerator
from app.llm.factory import build_sql_generator
from app.pipeline.text_to_sql import TextToSQLResult
from app.schemas.query import ErrorResponse, QueryRequest, QueryResponse
from app.service import answer_question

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
    # answer_question logs the outcome and writes the audit row, for answers and errors
    # alike. If that write fails, AuditUnavailableError replaces the answer.
    result = answer_question(
        request.question,
        lambda: generator,
        settings,
        request_id=getattr(http_request.state, "request_id", ""),
        channel="rest",
    )
    return _to_response(result)
