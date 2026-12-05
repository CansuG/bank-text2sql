"""Request and response models for the text-to-SQL API."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
# SQLite returns only these Python types for the column types in our schema.
CellValue = str | int | float | None


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Question


class QueryResponse(BaseModel):
    question: str
    sql: str
    explanation: str
    # How the model read ambiguous parts of the question (e.g. the period it chose), in Turkish.
    assumptions: list[str]
    columns: list[str]
    rows: list[list[CellValue]]
    row_count: int
    truncated: bool
    elapsed_ms: float


class ErrorResponse(BaseModel):
    error_code: str
    message: str
