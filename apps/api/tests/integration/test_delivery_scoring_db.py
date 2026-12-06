"""PPS-251: a delivery receipt, not «Record outcome», scores an order's delivery.

Orders are created and submitted through the orders service (so their purchases are recorded as
«ordered», ADR-029); receipts are inserted as the table owner, as a fixture.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from integration.catalogue_helpers import TEST_DATABASE_URL
from integration.test_saving_on_submit import OrderCase, _outcome, case  # noqa: F401  (fixture)
from procurepilot_api import db
from procurepilot_api.modules.alerts.conditions import _get_supplier_quality_stats
from procurepilot_api.modules.offers.delivery_scoring import load_scored_deliveries
from procurepilot_api.modules.offers.service import _authenticated_db
from procurepilot_api.modules.offers.supplier_iq import _load_source_data, calculate_scorecard

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")

# Relative to today, so the alert's live 180-day lookback always covers the scenario.
TODAY = datetime.now(UTC).date()
WINDOW_START = TODAY - timedelta(days=180)
PLACED = TODAY - timedelta(days=60)
DUE = TODAY - timedelta(days=40)
BEFORE_WINDOW = TODAY - timedelta(days=300)


def _receive(case: OrderCase, order_id: UUID, share: Decimal, on: date) -> None:  # noqa: F811
    with db.connect(TEST_DATABASE_URL or "") as conn:
        lines = conn.execute(
            "select id, ordered_quantity from purchase_order_line where purchase_order_id = %s",
            (order_id,),
        ).fetchall()
        receipt_id = uuid4()
        conn.execute(
            "insert into delivery_receipt (id,tenant_id,purchase_order_id,receipt_reference,"
            "receipt_date,received_by,source_kind,source_reference) "
            "values (%s,%s,%s,%s,%s,%s,'manual','pps-251')",
            (
                receipt_id,
                case.member.tenant_id,
                order_id,
                f"GRN-{uuid4().hex[:8]}",
                on,
                case.member.membership_id,
            ),
        )
        for line_id, ordered in lines:
            conn.execute(
                "insert into delivery_receipt_line (id,tenant_id,delivery_receipt_id,"
                "purchase_order_id,purchase_order_line_id,received_quantity) "
                "values (%s,%s,%s,%s,%s,%s)",
                (uuid4(), case.member.tenant_id, receipt_id, order_id, line_id, ordered * share),
            )
        conn.commit()


def _dispute_on_its_line(case: OrderCase, order_id: UUID) -> None:  # noqa: F811
    """«Record outcome» on the order's line, as orders from before ADR-029 got their outcome."""
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    payload = _outcome(line, quantity="4", total="48.00").model_copy(
        update={"delivery_result": "disputed"}
    )
    _, created = case.savings.record_purchase(
        member=case.member, payload=payload, idempotency_key=uuid4()
    )
    assert created


def _backdate_outcomes(order_id: UUID, recorded_at: date) -> None:
    """Move the order's outcomes back in time, as the table owner (a fixture)."""
    with db.connect(TEST_DATABASE_URL or "") as conn:
        conn.execute("set local session_replication_role = replica")
        conn.execute(
            "update purchase_record set recorded_at = %s where purchase_order_line_id in "
            "(select id from purchase_order_line where purchase_order_id = %s)",
            (recorded_at, order_id),
        )
        conn.commit()


def test_receipts_score_orders_for_supplier_iq_and_the_dispute_alert(case: OrderCase) -> None:  # noqa: F811
    with db.connect(TEST_DATABASE_URL or "") as conn:  # room for four orders on the request
        conn.execute(
            "update purchase_request_line set quantity = 25 where id = %s",
            (case.payload.lines[0].source_request_line_id,),
        )
        conn.commit()
    case.payload = case.payload.model_copy(
        update={"expected_delivery_date": DUE, "order_date": PLACED}
    )
    in_full, short = case.create(), case.create()
    case.submit(in_full)
    case.submit(short)
    _receive(case, in_full, Decimal("1"), DUE)
    _receive(case, short, Decimal("0.5"), DUE)
    # Open, undated, no receipts: scored from the outcome recorded on its line (review F1).
    # Placed before the window, its outcome recorded in it (review round 2, F2).
    case.payload = case.payload.model_copy(
        update={"expected_delivery_date": None, "order_date": BEFORE_WINDOW}
    )
    disputed = case.create()
    case.submit(disputed)
    _dispute_on_its_line(case, disputed)
    # Placed before the window, undated, and received in it, so only its receipt places it in the
    # window; its line's dispute was recorded before the window and still stands (review round 4,
    # F1 and F2).
    case.payload = case.payload.model_copy(
        update={"expected_delivery_date": None, "order_date": BEFORE_WINDOW}
    )
    older = case.create()
    case.submit(older)
    _dispute_on_its_line(case, older)
    _backdate_outcomes(older, BEFORE_WINDOW)
    _receive(case, older, Decimal("1"), DUE)
    supplier_id = case.payload.supplier_id
    now = datetime.now(UTC)

    with _authenticated_db(case.savings._settings, case.member) as conn:
        scored = load_scored_deliveries(
            conn,
            supplier_id=supplier_id,
            window_start=WINDOW_START,
            window_end=TODAY + timedelta(days=1),
            today=TODAY,
        )
        source_data = _load_source_data(
            conn, supplier_id=supplier_id, window_start=WINDOW_START, window_end=TODAY
        )

    assert {delivery.id: (delivery.score, delivery.disputed) for delivery in scored} == {
        in_full: (Decimal("1"), False),
        short: (Decimal("0.5"), False),
        disputed: (Decimal("0"), True),
        older: (Decimal("1"), True),
    }
    # The scorecard loads its own rows (review F6).
    scorecard = calculate_scorecard(
        supplier_id=supplier_id,
        window_start=WINDOW_START,
        window_end=TODAY,
        computed_at=now,
        source_data=source_data,
    )
    fulfilment = scorecard.metrics["fulfilment_rate"]
    assert (fulfilment.value, fulfilment.sample_count) == ("0.6250", 4)

    # A quality issue reported today counts, as today's deliveries do (review round 3, F2).
    with db.connect(TEST_DATABASE_URL or "") as conn:
        conn.execute(
            "insert into delivery_quality_issue "
            "(tenant_id, purchase_request_id, reported_by_membership_id, description) "
            "select tenant_id, purchase_request_id, %s, 'pps-251: damaged' "
            "from purchase_request_line where id = %s",
            (case.member.membership_id, case.payload.lines[0].source_request_line_id),
        )
        conn.commit()

    stats = _get_supplier_quality_stats(case.savings._settings, case.member, supplier_id)
    assert stats is not None
    dispute_rate, _quality, incidents, sample_count = stats
    assert (dispute_rate, incidents, sample_count) == (Decimal("0.5"), 1, 4)
