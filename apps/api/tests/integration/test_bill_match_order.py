"""PPS-253: a supplier bill matches a whole purchase order, and the match ends with the order."""

# ruff: noqa: F811  (`case` is the order fixture imported from test_saving_on_submit)

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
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
from procurepilot_api.modules.accounting.matching_service import MatchingService
from procurepilot_api.modules.accounting.reconciliation_service import ReconciliationService
from procurepilot_api.modules.accounting.service import ConnectionService
from procurepilot_api.modules.orders.schemas import PurchaseOrderCreate

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")


_VENDORS: dict[UUID, tuple[UUID, UUID]] = {}


def _bill(case: OrderCase, amount: str = "62.50", *, status: str = "open") -> UUID:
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
        provider_status=status,
    )


def _worker_session(conn: psycopg.Connection, case: OrderCase) -> None:
    """The accounting sync worker's tenant session: no member_role claim."""
    conn.execute("set local role authenticated")
    conn.execute(
        "select set_config('request.jwt.claims', %s, true)",
        (json.dumps({"tenant_id": str(case.member.tenant_id), "role": "authenticated"}),),
    )


def _member_session(
    conn: psycopg.Connection, case: OrderCase, member_role: str, *, user_id: UUID | None = None
) -> None:
    """A member's own token against the database API (the case's owner unless `user_id`)."""
    conn.execute("set local role authenticated")
    conn.execute(
        "select set_config('request.jwt.claims', %s, true)",
        (
            json.dumps(
                {
                    "tenant_id": str(case.member.tenant_id),
                    "role": "authenticated",
                    "member_role": member_role,
                    "sub": str(user_id or case.member.user_id),
                    "membership_id": str(case.member.membership_id),
                }
            ),
        ),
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


def _two_line_taxed_order(case: OrderCase, *, ordered: date | None = None) -> UUID:
    """Rice ×5 at 12.50 (tax 9.38) and ×2 at 12.50 (tax 3.75): gross 100.63, of which tax 13.13.

    Line totals and the order total include tax (orders/schemas.py)."""
    payload = case.payload.model_dump(mode="json")
    first = payload["lines"][0]
    first |= {
        "tax": {"amount": "9.38", "currency": "USD"},
        "line_total": {"amount": "71.88", "currency": "USD"},
    }
    second = first | {
        "line_number": 2,
        "ordered_quantity": "2",
        "line_total": {"amount": "28.75", "currency": "USD"},
        "tax": {"amount": "3.75", "currency": "USD"},
    }
    payload |= {
        "order_number": f"PO-{uuid4().hex[:12]}",
        "order_date": (ordered or date.today()).isoformat(),
        "lines": [first, second],
        "total": {"amount": "100.63", "currency": "USD"},
        "tax": {"amount": "13.13", "currency": "USD"},
    }
    order, created = case.orders.create_order(
        bearer_token="test",
        member=case.member,
        payload=PurchaseOrderCreate.model_validate(payload),
        idempotency_key=uuid4(),
    )
    assert created
    case.order_numbers[order.id] = payload["order_number"]
    case.submit(order.id)
    return order.id


def _run_matching(case: OrderCase, bill: UUID) -> dict[str, object] | None:
    """Match one bill as the sync worker does: a tenant session with no member role."""
    tenant = case.member.tenant_id
    columns = ["id", "matched_supplier_id", "amount", "currency", "bill_date", "provider_status"]
    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        _worker_session(conn, case)
        row = conn.execute(
            f"select {', '.join(columns)} from synced_bill where id = %s", (bill,)
        ).fetchone()
        bill_row = dict(zip(columns, row, strict=True))
        MatchingService().match_bill(conn, tenant_id=tenant, bill_row=bill_row)
        conn.commit()
    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        match = conn.execute(
            "select purchase_order_id, purchase_record_id from purchase_bill_match "
            "where synced_bill_id = %s",
            (bill,),
        ).fetchone()
    if match is None:
        return None
    return {"purchase_order_id": match[0], "purchase_record_id": match[1]}


def test_a_bill_matches_the_order_with_the_same_gross_total(case: OrderCase) -> None:
    order = _two_line_taxed_order(case)
    bill = _bill(case, "100.63")

    assert _run_matching(case, bill) == {"purchase_order_id": order, "purchase_record_id": None}


def test_a_bill_equal_to_one_lines_net_does_not_match_that_line(case: OrderCase) -> None:
    """The bill pays the whole order: matching one line's net would be the wrong purchase."""
    _two_line_taxed_order(case)
    bill = _bill(case, "62.50")

    assert _run_matching(case, bill) is None


def test_a_cancelled_order_is_not_matched(case: OrderCase) -> None:
    order = _two_line_taxed_order(case)
    case.cancel(order)
    bill = _bill(case, "100.63")

    assert _run_matching(case, bill) is None


def test_an_order_with_a_match_is_not_matched_again(case: OrderCase) -> None:
    order = _two_line_taxed_order(case)
    first, second = _bill(case, "100.63"), _bill(case, "100.63")

    assert _run_matching(case, first) == {"purchase_order_id": order, "purchase_record_id": None}
    assert _run_matching(case, second) is None


def _reconcile(case: OrderCase) -> list[tuple[str, object, object, object]]:
    """Recompute as the sync worker does; returns open (type, bill, record, order) rows."""
    tenant = case.member.tenant_id
    connection, _vendor = _VENDORS[tenant]
    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        conn.execute("set local role authenticated")
        conn.execute(
            "select set_config('request.jwt.claims', %s, true)",
            (json.dumps({"tenant_id": str(tenant), "role": "authenticated"}),),
        )
        ReconciliationService().recompute_discrepancies(
            conn, tenant_id=tenant, connection_id=connection
        )
        conn.commit()
    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        rows = conn.execute(
            "select discrepancy_type::text, synced_bill_id, purchase_record_id, purchase_order_id "
            "from reconciliation_discrepancy where tenant_id = %s and status = 'open' "
            "and discrepancy_type in ('unmatched_purchase', 'amount_mismatch') order by 1",
            (tenant,),
        ).fetchall()
    return [tuple(row) for row in rows]


def test_an_old_unmatched_order_is_flagged_once_not_once_per_line(case: OrderCase) -> None:
    order = _two_line_taxed_order(case, ordered=date.today() - timedelta(days=40))
    _bill(case, "999.00")  # links the supplier to the accounting connection

    assert _reconcile(case) == [("unmatched_purchase", None, None, order)]


def test_a_bill_matched_to_an_order_is_checked_against_the_orders_total(case: OrderCase) -> None:
    order = _two_line_taxed_order(case, ordered=date.today() - timedelta(days=40))
    bill = _bill(case, "100.00")
    _match(case, bill, order=order, record=None)

    assert _reconcile(case) == [("amount_mismatch", bill, None, order)]


def test_the_discrepancy_list_shows_the_orders_total(case: OrderCase) -> None:
    order = _two_line_taxed_order(case, ordered=date.today() - timedelta(days=40))
    bill = _bill(case, "100.00")
    _match(case, bill, order=order, record=None)
    _reconcile(case)

    listing = ReconciliationService(case.savings._settings).list_discrepancies(case.member)

    [mismatch] = [d for d in listing.items if d.discrepancy_type == "amount_mismatch"]
    assert mismatch.purchase_order_id == order
    assert mismatch.purchase_order_detail is not None
    assert (
        mismatch.purchase_order_detail.total_amount,
        mismatch.purchase_order_detail.total_currency,
    ) == (
        Decimal("100.63"),
        "USD",
    )


def test_the_bills_list_names_the_matched_order(case: OrderCase) -> None:
    order = _two_line_taxed_order(case)
    bill = _bill(case, "100.63")
    _run_matching(case, bill)

    listing = ConnectionService(case.savings._settings).list_bills(
        case.member, match_status="matched"
    )

    [item] = [b for b in listing.items if b.id == bill]
    assert (item.matched, item.purchase_order_id, item.purchase_record_id) == (True, order, None)
    assert item.order_number == case.order_numbers[order]


_INSERT_AUTOMATIC = (
    "insert into purchase_bill_match (tenant_id, synced_bill_id, purchase_order_id, match_method) "
    "values (%s, %s, %s, 'automatic')"
)


@pytest.mark.parametrize("member_role", ["viewer", "approver", "owner"])
def test_a_member_token_cannot_create_an_automatic_match(case: OrderCase, member_role: str) -> None:
    """Only the sync worker matches automatically; a match hides the order from reconciliation."""
    order = _two_line_taxed_order(case)
    bill = _bill(case, "100.63")

    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        _member_session(conn, case, member_role)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(_INSERT_AUTOMATIC, (case.member.tenant_id, bill, order))


def test_a_viewer_cannot_delete_an_automatic_match(case: OrderCase) -> None:
    order = _two_line_taxed_order(case)
    bill = _bill(case, "100.63")
    _match(case, bill, order=order, record=None)
    viewer_user = uuid4()
    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        # A real viewer: policies follow the live membership, not the token's role (PPS-260).
        conn.execute(
            "insert into auth.users (id,email) values (%s,%s)",
            (viewer_user, f"viewer-{viewer_user.hex[:8]}@example.test"),
        )
        conn.execute(
            "insert into membership (tenant_id,user_id,email,role) values (%s,%s,%s,'viewer')",
            (case.member.tenant_id, viewer_user, f"viewer-{viewer_user.hex[:8]}@example.test"),
        )

    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        _member_session(conn, case, "viewer", user_id=viewer_user)
        conn.execute("delete from purchase_bill_match where synced_bill_id = %s", (bill,))
        conn.commit()

    assert _matches(case, bill) == 1


@pytest.mark.parametrize("target", ["cancelled order", "void bill"])
def test_a_match_to_a_cancelled_order_or_from_a_void_bill_is_refused(
    case: OrderCase, target: str
) -> None:
    order = _two_line_taxed_order(case)
    bill = _bill(case, "100.63", status="void" if target == "void bill" else "open")
    if target == "cancelled order":
        case.cancel(order)

    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        _worker_session(conn, case)
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(_INSERT_AUTOMATIC, (case.member.tenant_id, bill, order))


def test_matching_waits_for_an_order_being_cancelled(case: OrderCase) -> None:
    """The cancel's trigger can't end a match committed after it ran, so matching must wait."""
    order = _two_line_taxed_order(case)
    bill = _bill(case, "100.63")

    with psycopg.connect(TEST_DATABASE_URL or "") as cancelling:
        _member_session(cancelling, case, "owner")
        cancelling.execute("set local role ledger_app")  # as the orders service cancels
        cancelling.execute("update purchase_order set status = 'cancelled' where id = %s", (order,))
        with ThreadPoolExecutor(max_workers=1) as pool:
            matching = pool.submit(_run_matching, case, bill)
            time.sleep(1)  # matching reads the order before the cancel commits
            cancelling.commit()
            assert matching.result(timeout=30) is None

    assert _matches(case, bill) == 0


def test_a_void_bill_is_not_matched(case: OrderCase) -> None:
    _two_line_taxed_order(case)
    bill = _bill(case, "100.63", status="void")

    assert _run_matching(case, bill) is None


def test_voiding_a_matched_bill_ends_its_match_and_frees_the_order(case: OrderCase) -> None:
    order = _two_line_taxed_order(case)
    voided = _bill(case, "100.63")
    assert _run_matching(case, voided) == {"purchase_order_id": order, "purchase_record_id": None}

    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        _worker_session(conn, case)
        conn.execute("update synced_bill set provider_status = 'void' where id = %s", (voided,))
        conn.commit()

    assert _matches(case, voided) == 0
    [ended] = _ended(case, voided)
    assert (ended["purchase_order_id"], ended["reason"]) == (str(order), "bill_voided")
    replacement = _bill(case, "100.63")
    assert _run_matching(case, replacement) == {
        "purchase_order_id": order,
        "purchase_record_id": None,
    }


def test_resolving_an_order_discrepancy_returns_the_orders_total(case: OrderCase) -> None:
    order = _two_line_taxed_order(case, ordered=date.today() - timedelta(days=40))
    bill = _bill(case, "100.00")
    _match(case, bill, order=order, record=None)
    _reconcile(case)
    service = ReconciliationService(case.savings._settings)
    [mismatch] = [
        d
        for d in service.list_discrepancies(case.member).items
        if d.discrepancy_type == "amount_mismatch"
    ]

    resolved = service.resolve(case.member, discrepancy_id=mismatch.id, note="credit note due")

    detail = resolved["purchase_order_detail"]
    assert (detail["total_amount"], detail["total_currency"]) == (Decimal("100.63"), "USD")
