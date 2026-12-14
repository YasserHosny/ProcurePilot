"""A budget is an allowance per period, and a request counts against the period it is needed in
(owner decision 2026-12-13, PPS-293)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from procurepilot_api.modules.requests.budget_status import (
    BudgetRow,
    SpendRow,
    budget_occurrence,
    budget_period_end,
    compute_budget_status,
)


def _budget(
    *,
    amount: str = "200000",
    period: str = "monthly",
    period_start: date = date(2026, 11, 1),
    scope: str = "cost_centre",
    branch_id: UUID | None = None,
    cost_centre_id: UUID | None = None,
) -> BudgetRow:
    return BudgetRow(
        id=uuid4(),
        amount=Decimal(amount),
        currency="EGP",
        period=period,
        period_start=period_start,
        scope=scope,
        branch_id=branch_id,
        cost_centre_id=cost_centre_id,
    )


def _spend(*, amount: str, cost_centre_id: UUID, needed: date) -> SpendRow:
    return SpendRow(
        request_id=uuid4(),
        amount=Decimal(amount),
        currency="EGP",
        branch_id=uuid4(),
        cost_centre_id=cost_centre_id,
        required_by_date=needed,
    )


def test_a_monthly_budget_from_november_covers_a_request_needed_in_december() -> None:
    # The Nuvara Group case: Administration had 200,000 a month from 1 Nov; requests needed on
    # 3 Dec showed "No budget configured".
    cost_centre_id = uuid4()

    result = compute_budget_status(
        request_id=uuid4(),
        request_amount=Decimal("39700"),
        request_currency="EGP",
        branch_id=uuid4(),
        cost_centre_id=cost_centre_id,
        required_by=date(2026, 12, 3),
        budgets=[_budget(cost_centre_id=cost_centre_id)],
        committed_spend=[],
    )

    assert result is not None
    assert result.status == "within"
    assert result.remaining_amount is not None
    assert Decimal(result.remaining_amount.amount) == Decimal("200000")


def test_a_request_counts_against_the_month_it_is_needed_in() -> None:
    cost_centre_id = uuid4()
    budget = _budget(cost_centre_id=cost_centre_id)
    loaded: list[BudgetRow] = []

    def committed(occurrence: BudgetRow) -> list[SpendRow]:
        loaded.append(occurrence)
        return [
            _spend(amount="59280", cost_centre_id=cost_centre_id, needed=date(2026, 11, 20)),
            _spend(amount="10425", cost_centre_id=cost_centre_id, needed=date(2026, 12, 3)),
        ]

    result = compute_budget_status(
        request_id=uuid4(),
        request_amount=Decimal("5340"),
        request_currency="EGP",
        branch_id=uuid4(),
        cost_centre_id=cost_centre_id,
        required_by=date(2026, 12, 3),
        budgets=[budget],
        committed_spend=committed,
    )

    # November's 59,280 is not December's spend; December's 10,425 is.
    assert result is not None
    assert Decimal(result.remaining_amount.amount) == Decimal("189575")
    # The loader is asked for December, so the service fetches only that month.
    assert loaded[0].id == budget.id
    assert loaded[0].period_start == date(2026, 12, 1)
    assert budget_period_end(loaded[0]) == date(2027, 1, 1)


def test_a_budget_does_not_reach_back_before_its_start() -> None:
    cost_centre_id = uuid4()

    result = compute_budget_status(
        request_id=uuid4(),
        request_amount=Decimal("100"),
        request_currency="EGP",
        branch_id=uuid4(),
        cost_centre_id=cost_centre_id,
        required_by=date(2026, 10, 31),
        budgets=[_budget(cost_centre_id=cost_centre_id)],
        committed_spend=[],
    )

    assert result is not None
    assert result.status == "no_budget"
    assert result.reason_code == "no_budget_at_cost_centre_level"


def test_a_newer_budget_replaces_the_older_one_from_its_own_start() -> None:
    cost_centre_id = uuid4()
    old = _budget(amount="200000", cost_centre_id=cost_centre_id)
    new = _budget(amount="250000", period_start=date(2026, 12, 1), cost_centre_id=cost_centre_id)

    def status(needed: date) -> Decimal:
        result = compute_budget_status(
            request_id=uuid4(),
            request_amount=Decimal("1"),
            request_currency="EGP",
            branch_id=uuid4(),
            cost_centre_id=cost_centre_id,
            required_by=needed,
            budgets=[old, new],
            committed_spend=[],
        )
        assert result is not None and result.remaining_amount is not None
        return Decimal(result.remaining_amount.amount)

    assert status(date(2026, 11, 15)) == Decimal("200000")
    assert status(date(2026, 12, 15)) == Decimal("250000")
    assert status(date(2027, 3, 15)) == Decimal("250000")


def test_quarterly_and_annual_budgets_recur_too() -> None:
    quarterly = _budget(period="quarterly", period_start=date(2026, 1, 1))
    annual = _budget(period="annual", period_start=date(2025, 7, 1))

    q = budget_occurrence(quarterly, date(2026, 12, 3))
    a = budget_occurrence(annual, date(2026, 12, 3))

    assert q is not None and (q.period_start, budget_period_end(q)) == (
        date(2026, 10, 1),
        date(2027, 1, 1),
    )
    assert a is not None and (a.period_start, budget_period_end(a)) == (
        date(2026, 7, 1),
        date(2027, 7, 1),
    )


def test_the_first_period_is_the_budget_itself() -> None:
    budget = _budget()

    assert budget_occurrence(budget, date(2026, 11, 1)) is budget
    assert budget_occurrence(budget, date(2026, 11, 30)) is budget
    assert budget_occurrence(budget, date(2026, 10, 31)) is None


def test_a_budget_starting_mid_month_keeps_its_day() -> None:
    budget = _budget(period_start=date(2026, 11, 15))

    before = budget_occurrence(budget, date(2026, 12, 14))
    on = budget_occurrence(budget, date(2026, 12, 15))

    assert before is budget
    assert on is not None and on.period_start == date(2026, 12, 15)


def test_a_budget_starting_on_the_31st_uses_the_last_day_of_shorter_months() -> None:
    budget = _budget(period_start=date(2026, 1, 31))

    february = budget_occurrence(budget, date(2026, 2, 28))
    march_30 = budget_occurrence(budget, date(2026, 3, 30))
    march_31 = budget_occurrence(budget, date(2026, 3, 31))

    assert february is not None and february.period_start == date(2026, 2, 28)
    assert march_30 is not None and march_30.period_start == date(2026, 2, 28)
    assert march_31 is not None and march_31.period_start == date(2026, 3, 31)
