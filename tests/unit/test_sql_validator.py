import pytest

from app.core.exceptions import QueryNotAllowedError
from app.pipeline.steps.sql_validator import validate_sql


@pytest.mark.parametrize("sql", [
    "SELECT 1",
    "SELECT customer_type, COUNT(*) FROM customers GROUP BY customer_type",
    "SELECT c.segment, SUM(a.balance) FROM customers c "
    "JOIN accounts a ON a.customer_id = c.customer_id GROUP BY c.segment",
    "WITH recent AS (SELECT * FROM transactions WHERE txn_date >= '2025-01-01') "
    "SELECT COUNT(*) FROM recent",
    "SELECT city FROM customers UNION SELECT 'X'",
    "SELECT 1;",
])
def test_select_queries_pass(sql: str) -> None:
    assert validate_sql(sql).upper().startswith(("SELECT", "WITH"))


@pytest.mark.parametrize("sql", [
    "INSERT INTO products VALUES (99, 'X', 'x', 'LOAN', 'ALL', 'TRY')",
    "INSERT INTO products SELECT * FROM products",
    "REPLACE INTO products VALUES (1)",
    "UPDATE customers SET city = 'X'",
    "DELETE FROM loans",
    "DROP TABLE loans",
    "CREATE TABLE evil (x)",
    "ALTER TABLE loans ADD COLUMN x",
    "PRAGMA query_only = OFF",
    "ATTACH DATABASE ':memory:' AS other",
    "VACUUM",
    "BEGIN",
])
def test_writes_and_non_queries_are_rejected(sql: str) -> None:
    with pytest.raises(QueryNotAllowedError):
        validate_sql(sql)


@pytest.mark.parametrize("sql", [
    "SELECT 1; SELECT 2",
    "SELECT 1; DROP TABLE loans",
    "SELECT * FROM loans; DELETE FROM loans;",
])
def test_multiple_statements_are_rejected(sql: str) -> None:
    with pytest.raises(QueryNotAllowedError):
        validate_sql(sql)


@pytest.mark.parametrize("sql", [
    "WITH gone AS (DELETE FROM loans RETURNING *) SELECT * FROM gone",
    "SELECT * INTO loans_copy FROM loans",
])
def test_writes_hidden_inside_a_select_are_rejected(sql: str) -> None:
    with pytest.raises(QueryNotAllowedError):
        validate_sql(sql)


@pytest.mark.parametrize("sql", ["", "   ", ";", "SELEC 1"])
def test_empty_or_unparseable_input_is_rejected(sql: str) -> None:
    with pytest.raises(QueryNotAllowedError):
        validate_sql(sql)


def test_comments_are_stripped_from_the_executed_sql() -> None:
    assert validate_sql("SELECT 1 -- ; DROP TABLE loans") == "SELECT 1"
