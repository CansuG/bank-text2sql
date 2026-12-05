"""Application error hierarchy.

Each error carries the HTTP status and a user-facing message, so a single
exception handler can turn any AppError into a consistent API response.
`detail` is for logs only and is never shown to the user.
"""

from typing import ClassVar


class AppError(Exception):
    status_code: ClassVar[int] = 500
    error_code: ClassVar[str] = "INTERNAL_ERROR"
    user_message: ClassVar[str] = "Beklenmeyen bir hata oluştu."

    def __init__(self, detail: str = "") -> None:
        super().__init__(detail or self.user_message)
        self.detail = detail


class QueryNotAllowedError(AppError):
    """The query tried something the read-only sandbox forbids."""

    status_code = 400
    error_code = "QUERY_NOT_ALLOWED"
    user_message = "Bu sorgu güvenlik kuralları nedeniyle çalıştırılamaz."


class QueryExecutionError(AppError):
    status_code = 500
    error_code = "QUERY_FAILED"
    user_message = "Sorgu çalıştırılırken bir hata oluştu."


class QueryTimeoutError(QueryExecutionError):
    status_code = 504
    error_code = "QUERY_TIMEOUT"
    user_message = "Sorgu zaman aşımına uğradı. Lütfen soruyu daraltmayı deneyin."


class DatabaseUnavailableError(AppError):
    """The bank database file is missing or cannot be opened (a deployment problem)."""

    status_code = 503
    error_code = "DATABASE_UNAVAILABLE"
    user_message = "Veritabanına şu anda erişilemiyor. Lütfen daha sonra tekrar deneyin."


class LLMOutputError(AppError):
    """The LLM answered, but its output did not pass schema validation."""

    status_code = 502
    error_code = "LLM_INVALID_OUTPUT"
    user_message = "Soru için geçerli bir sorgu üretilemedi. Lütfen farklı ifade etmeyi deneyin."


class LLMNotConfiguredError(AppError):
    """No LLM client is configured for this deployment."""

    status_code = 503
    error_code = "LLM_NOT_CONFIGURED"
    user_message = "Dil modeli bağlantısı yapılandırılmamış."


class LLMUnavailableError(AppError):
    """The LLM provider could not be reached or rejected the request (network, quota, auth)."""

    status_code = 502
    error_code = "LLM_UNAVAILABLE"
    user_message = "Dil modeli servisine şu anda ulaşılamıyor. Lütfen daha sonra tekrar deneyin."
