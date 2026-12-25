import sqlite3
from pathlib import Path

import pytest

from app.audit.store import AuditRecord, mask_identifiers, write_audit_record
from app.core.exceptions import AuditUnavailableError


def record(**changes: object) -> AuditRecord:
    values: dict[str, object] = {
        "request_id": "r-1", "ts": "2026-12-26T10:00:00.000+00:00",
        "question": "Kaç müşteri var?", "outcome": "answered", "error_code": None,
        "guardrail_rule": None, "periods": None, "llm_provider": "gemini",
        "llm_model": "m", "draft_sql": "SELECT 1", "executed_sql": "SELECT 1",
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
