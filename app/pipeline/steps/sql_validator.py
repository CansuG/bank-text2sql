"""AST-level validation of LLM-generated SQL, before it reaches the database.

This is the check that runs before execution; the SQLite authorizer in app.db.connection
is the last line of defense at execution time. Both must reject writes on their own.

Rules:
    1. The input parses (SQLite dialect) into exactly one statement.
    2. That statement is a query (SELECT, or a set operation such as UNION).
    3. No node anywhere in the tree is a write, DDL, PRAGMA, ATTACH, transaction
       or unparsed command (e.g. DML hidden inside a CTE, or SELECT ... INTO).

The SQL that is returned is regenerated from the validated AST, without comments,
so the database executes exactly what was checked, not the raw LLM text.
"""

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from app.core.exceptions import QueryNotAllowedError

DIALECT = "sqlite"

FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.TruncateTable,
    exp.Pragma,
    exp.Attach,
    exp.Detach,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Command,
    exp.Into,
)


def validate_sql(sql: str) -> str:
    """Return a safe, normalized SELECT statement or raise QueryNotAllowedError."""
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except SqlglotError as exc:
        raise QueryNotAllowedError(f"SQL could not be parsed: {exc}") from exc

    if not statements:
        raise QueryNotAllowedError("Empty SQL")
    if len(statements) > 1:
        raise QueryNotAllowedError(f"Expected one statement, got {len(statements)}")

    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise QueryNotAllowedError(f"Only SELECT queries are allowed, got {type(tree).__name__}")

    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise QueryNotAllowedError(f"Forbidden construct in query: {type(node).__name__}")

    return tree.sql(dialect=DIALECT, comments=False)
