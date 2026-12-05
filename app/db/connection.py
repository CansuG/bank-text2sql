"""Read-only execution of untrusted (LLM-generated) SQL against the bank database.

Independent layers, each covering a gap the others leave:
    1. mode=ro URI       -> the file itself is opened read-only.
    2. query_only pragma -> SQLite refuses writes on this connection.
    3. authorizer        -> whitelist: only SELECT / column reads / functions;
                            PII columns, ATTACH, PRAGMA and everything else denied.
    4. progress handler  -> wall-clock timeout for runaway queries.
Plus a row cap, so a huge result set cannot exhaust memory.
"""

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from app.core.exceptions import (
    DatabaseUnavailableError,
    QueryExecutionError,
    QueryNotAllowedError,
    QueryTimeoutError,
)

# (table, column) pairs that must never leave the database at row level.
PII_COLUMNS: frozenset[tuple[str, str]] = frozenset({
    ("customers", "full_name"),
    ("customers", "national_id"),
    ("customers", "tax_no"),
})

ALLOWED_ACTIONS: frozenset[int] = frozenset({
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
})

PROGRESS_CHECK_EVERY_N_OPS = 10_000


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[tuple[object, ...]]
    truncated: bool  # True when the query returned more than max_rows rows
    elapsed_ms: float


def _authorizer(
    action: int, arg1: str | None, arg2: str | None, db_name: str | None, trigger: str | None
) -> int:
    if action not in ALLOWED_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_READ and (arg1, arg2) in PII_COLUMNS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def open_readonly(db_path: Path) -> sqlite3.Connection:
    # is_file(), not exists(): a directory would pass exists() and fail later in sqlite.
    if not db_path.is_file():
        raise DatabaseUnavailableError(f"Database file not found: {db_path}")
    try:
        conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
        conn.execute("PRAGMA query_only = ON")  # must run before the authorizer bans PRAGMA
    except sqlite3.Error as exc:
        raise DatabaseUnavailableError(f"Cannot open database {db_path}: {exc}") from exc
    conn.set_authorizer(_authorizer)
    return conn


def execute_readonly_query(
    db_path: Path, sql: str, *, timeout_seconds: float = 5.0, max_rows: int = 1000
) -> QueryResult:
    conn = open_readonly(db_path)
    deadline = time.monotonic() + timeout_seconds
    conn.set_progress_handler(
        lambda: int(time.monotonic() > deadline), PROGRESS_CHECK_EVERY_N_OPS
    )
    started = time.perf_counter()
    try:
        cursor = conn.execute(sql)
        rows = cursor.fetchmany(max_rows + 1)
        columns = [col[0] for col in cursor.description or []]
    # Older Pythons raise sqlite3.Warning (not an sqlite3.Error) for multiple statements.
    except (sqlite3.Error, sqlite3.Warning) as exc:
        raise _classify(exc) from exc
    finally:
        conn.close()

    return QueryResult(
        columns=columns,
        rows=rows[:max_rows],
        truncated=len(rows) > max_rows,
        elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
    )


def _classify(exc: Exception) -> Exception:
    """Map a raw sqlite3 error to the application's error hierarchy."""
    message = str(exc).lower()
    if "interrupted" in message:
        return QueryTimeoutError(str(exc))
    if any(marker in message for marker in (
        "not authorized", "prohibited", "readonly", "one statement at a time",
    )):
        return QueryNotAllowedError(str(exc))
    return QueryExecutionError(str(exc))
