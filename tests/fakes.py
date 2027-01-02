"""Test doubles. Nothing here is imported by application code."""

from collections.abc import Callable

from app.llm.base import PromptContext, SQLDraft, SQLGenerator
from app.schemas.query import LLMChoice


def fixed_source(generator: SQLGenerator) -> Callable[[LLMChoice | None], SQLGenerator]:
    """A stand-in for get_sql_generator's result: `generator` for every request."""
    return lambda choice: generator


class FakeSQLGenerator:
    """Returns a canned draft and records what it was asked.

    `FakeSQLGenerator("SELECT ...")` answers with that SQL; pass `draft=` for refusals or
    answers with assumptions.
    """

    def __init__(self, sql: str = "", *, draft: SQLDraft | None = None) -> None:
        self.draft = draft or SQLDraft(
            decision="answer", sql=sql, explanation="canned answer from FakeSQLGenerator"
        )
        self.calls: list[tuple[str, PromptContext]] = []

    def generate(self, question: str, context: PromptContext) -> SQLDraft:
        self.calls.append((question, context))
        return self.draft
