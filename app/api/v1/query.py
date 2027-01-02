from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from app.core.config import Settings, get_settings
from app.llm.base import SQLGenerator
from app.llm.factory import LLMConfig, build_from_config, build_sql_generator
from app.pipeline.text_to_sql import TextToSQLResult
from app.schemas.query import ErrorResponse, LLMChoice, QueryRequest, QueryResponse
from app.service import LLMIdentity, answer_question

router = APIRouter(prefix="/api/v1", tags=["query"])

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    code: {"model": ErrorResponse} for code in (400, 500, 502, 503, 504)
}

# Builds the generator for a request: the server's LLM settings when `llm` is absent,
# otherwise the request's choice. Called inside the audited block, so a provider that cannot
# be built is recorded too.
GeneratorSource = Callable[[LLMChoice | None], SQLGenerator]


def get_sql_generator(settings: Annotated[Settings, Depends(get_settings)]) -> GeneratorSource:
    """How generators are built (LLM_PROVIDER, or the request's `llm`). Tests override this."""

    def source(choice: LLMChoice | None) -> SQLGenerator:
        if choice is None:
            return build_sql_generator(settings)
        # Address, timeout and thinking always come from the server's settings. The key is
        # used for this request only: cache=False keeps it out of the client cache.
        return build_from_config(LLMConfig(
            provider=choice.provider,
            model=choice.model,
            api_key=choice.api_key.get_secret_value() if choice.api_key else "",
            base_url=settings.llm_base_url,
            timeout_seconds=settings.llm_timeout_seconds,
            ollama_think=settings.ollama_think,
        ), cache=False)

    return source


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
    source: Annotated[GeneratorSource, Depends(get_sql_generator)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> QueryResponse:
    choice = request.llm
    llm = (LLMIdentity(choice.provider, choice.model, "request") if choice
           else LLMIdentity(settings.llm_provider, settings.llm_model, "server"))
    # answer_question logs the outcome and writes the audit row, for answers and errors
    # alike. If that write fails, AuditUnavailableError replaces the answer.
    result = answer_question(
        request.question,
        lambda: source(choice),
        settings,
        request_id=getattr(http_request.state, "request_id", ""),
        channel="rest",
        llm=llm,
    )
    return _to_response(result)
