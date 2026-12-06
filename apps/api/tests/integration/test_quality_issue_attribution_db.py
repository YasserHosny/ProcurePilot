"""PPS-277: a delivery incident counts against the supplier that fulfilled its request.

An incident is reported on a purchase request. Supplier IQ v1's quality metric and the supplier
quality alert counted it against the supplier whose quote priced the request; they now count it
against the supplier of the order placed from it (any order not draft or cancelled), and against
none when orders from more than one supplier were placed from the request.

The request here is priced by supplier A's quote (the fixture's estimate), so attributing through
the estimate would always name A.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from integration.catalogue_helpers import TEST_DATABASE_URL
from integration.test_delivery_scoring_db import _receive
from integration.test_saving_on_submit import OrderCase, case  # noqa: F401  (fixture)
from procurepilot_api import db
from procurepilot_api.modules.alerts.conditions import _get_supplier_quality_stats
from procurepilot_api.modules.offers.service import _authenticated_db
from procurepilot_api.modules.offers.supplier_iq import _load_source_data
from procurepilot_api.modules.offers.supplier_iq_repository import load_service_risk_evidence

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")


def _report_incident(case: OrderCase) -> UUID:  # noqa: F811
    with db.connect(TEST_DATABASE_URL or "") as conn:
        row = conn.execute(
            "insert into delivery_quality_issue "
            "(tenant_id, purchase_request_id, reported_by_membership_id, description) "
            "select tenant_id, purchase_request_id, %s, 'pps-277: damaged' "
            "from purchase_request_line where id = %s returning id",
            (case.member.membership_id, case.payload.lines[0].source_request_line_id),
        ).fetchone()
        conn.commit()
    assert row is not None
    return row[0]


def _order_from(case: OrderCase, supplier_id: UUID) -> UUID:  # noqa: F811
    case.payload = case.payload.model_copy(update={"supplier_id": supplier_id})
    order_id = case.create()
    case.submit(order_id)
    return order_id


def _scorecard_incidents(case: OrderCase, supplier_id: UUID) -> set[UUID]:  # noqa: F811
    today = datetime.now(UTC).date()
    with _authenticated_db(case.savings._settings, case.member) as conn:
        source = _load_source_data(
            conn,
            supplier_id=supplier_id,
            window_start=today - timedelta(days=180),
            window_end=today,
        )
    return {UUID(str(row["id"])) for row in source.quality_issues}


def _alert_incidents(case: OrderCase, supplier_id: UUID) -> int:  # noqa: F811
    stats = _get_supplier_quality_stats(case.savings._settings, case.member, supplier_id)
    return 0 if stats is None else stats[2]


def _room_for_orders(case: OrderCase, quantity: int) -> None:  # noqa: F811
    with db.connect(TEST_DATABASE_URL or "") as conn:
        conn.execute(
            "update purchase_request_line set quantity = %s where id = %s",
            (quantity, case.payload.lines[0].source_request_line_id),
        )
        conn.commit()


def test_an_incident_counts_against_the_supplier_that_fulfilled_the_request(
    case: OrderCase,  # noqa: F811
) -> None:
    quoted, fulfilling = case.context.supplier_ids
    case.payload = case.payload.model_copy(update={"order_date": date.today()})
    _order_from(case, fulfilling)
    incident = _report_incident(case)

    assert incident in _scorecard_incidents(case, fulfilling)
    assert incident not in _scorecard_incidents(case, quoted)
    assert _alert_incidents(case, fulfilling) == 1
    assert _alert_incidents(case, quoted) == 0


def test_an_incident_on_a_request_split_across_suppliers_counts_against_none(
    case: OrderCase,  # noqa: F811
) -> None:
    first, second = case.context.supplier_ids
    _room_for_orders(case, 10)
    case.payload = case.payload.model_copy(update={"order_date": date.today()})
    _order_from(case, first)
    _order_from(case, second)
    incident = _report_incident(case)

    for supplier_id in (first, second):
        assert incident not in _scorecard_incidents(case, supplier_id)
        assert _alert_incidents(case, supplier_id) == 0


def test_a_cancelled_order_does_not_name_the_supplier(case: OrderCase) -> None:  # noqa: F811
    cancelled, fulfilling = case.context.supplier_ids
    _room_for_orders(case, 10)
    case.payload = case.payload.model_copy(update={"order_date": date.today()})
    case.cancel(_order_from(case, cancelled))
    _order_from(case, fulfilling)
    incident = _report_incident(case)

    assert incident in _scorecard_incidents(case, fulfilling)
    assert incident not in _scorecard_incidents(case, cancelled)


def test_an_incident_on_a_request_with_no_order_counts_against_none(
    case: OrderCase,  # noqa: F811
) -> None:
    quoted, _other = case.context.supplier_ids
    incident = _report_incident(case)

    assert incident not in _scorecard_incidents(case, quoted)
    assert _alert_incidents(case, quoted) == 0


def _brief_evidence(case: OrderCase, supplier_id: UUID) -> tuple[set[UUID], set[UUID]]:  # noqa: F811
    """What a negotiation brief's service-risk rate counts: (incidents, completed orders)."""
    today = datetime.now(UTC).date()
    with _authenticated_db(case.savings._settings, case.member) as conn:
        evidence = load_service_risk_evidence(
            conn,
            supplier_id=supplier_id,
            window_start=today - timedelta(days=180),
            window_end=today + timedelta(days=1),
        )
    return set(evidence.quality_issue_ids), set(evidence.completed_order_ids)


def _mark_received(order_id: UUID) -> None:
    """Move the order to received as the table owner (a fixture; receipts go through the API)."""
    with db.connect(TEST_DATABASE_URL or "") as conn:
        conn.execute("set local session_replication_role = replica")
        conn.execute("update purchase_order set status = 'received' where id = %s", (order_id,))
        conn.commit()


def test_a_negotiation_brief_counts_an_incident_only_once_its_order_is_completed(
    case: OrderCase,  # noqa: F811
) -> None:
    """PPS-283 (owner decision 2026-12-06): a brief's service-risk rate is incidents on completed
    orders ÷ completed orders, so an incident on an open order isn't in it yet, while the
    scorecard and the quality alert (PPS-277) already count it."""
    _quoted, fulfilling = case.context.supplier_ids
    case.payload = case.payload.model_copy(update={"order_date": date.today()})
    order_id = _order_from(case, fulfilling)
    incident = _report_incident(case)

    assert incident in _scorecard_incidents(case, fulfilling)
    assert _brief_evidence(case, fulfilling) == (set(), set())

    _mark_received(order_id)

    assert _brief_evidence(case, fulfilling) == ({incident}, {order_id})


def test_a_negotiation_brief_windows_by_order_date(case: OrderCase) -> None:  # noqa: F811
    """Review F3: an order placed before the window is out of the brief's rate with its incident,
    even when the incident is reported inside it (the scorecard windows by report date)."""
    _quoted, fulfilling = case.context.supplier_ids
    case.payload = case.payload.model_copy(
        update={"order_date": date.today() - timedelta(days=200)}
    )
    _mark_received(_order_from(case, fulfilling))
    incident = _report_incident(case)

    assert incident in _scorecard_incidents(case, fulfilling)
    assert _brief_evidence(case, fulfilling) == (set(), set())


def test_a_cancelled_order_from_another_supplier_does_not_split_the_brief(
    case: OrderCase,  # noqa: F811
) -> None:
    """Review F2: a cancelled order doesn't make the request split, so the replacement's
    supplier is still charged with the incident, as the scorecard and alert do (PPS-277)."""
    cancelled, fulfilling = case.context.supplier_ids
    _room_for_orders(case, 10)
    case.payload = case.payload.model_copy(update={"order_date": date.today()})
    case.cancel(_order_from(case, cancelled))
    replacement = _order_from(case, fulfilling)
    _mark_received(replacement)
    incident = _report_incident(case)

    assert _brief_evidence(case, fulfilling) == ({incident}, {replacement})


def test_a_negotiation_brief_leaves_out_an_incident_on_a_request_split_across_suppliers(
    case: OrderCase,  # noqa: F811
) -> None:
    """Review round 2, F1: one supplier's order received, another's still open on the same
    request: the brief keeps the received order in its denominator and charges no one."""
    open_supplier, fulfilling = case.context.supplier_ids
    _room_for_orders(case, 10)
    case.payload = case.payload.model_copy(update={"order_date": date.today()})
    _order_from(case, open_supplier)
    received = _order_from(case, fulfilling)
    _mark_received(received)
    _report_incident(case)

    assert _brief_evidence(case, fulfilling) == (set(), {received})


def test_an_order_cancelled_after_a_partial_delivery_still_splits_the_request(
    case: OrderCase,  # noqa: F811
) -> None:
    """Review round 2, D1: an order cancelled after part of it arrived still delivered, so the
    incident can't be pinned on the other supplier, in the brief or the scorecard."""
    partly, fulfilling = case.context.supplier_ids
    _room_for_orders(case, 10)
    case.payload = case.payload.model_copy(update={"order_date": date.today()})
    partial = _order_from(case, partly)
    _receive(case, partial, Decimal("0.5"), date.today())
    case.cancel(partial)
    incident = _report_incident(case)
    # Review round 3, F2: alone on the request, the supplier that partly delivered is charged.
    assert incident in _scorecard_incidents(case, partly)
    assert _alert_incidents(case, partly) == 1

    received = _order_from(case, fulfilling)
    _mark_received(received)

    assert _brief_evidence(case, fulfilling) == (set(), {received})
    assert incident not in _scorecard_incidents(case, fulfilling)
    assert incident not in _scorecard_incidents(case, partly)


def test_a_cancelled_order_with_only_a_later_dated_receipt_does_not_split_the_request(
    case: OrderCase,  # noqa: F811
) -> None:
    """Review round 3, F1: a receipt dated after today hasn't arrived, so the cancelled order
    delivered nothing yet and the supplier that did deliver is charged."""
    cancelled, fulfilling = case.context.supplier_ids
    _room_for_orders(case, 10)
    case.payload = case.payload.model_copy(update={"order_date": date.today()})
    later = _order_from(case, cancelled)
    _receive(case, later, Decimal("0.5"), date.today() + timedelta(days=2))
    case.cancel(later)
    received = _order_from(case, fulfilling)
    _mark_received(received)
    incident = _report_incident(case)

    assert incident in _scorecard_incidents(case, fulfilling)
    assert _brief_evidence(case, fulfilling) == ({incident}, {received})
