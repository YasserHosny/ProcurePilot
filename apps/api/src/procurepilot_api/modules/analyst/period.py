"""The period an analyst question names, in the workspace's calendar (PPS-272).

Deterministic, so a relative period resolves the same way whichever intent provider classified
the question. The intent model is told today's date as well, and an explicit date range it
extracts ("in March 2026") is used when no phrase here matches.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]  # fmt: skip

_LAST_DAYS = (
    re.compile(r"\b(?:last|past)\s+(\d{1,3})\s+days?\b"),
    re.compile(r"آخر\s+(\d{1,3})\s+(?:يوم|يومًا|يوما|أيام)"),
)
_LAST_MONTH = re.compile(r"\b(?:last|previous)\s+month\b|الشهر\s+(?:الماضي|السابق)")
_THIS_MONTH = re.compile(r"\bthis\s+month\b|\bmonth\s+to\s+date\b|هذا\s+الشهر|الشهر\s+الحالي")
_LAST_QUARTER = re.compile(r"\b(?:last|previous)\s+quarter\b|الربع\s+(?:الماضي|السابق)")
_THIS_QUARTER = re.compile(r"\bthis\s+quarter\b|هذا\s+الربع|الربع\s+الحالي")
_LAST_YEAR = re.compile(
    r"\b(?:last|previous)\s+year\b|(?:العام|السنة)\s+(?:الماضي|الماضية|السابق|السابقة)"
)
_THIS_YEAR = re.compile(
    r"\bthis\s+year\b|\byear\s+to\s+date\b|\bytd\b|هذا\s+العام|هذه\s+السنة|(?:العام|السنة)\s+(?:الحالي|الحالية)"
)


def resolve_period(question: str, today: date) -> tuple[date, date] | None:
    """The inclusive date range a question names relative to `today`, or None if it names none."""
    text = question.lower().translate(_ARABIC_DIGITS)
    for pattern in _LAST_DAYS:
        match = pattern.search(text)
        if match and int(match.group(1)) > 0:
            return today - timedelta(days=int(match.group(1)) - 1), today
    if _LAST_MONTH.search(text):
        return _month(today.replace(day=1) - timedelta(days=1))
    if _THIS_MONTH.search(text):
        return _month(today)
    quarter = (today.month - 1) // 3 + 1
    if _LAST_QUARTER.search(text):
        return _quarter(today.year - 1, 4) if quarter == 1 else _quarter(today.year, quarter - 1)
    if _THIS_QUARTER.search(text):
        return _quarter(today.year, quarter)
    if _LAST_YEAR.search(text):
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
    if _THIS_YEAR.search(text):
        return date(today.year, 1, 1), date(today.year, 12, 31)
    return None


def period_label(start: date | None, end: date | None) -> str:
    """How an answer names its period: «December 2026», «Q4 2026», «2026», or the dates."""
    if start is None and end is None:
        return "All time"
    if end is None:
        return f"From {start:%Y-%m-%d}"
    if start is None:
        return f"Until {end:%Y-%m-%d}"
    if (start, end) == _month(start):
        return f"{_MONTHS[start.month - 1]} {start.year}"
    if start.month in (1, 4, 7, 10) and (start, end) == _quarter(start.year, start.month // 3 + 1):
        return f"Q{start.month // 3 + 1} {start.year}"
    if (start, end) == (date(start.year, 1, 1), date(start.year, 12, 31)):
        return str(start.year)
    return f"{start:%Y-%m-%d} to {end:%Y-%m-%d}"


def _month(day: date) -> tuple[date, date]:
    last = calendar.monthrange(day.year, day.month)[1]
    return day.replace(day=1), day.replace(day=last)


def _quarter(year: int, quarter: int) -> tuple[date, date]:
    return date(year, 3 * quarter - 2, 1), _month(date(year, 3 * quarter, 1))[1]
