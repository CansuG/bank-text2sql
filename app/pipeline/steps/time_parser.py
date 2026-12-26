"""Turn Turkish time expressions in a question into exact date ranges, in code.

The LLM is told to use these ranges verbatim, and the pipeline checks that it did. The
assumption sentences shown to the user also come from here, so the stated period and the
queried period cannot disagree.

Conventions:
    * Everything is anchored to `today`, not to the end of the data.
    * "son N gün/hafta/ay/yıl" is a rolling window that ends today: "son 3 ay" on
      2026-12-26 is 2026-09-27..2026-12-26.
    * A month, quarter or "this ..." period that is still running ends today.
    * A month or quarter without a year means the most recent one that starts on or
      before today.
    * Explicit dates ("01.03.2025", "2025-06-30", "15 Ocak 2026", "1-15 Mart 2025",
      "01.03.2025 - 15.03.2025") are resolved before anything else, so the year or month
      inside them is not read as a whole year or month. A day and month without a year
      means the most recent such day; an impossible date is left to the LLM.
    * "<ay> sonu/başı", "geçen ay sonu", "2025 sonu", "bu yıl başı" are one day: the last or
      first day of that month or year. A bare "ay sonu" is not resolved: "aylık ay sonu
      bakiyeleri" means every month's last day, a series the LLM has to build.
    * Expressions that are not recognised are left to the LLM and its prompt rule.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from app.core.text import TURKISH_LETTER, normalize

MONTHS = ("ocak", "şubat", "mart", "nisan", "mayıs", "haziran", "temmuz", "ağustos",
          "eylül", "ekim", "kasım", "aralık")
NUMBER_WORDS = {
    "bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5, "altı": 6, "yedi": 7, "sekiz": 8,
    "dokuz": 9, "on": 10, "on bir": 11, "on iki": 12,
}
QUARTER_WORDS = {"ilk": 1, "birinci": 1, "ikinci": 2, "üçüncü": 3, "dördüncü": 4}

_W = TURKISH_LETTER
_SUFFIX = rf"(?:'?{_W}*)"  # optional case suffix: Eylül'de, eylülde, 2025'te
_START = rf"(?<!{_W})(?<!\d)"
_END = rf"(?!{_W})(?!\d)"
_YEAR = r"(20\d{2})"
_MONTH = "(" + "|".join(MONTHS) + ")"
_NUMBER = r"(\d{1,3}|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + ")"
_UNIT = r"(gün|hafta|ay|yıl|sene)"
_QUARTER = r"(?:([1-4])\.?|(" + "|".join(QUARTER_WORDS) + r"))\s*çeyrek"
# A numeric date: 01.03.2025, 1/3/2025, 01-03-2025 or 2025-03-01.
_NUMERIC_DATE = r"(?:\d{1,2}[./-]\d{1,2}[./-]20\d{2}|20\d{2}-\d{1,2}-\d{1,2})"
_RANGE_JOIN = r"(?:\s*[-–]\s*|\s+ile\s+)"
# "sonu" / "başı" with the case endings used in questions; not "sonuç" (result).
_EDGE = r"(sonu|başı)(?:n(?:da|daki|dan|a))?"
_MONTH_WORD = rf"(?:\s+ay{_W}*)?"  # "Eylül ayı sonu", "Eylül ayının sonu"
_YEAR_WORD = r"(?:\s+(?:yıl|yılı|yılın|yılının|sene|senesi|senesinin))?"


@dataclass(frozen=True)
class ResolvedPeriod:
    text: str  # the expression as written in the question
    start: date
    end: date  # inclusive

    @property
    def end_exclusive(self) -> date:
        return self.end + timedelta(days=1)

    @property
    def assumption(self) -> str:
        if self.start == self.end:
            return f"'{self.text}' {self.start.isoformat()} olarak alındı."
        return f"'{self.text}' {self.start.isoformat()} – {self.end.isoformat()} olarak alındı."


# --------------------------------------------------------------------------- date helpers


def _add_months(day: date, months: int) -> date:
    """Shift by calendar months, clamping the day: 31 March - 1 month is 28 February."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, last))


def _month_range(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _quarter_range(year: int, quarter: int) -> tuple[date, date]:
    start, _ = _month_range(year, 3 * quarter - 2)
    _, end = _month_range(year, 3 * quarter)
    return start, end


def _clip(start: date, end: date, today: date) -> tuple[date, date]:
    """A period that is still running ends today; a future period is kept whole."""
    return (start, today) if start <= today < end else (start, end)


# --------------------------------------------------------------------------- parsing


def _rolling(number: str, unit: str, today: date) -> tuple[date, date]:
    n = int(number) if number.isdigit() else NUMBER_WORDS[number]
    if unit == "gün":
        start = today - timedelta(days=n)
    elif unit == "hafta":
        start = today - timedelta(weeks=n)
    elif unit == "ay":
        start = _add_months(today, -n)
    else:  # yıl, sene
        start = _add_months(today, -12 * n)
    return start + timedelta(days=1), today


def _relative(word: str, unit: str, today: date) -> tuple[date, date]:
    if unit == "gün":  # bugün / dün are matched separately
        raise ValueError(unit)
    if unit == "hafta":
        monday = today - timedelta(days=today.weekday())
        if word == "bu":
            return monday, today
        return monday - timedelta(days=7), monday - timedelta(days=1)
    if unit == "ay":
        if word == "bu":
            return date(today.year, today.month, 1), today
        previous = _add_months(today, -1)
        return _month_range(previous.year, previous.month)
    if word == "bu":  # yıl, sene
        return date(today.year, 1, 1), today
    return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)


def _latest_month(month: int, today: date) -> tuple[date, date]:
    year = today.year if month <= today.month else today.year - 1
    return _clip(*_month_range(year, month), today)


def _latest_quarter(quarter: int, today: date) -> tuple[date, date]:
    current = (today.month - 1) // 3 + 1
    year = today.year if quarter <= current else today.year - 1
    return _clip(*_quarter_range(year, quarter), today)


def _quarter_number(digit: str | None, word: str | None) -> int:
    return int(digit) if digit else QUARTER_WORDS[word or ""]


def _make_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _numeric_date(text: str) -> date | None:
    parts = [int(x) for x in re.split(r"[./-]", text)]
    if parts[0] >= 2000:  # 2025-03-01
        return _make_date(parts[0], parts[1], parts[2])
    return _make_date(parts[2], parts[1], parts[0])  # 01.03.2025 is day.month.year


def _numeric_range(m: re.Match[str], today: date) -> tuple[date, date] | None:
    first, last = _numeric_date(m[1]), _numeric_date(m[2])
    return (first, last) if first and last and first <= last else None


def _numeric_day(m: re.Match[str], today: date) -> tuple[date, date] | None:
    day = _numeric_date(m[1])
    return (day, day) if day else None


def _year_for(month: int, day: int, year: str | None, today: date) -> int:
    """The given year, or the most recent year in which month/day is not after today."""
    if year:
        return int(year)
    candidate = _make_date(today.year, month, min(day, 28))
    return today.year if candidate and (month, day) <= (today.month, today.day) else today.year - 1


def _named_day(m: re.Match[str], today: date) -> tuple[date, date] | None:
    month = MONTHS.index(m[2]) + 1
    day = _make_date(_year_for(month, int(m[1]), m[3], today), month, int(m[1]))
    return (day, day) if day else None


def _edge_day(year: int, month: int | None, edge: str) -> tuple[date, date]:
    """The last ("sonu") or first ("başı") day of a month, or of a year without a month."""
    if month is None:
        day = date(year, 12, 31) if edge == "sonu" else date(year, 1, 1)
    else:
        first, last = _month_range(year, month)
        day = last if edge == "sonu" else first
    return day, day


def _latest_year_of(month: int, today: date) -> int:
    return today.year if month <= today.month else today.year - 1


def _relative_edge(word: str, unit: str, edge: str, today: date) -> tuple[date, date]:
    if unit == "ay":
        anchor = today if word == "bu" else _add_months(today, -1)
        return _edge_day(anchor.year, anchor.month, edge)
    return _edge_day(today.year if word == "bu" else today.year - 1, None, edge)


def _named_day_range(m: re.Match[str], today: date) -> tuple[date, date] | None:
    month = MONTHS.index(m[3]) + 1
    year = int(m[4]) if m[4] else (today.year if month <= today.month else today.year - 1)
    first, last = _make_date(year, month, int(m[1])), _make_date(year, month, int(m[2]))
    if not (first and last and first <= last):
        return None
    return _clip(first, last, today)


# Each rule: (pattern, resolver(match, today) -> (start, end) or None). Rules are tried in
# order and a matched span is masked, so "Eylül 2025" is one period, not a month and a year.
# A resolver returns None for an impossible date: the span is masked, no period is made.
Resolver = Callable[[re.Match[str], date], tuple[date, date] | None]

_RULES: list[tuple[re.Pattern[str], Resolver]] = [
    # Explicit dates first: their year and month must not be read on their own.
    (re.compile(rf"{_START}({_NUMERIC_DATE}){_SUFFIX}{_RANGE_JOIN}({_NUMERIC_DATE}){_SUFFIX}"
                rf"{_END}"), _numeric_range),
    (re.compile(rf"{_START}({_NUMERIC_DATE}){_SUFFIX}{_END}"), _numeric_day),
    (re.compile(rf"{_START}(\d{{1,2}}){_RANGE_JOIN}(\d{{1,2}})\s+{_MONTH}{_SUFFIX}"
                rf"(?:\s+{_YEAR}{_SUFFIX})?{_END}"), _named_day_range),
    (re.compile(rf"{_START}(\d{{1,2}})\s+{_MONTH}{_SUFFIX}(?:\s+{_YEAR}{_SUFFIX})?{_END}"),
     _named_day),
    # The last or first day of a month or year, before the month and year rules.
    (re.compile(rf"{_START}{_MONTH}{_SUFFIX}\s+{_YEAR}{_SUFFIX}{_MONTH_WORD}\s+{_EDGE}{_END}"),
     lambda m, t: _edge_day(int(m[2]), MONTHS.index(m[1]) + 1, m[3])),
    (re.compile(rf"{_START}{_YEAR}{_SUFFIX}\s+{_MONTH}{_SUFFIX}{_MONTH_WORD}\s+{_EDGE}{_END}"),
     lambda m, t: _edge_day(int(m[1]), MONTHS.index(m[2]) + 1, m[3])),
    (re.compile(rf"{_START}{_MONTH}{_SUFFIX}{_MONTH_WORD}\s+{_EDGE}{_END}"),
     lambda m, t: _edge_day(_latest_year_of(MONTHS.index(m[1]) + 1, t),
                            MONTHS.index(m[1]) + 1, m[2])),
    (re.compile(rf"{_START}(bu|geçen|önceki)\s+(ay|yıl|sene)(?:ın)?\s+{_EDGE}{_END}"),
     lambda m, t: _relative_edge("bu" if m[1] == "bu" else "geçen",
                                 "ay" if m[2] == "ay" else "yıl", m[3], t)),
    (re.compile(rf"{_START}{_YEAR}{_SUFFIX}{_YEAR_WORD}\s+{_EDGE}{_END}"),
     lambda m, t: _edge_day(int(m[1]), None, m[2])),
    (re.compile(rf"{_START}son\s+{_NUMBER}\s+{_UNIT}{_SUFFIX}{_END}"),
     lambda m, t: _rolling(m[1], m[2], t)),
    (re.compile(rf"{_START}son\s+(hafta|ay|yıl|sene){_SUFFIX}{_END}"),
     lambda m, t: _rolling("1", m[1], t)),
    (re.compile(rf"{_START}(bu|geçen|önceki)\s+(hafta|ay|yıl|sene){_SUFFIX}{_END}"),
     lambda m, t: _relative("bu" if m[1] == "bu" else "geçen", m[2], t)),
    (re.compile(rf"{_START}bugün{_SUFFIX}{_END}"), lambda m, t: (t, t)),
    (re.compile(rf"{_START}dün{_SUFFIX}{_END}"),
     lambda m, t: (t - timedelta(days=1), t - timedelta(days=1))),
    (re.compile(rf"{_START}{_YEAR}{_SUFFIX}\s+{_QUARTER}{_SUFFIX}{_END}"),
     lambda m, t: _clip(*_quarter_range(int(m[1]), _quarter_number(m[2], m[3])), t)),
    (re.compile(rf"{_START}{_QUARTER}\s+{_YEAR}{_SUFFIX}{_END}"),
     lambda m, t: _clip(*_quarter_range(int(m[3]), _quarter_number(m[1], m[2])), t)),
    (re.compile(rf"{_START}q([1-4])\s*{_YEAR}{_SUFFIX}{_END}"),
     lambda m, t: _clip(*_quarter_range(int(m[2]), int(m[1])), t)),
    (re.compile(rf"{_START}{_YEAR}\s*q([1-4]){_SUFFIX}{_END}"),
     lambda m, t: _clip(*_quarter_range(int(m[1]), int(m[2])), t)),
    (re.compile(rf"{_START}{_QUARTER}{_SUFFIX}{_END}"),
     lambda m, t: _latest_quarter(_quarter_number(m[1], m[2]), t)),
    (re.compile(rf"{_START}{_MONTH}{_SUFFIX}\s+{_YEAR}{_SUFFIX}{_END}"),
     lambda m, t: _clip(*_month_range(int(m[2]), MONTHS.index(m[1]) + 1), t)),
    (re.compile(rf"{_START}{_YEAR}{_SUFFIX}\s+{_MONTH}{_SUFFIX}{_END}"),
     lambda m, t: _clip(*_month_range(int(m[1]), MONTHS.index(m[2]) + 1), t)),
    (re.compile(rf"{_START}{_MONTH}{_SUFFIX}{_END}"),
     lambda m, t: _latest_month(MONTHS.index(m[1]) + 1, t)),
    (re.compile(rf"{_START}{_YEAR}{_SUFFIX}(?:\s+(?:yılı|yılında|senesi|senesinde))?{_END}"),
     lambda m, t: _clip(date(int(m[1]), 1, 1), date(int(m[1]), 12, 31), t)),
]


def resolve_time_expressions(question: str, today: date) -> list[ResolvedPeriod]:
    """Find the recognised time expressions in `question`, in order of appearance."""
    text = normalize(question)
    found: list[tuple[int, ResolvedPeriod]] = []
    for pattern, resolve in _RULES:
        for match in pattern.finditer(text):
            resolved = resolve(match, today)
            span = match.span()
            if resolved is not None:
                start, end = resolved
                found.append((span[0], ResolvedPeriod(question[span[0]:span[1]], start, end)))
            text = text[:span[0]] + " " * (span[1] - span[0]) + text[span[1]:]
    return [period for _, period in sorted(found, key=lambda item: item[0])]


def coverage_note(
    periods: list[ResolvedPeriod], data_start: date, data_end: date, today: date
) -> str | None:
    """A Turkish note when a period reaches outside the data, or None.

    The data normally ends yesterday, so a period that only misses today is not reported.
    """
    def misses_data(period: ResolvedPeriod) -> bool:
        # Ignore today alone: it is never in the data yet.
        needed_end = today - timedelta(days=1) if period.end == today else period.end
        return period.start < data_start or needed_end > data_end

    if not any(misses_data(p) for p in periods):
        return None
    return (f"Veri {data_start.isoformat()} – {data_end.isoformat()} dönemini kapsıyor; "
            "seçilen dönemin bu aralık dışındaki kısmı için kayıt yok.")
