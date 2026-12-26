"""Check that generated SQL filters on every resolved period, by meaning rather than text.

The SQL is parsed and every date comparison is turned into the bound it sets: a lower bound
(first day included) or an upper bound (first day excluded). A resolved period passes when
its start is among the lower bounds and its exclusive end among the upper bounds.

So these all express "1 to 30 November" on a date column and pass:
    col >= '2025-11-01' AND col < '2025-12-01'
    col >= '2025-11-01 00:00:00' AND col <= '2025-11-30'
    col BETWEEN '2025-11-01' AND '2025-11-30'
    strftime('%Y-%m', col) = '2025-11'
while txn_ts <= '2025-11-30' does not: on a timestamp column it drops the last day.

Adjacent periods ("2025 ve 2026") also pass as one merged range. A query over the wrong
period, or one that leaves a bound out, raises LLMOutputError: a plausible answer for the
wrong dates is worse than no answer.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import cast

import sqlglot
from sqlglot import exp

from app.core.exceptions import LLMOutputError
from app.pipeline.steps.time_parser import ResolvedPeriod

# Columns holding 'YYYY-MM-DD HH:MM:SS'; every other column compared with a date is a date.
TIMESTAMP_COLUMNS = frozenset({"txn_ts"})

_DATE_LITERAL = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?$")
_ONE_DAY = timedelta(days=1)

Kind = str  # "date" or "timestamp"
Point = tuple[date, str | None]  # the day, and its time of day if the literal has one


@dataclass
class Bounds:
    lower: set[date] = field(default_factory=set)  # first day included
    upper: set[date] = field(default_factory=set)  # first day excluded


def _point(node: exp.Expression) -> Point | None:
    if not (isinstance(node, exp.Literal) and node.is_string):
        return None
    match = _DATE_LITERAL.match(node.this)
    if not match:
        return None
    year, month, day, hour, minute, second = match.groups()
    try:
        day_ = date(int(year), int(month), int(day))
    except ValueError:
        return None
    clock = None if hour is None else f"{hour}:{minute}:{second or '00'}"
    return day_, clock


def _kind(node: exp.Expression) -> Kind | None:
    if isinstance(node, exp.Column):
        return "timestamp" if node.name.lower() in TIMESTAMP_COLUMNS else "date"
    if isinstance(node, exp.Date) and isinstance(node.this, exp.Column):
        return "date"  # date(txn_ts) drops the time of day
    return None


def _lower(point: Point, kind: Kind, strict: bool) -> date | None:
    day, clock = point
    if not strict:  # >=
        return day if clock in (None, "00:00:00") else None
    if clock == "23:59:59" or (clock is None and kind == "date"):  # >
        return day + _ONE_DAY
    if clock is None:  # txn_ts > 'day' only drops the stroke of midnight
        return day
    return None


def _upper(point: Point, kind: Kind, strict: bool) -> date | None:
    day, clock = point
    if strict:  # <
        return day if clock in (None, "00:00:00") else None
    if clock == "23:59:59" or (clock is None and kind == "date"):  # <=
        return day + _ONE_DAY
    if clock in (None, "00:00:00"):  # txn_ts <= 'day' keeps only midnight of that day
        return day
    return None


_FLIPPED: dict[type[exp.Expression], type[exp.Expression]] = {
    exp.GTE: exp.LTE, exp.GT: exp.LT, exp.LTE: exp.GTE, exp.LT: exp.GT, exp.EQ: exp.EQ,
}


def _strftime_range(node: exp.Expression, literal: exp.Expression) -> tuple[date, date] | None:
    """strftime('%Y-%m', col) = '2025-11' and the like, as [first day, first day after)."""
    if not (isinstance(node, exp.TimeToStr) and isinstance(literal, exp.Literal)):
        return None
    fmt, value = node.args.get("format"), literal.this
    if not isinstance(fmt, exp.Literal):
        return None
    try:
        if fmt.this == "%Y" and re.fullmatch(r"\d{4}", value):
            year = int(value)
            return date(year, 1, 1), date(year + 1, 1, 1)
        if fmt.this == "%Y-%m" and re.fullmatch(r"\d{4}-\d{2}", value):
            year, month = int(value[:4]), int(value[5:])
            last = calendar.monthrange(year, month)[1]
            return date(year, month, 1), date(year, month, last) + _ONE_DAY
        if fmt.this == "%Y-%m-%d" and (point := _point(literal)) and point[1] is None:
            return point[0], point[0] + _ONE_DAY
    except ValueError:
        return None
    return None


def _add_comparison(bounds: Bounds, op: type[exp.Expression], left: exp.Expression,
                    right: exp.Expression) -> None:
    if _point(left) is not None or isinstance(left, exp.Literal):
        op, left, right = _FLIPPED[op], right, left  # '2025-01-01' <= col
    if op is exp.EQ and (span := _strftime_range(left, right)):
        bounds.lower.add(span[0])
        bounds.upper.add(span[1])
        return
    kind, point = _kind(left), _point(right)
    if kind is None or point is None:
        return
    if op is exp.EQ:
        if kind == "date" and point[1] is None:
            bounds.lower.add(point[0])
            bounds.upper.add(point[0] + _ONE_DAY)
        return
    if op in (exp.GTE, exp.GT):
        value = _lower(point, kind, strict=op is exp.GT)
        if value:
            bounds.lower.add(value)
    else:
        value = _upper(point, kind, strict=op is exp.LT)
        if value:
            bounds.upper.add(value)


def extract_bounds(sql: str) -> Bounds:
    """Every date bound the query sets, anywhere in it (subqueries and CTEs included)."""
    bounds = Bounds()
    tree = sqlglot.parse_one(sql, read="sqlite")
    for node in tree.find_all(exp.GTE, exp.GT, exp.LTE, exp.LT, exp.EQ, exp.Between):
        if isinstance(node, exp.Between):
            _add_comparison(bounds, exp.GTE, node.this, node.args["low"])
            _add_comparison(bounds, exp.LTE, node.this, node.args["high"])
        else:
            op = cast(type[exp.Expression], type(node))
            _add_comparison(bounds, op, node.this, node.expression)
    return bounds


def _components(periods: list[ResolvedPeriod]) -> list[list[ResolvedPeriod]]:
    """Group periods that touch or overlap, so adjacent ones can be checked as one range."""
    groups: list[list[ResolvedPeriod]] = []
    for period in sorted(periods, key=lambda p: (p.start, p.end)):
        if groups and period.start <= max(p.end_exclusive for p in groups[-1]):
            groups[-1].append(period)
        else:
            groups.append([period])
    return groups


def check_periods_are_used(sql: str, periods: list[ResolvedPeriod]) -> None:
    """Raise LLMOutputError unless the SQL filters on every resolved period."""
    if not periods:
        return
    bounds = extract_bounds(sql)

    def covered(start: date, end_exclusive: date) -> bool:
        return start in bounds.lower and end_exclusive in bounds.upper

    for group in _components(periods):
        each = all(covered(p.start, p.end_exclusive) for p in group)
        merged = covered(min(p.start for p in group), max(p.end_exclusive for p in group))
        if not (each or merged):
            names = ", ".join(repr(p.text) for p in group)
            ranges = ", ".join(f">= '{p.start}' AND < '{p.end_exclusive}'" for p in group)
            raise LLMOutputError(f"SQL does not filter on the resolved period for {names}: "
                                 f"expected {ranges}")
