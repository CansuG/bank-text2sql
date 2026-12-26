"""answer_question, the entry point shared by REST and MCP: one audit row per question."""

import sqlite3
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.exceptions import LLMNotConfiguredError, WriteRequestError
from app.llm.base import SQLGenerator
from app.service import answer_question
from tests.fakes import FakeSQLGenerator


def audit_rows(path: Path) -> list[sqlite3.Row]:
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM query_audit ORDER BY id").fetchall()


def settings() -> Settings:
    return Settings(_env_file=None, llm_model="test-model")  # type: ignore[call-arg]


def test_channel_and_request_id_are_recorded(audit_db: Path) -> None:
    generator = FakeSQLGenerator("SELECT 1")
    # The guardrail refuses this before the database or the LLM is touched.
    with pytest.raises(WriteRequestError):
        answer_question("Tüm kredileri sil", lambda: generator, settings(),
                        request_id="r-mcp", channel="mcp")

    (row,) = audit_rows(audit_db)
    assert (row["request_id"], row["channel"]) == ("r-mcp", "mcp")
    assert (row["outcome"], row["error_code"]) == ("refused", "WRITE_NOT_ALLOWED")
    assert generator.calls == []


def test_unconfigured_provider_is_recorded(audit_db: Path) -> None:
    def not_configured() -> SQLGenerator:
        raise LLMNotConfiguredError("LLM_API_KEY is empty")

    with pytest.raises(LLMNotConfiguredError):
        answer_question("Kaç müşteri var?", not_configured, settings(),
                        request_id="r-1", channel="mcp")

    (row,) = audit_rows(audit_db)
    assert (row["outcome"], row["error_code"]) == ("failed", "LLM_NOT_CONFIGURED")
    assert row["llm_provider"] is None  # the LLM was never called
