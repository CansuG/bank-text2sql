from datetime import date

import pytest

from app.core.exceptions import LLMOutputError
from app.pipeline.steps.period_check import check_periods_are_used, extract_bounds
from app.pipeline.steps.time_parser import ResolvedPeriod

NOVEMBER = [ResolvedPeriod("geçen ay", date(2025, 11, 1), date(2025, 11, 30))]


def where(condition: str) -> str:
    return f"SELECT COUNT(*) FROM t WHERE {condition}"


@pytest.mark.parametrize("condition", [
    "open_date >= '2025-11-01' AND open_date < '2025-12-01'",
    "txn_ts >= '2025-11-01 00:00:00' AND txn_ts < '2025-12-01 00:00:00'",
    "open_date >= '2025-11-01' AND open_date <= '2025-11-30'",
    "open_date BETWEEN '2025-11-01' AND '2025-11-30'",
    "txn_ts BETWEEN '2025-11-01' AND '2025-11-30 23:59:59'",
    "date(txn_ts) BETWEEN '2025-11-01' AND '2025-11-30'",
    "strftime('%Y-%m', txn_ts) = '2025-11'",
    "'2025-11-01' <= open_date AND '2025-12-01' > open_date",
    "open_date > '2025-10-31' AND open_date < '2025-12-01'",
])
def test_equivalent_ways_to_write_the_period_pass(condition: str) -> None:
    check_periods_are_used(where(condition), NOVEMBER)


@pytest.mark.parametrize("condition", [
    "txn_ts >= '2025-11-01' AND txn_ts <= '2025-11-30'",      # drops the last day
    "open_date >= '2025-10-01' AND open_date < '2025-12-01'",  # wrong start
    "open_date >= '2025-11-01' AND open_date < '2025-11-30'",  # drops the last day
    "open_date >= '2025-11-01'",                               # no end
    "strftime('%Y-%m', txn_ts) = '2025-10'",                   # wrong month
    "customer_type = 'INDIVIDUAL'",                            # no period at all
])
def test_wrong_or_partial_periods_are_rejected(condition: str) -> None:
    with pytest.raises(LLMOutputError):
        check_periods_are_used(where(condition), NOVEMBER)


def test_single_day_by_equality() -> None:
    day = [ResolvedPeriod("01.03.2025", date(2025, 3, 1), date(2025, 3, 1))]
    check_periods_are_used(where("open_date = '2025-03-01'"), day)
    with pytest.raises(LLMOutputError):
        check_periods_are_used(where("txn_ts = '2025-03-01'"), day)  # no row has midnight


def test_adjacent_periods_pass_separately_or_merged() -> None:
    years = [ResolvedPeriod("2025", date(2025, 1, 1), date(2025, 12, 31)),
             ResolvedPeriod("2026", date(2026, 1, 1), date(2026, 12, 26))]
    check_periods_are_used(where(
        "(open_date >= '2025-01-01' AND open_date < '2026-01-01') "
        "OR (open_date >= '2026-01-01' AND open_date < '2026-12-27')"), years)
    check_periods_are_used(where("open_date >= '2025-01-01' AND open_date < '2026-12-27'"),
                           years)


def test_separate_periods_cannot_be_merged() -> None:
    gap = [ResolvedPeriod("2024", date(2024, 1, 1), date(2024, 12, 31)),
           ResolvedPeriod("2026", date(2026, 1, 1), date(2026, 12, 26))]
    with pytest.raises(LLMOutputError):
        check_periods_are_used(where("open_date >= '2024-01-01' AND open_date < '2026-12-27'"),
                               gap)


def test_snapshot_bounds_inside_a_subquery_count() -> None:
    sql = ("SELECT SUM(balance) FROM account_daily_balances WHERE balance_date = "
           "(SELECT MAX(balance_date) FROM account_daily_balances "
           "WHERE balance_date >= '2025-11-01' AND balance_date < '2025-12-01')")
    check_periods_are_used(sql, NOVEMBER)


def test_no_periods_means_no_check() -> None:
    check_periods_are_used(where("customer_type = 'INDIVIDUAL'"), [])


def test_bounds_ignore_non_date_literals() -> None:
    bounds = extract_bounds(where("amount > 1000 AND city = 'İzmir' AND status = 'ACTIVE'"))
    assert bounds.lower == set() and bounds.upper == set()
