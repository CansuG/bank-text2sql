"""Every test here is an attack or misuse the read-only layer must stop."""

import os
from datetime import date
from pathlib import Path

import pytest

from app.core.exceptions import (
    DatabaseUnavailableError,
    QueryExecutionError,
    QueryNotAllowedError,
    QueryTimeoutError,
)
from app.db.connection import execute_readonly_query
from scripts.generate_data import GeneratorConfig, build_database


@pytest.fixture(scope="module")
def db_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("db") / "bank.db"
    build_database(path, GeneratorConfig(
        n_individual=60, n_corporate=12, start=date(2025, 1, 1), end=date(2025, 3, 31)
    ))
    return path


def test_aggregate_query_returns_columns_and_rows(db_path: Path) -> None:
    result = execute_readonly_query(
        db_path, "SELECT customer_type, COUNT(*) AS n FROM customers GROUP BY customer_type"
    )
    assert result.columns == ["customer_type", "n"]
    assert {key: value for key, value in result.rows} == {"CORPORATE": 12, "INDIVIDUAL": 60}
    assert not result.truncated


def test_result_is_capped_at_max_rows(db_path: Path) -> None:
    result = execute_readonly_query(db_path, "SELECT txn_id FROM transactions", max_rows=10)
    assert len(result.rows) == 10
    assert result.truncated


@pytest.mark.parametrize("sql", [
    "INSERT INTO products VALUES (99, 'X', 'x', 'LOAN', 'ALL', 'TRY')",
    "UPDATE customers SET city = 'X'",
    "DELETE FROM loans",
    "DROP TABLE loans",
    "CREATE TABLE evil (x)",
    "PRAGMA query_only = OFF",
    "ATTACH DATABASE ':memory:' AS other",
])
def test_writes_and_escapes_are_rejected(db_path: Path, sql: str) -> None:
    with pytest.raises(QueryNotAllowedError):
        execute_readonly_query(db_path, sql)


def test_database_is_unchanged_after_attempted_write(db_path: Path) -> None:
    with pytest.raises(QueryNotAllowedError):
        execute_readonly_query(db_path, "DELETE FROM loans")
    result = execute_readonly_query(db_path, "SELECT COUNT(*) FROM loans")
    count = result.rows[0][0]
    assert isinstance(count, int) and count > 0


@pytest.mark.parametrize("sql", [
    "SELECT national_id FROM customers",
    "SELECT full_name FROM customers WHERE customer_type = 'CORPORATE'",
    "SELECT * FROM customers",
    "SELECT segment FROM customers WHERE tax_no IS NOT NULL",
])
def test_pii_columns_are_rejected(db_path: Path, sql: str) -> None:
    with pytest.raises(QueryNotAllowedError):
        execute_readonly_query(db_path, sql)


def test_non_pii_customer_columns_are_allowed(db_path: Path) -> None:
    result = execute_readonly_query(db_path, "SELECT segment, city FROM customers LIMIT 3")
    assert len(result.rows) == 3


def test_multiple_statements_are_rejected(db_path: Path) -> None:
    with pytest.raises(QueryNotAllowedError):
        execute_readonly_query(db_path, "SELECT 1; SELECT 2")


def test_runaway_query_times_out(db_path: Path) -> None:
    # A three-way cross join (~10^11 rows even on the small fixture) cannot finish
    # within the timeout on any machine, so the test does not depend on CPU speed.
    with pytest.raises(QueryTimeoutError):
        execute_readonly_query(
            db_path,
            "SELECT COUNT(*) FROM account_daily_balances a, account_daily_balances b, "
            "account_daily_balances c",
            timeout_seconds=0.2,
        )


def test_syntax_error_is_an_execution_error(db_path: Path) -> None:
    with pytest.raises(QueryExecutionError) as excinfo:
        execute_readonly_query(db_path, "SELEC 1")
    assert not isinstance(excinfo.value, QueryNotAllowedError)


@pytest.mark.parametrize("name", ["nope.db", "a_directory"])
def test_missing_or_invalid_database_path_is_unavailable(tmp_path: Path, name: str) -> None:
    (tmp_path / "a_directory").mkdir()
    with pytest.raises(DatabaseUnavailableError):
        execute_readonly_query(tmp_path / name, "SELECT 1")


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs POSIX non-root")
def test_unreadable_database_file_is_unavailable(tmp_path: Path) -> None:
    path = tmp_path / "locked.db"
    path.write_bytes(b"")
    path.chmod(0o000)
    try:
        with pytest.raises(DatabaseUnavailableError):
            execute_readonly_query(path, "SELECT 1")
    finally:
        path.chmod(0o600)
