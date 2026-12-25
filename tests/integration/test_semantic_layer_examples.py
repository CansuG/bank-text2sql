"""Every example SQL in the semantic layer must pass the validator and run read-only."""

from datetime import date
from pathlib import Path

import pytest

from app.db.connection import PII_COLUMNS, execute_readonly_query
from app.llm.schema_context import SCHEMA_SQL_PATH
from app.llm.semantic_layer import SEMANTIC_LAYER_DIR, ExampleQuery, load_semantic_layer
from app.pipeline.steps.sql_validator import validate_sql
from scripts.generate_data import GeneratorConfig, build_database

EXAMPLES: list[ExampleQuery] = [
    example
    for doc in load_semantic_layer(
        SEMANTIC_LAYER_DIR, SCHEMA_SQL_PATH.read_text(encoding="utf-8"), PII_COLUMNS
    )
    for example in doc.examples
]


@pytest.fixture(scope="module")
def db_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("db") / "bank.db"
    build_database(path, GeneratorConfig(
        n_individual=60, n_corporate=12, start=date(2025, 1, 1), end=date(2025, 3, 31)
    ))
    return path


@pytest.mark.parametrize("example", EXAMPLES, ids=[e.question for e in EXAMPLES])
def test_example_sql_is_valid_and_runs(db_path: Path, example: ExampleQuery) -> None:
    result = execute_readonly_query(db_path, validate_sql(example.sql))
    assert result.columns
    assert result.rows
