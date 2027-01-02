"""MCP server: the bank data assistant as tools an agent (Claude Desktop, Claude Code) can call.

Three read-only tools:
- `ask_bank_data(question)` runs the same audited path as POST /api/v1/query
  (`answer_question`, channel "mcp"): guardrail, SQL from the configured LLM, validator,
  period check, read-only execution, one audit row per question.
- `list_tables()` and `business_terms(table)` describe what can be asked, from the semantic
  layer, so the agent can phrase a good question. They never touch the bank database.

There is no tool that runs SQL written by the agent: every query goes through the evaluated
pipeline. The agent's own model sees what a tool returns, so `ask_bank_data` returns at most
MCP_MAX_ROWS rows, and errors carry only the safe user message, never the technical detail.
"""

import uuid
from collections.abc import Callable

import anyio
import structlog
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field, ValidationError

from app.core.config import Settings
from app.core.exceptions import AppError
from app.llm.base import SQLGenerator
from app.llm.semantic_layer import TableDoc, load_table_docs
from app.schemas.query import QueryRequest, QueryResponse
from app.service import answer_question

logger = structlog.get_logger()

READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

INSTRUCTIONS = (
    "Answers questions about a bank's data (customers, accounts, loans, products, "
    "transactions, daily balances) in Turkish. Call list_tables or business_terms to see what "
    "can be asked, then ask_bank_data with one question at a time. Personal data (names, "
    "national id and tax numbers) and any change to the data are refused."
)


class TableSummary(BaseModel):
    table: str
    description: str
    turkish_terms: list[str]


class TableList(BaseModel):
    tables: list[TableSummary]


class ColumnTerms(BaseModel):
    column: str
    description: str
    values: dict[str, str] = Field(description="Coded value -> Turkish meaning")


class TableTerms(BaseModel):
    table: str
    description: str
    turkish_terms: list[str]
    columns: list[ColumnTerms]
    rules: list[str]
    example_questions: list[str]


def _terms(doc: TableDoc) -> TableTerms:
    # Example questions only: their SQL is prompt material for our generator, not for the agent.
    return TableTerms(
        table=doc.table,
        description=doc.description,
        turkish_terms=list(doc.synonyms),
        columns=[ColumnTerms(column=name, description=col.description, values=dict(col.values))
                 for name, col in doc.columns.items()],
        rules=list(doc.rules),
        example_questions=[example.question for example in doc.examples],
    )


def _tool_error(exc: AppError) -> ToolError:
    return ToolError(f"[{exc.error_code}] {exc.user_message}")


def _respond(question: str, get_generator: Callable[[], SQLGenerator], settings: Settings,
             request_id: str) -> QueryResponse:
    result = answer_question(question, get_generator, settings,
                             request_id=request_id, channel="mcp")
    rows = [list(row) for row in result.result.rows]
    shown = rows[: settings.mcp_max_rows]
    return QueryResponse(
        question=result.question,
        sql=result.sql,
        explanation=result.explanation,
        assumptions=list(result.assumptions),
        columns=result.result.columns,
        rows=shown,
        row_count=len(shown),
        truncated=result.result.truncated or len(shown) < len(rows),
        elapsed_ms=result.result.elapsed_ms,
    )


def create_server(
    get_settings: Callable[[], Settings], get_generator: Callable[[], SQLGenerator]
) -> MCPServer:
    """Build the server. Both callables are called per tool call, so tests can swap them."""
    server = MCPServer(name="bank-text2sql", instructions=INSTRUCTIONS)

    @server.tool(title="Ask the bank data", annotations=READ_ONLY)
    async def ask_bank_data(question: str) -> QueryResponse:
        """Answer one question about the bank's data, asked in Turkish, with the SQL used.

        The question is turned into a read-only SQL query, checked and run. Returns the
        columns and rows (at most a fixed number; `truncated` says when rows were left out),
        the SQL, a short explanation and the assumptions made (for example the period chosen).
        Ask one question per call; split comparisons into several calls.
        """
        try:
            question = QueryRequest(question=question).question
        except ValidationError as exc:
            raise ToolError("[INVALID_QUESTION] Soru 1 ile 500 karakter arasında olmalı.") from exc
        request_id = str(uuid.uuid4())
        with structlog.contextvars.bound_contextvars(request_id=request_id):
            try:
                return await anyio.to_thread.run_sync(
                    _respond, question, get_generator, get_settings(), request_id
                )
            except AppError as exc:
                logger.warning("mcp_tool_failed", error_code=exc.error_code, detail=exc.detail)
                raise _tool_error(exc) from exc
            except Exception as exc:
                # Anything else would reach the agent with its raw message; log it instead.
                logger.exception("mcp_tool_crashed")
                raise _tool_error(AppError()) from exc

    @server.tool(title="List the tables", annotations=READ_ONLY)
    def list_tables() -> TableList:
        """List the tables that can be asked about, with what each holds and its Turkish terms."""
        return TableList(tables=[
            TableSummary(table=doc.table, description=doc.description,
                         turkish_terms=list(doc.synonyms))
            for doc in load_table_docs()
        ])

    @server.tool(title="Business terms of a table", annotations=READ_ONLY)
    def business_terms(table: str) -> TableTerms:
        """Describe one table for question writing: its columns, the meaning of coded values,
        business rules and example questions. Take the table name from list_tables."""
        for doc in load_table_docs():
            if doc.table == table:
                return _terms(doc)
        names = ", ".join(doc.table for doc in load_table_docs())
        raise ToolError(f"[UNKNOWN_TABLE] Böyle bir tablo yok. Tablolar: {names}")

    return server
