from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from dateutil.relativedelta import relativedelta

from procurepilot_api.modules.requests.schemas import BudgetStatus, Money

type BudgetScope = Literal["organisation", "branch", "cost_centre"]
type BudgetPeriod = Literal["monthly", "quarterly", "annual"]


@dataclass(frozen=True)
class BudgetRow:
    id: UUID
    amount: Decimal
    currency: str
    period: BudgetPeriod
    period_start: date
    scope: BudgetScope
    branch_id: UUID | None
    cost_centre_id: UUID | None


@dataclass(frozen=True)
class SpendRow:
    request_id: UUID
    amount: Decimal
    currency: str
    branch_id: UUID
    cost_centre_id: UUID | None
    required_by_date: date
    # The RFQ split the request belongs to, if any: a split is approved as one (ADR-023).
    request_group_id: UUID | None = None


def compute_budget_status(
    *,
    request_id: UUID,
    request_amount: Decimal | None,
    request_currency: str | None,
    branch_id: UUID,
    cost_centre_id: UUID | None,
    required_by: date,
    budgets: list[BudgetRow],
    committed_spend: list[SpendRow] | Callable[[BudgetRow], list[SpendRow]],
    request_group_id: UUID | None = None,
) -> BudgetStatus | None:
    """``committed_spend`` may be a loader called with the chosen budget, so the caller can
    fetch only that budget's period, currency and scope rather than every committed request.

    A request in an RFQ split (``request_group_id``) is judged with its split: the remaining
    figure leaves out every request of the split, and the status compares the split's committed
    total with it. So all requests of one split show the same figure, as they are approved as
    one (PPS-294). Before, each showed a different remaining: the others subtracted, itself not.
    """
    if request_amount is None or request_currency is None:
        return None

    applicable = [
        budget
        for budget in budgets
        if budget.currency == request_currency
        and budget_occurrence(budget, required_by) is not None
        and _budget_targets_request(
            budget,
            branch_id=branch_id,
            cost_centre_id=cost_centre_id,
        )
    ]
    selected = _most_specific_budgets(
        applicable,
        cost_centre_id=cost_centre_id,
    )
    chosen = _current_period_budget(selected)
    if chosen is None:
        return BudgetStatus(
            status="no_budget",
            reason_code=(
                "no_budget_at_cost_centre_level"
                if cost_centre_id is not None
                and any(
                    b.scope == "cost_centre" and b.cost_centre_id == cost_centre_id for b in budgets
                )
                else "no_budget_for_branch"
            ),
        )

    # The budget repeats every period: count against the occurrence the request is needed in.
    chosen = budget_occurrence(chosen, required_by) or chosen
    period_start = chosen.period_start
    period_end = budget_period_end(chosen)
    budget_amount = chosen.amount
    if callable(committed_spend):
        committed_spend = committed_spend(chosen)
    drawing = [
        spend
        for spend in committed_spend
        if spend.request_id != request_id
        and spend.currency == request_currency
        and period_start <= spend.required_by_date < period_end
        and _spend_matches_budget_scope(
            spend,
            scope=chosen.scope,
            branch_id=branch_id,
            cost_centre_id=cost_centre_id,
        )
    ]
    siblings = [
        spend
        for spend in drawing
        if request_group_id is not None and spend.request_group_id == request_group_id
    ]
    spent_amount = sum(
        (spend.amount for spend in drawing if spend not in siblings),
        Decimal("0"),
    )
    request_amount += sum((spend.amount for spend in siblings), Decimal("0"))
    remaining = budget_amount - spent_amount
    if request_amount <= remaining:
        status = (
            "near" if spent_amount + request_amount >= budget_amount * Decimal("0.8") else "within"
        )
        return BudgetStatus(
            remaining_amount=Money(amount=_format_decimal(remaining), currency=request_currency),
            status=status,
        )
    return BudgetStatus(
        remaining_amount=Money(
            amount=_format_decimal(remaining),
            currency=request_currency,
        ),
        exceeds=True,
        status="over",
    )


_PERIOD_RANK: dict[BudgetPeriod, int] = {
    "monthly": 0,
    "quarterly": 1,
    "annual": 2,
}


def _current_period_budget(budgets: list[BudgetRow]) -> BudgetRow | None:
    """FR-011 compares a request against *one* budget — "whichever R2.0 budget applies to its
    scope for the current period". ``_most_specific_budgets`` has already narrowed to a single
    scope tier; when several budgets at that tier still overlap the request's required-by date
    (the data model deliberately allows it — e.g. a running annual budget plus a supplementary
    quarterly top-up, see the ``budget`` migration), pick the one that most tightly bounds
    "now": shortest period, then latest start, then id for a deterministic result. Budgets
    recur (PPS-293), so "latest start" also means a newer budget for the same scope and period
    replaces the older one from its own start date onward.

    This mirrors the narrowest-range-wins tie-break routing already uses (research.md R3). It
    deliberately does NOT sum amounts or union the periods of overlapping budgets — that would
    double-count spend that draws down both and invent an envelope no owner defined; a genuine
    overlap is surfaced as a warning at budget-creation time (R2.0), not reconciled here.
    """
    if not budgets:
        return None
    return min(
        budgets,
        key=lambda budget: (
            _PERIOD_RANK[budget.period],
            -budget.period_start.toordinal(),
            str(budget.id),
        ),
    )


def _most_specific_budgets(
    budgets: list[BudgetRow],
    *,
    cost_centre_id: UUID | None,
) -> list[BudgetRow]:
    if cost_centre_id is not None:
        cost_centre_budgets = [budget for budget in budgets if budget.scope == "cost_centre"]
        if cost_centre_budgets:
            return cost_centre_budgets
    branch_budgets = [budget for budget in budgets if budget.scope == "branch"]
    if branch_budgets:
        return branch_budgets
    return [budget for budget in budgets if budget.scope == "organisation"]


def _budget_targets_request(
    budget: BudgetRow,
    *,
    branch_id: UUID,
    cost_centre_id: UUID | None,
) -> bool:
    if budget.scope == "organisation":
        return True
    if budget.scope == "branch":
        return budget.branch_id == branch_id
    return cost_centre_id is not None and budget.cost_centre_id == cost_centre_id


def _spend_matches_budget_scope(
    spend: SpendRow,
    *,
    scope: BudgetScope,
    branch_id: UUID,
    cost_centre_id: UUID | None,
) -> bool:
    if scope == "organisation":
        return True
    if scope == "branch":
        return spend.branch_id == branch_id
    return cost_centre_id is not None and spend.cost_centre_id == cost_centre_id


_PERIOD_MONTHS: dict[BudgetPeriod, int] = {"monthly": 1, "quarterly": 3, "annual": 12}


def budget_occurrence(budget: BudgetRow, on: date) -> BudgetRow | None:
    """The budget as it applies on on: the same row with period_start moved to the
    period that contains the date. None before the budget's first period.

    A budget is an allowance per period, not for one period only (owner decision 2026-12-13,
    PPS-293): a monthly budget from 1 November also covers December, with December's own
    spend. Each start is computed from the original start, so a budget that begins on the
    31st lands on the last day of shorter months and returns to the 31st afterwards.
    """
    if on < budget.period_start:
        return None
    months = _PERIOD_MONTHS[budget.period]
    elapsed = (on.year - budget.period_start.year) * 12 + (on.month - budget.period_start.month)
    index = elapsed // months
    start = budget.period_start + relativedelta(months=index * months)
    if start > on:
        index -= 1
        start = budget.period_start + relativedelta(months=index * months)
    return budget if index == 0 else replace(budget, period_start=start)


def budget_period_end(budget: BudgetRow) -> date:
    return budget.period_start + relativedelta(months=_PERIOD_MONTHS[budget.period])


def _format_decimal(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.0001")), "f")
