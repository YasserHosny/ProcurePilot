"""PPS-251: a delivery receipt, not «Record outcome», scores an order's delivery.

Orders are created and submitted through the orders service (so their purchases are recorded as
«ordered», ADR-029); receipts are inserted as the table owner, as a fixture.
"""

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from integration.catalogue_helpers import TEST_DATABASE_URL
from integration.test_saving_on_submit import OrderCase, case  # noqa: F401  (fixture)
from procurepilot_api import db
from procurepilot_api.modules.alerts.conditions import _get_supplier_quality_stats
from procurepilot_api.modules.offers.delivery_scoring import load_scored_deliveries
from procurepilot_api.modules.offers.service import _authenticated_db

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")

DUE = date(2026, 10, 5)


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


def test_receipts_score_orders_for_supplier_iq_and_the_dispute_alert(case: OrderCase) -> None:  # noqa: F811
    case.payload = case.payload.model_copy(update={"expected_delivery_date": DUE})
    in_full, short = case.create(), case.create()
    case.submit(in_full)
    case.submit(short)
    _receive(case, in_full, Decimal("1"), DUE)
    _receive(case, short, Decimal("0.5"), DUE)
    supplier_id = case.payload.supplier_id

    with _authenticated_db(case.savings._settings, case.member) as conn:
        scored = load_scored_deliveries(
            conn,
            supplier_id=supplier_id,
            window_start=date(2026, 6, 1),
            window_end=date(2027, 1, 1),
            today=date(2026, 12, 5),
        )

    assert {delivery.id: delivery.score for delivery in scored} == {
        in_full: Decimal("1"),
        short: Decimal("0.5"),
    }
    stats = _get_supplier_quality_stats(case.savings._settings, case.member, supplier_id)
    assert stats is not None
    _dispute_rate, _quality, _incidents, sample_count = stats
    assert sample_count == 2
