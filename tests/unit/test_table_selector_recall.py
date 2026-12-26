"""The table selector must keep every table a correct query needs.

Three sets: the evaluation cases, the semantic-layer examples (both used while building the
selector) and the held-out questions in evals/retrieval_holdout.toml (not used to tune it).
"""

import pytest

from app.llm.semantic_layer import load_table_docs
from app.llm.table_selector import select_tables
from evals.cases import load_cases, load_retrieval_holdout
from evals.compare import tables_in

EVAL = [pytest.param(c.question, set(c.tables), id=c.id)
        for c in load_cases() if c.gold_sql is not None]
EXAMPLES = [pytest.param(e.question, tables_in(e.sql), id=f"{d.table}-{i}")
            for d in load_table_docs() for i, e in enumerate(d.examples)]
HOLDOUT = [pytest.param(c.question, set(c.tables), id=c.id) for c in load_retrieval_holdout()]


@pytest.mark.parametrize(("question", "needed"), [*EVAL, *EXAMPLES, *HOLDOUT])
def test_selector_keeps_the_needed_tables(question: str, needed: set[str]) -> None:
    assert needed <= set(select_tables(question).tables)


def test_holdout_is_loaded() -> None:
    assert len(HOLDOUT) == 20
