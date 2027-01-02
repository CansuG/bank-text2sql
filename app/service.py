"""Answer one question and record it: the entry point shared by REST and MCP.

Every entry point (POST /api/v1/query, the MCP tool) calls `answer_question`, so the audit
rule is the same for all of them: one audit row per question, answered, refused or failed,
and no answer without that row.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

import structlog

from app.audit.store import AuditRecord, write_audit_record
from app.core.config import Settings
from app.core.exceptions import AppError, QuestionRejectedError
from app.llm.base import SQLGenerator
from app.pipeline.text_to_sql import QueryTrace, TextToSQLResult, run_text_to_sql

logger = structlog.get_logger()

Channel = Literal["rest", "mcp"]


@dataclass(frozen=True)
class LLMIdentity:
    """Which model answers, for the audit row. `source`: the server's settings, or a request."""

    provider: str
    model: str
    source: Literal["server", "request"]


def answer_question(
    question: str,
    get_generator: Callable[[], SQLGenerator],
    settings: Settings,
    *,
    request_id: str,
    channel: Channel,
    llm: LLMIdentity | None = None,
) -> TextToSQLResult:
    """Run the text-to-SQL pipeline for one question, then log it and write its audit row.

    `get_generator` is called inside the audited block, so a provider that is not configured
    (LLMNotConfiguredError) is recorded like any other failure. If the audit write fails,
    AuditUnavailableError replaces the answer or the original error. `llm` defaults to the
    server's LLM settings.
    """
    llm = llm or LLMIdentity(settings.llm_provider, settings.llm_model, "server")
    trace = QueryTrace()
    started_at = datetime.now(UTC)
    started = time.perf_counter()
    status, error_code = "failed", "INTERNAL_ERROR"
    result: TextToSQLResult | None = None
    try:
        result = run_text_to_sql(question, get_generator(), settings, trace=trace)
        status, error_code = "answered", ""
        return result
    except QuestionRejectedError as exc:
        status, error_code = "refused", exc.error_code
        raise
    except AppError as exc:
        error_code = exc.error_code
        raise
    finally:
        total_ms = round((time.perf_counter() - started) * 1000, 1)
        row_count = len(result.result.rows) if result else None
        logger.info("query_completed", channel=channel, outcome=status,
                    error_code=error_code or None, row_count=row_count, total_ms=total_ms)
        write_audit_record(settings.audit_db_path, AuditRecord(
            request_id=request_id,
            channel=channel,
            ts=started_at.isoformat(timespec="milliseconds"),
            question=question,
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
            llm_provider=llm.provider if trace.llm_ms is not None else None,
            llm_model=llm.model if trace.llm_ms is not None else None,
            llm_source=llm.source,
            draft_sql=trace.draft_sql,
            executed_sql=trace.executed_sql,
            row_count=row_count,
            truncated=result.result.truncated if result else None,
            llm_ms=trace.llm_ms,
            sql_ms=trace.sql_ms,
            total_ms=total_ms,
        ))
