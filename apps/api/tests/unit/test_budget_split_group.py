"""Requests of one RFQ split show one remaining-budget figure, as they are approved as one
(PPS-294)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from procurepilot_api.modules.requests.budget_status import (
    BudgetRow,
    BudgetStatus,
    SpendRow,
    compute_budget_status,
)

NEEDED = date(2026, 12, 3)


def _budget(cost_centre_id: UUID, amount: str = "200000") -> BudgetRow:
    return BudgetRow(
        id=uuid4(),
        amount=Decimal(amount),
        currency="EGP",
        period="monthly",
        period_start=date(2026, 12, 1),
        scope="cost_centre",
        branch_id=None,
        cost_centre_id=cost_centre_id,
    )


def _spend(
    amount: str, cost_centre_id: UUID, *, request_id: UUID | None = None, group: UUID | None = None
) -> SpendRow:
    return SpendRow(
        request_id=request_id or uuid4(),
        amount=Decimal(amount),
        currency="EGP",
        branch_id=uuid4(),
        cost_centre_id=cost_centre_id,
        required_by_date=NEEDED,
        request_group_id=group,
    )


def _status(
    request_id: UUID,
    amount: str,
    cost_centre_id: UUID,
    budgets: list[BudgetRow],
    spend: list[SpendRow],
    group: UUID | None = None,
) -> BudgetStatus:
    result = compute_budget_status(
        request_id=request_id,
        request_amount=Decimal(amount),
        request_currency="EGP",
        branch_id=uuid4(),
        cost_centre_id=cost_centre_id,
        required_by=NEEDED,
        budgets=budgets,
        committed_spend=spend,
        request_group_id=group,
    )
    assert result is not None and result.remaining_amount is not None
    return result


def test_every_request_of_a_split_shows_the_same_remaining() -> None:
    # The Nuvara Group split: 39,700 + 10,425 + 5,340 against 200,000. The queue showed
    # 154,960 / 149,875 / 184,235.
    cost_centre_id, group = uuid4(), uuid4()
    amounts = {uuid4(): "39700", uuid4(): "10425", uuid4(): "5340"}
    spend = [_spend(a, cost_centre_id, request_id=i, group=group) for i, a in amounts.items()]
    budgets = [_budget(cost_centre_id)]

    results = [_status(i, a, cost_centre_id, budgets, spend, group) for i, a in amounts.items()]

    assert {Decimal(r.remaining_amount.amount) for r in results} == {Decimal("200000")}
    assert {r.status for r in results} == {"within"}


def test_spend_outside_the_split_still_counts() -> None:
    cost_centre_id, group = uuid4(), uuid4()
    first, second = uuid4(), uuid4()
    spend = [
        _spend("39700", cost_centre_id, request_id=first, group=group),
        _spend("10425", cost_centre_id, request_id=second, group=group),
        _spend("59280", cost_centre_id),
        _spend("1000", cost_centre_id, group=uuid4()),
    ]

    result = _status(first, "39700", cost_centre_id, [_budget(cost_centre_id)], spend, group)

    assert Decimal(result.remaining_amount.amount) == Decimal("139720")


def test_the_split_is_over_budget_as_a_whole_even_when_each_request_fits() -> None:
    cost_centre_id, group = uuid4(), uuid4()
    first, second = uuid4(), uuid4()
    spend = [
        _spend("600", cost_centre_id, request_id=first, group=group),
        _spend("600", cost_centre_id, request_id=second, group=group),
    ]
    budgets = [_budget(cost_centre_id, "1000")]

    results = [
        _status(first, "600", cost_centre_id, budgets, spend, group),
        _status(second, "600", cost_centre_id, budgets, spend, group),
    ]

    assert {r.status for r in results} == {"over"}
    assert all(r.exceeds for r in results)
    assert {Decimal(r.remaining_amount.amount) for r in results} == {Decimal("1000")}


def test_the_split_reaches_the_near_threshold_as_a_whole() -> None:
    cost_centre_id, group = uuid4(), uuid4()
    first, second = uuid4(), uuid4()
    spend = [
        _spend("450", cost_centre_id, request_id=first, group=group),
        _spend("450", cost_centre_id, request_id=second, group=group),
    ]

    result = _status(first, "450", cost_centre_id, [_budget(cost_centre_id, "1000")], spend, group)

    assert result.status == "near"


def test_a_draft_split_request_counts_itself_and_its_committed_siblings() -> None:
    # Drafts are not committed spend: the request's own amount is added to the siblings found.
    cost_centre_id, group = uuid4(), uuid4()
    spend = [_spend("600", cost_centre_id, group=group)]

    result = _status(
        uuid4(), "500", cost_centre_id, [_budget(cost_centre_id, "1000")], spend, group
    )

    assert result.status == "over"
    assert Decimal(result.remaining_amount.amount) == Decimal("1000")


def test_an_ordinary_request_is_unchanged() -> None:
    cost_centre_id = uuid4()
    own = uuid4()
    spend = [
        _spend("100", cost_centre_id, request_id=own),
        _spend("300", cost_centre_id, group=uuid4()),
    ]

    result = _status(own, "100", cost_centre_id, [_budget(cost_centre_id, "1000")], spend)

    assert Decimal(result.remaining_amount.amount) == Decimal("700")
    assert result.status == "within"
