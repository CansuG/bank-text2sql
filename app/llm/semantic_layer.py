"""Semantic layer: per-table business docs that go into the LLM prompt next to the schema.

Each `semantic_layer/tables/<table>.toml` describes one table: what it holds, Turkish business
terms, the meaning of coded values, usage rules and example questions with SQL. The docs are
checked against app/db/schema.sql when loaded, so they cannot name a table or column that does
not exist, list a value that a CHECK constraint forbids, or mention a PII column.
"""

import re
import tomllib
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import NoReturn

import sqlglot
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlglot import exp
from sqlglot.errors import SqlglotError

from app.db.connection import PII_COLUMNS
from app.llm.schema_context import SCHEMA_SQL_PATH

SEMANTIC_LAYER_DIR = Path(__file__).resolve().parents[2] / "semantic_layer" / "tables"


class SemanticLayerError(ValueError):
    """A semantic-layer file is invalid or does not match the schema."""


class _Doc(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ColumnDoc(_Doc):
    description: str = ""
    values: dict[str, str] = Field(default_factory=dict)  # coded value -> Turkish meaning


class ExampleQuery(_Doc):
    question: str = Field(min_length=1)
    sql: str = Field(min_length=1)


class TableDoc(_Doc):
    table: str = Field(min_length=1)
    description: str = Field(min_length=1)
    synonyms: list[str] = Field(default_factory=list)  # Turkish business terms for the table
    columns: dict[str, ColumnDoc] = Field(default_factory=dict)
    rules: list[str] = Field(default_factory=list)
    examples: list[ExampleQuery] = Field(default_factory=list)


class _SchemaInfo:
    """Tables, columns and CHECK ... IN (...) value lists parsed from the schema DDL."""

    def __init__(self, schema_sql: str) -> None:
        self.columns: dict[str, list[str]] = {}
        self.allowed_values: dict[tuple[str, str], set[str]] = defaultdict(set)
        for statement in sqlglot.parse(schema_sql, read="sqlite"):
            if not (isinstance(statement, exp.Create) and statement.kind == "TABLE"):
                continue
            table = statement.this.this.name
            self.columns[table] = [
                e.name for e in statement.this.expressions if isinstance(e, exp.ColumnDef)
            ]
            for in_node in statement.find_all(exp.In):
                if isinstance(in_node.this, exp.Column):
                    self.allowed_values[(table, in_node.this.name)].update(
                        e.name for e in in_node.expressions if isinstance(e, exp.Literal)
                    )


def _texts(doc: TableDoc) -> list[str]:
    texts = [doc.description, *doc.synonyms, *doc.rules]
    for column in doc.columns.values():
        texts += [column.description, *column.values.values()]
    for example in doc.examples:
        texts += [example.question, example.sql]
    return texts


def check_table_doc(
    doc: TableDoc, schema: _SchemaInfo, hidden: frozenset[tuple[str, str]], source: str
) -> None:
    def fail(message: str) -> NoReturn:
        raise SemanticLayerError(f"{source}: {message}")

    if doc.table not in schema.columns:
        fail(f"unknown table {doc.table!r}")
    hidden_names = {col for _, col in hidden}
    for name in doc.columns:
        if (doc.table, name) in hidden:
            fail(f"documents PII column {name!r}")
        if name not in schema.columns[doc.table]:
            fail(f"unknown column {doc.table}.{name}")
        allowed = schema.allowed_values.get((doc.table, name))
        extra = set(doc.columns[name].values) - allowed if allowed else set()
        if extra:
            fail(f"values not allowed by the schema for {doc.table}.{name}: {sorted(extra)}")
    for text in _texts(doc):
        for col in hidden_names:
            if re.search(rf"\b{re.escape(col)}\b", text, flags=re.IGNORECASE):
                fail(f"mentions PII column {col!r}")
    for example in doc.examples:
        try:
            parsed = sqlglot.parse_one(example.sql, read="sqlite")
        except SqlglotError as exc:
            fail(f"example SQL does not parse ({example.question!r}): {exc}")
        else:
            for table in parsed.find_all(exp.Table):
                if table.name not in schema.columns:
                    fail(f"example SQL uses unknown table {table.name!r}")


def load_semantic_layer(
    directory: Path, schema_sql: str, hidden: frozenset[tuple[str, str]]
) -> tuple[TableDoc, ...]:
    """Load and check every table doc; return them in schema order, one per schema table."""
    schema = _SchemaInfo(schema_sql)
    docs: dict[str, TableDoc] = {}
    for path in sorted(directory.glob("*.toml")):
        try:
            doc = TableDoc.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
        except (tomllib.TOMLDecodeError, ValidationError) as exc:
            raise SemanticLayerError(f"{path.name}: {exc}") from exc
        if path.stem != doc.table:
            raise SemanticLayerError(f"{path.name}: file name must match table {doc.table!r}")
        check_table_doc(doc, schema, hidden, path.name)
        docs[doc.table] = doc
    missing = [table for table in schema.columns if table not in docs]
    if missing:
        raise SemanticLayerError(f"no semantic-layer doc for tables: {missing}")
    return tuple(docs[table] for table in schema.columns)


def render_semantic_context(docs: tuple[TableDoc, ...]) -> str:
    """Compact plain-text rendering for the prompt."""
    sections: list[str] = []
    for doc in docs:
        lines = [f"### {doc.table}", doc.description]
        if doc.synonyms:
            lines.append("Turkish terms: " + ", ".join(doc.synonyms))
        if doc.columns:
            lines.append("Columns:")
            for name, column in doc.columns.items():
                parts = [f"- {name}:"]
                if column.description:
                    parts.append(column.description)
                if column.values:
                    parts.append("Values: " + "; ".join(
                        f"{value} = {meaning}" for value, meaning in column.values.items()
                    ))
                lines.append(" ".join(parts))
        if doc.rules:
            lines.append("Rules:")
            lines += [f"- {rule}" for rule in doc.rules]
        if doc.examples:
            lines.append("Examples:")
            for example in doc.examples:
                lines += [f"Q: {example.question}", f"SQL: {' '.join(example.sql.split())}"]
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


@lru_cache
def load_table_docs() -> tuple[TableDoc, ...]:
    return load_semantic_layer(
        SEMANTIC_LAYER_DIR, SCHEMA_SQL_PATH.read_text(encoding="utf-8"), PII_COLUMNS
    )


@lru_cache
def load_semantic_context(only: frozenset[str] | None = None) -> str:
    """The rendered notes for every table, or with `only`, just those tables."""
    docs = load_table_docs()
    return render_semantic_context(
        docs if only is None else tuple(d for d in docs if d.table in only)
    )
