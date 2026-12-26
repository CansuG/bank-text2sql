"""Tests for the deterministic time-expression parser. Today is fixed to 2026-12-26."""

from datetime import date

import pytest

from app.pipeline.steps.time_parser import (
    ResolvedPeriod,
    coverage_note,
    resolve_time_expressions,
)
from app.pipeline.text_to_sql import format_time_ranges

TODAY = date(2026, 12, 26)  # a Saturday


def periods(question: str, today: date = TODAY) -> list[tuple[str, str, str]]:
    return [(p.text, p.start.isoformat(), p.end.isoformat())
            for p in resolve_time_expressions(question, today)]


@pytest.mark.parametrize(("question", "expected"), [
    # Rolling windows end today. "son 3 ay" is the case that motivated Phase 2.3.
    ("Son 3 ayda kaç kredi verildi?", [("Son 3 ayda", "2026-09-27", "2026-12-26")]),
    ("son üç ay", [("son üç ay", "2026-09-27", "2026-12-26")]),
    ("son ay", [("son ay", "2026-11-27", "2026-12-26")]),
    ("son 7 gün", [("son 7 gün", "2026-12-20", "2026-12-26")]),
    ("son 2 hafta", [("son 2 hafta", "2026-12-13", "2026-12-26")]),
    ("son 2 yıl", [("son 2 yıl", "2024-12-27", "2026-12-26")]),
    ("son on iki ay", [("son on iki ay", "2025-12-27", "2026-12-26")]),
    # Relative calendar periods.
    ("bugün", [("bugün", "2026-12-26", "2026-12-26")]),
    ("dün", [("dün", "2026-12-25", "2026-12-25")]),
    ("bu hafta", [("bu hafta", "2026-12-21", "2026-12-26")]),
    ("geçen hafta", [("geçen hafta", "2026-12-14", "2026-12-20")]),
    ("bu ay", [("bu ay", "2026-12-01", "2026-12-26")]),
    ("geçen ay", [("geçen ay", "2026-11-01", "2026-11-30")]),
    ("bu sene", [("bu sene", "2026-01-01", "2026-12-26")]),
    ("geçen yıl", [("geçen yıl", "2025-01-01", "2025-12-31")]),
    # Months: without a year, the most recent one that has started.
    ("Eylül'de", [("Eylül'de", "2026-09-01", "2026-09-30")]),
    ("eylülde", [("eylülde", "2026-09-01", "2026-09-30")]),
    ("Aralık", [("Aralık", "2026-12-01", "2026-12-26")]),
    ("EYLÜL 2025", [("EYLÜL 2025", "2025-09-01", "2025-09-30")]),
    ("2024 Şubat", [("2024 Şubat", "2024-02-01", "2024-02-29")]),
    # Years and quarters.
    ("2025'te", [("2025'te", "2025-01-01", "2025-12-31")]),
    ("2025 yılında", [("2025 yılında", "2025-01-01", "2025-12-31")]),
    ("3. çeyrek 2025", [("3. çeyrek 2025", "2025-07-01", "2025-09-30")]),
    ("2025 Q3", [("2025 Q3", "2025-07-01", "2025-09-30")]),
    ("ilk çeyrek", [("ilk çeyrek", "2026-01-01", "2026-03-31")]),
    # Several expressions, in order of appearance.
    ("Eylül 2025 ile 2024 Eylül", [("Eylül 2025", "2025-09-01", "2025-09-30"),
                                  ("2024 Eylül", "2024-09-01", "2024-09-30")]),
    ("geçen ay ve bu yıl", [("geçen ay", "2026-11-01", "2026-11-30"),
                            ("bu yıl", "2026-01-01", "2026-12-26")]),
    # Explicit dates: their year or month is not read on its own.
    ("01.03.2025 tarihinde", [("01.03.2025", "2025-03-01", "2025-03-01")]),
    ("1/3/2025", [("1/3/2025", "2025-03-01", "2025-03-01")]),
    ("2025-06-30 itibarıyla", [("2025-06-30", "2025-06-30", "2025-06-30")]),
    ("15 Ocak 2026 günü", [("15 Ocak 2026", "2026-01-15", "2026-01-15")]),
    ("15 Ocak'ta", [("15 Ocak'ta", "2026-01-15", "2026-01-15")]),
    ("27 Aralık", [("27 Aralık", "2025-12-27", "2025-12-27")]),     # not yet this year
    ("1-15 Mart 2025 arasında", [("1-15 Mart 2025", "2025-03-01", "2025-03-15")]),
    ("1 ile 15 Mart 2025", [("1 ile 15 Mart 2025", "2025-03-01", "2025-03-15")]),
    ("20-30 Aralık", [("20-30 Aralık", "2026-12-20", "2026-12-26")]),  # runs until today
    ("01.03.2025 - 15.03.2025 arası", [("01.03.2025 - 15.03.2025", "2025-03-01",
                                        "2025-03-15")]),
    ("31.02.2025 tarihinde", []),                                      # impossible: left to LLM
    # The last or first day of a month or year.
    ("Eylül sonu itibarıyla", [("Eylül sonu", "2026-09-30", "2026-09-30")]),
    ("eylül ayının sonunda", [("eylül ayının sonunda", "2026-09-30", "2026-09-30")]),
    ("Eylül 2025 sonu", [("Eylül 2025 sonu", "2025-09-30", "2025-09-30")]),
    ("2025 Eylül sonu", [("2025 Eylül sonu", "2025-09-30", "2025-09-30")]),
    ("Mart başında", [("Mart başında", "2026-03-01", "2026-03-01")]),
    ("geçen ayın sonu", [("geçen ayın sonu", "2026-11-30", "2026-11-30")]),
    ("bu ay başı", [("bu ay başı", "2026-12-01", "2026-12-01")]),
    ("2025 yıl sonu itibarıyla", [("2025 yıl sonu", "2025-12-31", "2025-12-31")]),
    ("geçen yıl sonu", [("geçen yıl sonu", "2025-12-31", "2025-12-31")]),
    ("bu yıl başı", [("bu yıl başı", "2026-01-01", "2026-01-01")]),
    ("aylık ay sonu bakiyeleri", []),                                  # a series, not a day
    ("Eylül sonuçları", [("Eylül", "2026-09-01", "2026-09-30")]),       # "sonuç" is not "sonu"
    # No time expression.
    ("İstanbul'daki müşteri sayısı", []),
    ("1000 TL üstü işlemler", []),
    ("Kaç müşteri var?", []),
])
def test_time_expressions_are_resolved(
    question: str, expected: list[tuple[str, str, str]]
) -> None:
    assert periods(question) == expected


def test_month_shift_clamps_to_the_end_of_month() -> None:
    assert periods("son 1 ay", date(2026, 3, 31)) == [("son 1 ay", "2026-03-01", "2026-03-31")]


def test_assumption_sentence() -> None:
    period = ResolvedPeriod("son 3 ay", date(2026, 9, 27), date(2026, 12, 26))
    assert period.assumption == "'son 3 ay' 2026-09-27 – 2026-12-26 olarak alındı."
    assert ResolvedPeriod("dün", TODAY, TODAY).assumption == "'dün' 2026-12-26 olarak alındı."


DATA = (date(2023, 1, 1), date(2026, 12, 25))  # data ends yesterday, as usual


def test_missing_today_alone_is_not_noted() -> None:
    period = ResolvedPeriod("son 3 ay", date(2026, 9, 27), TODAY)
    assert coverage_note([period], *DATA, TODAY) is None


@pytest.mark.parametrize("period", [
    ResolvedPeriod("2022", date(2022, 1, 1), date(2022, 12, 31)),        # before the data
    ResolvedPeriod("2027", date(2027, 1, 1), date(2027, 12, 31)),        # in the future
])
def test_period_outside_the_data_is_noted(period: ResolvedPeriod) -> None:
    note = coverage_note([period], *DATA, TODAY)
    assert note is not None
    assert note.startswith("Veri 2023-01-01 – 2026-12-25 dönemini kapsıyor")


def test_stale_data_is_noted() -> None:
    period = ResolvedPeriod("son 3 ay", date(2026, 9, 27), TODAY)
    assert coverage_note([period], date(2023, 1, 1), date(2026, 9, 30), TODAY) is not None


def test_prompt_ranges_use_half_open_bounds() -> None:
    period = ResolvedPeriod("son 3 ay", date(2026, 9, 27), TODAY)
    assert format_time_ranges([period]) == (
        "  - \"son 3 ay\": start '2026-09-27', end_exclusive '2026-12-27'"
    )
    assert format_time_ranges([]) == "  (none)"
