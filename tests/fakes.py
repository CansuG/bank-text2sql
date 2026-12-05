"""Test doubles. Nothing here is imported by application code."""

from app.llm.base import SQLDraft


class FakeSQLGenerator:
    """Returns a canned SQL string and records what it was asked."""

    def __init__(self, sql: str) -> None:
        self.sql = sql
        self.calls: list[tuple[str, str]] = []

    def generate(self, question: str, schema_context: str) -> SQLDraft:
        self.calls.append((question, schema_context))
        return SQLDraft(sql=self.sql, explanation="canned answer from FakeSQLGenerator")
