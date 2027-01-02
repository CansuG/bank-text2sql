"""Request and response models for the text-to-SQL API."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, model_validator

Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
# A Gemini model id becomes part of a URL path, so only id characters are allowed.
ModelName = Annotated[str, StringConstraints(
    strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$"
)]
# SQLite returns only these Python types for the column types in our schema.
CellValue = str | int | float | None


class LLMChoice(BaseModel):
    """The provider and model for one request, with the caller's own key for a hosted one.

    There is no address field: a local provider is reached only at LLM_BASE_URL (SSRF).
    The key is a SecretStr, so it never shows in a repr or a log line, and it is never stored.
    """

    model_config = ConfigDict(extra="forbid")

    provider: Literal["gemini", "ollama"]
    model: ModelName
    api_key: SecretStr | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _key_matches_provider(self) -> Self:
        if ".." in self.model:
            raise ValueError("model must not contain '..'")
        has_key = bool(self.api_key and self.api_key.get_secret_value().strip())
        if self.provider == "gemini" and not has_key:
            raise ValueError("api_key is required for gemini")
        if self.provider == "ollama" and self.api_key is not None:
            raise ValueError("api_key is not used for ollama")
        return self


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Question
    # Absent: the server's own LLM settings (LLM_PROVIDER, LLM_MODEL, LLM_API_KEY).
    llm: LLMChoice | None = None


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
