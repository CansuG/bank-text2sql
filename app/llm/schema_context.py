"""Builds the schema description the LLM sees, derived from app/db/schema.sql.

PII columns are removed, together with any table constraint that mentions them,
so the model never learns their names and cannot be steered into selecting them.
The SQLite authorizer still blocks PII reads at execution time.
"""

from functools import lru_cache
from pathlib import Path

import sqlglot
from sqlglot import exp

from app.db.connection import PII_COLUMNS

SCHEMA_SQL_PATH = Path(__file__).resolve().parent.parent / "db" / "schema.sql"


def build_schema_context(
    schema_sql: str,
    hidden: frozenset[tuple[str, str]],
    only: frozenset[str] | None = None,
) -> str:
    """CREATE TABLE statements without PII; with `only`, just those tables (schema order)."""
    tables: list[str] = []
    for statement in sqlglot.parse(schema_sql, read="sqlite"):
        if not (isinstance(statement, exp.Create) and statement.kind == "TABLE"):
            continue
        schema = statement.this
        table = schema.this.name
        if only is not None and table not in only:
            continue
        hidden_cols = {col for tbl, col in hidden if tbl == table}

        def is_hidden(node: exp.Expression, cols: set[str] = hidden_cols) -> bool:
            if isinstance(node, exp.ColumnDef):
                return node.name in cols
            return any(c.name in cols for c in node.find_all(exp.Column, exp.Identifier))

        schema.set("expressions", [e for e in schema.expressions if not is_hidden(e)])
        tables.append(statement.sql(dialect="sqlite", pretty=True, comments=False) + ";")
    return "\n\n".join(tables)


@lru_cache
def load_schema_context(only: frozenset[str] | None = None) -> str:
    return build_schema_context(SCHEMA_SQL_PATH.read_text(encoding="utf-8"), PII_COLUMNS, only)
