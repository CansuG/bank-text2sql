import sqlite3
from pathlib import Path

import pytest

from app.audit.store import AuditRecord, mask_identifiers, write_audit_record
from app.core.exceptions import AuditUnavailableError


def record(**changes: object) -> AuditRecord:
    values: dict[str, object] = {
        "request_id": "r-1", "channel": "rest", "ts": "2026-12-26T10:00:00.000+00:00",
        "question": "Kaç müşteri var?", "outcome": "answered", "error_code": None,
        "guardrail_rule": None, "periods": None, "selected_tables": None,
        "prompt_chars": None, "llm_provider": "gemini",
        "llm_model": "m", "llm_source": "server",
        "draft_sql": "SELECT 1", "executed_sql": "SELECT 1",
        "row_count": 1, "truncated": False, "llm_ms": 10.0, "sql_ms": 1.0, "total_ms": 12.0,
    }
    values.update(changes)
    return AuditRecord(**values)  # type: ignore[arg-type]


def rows(path: Path) -> list[sqlite3.Row]:
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM query_audit ORDER BY id").fetchall()


def test_records_are_appended(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "audit.db"  # the folder is created on first write
    write_audit_record(path, record())
    write_audit_record(path, record(request_id="r-2", outcome="refused",
                                    error_code="WRITE_NOT_ALLOWED", guardrail_rule="write_verb"))

    first, second = rows(path)
    assert (first["request_id"], first["outcome"], first["row_count"]) == ("r-1", "answered", 1)
    assert (second["error_code"], second["guardrail_rule"]) == ("WRITE_NOT_ALLOWED", "write_verb")


def test_database_uses_wal(tmp_path: Path) -> None:
    path = tmp_path / "audit.db"
    write_audit_record(path, record())
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_identifiers_in_the_question_are_masked(tmp_path: Path) -> None:
    path = tmp_path / "audit.db"
    write_audit_record(path, record(question="12345678901 ve 1234567890 numaralı müşteriler"))
    assert rows(path)[0]["question"] == "[MASKED] ve [MASKED] numaralı müşteriler"


@pytest.mark.parametrize("text", ["2025 yılında 1000 TL üstü", "123456789 adet", "123456789012"])
def test_short_and_long_numbers_are_kept(text: str) -> None:
    assert mask_identifiers(text) == text


def test_write_failure_raises_audit_unavailable(tmp_path: Path) -> None:
    folder = tmp_path / "audit.db"
    folder.mkdir()  # a folder where the file should be
    with pytest.raises(AuditUnavailableError):
        write_audit_record(folder, record())


def test_old_audit_file_gets_the_new_columns(tmp_path: Path) -> None:
    path = tmp_path / "audit.db"
    with sqlite3.connect(path) as conn:  # the table as it was before schema retrieval
        conn.execute(
            "CREATE TABLE query_audit (id INTEGER PRIMARY KEY, request_id TEXT NOT NULL, "
            "ts TEXT NOT NULL, question TEXT NOT NULL, outcome TEXT NOT NULL, "
            "error_code TEXT, guardrail_rule TEXT, periods TEXT, llm_provider TEXT, "
            "llm_model TEXT, draft_sql TEXT, executed_sql TEXT, row_count INTEGER, "
            "truncated INTEGER, llm_ms REAL, sql_ms REAL, total_ms REAL NOT NULL)"
        )
        conn.execute("INSERT INTO query_audit (request_id, ts, question, outcome, total_ms) "
                     "VALUES ('old', 't', 'q', 'answered', 1.0)")
    write_audit_record(path, record(selected_tables='["loans"]', prompt_chars=1234,
                                    channel="mcp", llm_source="request"))

    old, new = rows(path)
    assert (old["selected_tables"], old["channel"], old["llm_source"]) == (None, None, None)
    assert (new["selected_tables"], new["prompt_chars"]) == ('["loans"]', 1234)
    assert (new["channel"], new["llm_source"]) == ("mcp", "request")


def test_unknown_channel_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(AuditUnavailableError):
        write_audit_record(tmp_path / "audit.db", record(channel="email"))


def test_unknown_llm_source_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(AuditUnavailableError):
        write_audit_record(tmp_path / "audit.db", record(llm_source="browser"))
