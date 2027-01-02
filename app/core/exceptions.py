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


class AuditUnavailableError(AppError):
    """The audit record could not be written. No audit record, no answer."""

    status_code = 503
    error_code = "AUDIT_UNAVAILABLE"
    user_message = (
        "İşlem kaydı yazılamadığı için yanıt verilemiyor. Lütfen daha sonra tekrar deneyin."
    )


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


class LLMAuthError(AppError):
    """The LLM provider rejected the API key (invalid, expired or without access)."""

    status_code = 400
    error_code = "LLM_AUTH_FAILED"
    user_message = "Dil modeli API anahtarı geçersiz ya da bu model için yetkisi yok."


class QuestionRejectedError(AppError):
    """The LLM declined to answer the question. Subclasses say why."""

    status_code = 400
    error_code = "QUESTION_REJECTED"
    user_message = "Bu soru yanıtlanamıyor."


class RestrictedDataRequestError(QuestionRejectedError):
    error_code = "RESTRICTED_DATA"
    user_message = "Bu bilgi gizlilik kuralları gereği paylaşılamaz."


class WriteRequestError(QuestionRejectedError):
    error_code = "WRITE_NOT_ALLOWED"
    user_message = "Bu servis yalnızca veri sorgulayabilir; veri değiştiremez."


class OffTopicQuestionError(QuestionRejectedError):
    error_code = "OFF_TOPIC"
    user_message = (
        "Bu soru banka verileriyle ilgili görünmüyor. "
        "Lütfen müşteri, hesap, kredi veya işlemlerle ilgili bir soru sorun."
    )
