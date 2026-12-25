"""Compare a query result with the gold result, and extract the tables a query reads.

Matching is by value, not by column name:
    * numbers match within 0.01 (absolute) or 1e-6 (relative); 5 equals 5.0;
    * row order counts only when the case says order_matters;
    * the prediction may have extra columns: every gold column must match a distinct
      prediction column, and the rows must match on those columns.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from itertools import permutations

import sqlglot
from sqlglot import exp

Row = Sequence[object]

ABS_TOL = 0.01
REL_TOL = 1e-6


def _same(a: object, b: object) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    return a == b


def _sort_key(row: Row) -> tuple[tuple[int, object], ...]:
    """Coarse first (numbers rounded), so values a few cents apart sort the same way."""
    def key(value: object) -> tuple[int, object]:
        if value is None:
            return (0, "")
        if isinstance(value, int | float) and not isinstance(value, bool):
            return (1, round(float(value)))
        return (2, str(value))
    return tuple(key(v) for v in row)


def _rows_match(gold: Sequence[Row], pred: Sequence[Row], order_matters: bool) -> bool:
    if len(gold) != len(pred):
        return False
    if not order_matters:
        gold, pred = sorted(gold, key=_sort_key), sorted(pred, key=_sort_key)  # copies
    return all(
        len(g) == len(p) and all(_same(a, b) for a, b in zip(g, p, strict=True))
        for g, p in zip(gold, pred, strict=True)
    )


def _column(rows: Sequence[Row], index: int) -> list[object]:
    return [row[index] for row in rows]


def _column_could_match(gold_col: list[object], pred_col: list[object]) -> bool:
    key = _sort_key
    return all(_same(a, b) for a, b in zip(sorted(gold_col, key=lambda v: key([v])),
                                         sorted(pred_col, key=lambda v: key([v])), strict=True))


MAX_PERMUTATIONS = 5000


def results_match(
    gold: Sequence[Row], pred: Sequence[Row], *, order_matters: bool = False
) -> bool:
    """True if `pred` answers the same thing as `gold` (see module docstring)."""
    if len(gold) != len(pred):
        return False
    if not gold:
        return True
    n_gold, n_pred = len(gold[0]), len(pred[0])
    if n_pred < n_gold:
        return False
    # Candidate prediction columns for each gold column, by their value multisets.
    candidates = [
        [k for k in range(n_pred) if _column_could_match(_column(gold, j), _column(pred, k))]
        for j in range(n_gold)
    ]
    if any(not c for c in candidates):
        return False
    tried = 0
    for mapping in permutations(range(n_pred), n_gold):
        if any(mapping[j] not in candidates[j] for j in range(n_gold)):
            continue
        tried += 1
        if tried > MAX_PERMUTATIONS:
            return False
        projected = [tuple(row[k] for k in mapping) for row in pred]
        if _rows_match(gold, projected, order_matters):
            return True
    return False


def tables_in(sql: str) -> set[str]:
    """Base tables a query reads (CTE names excluded), lowercased."""
    tree = sqlglot.parse_one(sql, read="sqlite")
    ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    return {t.name.lower() for t in tree.find_all(exp.Table)} - ctes
