"""Load and check evaluation cases from evals/cases/*.toml."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from evals.config import CASES_DIR, RETRIEVAL_HOLDOUT_PATH

CaseId = Annotated[str, StringConstraints(pattern=r"^[a-z]+-\d{3}$")]


class EvalCase(BaseModel):
    """One question and what a correct answer is.

    An answer case has gold_sql (and optionally alt_gold_sql: other SQL that is just as
    correct, for example grouping by product_code instead of product_name). A refusal case
    has expected_error, the error code the service must return.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: CaseId
    question: str = Field(min_length=1, max_length=500)
    tags: list[str] = Field(min_length=1)
    tables: list[str] = Field(default_factory=list)  # tables a correct query reads
    gold_sql: str | None = None
    alt_gold_sql: list[str] = Field(default_factory=list)
    expected_error: str | None = None
    order_matters: bool = False  # compare row order (top-N, rankings)
    # False when the time parser is known to resolve the question's dates wrongly, so the
    # gold SQL cannot use its bounds. These cases measure that gap; see notes.
    period_check: bool = True
    notes: str = ""

    @model_validator(mode="after")
    def _answer_or_refusal(self) -> Self:
        if (self.gold_sql is None) == (self.expected_error is None):
            raise ValueError(f"{self.id}: give exactly one of gold_sql and expected_error")
        if self.gold_sql is not None and not self.tables:
            raise ValueError(f"{self.id}: an answer case needs tables")
        if self.expected_error is not None and (self.alt_gold_sql or self.tables):
            raise ValueError(f"{self.id}: a refusal case has no SQL and no tables")
        return self

    @property
    def category(self) -> str:
        return self.id.split("-")[0]

    @property
    def gold_sqls(self) -> list[str]:
        return [self.gold_sql, *self.alt_gold_sql] if self.gold_sql else []


def load_cases(cases_dir: Path = CASES_DIR) -> list[EvalCase]:
    cases: list[EvalCase] = []
    for path in sorted(cases_dir.glob("*.toml")):
        with path.open("rb") as file:
            data = tomllib.load(file)
        cases += [EvalCase.model_validate(item) for item in data.get("case", [])]
    ids = [case.id for case in cases]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ValueError(f"duplicate case ids: {duplicates}")
    return cases


class RetrievalCase(BaseModel):
    """A held-out question for the table selector: the tables a correct query needs."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: CaseId
    question: str = Field(min_length=1, max_length=500)
    tables: list[str] = Field(min_length=1)


def load_retrieval_holdout(path: Path = RETRIEVAL_HOLDOUT_PATH) -> list[RetrievalCase]:
    with path.open("rb") as file:
        data = tomllib.load(file)
    return [RetrievalCase.model_validate(item) for item in data.get("case", [])]
