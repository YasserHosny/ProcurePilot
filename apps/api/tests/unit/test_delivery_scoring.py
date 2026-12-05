"""PPS-251: Supplier IQ scores delivery from what arrived (delivery receipts), not «Record outcome».

An order earns the share of its ordered quantity received by its expected date, averaged over its
lines. Orders not yet due are skipped. A purchase recorded by hand outside an order keeps its
recorded outcome; an order with no receipts falls back to outcomes recorded on its lines.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from procurepilot_api.modules.offers.delivery_scoring import score_deliveries

TODAY = date(2026, 12, 5)
ZERO_SCORE = Decimal("0")


def _order(
    *, due: date | None, status: str = "submitted", lines: dict[UUID, str]
) -> tuple[UUID, list[dict[str, object]]]:
    order_id = uuid4()
    rows = [
        {
            "id": order_id,
            "expected_delivery_date": due,
            "status": status,
            "line_id": line_id,
            "ordered_quantity": Decimal(quantity),
        }
        for line_id, quantity in lines.items()
    ]
    return order_id, rows


def _receipt(order_id: UUID, line_id: UUID, quantity: str, on: date) -> dict[str, object]:
    return {
        "id": uuid4(),
        "purchase_order_id": order_id,
        "purchase_order_line_id": line_id,
        "received_quantity": Decimal(quantity),
        "receipt_date": on,
    }


Rows = list[dict[str, object]]


def _scores(
    orders: Rows, receipts: Rows | None = None, purchases: Rows | None = None
) -> dict[UUID, Decimal]:
    return {
        scored.id: scored.score
        for scored in score_deliveries(
            orders=orders, receipts=receipts or [], purchases=purchases or [], today=TODAY
        )
    }


def test_an_order_received_in_full_by_its_due_date_scores_one() -> None:
    line = uuid4()
    order_id, rows = _order(due=date(2026, 12, 1), lines={line: "10"})

    assert _scores(rows, [_receipt(order_id, line, "10", date(2026, 12, 1))]) == {
        order_id: Decimal("1")
    }


def test_a_short_receipt_scores_the_share_received() -> None:
    a, b = uuid4(), uuid4()
    order_id, rows = _order(due=date(2026, 12, 1), lines={a: "10", b: "4"})
    receipts = [
        _receipt(order_id, a, "5", date(2026, 11, 30)),
        _receipt(order_id, b, "4", date(2026, 12, 1)),
    ]

    # (5/10 + 4/4) / 2
    assert _scores(rows, receipts) == {order_id: Decimal("0.75")}


def test_a_receipt_after_the_due_date_counts_as_not_received() -> None:
    line = uuid4()
    order_id, rows = _order(due=date(2026, 12, 1), lines={line: "10"})

    assert _scores(rows, [_receipt(order_id, line, "10", date(2026, 12, 2))]) == {
        order_id: Decimal("0")
    }


def test_more_than_ordered_counts_as_in_full_not_more() -> None:
    line = uuid4()
    order_id, rows = _order(due=date(2026, 12, 1), lines={line: "10"})

    assert _scores(rows, [_receipt(order_id, line, "12", date(2026, 12, 1))]) == {
        order_id: Decimal("1")
    }


def test_an_order_not_yet_due_is_not_scored() -> None:
    line = uuid4()
    _order_id, rows = _order(due=TODAY, lines={line: "10"})

    assert _scores(rows) == {}


def test_an_order_without_a_due_date_is_scored_once_all_of_it_has_arrived() -> None:
    line = uuid4()
    order_id, rows = _order(due=None, status="partially_received", lines={line: "8"})
    assert _scores(rows, [_receipt(order_id, line, "6", date(2026, 12, 3))]) == {}

    order_id, rows = _order(due=None, status="received", lines={line: "8"})
    assert _scores(rows, [_receipt(order_id, line, "8", date(2026, 12, 3))]) == {
        order_id: Decimal("1")
    }


def test_an_open_order_without_a_due_date_is_not_scored() -> None:
    line = uuid4()
    _order_id, rows = _order(due=None, lines={line: "8"})

    assert _scores(rows) == {}


def test_an_order_without_receipts_keeps_outcomes_recorded_on_its_lines() -> None:
    """Orders from before PPS-247 got their delivery outcome from «Record outcome»."""
    line = uuid4()
    order_id, rows = _order(due=date(2026, 11, 1), status="confirmed", lines={line: "10"})
    recorded = {
        "id": uuid4(),
        "purchase_order_id": order_id,
        "purchase_order_line_id": line,
        "delivery_result": "partially_delivered",
    }

    assert _scores(rows, purchases=[recorded]) == {order_id: Decimal("0.5")}


def test_a_purchase_recorded_outside_an_order_keeps_its_outcome() -> None:
    purchase_id = uuid4()
    manual = {
        "id": purchase_id,
        "purchase_order_id": None,
        "purchase_order_line_id": None,
        "delivery_result": "delivered",
    }
    still_open = {**manual, "id": uuid4(), "delivery_result": "ordered"}

    assert _scores([], purchases=[manual, still_open]) == {purchase_id: Decimal("1")}


def test_an_open_undated_order_with_an_outcome_recorded_on_its_line_is_scored() -> None:
    # Review F1: «Record outcome» on a submitted order leaves it open; its outcome still counts.
    line = uuid4()
    order_id, orders = _order(due=None, lines={line: "4"})
    purchase = {
        "id": uuid4(),
        "purchase_order_id": order_id,
        "purchase_order_line_id": line,
        "delivery_result": "delivered",
    }
    assert _scores(orders, purchases=[purchase]) == {order_id: Decimal("1")}


def test_a_receipt_dated_after_today_is_not_counted_yet() -> None:
    # Review F2: a receipt dated tomorrow doesn't earn credit, or make an undated order due, today.
    line = uuid4()
    order_id, orders = _order(due=None, status="received", lines={line: "4"})
    tomorrow = date(2026, 12, 6)
    assert _scores(orders, [_receipt(order_id, line, "4", tomorrow)]) == {}

    late_line = uuid4()
    overdue_id, overdue = _order(due=date(2026, 12, 1), lines={late_line: "4"})
    receipts = [
        _receipt(overdue_id, late_line, "2", TODAY),
        _receipt(overdue_id, late_line, "2", tomorrow),
    ]
    assert _scores(overdue, receipts) == {overdue_id: ZERO_SCORE}


def test_an_order_with_several_disputed_lines_is_one_disputed_delivery() -> None:
    # Review F3: the dispute alert counts disputed deliveries over the same scored set.
    lines = [uuid4(), uuid4()]
    order_id, orders = _order(due=date(2026, 12, 1), lines={line: "1" for line in lines})
    purchases = [
        {
            "id": uuid4(),
            "purchase_order_id": order_id,
            "purchase_order_line_id": line,
            "delivery_result": "disputed",
        }
        for line in lines
    ]
    standalone = {
        "id": uuid4(),
        "purchase_order_id": None,
        "purchase_order_line_id": None,
        "delivery_result": "disputed",
    }
    scored = score_deliveries(
        orders=orders, receipts=[], purchases=[*purchases, standalone], today=TODAY
    )
    assert sorted((d.kind, d.disputed) for d in scored) == [
        ("purchase_order", True),
        ("purchase_record", True),
    ]


def test_a_partly_received_order_not_yet_due_is_not_scored() -> None:
    # Review round 2, F1: a receipt dated tomorrow can mark the order received; until all of it
    # has arrived by today's receipts, it isn't scored before its due date.
    line = uuid4()
    order_id, orders = _order(due=date(2026, 12, 7), status="received", lines={line: "10"})
    receipts = [
        _receipt(order_id, line, "4", TODAY),
        _receipt(order_id, line, "6", date(2026, 12, 6)),
    ]
    assert _scores(orders, receipts) == {}
    assert _scores(orders, [_receipt(order_id, line, "10", TODAY)]) == {order_id: Decimal("1")}


def test_a_scored_delivery_names_the_records_behind_its_score() -> None:
    # Review round 2, F4: the snapshot's evidence names the receipt lines, or the purchase records.
    line = uuid4()
    order_id, orders = _order(due=date(2026, 12, 1), lines={line: "4"})
    receipt = _receipt(order_id, line, "4", date(2026, 11, 30))
    legacy_line = uuid4()
    legacy_id, legacy = _order(due=date(2026, 12, 1), lines={legacy_line: "4"})
    outcome = {
        "id": uuid4(),
        "purchase_order_id": legacy_id,
        "purchase_order_line_id": legacy_line,
        "delivery_result": "delivered",
    }
    scored = score_deliveries(
        orders=[*orders, *legacy], receipts=[receipt], purchases=[outcome], today=TODAY
    )
    assert {d.id: d.source_ids for d in scored} == {
        order_id: (receipt["id"],),
        legacy_id: (outcome["id"],),
    }


def test_a_closed_order_received_only_by_a_later_dated_receipt_waits_for_its_due_date() -> None:
    # Review round 3, F1: a receipt dated tomorrow can let the order be closed; closing it doesn't
    # make it a failed delivery before its due date.
    line = uuid4()
    order_id, orders = _order(due=date(2026, 12, 7), status="closed", lines={line: "4"})
    receipts = [_receipt(order_id, line, "4", date(2026, 12, 6))]
    assert _scores(orders, receipts) == {}
