"""PPS-253: a supplier bill matches a whole purchase order, and the match ends with the order."""

# ruff: noqa: F811  (`case` is the order fixture imported from test_saving_on_submit)

from decimal import Decimal
from uuid import UUID, uuid4

import psycopg
import pytest

from integration.catalogue_helpers import TEST_DATABASE_URL
from integration.test_reconciliation_discrepancies import (
    _seed_bill,
    _seed_connection,
    _seed_vendor,
)
from integration.test_saving_on_submit import OrderCase, case  # noqa: F401

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")


_VENDORS: dict[UUID, tuple[UUID, UUID]] = {}


def _bill(case: OrderCase, amount: str = "62.50") -> UUID:
    """A synced bill from the order's supplier; one accounting connection per workspace."""
    tenant = case.member.tenant_id
    if tenant not in _VENDORS:
        connection = _seed_connection(tenant, case.member.membership_id)
        vendor = _seed_vendor(tenant, connection, matched_supplier_id=case.payload.supplier_id)
        _VENDORS[tenant] = (connection, vendor)
    connection, vendor = _VENDORS[tenant]
    return _seed_bill(
        tenant,
        connection,
        vendor,
        amount=Decimal(amount),
        matched_supplier_id=case.payload.supplier_id,
    )


def _match(case: OrderCase, bill: UUID, *, order: UUID | None, record: UUID | None) -> None:
    with psycopg.connect(TEST_DATABASE_URL or "") as conn, conn.cursor() as cur:
        cur.execute("set local role service_role")
        cur.execute(
            "insert into purchase_bill_match (tenant_id,synced_bill_id,purchase_order_id,"
            "purchase_record_id,match_method) values (%s,%s,%s,%s,'automatic')",
            (case.member.tenant_id, bill, order, record),
        )


def _matches(case: OrderCase, bill: UUID) -> int:
    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        return conn.execute(
            "select count(*) from purchase_bill_match where tenant_id = %s and synced_bill_id = %s",
            (case.member.tenant_id, bill),
        ).fetchone()[0]


def _ended(case: OrderCase, bill: UUID) -> list[dict[str, object]]:
    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        rows = conn.execute(
            "select target from audit_event where tenant_id = %s "
            "and action = 'accounting.bill_match_ended' and target->>'synced_bill_id' = %s",
            (case.member.tenant_id, str(bill)),
        ).fetchall()
    return [row[0] for row in rows]


def test_a_bill_matches_one_whole_order(case: OrderCase) -> None:
    order = case.create()
    case.submit(order)
    first, second = _bill(case), _bill(case)

    _match(case, first, order=order, record=None)

    assert _matches(case, first) == 1
    with pytest.raises(psycopg.errors.UniqueViolation):
        _match(case, second, order=order, record=None)
    with pytest.raises(psycopg.errors.CheckViolation):
        _match(case, second, order=None, record=None)


@pytest.mark.parametrize("ending", ["cancel", "withdraw"])
def test_cancelling_or_withdrawing_an_order_ends_its_bill_match(
    case: OrderCase, ending: str
) -> None:
    order = case.create()
    case.submit(order)
    bill = _bill(case)
    _match(case, bill, order=order, record=None)

    getattr(case, ending)(order)

    assert _matches(case, bill) == 0
    [ended] = _ended(case, bill)
    assert ended["purchase_order_id"] == str(order)
    assert ended["reason"] == {"cancel": "order_cancelled", "withdraw": "order_withdrawn"}[ending]


def test_a_line_level_match_on_a_cancelled_orders_purchase_ends_too(case: OrderCase) -> None:
    """Matches made before bills matched whole orders link one purchase record (a line)."""
    order = case.create()
    case.submit(order)
    [saving] = case.recorded_savings(order)
    bill = _bill(case)
    _match(case, bill, order=None, record=saving.purchase_record_id)

    case.cancel(order)

    assert _matches(case, bill) == 0
    [ended] = _ended(case, bill)
    assert ended["purchase_record_id"] == str(saving.purchase_record_id)


def test_reconciliation_can_flag_a_whole_order(case: OrderCase) -> None:
    order = case.create()
    case.submit(order)
    bill = _bill(case, "71.88")
    with psycopg.connect(TEST_DATABASE_URL or "") as conn, conn.cursor() as cur:
        cur.execute("set local role service_role")
        for kind, bill_id in (("unmatched_purchase", None), ("amount_mismatch", bill)):
            cur.execute(
                "insert into reconciliation_discrepancy (id,tenant_id,discrepancy_type,"
                "synced_bill_id,purchase_order_id) values (%s,%s,%s,%s,%s)",
                (uuid4(), case.member.tenant_id, kind, bill_id, order),
            )
