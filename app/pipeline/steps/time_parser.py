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
    * Expressions that are not recognised are left to the LLM and its prompt rule.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

MONTHS = ("ocak", "şubat", "mart", "nisan", "mayıs", "haziran", "temmuz", "ağustos",
          "eylül", "ekim", "kasım", "aralık")
NUMBER_WORDS = {
    "bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5, "altı": 6, "yedi": 7, "sekiz": 8,
    "dokuz": 9, "on": 10, "on bir": 11, "on iki": 12,
}
QUARTER_WORDS = {"ilk": 1, "birinci": 1, "ikinci": 2, "üçüncü": 3, "dördüncü": 4}

_W = r"[a-zçğıöşü]"  # a Turkish lowercase letter, for suffixes and word boundaries
_SUFFIX = rf"(?:'?{_W}*)"  # optional case suffix: Eylül'de, eylülde, 2025'te
_START = rf"(?<!{_W})(?<!\d)"
_END = rf"(?!{_W})(?!\d)"
_YEAR = r"(20\d{2})"
_MONTH = "(" + "|".join(MONTHS) + ")"
_NUMBER = r"(\d{1,3}|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + ")"
_UNIT = r"(gün|hafta|ay|yıl|sene)"
_QUARTER = r"(?:([1-4])\.?|(" + "|".join(QUARTER_WORDS) + r"))\s*çeyrek"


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


def normalize(text: str) -> str:
    """Lowercase with Turkish rules, keeping every character at its index.

    str.lower() turns 'İ' into two characters ('i' + combining dot) and 'I' into 'i';
    both are wrong for Turkish and the first would shift the match positions.
    """
    text = text.replace("İ", "i").replace("I", "ı").replace("’", "'").replace("‘", "'")
    return text.lower()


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


# Each rule: (pattern, resolver(match, today) -> (start, end)). Rules are tried in order and
# a matched span is masked, so "Eylül 2025" is one period, not a month and a year.
Resolver = Callable[[re.Match[str], date], tuple[date, date]]

_RULES: list[tuple[re.Pattern[str], Resolver]] = [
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
            start, end = resolve(match, today)
            span = match.span()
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
