"""The evaluation cases must be well formed; their gold SQL must be valid and runnable.

These checks need no LLM, so they run with the normal test suite.
"""

from datetime import date
from pathlib import Path

import pytest

from app.core import exceptions
from app.db.connection import PII_COLUMNS, execute_readonly_query
from app.llm.schema_context import SCHEMA_SQL_PATH
from app.llm.semantic_layer import SEMANTIC_LAYER_DIR, load_semantic_layer
from app.pipeline.steps.guardrail import check_question
from app.pipeline.steps.period_check import check_periods_are_used
from app.pipeline.steps.sql_validator import validate_sql
from app.pipeline.steps.time_parser import resolve_time_expressions
from evals.cases import EvalCase, load_cases
from evals.compare import tables_in
from evals.config import EVAL_TODAY
from scripts.generate_data import GeneratorConfig, build_database

CASES = load_cases()
ANSWERS = [c for c in CASES if c.gold_sql is not None]
REFUSALS = [c for c in CASES if c.expected_error is not None]
SCHEMA_TABLES = {"customers", "products", "accounts", "account_daily_balances", "loans",
                 "transactions"}
ERROR_CODES = {
    cls.error_code for cls in vars(exceptions).values()
    if isinstance(cls, type) and issubclass(cls, exceptions.AppError)
}


def ids(cases: list[EvalCase]) -> list[str]:
    return [c.id for c in cases]


@pytest.fixture(scope="module")
def db_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("db") / "bank.db"
    build_database(path, GeneratorConfig(
        n_individual=60, n_corporate=12, start=date(2025, 1, 1), end=date(2025, 3, 31)
    ))
    return path


def test_every_category_has_cases() -> None:
    assert {c.category for c in CASES} == {
        "basic", "terms", "time", "balance", "join", "rank", "dates", "refuse"}
    assert len(CASES) >= 60


def test_no_case_repeats_a_semantic_layer_example() -> None:
    """The examples are in the prompt; an eval question equal to one would leak the answer."""
    examples = {
        e.question.casefold()
        for doc in load_semantic_layer(
            SEMANTIC_LAYER_DIR, SCHEMA_SQL_PATH.read_text(encoding="utf-8"), PII_COLUMNS)
        for e in doc.examples
    }
    assert not [c.id for c in CASES if c.question.casefold() in examples]


@pytest.mark.parametrize("case", REFUSALS, ids=ids(REFUSALS))
def test_refusal_codes_exist(case: EvalCase) -> None:
    assert case.expected_error in ERROR_CODES


@pytest.mark.parametrize("case", CASES, ids=ids(CASES))
def test_guardrail_tag_matches_the_guardrail(case: EvalCase) -> None:
    assert (check_question(case.question) is not None) == ("guardrail" in case.tags)


@pytest.mark.parametrize("case", ANSWERS, ids=ids(ANSWERS))
def test_tables_field_matches_the_gold_sql(case: EvalCase) -> None:
    assert case.gold_sql is not None
    assert set(case.tables) <= SCHEMA_TABLES
    assert tables_in(case.gold_sql) == set(case.tables)


@pytest.mark.parametrize("case", [c for c in ANSWERS if c.period_check],
                         ids=ids([c for c in ANSWERS if c.period_check]))
def test_gold_sql_uses_the_resolved_periods(case: EvalCase) -> None:
    """Gold SQL must pass the same period check as the pipeline, with the pinned today."""
    periods = resolve_time_expressions(case.question, EVAL_TODAY)
    for sql in case.gold_sqls:
        check_periods_are_used(validate_sql(sql), periods)


@pytest.mark.parametrize("case", ANSWERS, ids=ids(ANSWERS))
def test_gold_sql_is_valid_and_runs(db_path: Path, case: EvalCase) -> None:
    for sql in case.gold_sqls:
        result = execute_readonly_query(db_path, validate_sql(sql))
        assert result.columns
