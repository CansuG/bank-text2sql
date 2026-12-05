import structlog
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.v1.query import router as query_router
from app.core.exceptions import AppError
from app.schemas.query import ErrorResponse

logger = structlog.get_logger()

app = FastAPI(title="bank-text2sql", version="0.1.0")
app.include_router(query_router)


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
