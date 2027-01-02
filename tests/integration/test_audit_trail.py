"""Every request to POST /api/v1/query leaves one audit row; no audit row, no answer."""

import json
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.v1.query import get_sql_generator
from app.core.config import Settings, get_settings
from app.llm.base import PromptContext, SQLDraft, SQLGenerator
from app.main import app
from scripts.generate_data import GeneratorConfig, build_database
from tests.fakes import FakeSQLGenerator, fixed_source

URL = "/api/v1/query"


@pytest.fixture(scope="module")
def db_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("db") / "bank.db"
    build_database(path, GeneratorConfig(
        n_individual=60, n_corporate=12, start=date(2025, 1, 1), end=date(2025, 3, 31)
    ))
    return path


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield TestClient(app)
    app.dependency_overrides.clear()


def wire(db_path: Path, generator: SQLGenerator, **overrides: object) -> None:
    settings = Settings(_env_file=None, bank_db_path=db_path, llm_model="test-model",
                        **overrides)  # type: ignore[arg-type]
    app.dependency_overrides[get_sql_generator] = lambda: fixed_source(generator)
    app.dependency_overrides[get_settings] = lambda: settings


def audit_rows(path: Path) -> list[sqlite3.Row]:
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM query_audit ORDER BY id").fetchall()


def test_answer_is_recorded_without_result_rows(
    client: TestClient, db_path: Path, audit_db: Path
) -> None:
    wire(db_path, FakeSQLGenerator("SELECT customer_type, COUNT(*) AS n FROM customers "
                                   "GROUP BY customer_type"))
    response = client.post(URL, json={"question": "Müşteri tipine göre kaç müşteri var?"})

    assert response.status_code == 200
    (row,) = audit_rows(audit_db)
    assert row["request_id"] == response.headers["X-Request-ID"]
    assert row["channel"] == "rest"
    assert row["outcome"] == "answered"
    assert row["error_code"] is None
    assert (row["llm_provider"], row["llm_model"]) == ("gemini", "test-model")
    assert row["executed_sql"].startswith("SELECT customer_type")
    assert (row["row_count"], row["truncated"]) == (2, 0)
    assert row["llm_ms"] is not None and row["sql_ms"] is not None
    assert "INDIVIDUAL" not in json.dumps(dict(row))  # result values are never stored


def test_selected_tables_and_prompt_size_are_recorded(
    client: TestClient, db_path: Path, audit_db: Path
) -> None:
    sql = "SELECT COUNT(*) AS n FROM customers"
    wire(db_path, FakeSQLGenerator(sql), schema_retrieval="off")
    client.post(URL, json={"question": "Kaç müşteri var?"})
    wire(db_path, FakeSQLGenerator(sql))  # lexical is the default
    client.post(URL, json={"question": "Kaç müşteri var?"})

    off, lexical = audit_rows(audit_db)
    assert off["selected_tables"] is None
    assert json.loads(lexical["selected_tables"]) == ["customers"]
    assert 0 < lexical["prompt_chars"] < off["prompt_chars"]


def test_guardrail_refusal_is_recorded_with_its_rule(
    client: TestClient, db_path: Path, audit_db: Path
) -> None:
    wire(db_path, FakeSQLGenerator("SELECT 1"))
    response = client.post(URL, json={"question": "Kredileri sil"})

    assert response.status_code == 400
    (row,) = audit_rows(audit_db)
    assert (row["outcome"], row["error_code"], row["guardrail_rule"]) == (
        "refused", "WRITE_NOT_ALLOWED", "write_verb")
    assert row["llm_provider"] is None  # the LLM was not called
    assert row["draft_sql"] is None


def test_llm_refusal_is_recorded(client: TestClient, db_path: Path, audit_db: Path) -> None:
    wire(db_path, FakeSQLGenerator(draft=SQLDraft(
        decision="refuse", refusal_reason="off_topic", explanation="x")))
    client.post(URL, json={"question": "Hava nasıl?"})

    (row,) = audit_rows(audit_db)
    assert (row["outcome"], row["error_code"], row["guardrail_rule"]) == (
        "refused", "OFF_TOPIC", None)
    assert row["llm_provider"] == "gemini"


def test_rejected_llm_sql_is_kept_for_review(
    client: TestClient, db_path: Path, audit_db: Path
) -> None:
    wire(db_path, FakeSQLGenerator("DELETE FROM loans"))
    response = client.post(URL, json={"question": "Kaç kredi var?"})

    assert response.status_code == 400
    (row,) = audit_rows(audit_db)
    assert (row["outcome"], row["error_code"]) == ("failed", "QUERY_NOT_ALLOWED")
    assert row["draft_sql"] == "DELETE FROM loans"
    assert row["executed_sql"] is None


def test_resolved_periods_and_masked_question_are_recorded(
    client: TestClient, db_path: Path, audit_db: Path
) -> None:
    wire(db_path, FakeSQLGenerator(
        "SELECT COUNT(*) AS n FROM loans "
        "WHERE disbursement_date >= '2025-03-01' AND disbursement_date < '2025-04-01'"))
    client.post(URL, json={"question": "12345678901 numaralı müşteri 2025 Mart ayında kaç "
                                       "kredi kullandı?"})

    (row,) = audit_rows(audit_db)
    assert row["question"].startswith("[MASKED] numaralı müşteri")
    assert json.loads(row["periods"]) == [
        {"text": "2025 Mart", "start": "2025-03-01", "end": "2025-03-31"}]


def test_no_answer_without_an_audit_record(
    client: TestClient, db_path: Path, audit_db: Path
) -> None:
    audit_db.mkdir()  # a folder where the file should be: every write fails
    wire(db_path, FakeSQLGenerator("SELECT COUNT(*) AS n FROM customers"))
    response = client.post(URL, json={"question": "Kaç müşteri var?"})

    assert response.status_code == 503
    assert response.json()["error_code"] == "AUDIT_UNAVAILABLE"
    assert "rows" not in response.json()


class ExplodingGenerator:
    def generate(self, question: str, context: PromptContext) -> SQLDraft:
        raise RuntimeError("internal details that must not leak")


def test_unexpected_error_returns_json_and_is_recorded(
    client: TestClient, db_path: Path, audit_db: Path
) -> None:
    wire(db_path, ExplodingGenerator())
    response = client.post(URL, json={"question": "Kaç müşteri var?"})

    assert response.status_code == 500
    assert response.json() == {"error_code": "INTERNAL_ERROR",
                               "message": "Beklenmeyen bir hata oluştu."}
    assert "internal details" not in response.text
    (row,) = audit_rows(audit_db)
    assert row["request_id"] == response.headers["X-Request-ID"]
    assert (row["outcome"], row["error_code"]) == ("failed", "INTERNAL_ERROR")


def test_every_response_has_a_request_id(client: TestClient) -> None:
    first = client.get("/health").headers["X-Request-ID"]
    second = client.get("/health").headers["X-Request-ID"]
    assert first != second
