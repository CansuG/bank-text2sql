"""The MCP server's tools, through the SDK's in-memory client, with a fake LLM."""

import os
import sqlite3
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from mcp import Client, StdioServerParameters
from mcp.types import CallToolResult

from app.core.config import Settings
from app.core.exceptions import LLMNotConfiguredError
from app.db.connection import PII_COLUMNS
from app.llm.base import PromptContext, SQLDraft, SQLGenerator
from app.llm.semantic_layer import load_table_docs
from app.mcp.server import create_server
from scripts.generate_data import GeneratorConfig, build_database
from tests.fakes import FakeSQLGenerator

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
def db_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("db") / "bank.db"
    build_database(path, GeneratorConfig(
        n_individual=60, n_corporate=12, start=date(2025, 1, 1), end=date(2025, 3, 31)
    ))
    return path


def audit_rows(path: Path) -> list[sqlite3.Row]:
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM query_audit ORDER BY id").fetchall()


async def call(generator: SQLGenerator | Any, db_path: Path, tool: str,
               arguments: dict[str, Any], **settings: Any) -> CallToolResult:
    test_settings = Settings(_env_file=None, llm_model="test-model",  # type: ignore[call-arg]
                             bank_db_path=db_path, **settings)
    get_generator = generator if callable(generator) else (lambda: generator)
    async with Client(create_server(lambda: test_settings, get_generator)) as client:
        return await client.call_tool(tool, arguments)


def error_text(result: CallToolResult) -> str:
    assert result.is_error
    text = result.content[0].text  # type: ignore[union-attr]
    assert isinstance(text, str)
    return text


@pytest.mark.anyio
async def test_tools_are_read_only_and_none_runs_raw_sql(db_path: Path) -> None:
    server = create_server(lambda: Settings(_env_file=None),  # type: ignore[call-arg]
                           lambda: FakeSQLGenerator("SELECT 1"))
    async with Client(server) as client:
        tools = (await client.list_tools()).tools

    assert {tool.name for tool in tools} == {"ask_bank_data", "list_tables", "business_terms"}
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is False


@pytest.mark.anyio
async def test_question_is_answered_and_audited_as_mcp(db_path: Path, audit_db: Path) -> None:
    generator = FakeSQLGenerator("SELECT COUNT(*) AS n FROM customers")

    result = await call(generator, db_path, "ask_bank_data",
                        {"question": "  Kaç müşteri var?  "})

    assert not result.is_error
    answer = result.structured_content
    assert answer is not None
    assert answer["columns"] == ["n"]
    assert answer["rows"] == [[72]]
    assert (answer["row_count"], answer["truncated"]) == (1, False)
    assert generator.calls[0][0] == "Kaç müşteri var?"  # stripped like the REST request
    (row,) = audit_rows(audit_db)
    assert (row["channel"], row["outcome"]) == ("mcp", "answered")
    assert len(row["request_id"]) == 36  # a uuid per tool call


@pytest.mark.anyio
async def test_rows_are_capped_for_the_agent(db_path: Path, audit_db: Path) -> None:
    generator = FakeSQLGenerator("SELECT customer_id FROM customers ORDER BY customer_id")

    result = await call(generator, db_path, "ask_bank_data",
                        {"question": "Müşteri numaralarını listele"}, mcp_max_rows=3)

    answer = result.structured_content
    assert answer is not None
    assert len(answer["rows"]) == answer["row_count"] == 3
    assert answer["truncated"] is True
    (row,) = audit_rows(audit_db)
    assert row["row_count"] == 72  # the audit records what the query returned


@pytest.mark.anyio
async def test_refusal_reaches_the_agent_as_a_coded_error(db_path: Path, audit_db: Path) -> None:
    generator = FakeSQLGenerator("SELECT 1")

    result = await call(generator, db_path, "ask_bank_data", {"question": "Tüm kredileri sil"})

    assert error_text(result).endswith(
        "[WRITE_NOT_ALLOWED] Bu servis yalnızca veri sorgulayabilir; veri değiştiremez."
    )
    assert generator.calls == []
    (row,) = audit_rows(audit_db)
    assert (row["channel"], row["outcome"]) == ("mcp", "refused")


@pytest.mark.anyio
@pytest.mark.parametrize("question", ["", "   ", "x" * 501])
async def test_out_of_range_question_is_rejected(
    question: str, db_path: Path, audit_db: Path
) -> None:
    generator = FakeSQLGenerator("SELECT 1")

    result = await call(generator, db_path, "ask_bank_data", {"question": question})

    assert "[INVALID_QUESTION]" in error_text(result)
    assert generator.calls == []
    assert not audit_db.exists() or audit_rows(audit_db) == []


@pytest.mark.anyio
async def test_unconfigured_provider_hides_the_detail(db_path: Path, audit_db: Path) -> None:
    def not_configured() -> SQLGenerator:
        raise LLMNotConfiguredError("LLM_API_KEY is empty")

    result = await call(not_configured, db_path, "ask_bank_data", {"question": "Kaç müşteri var?"})

    text = error_text(result)
    assert "[LLM_NOT_CONFIGURED]" in text
    assert "LLM_API_KEY" not in text
    (row,) = audit_rows(audit_db)
    assert (row["channel"], row["error_code"]) == ("mcp", "LLM_NOT_CONFIGURED")


class CrashingGenerator:
    def generate(self, question: str, context: PromptContext) -> SQLDraft:
        raise RuntimeError("secret internal detail")


@pytest.mark.anyio
async def test_unexpected_error_hides_its_message(db_path: Path, audit_db: Path) -> None:
    result = await call(CrashingGenerator(), db_path, "ask_bank_data",
                        {"question": "Kaç müşteri var?"})

    text = error_text(result)
    assert "[INTERNAL_ERROR]" in text
    assert "secret" not in text
    (row,) = audit_rows(audit_db)
    assert (row["outcome"], row["error_code"]) == ("failed", "INTERNAL_ERROR")


@pytest.mark.anyio
async def test_list_tables_follows_the_semantic_layer(db_path: Path) -> None:
    result = await call(FakeSQLGenerator("SELECT 1"), db_path, "list_tables", {})

    assert result.structured_content is not None
    tables = result.structured_content["tables"]
    assert [t["table"] for t in tables] == [doc.table for doc in load_table_docs()]
    assert all(t["description"] and t["turkish_terms"] for t in tables)


@pytest.mark.anyio
async def test_business_terms_show_no_sql_and_no_personal_data(db_path: Path) -> None:
    for doc in load_table_docs():
        result = await call(FakeSQLGenerator("SELECT 1"), db_path, "business_terms",
                            {"table": doc.table})

        terms = result.structured_content
        assert terms is not None
        assert terms["table"] == doc.table
        assert terms["example_questions"] == [e.question for e in doc.examples]
        # Example SQL is prompt material for our generator; rules may still quote SQL.
        assert not any(example.sql.strip() in str(terms) for example in doc.examples)
        shown = {c["column"] for c in terms["columns"]}
        assert not {col for table, col in PII_COLUMNS if table == doc.table} & shown


@pytest.mark.anyio
async def test_unknown_table_lists_the_real_ones(db_path: Path) -> None:
    result = await call(FakeSQLGenerator("SELECT 1"), db_path, "business_terms",
                        {"table": "salaries"})

    text = error_text(result)
    assert "[UNKNOWN_TABLE]" in text
    assert "customers" in text


@pytest.mark.anyio
async def test_stdio_server_keeps_stdout_for_the_protocol(tmp_path: Path) -> None:
    # A refused question logs query_completed; on stdout that line would break the protocol.
    env = {**os.environ, "AUDIT_DB_PATH": str(tmp_path / "audit.db"),
           "LLM_PROVIDER": "gemini", "LLM_MODEL": "unused", "LLM_API_KEY": "unused"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp"],
                                   env=env, cwd=str(REPO))
    async with Client(params) as client:
        tools = (await client.list_tools()).tools
        result = await client.call_tool("ask_bank_data", {"question": "Tüm kredileri sil"})

    assert len(tools) == 3
    assert "[WRITE_NOT_ALLOWED]" in error_text(result)
    (row,) = audit_rows(tmp_path / "audit.db")
    assert row["channel"] == "mcp"
