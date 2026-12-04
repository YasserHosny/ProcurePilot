"""PPS-272: the analyst resolves the period a question names, in the workspace's calendar."""

from datetime import date

import pytest

from procurepilot_api.modules.analyst.intent import build_intent_prompt
from procurepilot_api.modules.analyst.period import period_label, resolve_period

TODAY = date(2026, 12, 4)


@pytest.mark.parametrize(
    ("question", "start", "end"),
    [
        ("How much have we spent this month?", date(2026, 12, 1), date(2026, 12, 31)),
        ("What did we spend last month?", date(2026, 11, 1), date(2026, 11, 30)),
        ("Spend this quarter", date(2026, 10, 1), date(2026, 12, 31)),
        ("savings last quarter", date(2026, 7, 1), date(2026, 9, 30)),
        ("How much have we saved this year?", date(2026, 1, 1), date(2026, 12, 31)),
        ("spend year to date", date(2026, 1, 1), date(2026, 12, 31)),
        ("What did we spend last year?", date(2025, 1, 1), date(2025, 12, 31)),
        ("spend in the last 30 days", date(2026, 11, 5), date(2026, 12, 4)),
        ("spend over the past 7 days", date(2026, 11, 28), date(2026, 12, 4)),
        ("كم أنفقنا هذا الشهر؟", date(2026, 12, 1), date(2026, 12, 31)),
        ("ما هو الإنفاق في الشهر الماضي؟", date(2026, 11, 1), date(2026, 11, 30)),
        ("التوفير هذا العام", date(2026, 1, 1), date(2026, 12, 31)),
        ("الإنفاق في السنة الماضية", date(2025, 1, 1), date(2025, 12, 31)),
        ("الإنفاق في آخر ٣٠ يومًا", date(2026, 11, 5), date(2026, 12, 4)),
    ],
)
def test_a_named_period_resolves_to_its_dates(question: str, start: date, end: date) -> None:
    assert resolve_period(question, TODAY) == (start, end)


def test_last_month_and_last_quarter_cross_the_year_in_january() -> None:
    january = date(2027, 1, 15)
    assert resolve_period("last month", january) == (date(2026, 12, 1), date(2026, 12, 31))
    assert resolve_period("last quarter", january) == (date(2026, 10, 1), date(2026, 12, 31))


def test_a_question_without_a_period_resolves_to_none() -> None:
    assert resolve_period("How much have we spent with Al Dahabi?", TODAY) is None


@pytest.mark.parametrize(
    ("start", "end", "label"),
    [
        (None, None, "All time"),
        (date(2026, 12, 1), date(2026, 12, 31), "December 2026"),
        (date(2026, 10, 1), date(2026, 12, 31), "Q4 2026"),
        (date(2026, 1, 1), date(2026, 12, 31), "2026"),
        (date(2026, 11, 5), date(2026, 12, 4), "2026-11-05 to 2026-12-04"),
        (date(2026, 3, 1), None, "From 2026-03-01"),
        (None, date(2026, 3, 31), "Until 2026-03-31"),
    ],
)
def test_a_period_is_named_in_the_answer(start: date | None, end: date | None, label: str) -> None:
    assert period_label(start, end) == label


def test_the_intent_prompt_tells_the_model_todays_date() -> None:
    prompt = build_intent_prompt("What did we spend in the first week of March?", "", TODAY)

    assert "Today is 2026-12-04 in the workspace's calendar" in prompt
    assert "Today is" not in build_intent_prompt("spend", "", None)
