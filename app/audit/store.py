"""Append-only audit trail of text-to-SQL requests, in its own SQLite file.

One row per question, from POST /api/v1/query or the MCP tool (`channel`): answered,
refused or failed. Result rows are never stored, only their count; nor is an API key sent
with a request, only that one was used (`llm_source`). Long digit runs in the question
(national ID and tax numbers) are masked before anything is written.

The bank database stays read-only; the audit trail lives at AUDIT_DB_PATH. A failed write
raises AuditUnavailableError: without an audit record the service gives no answer.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import astuple, dataclass, fields
from pathlib import Path

from app.core.exceptions import AuditUnavailableError

SCHEMA = """
CREATE TABLE IF NOT EXISTS query_audit (
    id             INTEGER PRIMARY KEY,
    request_id     TEXT NOT NULL,
    channel        TEXT CHECK (channel IN ('rest', 'mcp')),  -- NULL in rows before MCP
    ts             TEXT NOT NULL,          -- UTC, ISO-8601
    question       TEXT NOT NULL,          -- with identifiers masked
    outcome        TEXT NOT NULL CHECK (outcome IN ('answered', 'refused', 'failed')),
    error_code     TEXT,
    guardrail_rule TEXT,
    periods        TEXT,                   -- JSON list of resolved periods
    selected_tables TEXT,                  -- JSON list; NULL when schema retrieval is off
    prompt_chars   INTEGER,
    llm_provider   TEXT,
    llm_model      TEXT,
    llm_source     TEXT CHECK (llm_source IN ('server', 'request')),  -- whose LLM settings
    draft_sql      TEXT,                   -- raw LLM SQL, also when it was rejected
    executed_sql   TEXT,                   -- validated SQL sent to the database
    row_count      INTEGER,
    truncated      INTEGER,
    llm_ms         REAL,
    sql_ms         REAL,
    total_ms       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_query_audit_ts ON query_audit (ts);
CREATE INDEX IF NOT EXISTS idx_query_audit_request ON query_audit (request_id);
"""

# Columns added after the first release: (name, type). Older audit files get them on write.
_ADDED_COLUMNS = (
    ("selected_tables", "TEXT"),
    ("prompt_chars", "INTEGER"),
    ("channel", "TEXT CHECK (channel IN ('rest', 'mcp'))"),
    ("llm_source", "TEXT CHECK (llm_source IN ('server', 'request'))"),
)

# 10 digits: tax number (VKN); 11 digits: national ID (TCKN). Amounts and years are shorter.
_IDENTIFIER = re.compile(r"(?<!\d)\d{10,11}(?!\d)")
MASK = "[MASKED]"


@dataclass(frozen=True)
class AuditRecord:
    request_id: str
    channel: str  # "rest" or "mcp": the entry point the question came through
    ts: str
    question: str
    outcome: str
    error_code: str | None
    guardrail_rule: str | None
    periods: str | None
    selected_tables: str | None
    prompt_chars: int | None
    llm_provider: str | None
    llm_model: str | None
    llm_source: str | None  # "server" (LLM_* settings) or "request" (the caller's own key)
    draft_sql: str | None
    executed_sql: str | None
    row_count: int | None
    truncated: bool | None
    llm_ms: float | None
    sql_ms: float | None
    total_ms: float


def mask_identifiers(text: str) -> str:
    return _IDENTIFIER.sub(MASK, text)


_COLUMNS = [f.name for f in fields(AuditRecord)]
_INSERT = (f"INSERT INTO query_audit ({', '.join(_COLUMNS)}) "
           f"VALUES ({', '.join('?' for _ in _COLUMNS)})")


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    existing = {row[1] for row in conn.execute("PRAGMA table_info(query_audit)")}
    for name, sql_type in _ADDED_COLUMNS:
        if name not in existing:
            conn.execute(f"ALTER TABLE query_audit ADD COLUMN {name} {sql_type}")


def write_audit_record(db_path: Path, record: AuditRecord) -> None:
    """Append one record, or raise AuditUnavailableError."""
    values = list(astuple(record))
    values[_COLUMNS.index("question")] = mask_identifiers(record.question)
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        # The timeout is SQLite's busy timeout: requests run in parallel worker threads.
        conn = sqlite3.connect(db_path, timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            _add_missing_columns(conn)
            with conn:
                conn.execute(_INSERT, values)
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        raise AuditUnavailableError(f"audit write to {db_path} failed: {exc}") from exc
