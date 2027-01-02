from datetime import date

import pytest

from app.core.exceptions import LLMOutputError
from app.db.connection import PII_COLUMNS
from app.llm.base import PromptContext, parse_sql_draft, render_text_to_sql_prompt
from app.llm.schema_context import load_schema_context


def test_answer_json_is_parsed() -> None:
    draft = parse_sql_draft(
        '{"decision": "answer", "sql": "SELECT 1", "explanation": "bir",'
        ' "assumptions": ["Eylül 2026 kullanıldı."]}'
    )
    assert draft.sql == "SELECT 1"
    assert draft.assumptions == ["Eylül 2026 kullanıldı."]
    assert draft.refusal_reason is None


@pytest.mark.parametrize("reason", ["restricted_data", "write_request", "off_topic"])
def test_refusal_json_is_parsed(reason: str) -> None:
    draft = parse_sql_draft(
        f'{{"decision": "refuse", "refusal_reason": "{reason}", "explanation": "x"}}'
    )
    assert draft.decision == "refuse"
    assert draft.refusal_reason == reason
    assert draft.sql is None


@pytest.mark.parametrize("raw", [
    "SELECT 1",                                                     # prose, not JSON
    '{"sql": "SELECT 1"}',                                          # missing decision
    '{"decision": "answer", "explanation": "no sql"}',              # answer without sql
    '{"decision": "answer", "sql": ""}',                            # empty sql
    '{"decision": "answer", "sql": "SELECT 1", "note": "extra"}',   # unexpected field
    '{"decision": "answer", "sql": "SELECT 1", "refusal_reason": "off_topic"}',
    '{"decision": "refuse", "explanation": "no reason"}',           # refusal without reason
    '{"decision": "refuse", "refusal_reason": "off_topic", "sql": "SELECT 1"}',
    '{"decision": "refuse", "refusal_reason": "bored"}',            # unknown reason
    '{"decision": "maybe", "sql": "SELECT 1"}',                     # unknown decision
    '{"decision": "answer", "sql": "SELECT 1", "assumptions": ["a","b","c","d","e","f"]}',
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


def test_prompt_contains_question_schema_semantic_notes_and_dates() -> None:
    context = PromptContext(
        schema="CREATE TABLE t (x);",
        semantic="### t\nNotes about t.",
        today=date(2026, 12, 5),
        data_start=date(2023, 1, 2),
        data_end=date(2026, 9, 30),
        time_ranges="  - \"son 3 ay\": start '2026-09-06', end_exclusive '2026-12-06'",
    )
    prompt = render_text_to_sql_prompt("Kaç müşteri var?", context)
    assert "Kaç müşteri var?" in prompt
    assert "CREATE TABLE t (x);" in prompt
    assert "### t\nNotes about t." in prompt
    assert "Today is 2026-12-05. The data covers 2023-01-02 to 2026-09-30." in prompt
    assert "\"son 3 ay\": start '2026-09-06', end_exclusive '2026-12-06'" in prompt
    assert "$" not in prompt


def test_only_the_tail_of_the_prompt_changes_between_questions() -> None:
    # Local models reuse the cached prefix a new prompt shares with the previous one, so
    # everything that changes per question (today, periods, question) must come last.
    # With SCHEMA_RETRIEVAL=off the schema and notes stay the same, so they are cached too.
    def render(question: str, today: date, time_ranges: str) -> str:
        return render_text_to_sql_prompt(question, PromptContext(
            schema="CREATE TABLE t (x);", semantic="### t\nNotes about t.", today=today,
            data_start=date(2023, 1, 2), data_end=date(2026, 9, 30), time_ranges=time_ranges,
        ))

    first = render("Geçen ay kaç işlem oldu?", date(2026, 12, 5),
                   "  - \"geçen ay\": start '2026-11-01', end_exclusive '2026-12-01'")
    second = render("Kaç müşteri var?", date(2026, 12, 5), "  (none)")

    shared = first[: next(i for i, (a, b) in enumerate(zip(first, second, strict=False))
                          if a != b)]
    assert "### t\nNotes about t." in shared
    assert shared.endswith("Today is 2026-12-05. The data covers 2023-01-02 to 2026-09-30."
                           "\n\nResolved time expressions (filter each with col >= 'start' AND"
                           " col < 'end_exclusive', both\nliterals exactly as given; end_exclusive"
                           " is the day after the last included day, not today):\n  ")
    # A new day changes only the tail too.
    assert render("x", date(2026, 12, 6), "  (none)").startswith(shared[: shared.index("Today")])
