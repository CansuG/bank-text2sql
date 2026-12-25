import uuid
from collections.abc import Awaitable, Callable

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.api.v1.query import router as query_router
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import configure_logging
from app.schemas.query import ErrorResponse

settings = get_settings()
configure_logging(settings.log_level, settings.log_format)
logger = structlog.get_logger()

app = FastAPI(title="bank-text2sql", version="0.1.0")
app.include_router(query_router)


@app.middleware("http")
async def request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Give every request an id (log lines, audit row, X-Request-ID header).

    Also the last line of defence: any exception that is not an AppError becomes the JSON
    error format with a generic message; the traceback goes to the log only.
    """
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("unhandled_error", path=request.url.path)
        body = ErrorResponse(error_code=AppError.error_code, message=AppError.user_message)
        response = JSONResponse(status_code=500, content=body.model_dump())
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(AppError)
async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
    """Users get the safe message; the technical detail goes to the log only."""
    logger.warning(
        "request_failed", error_code=exc.error_code, detail=exc.detail, path=request.url.path
    )
    body = ErrorResponse(error_code=exc.error_code, message=exc.user_message)
    return JSONResponse(status_code=exc.status_code, content=body.model_dump())


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check: confirms the API process is up."""
    return {"status": "ok"}
