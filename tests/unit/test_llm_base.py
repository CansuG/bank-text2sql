import pytest

from app.core.exceptions import LLMOutputError
from app.db.connection import PII_COLUMNS
from app.llm.base import parse_sql_draft, render_text_to_sql_prompt
from app.llm.schema_context import load_schema_context


def test_valid_llm_json_is_parsed() -> None:
    draft = parse_sql_draft('{"sql": "SELECT 1", "explanation": "one"}')
    assert draft.sql == "SELECT 1"


@pytest.mark.parametrize("raw", [
    "SELECT 1",                                  # prose, not JSON
    '{"explanation": "no sql"}',                 # missing field
    '{"sql": ""}',                               # empty sql
    '{"sql": "SELECT 1", "note": "extra"}',      # unexpected field
])
def test_invalid_llm_output_is_rejected(raw: str) -> None:
    with pytest.raises(LLMOutputError):
        parse_sql_draft(raw)


def test_schema_context_lists_tables_but_hides_pii_columns() -> None:
    context = load_schema_context()
    for table in ("customers", "accounts", "account_daily_balances", "loans", "transactions"):
        assert f"CREATE TABLE {table}" in context
    for _, column in PII_COLUMNS:
        assert column not in context


def test_prompt_contains_question_and_schema() -> None:
    prompt = render_text_to_sql_prompt("Kaç müşteri var?", "CREATE TABLE t (x);")
    assert "Kaç müşteri var?" in prompt
    assert "CREATE TABLE t (x);" in prompt
    assert "$" not in prompt
