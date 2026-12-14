"""Spec 026 US2 (T022): the guardrail counts a linked reply like an emailed one (PPS-246).

A linked upload still in review is a pending reply, so it holds the guardrail back (ADR-019's
settled set); once it is settled (here: refused), the guardrail can decide again.
"""

from __future__ import annotations

import psycopg
import pytest
from psycopg.rows import dict_row

from integration.catalogue_helpers import TEST_DATABASE_URL, act_as, reset_role
from integration.fixtures.round1_rfq import round1_rfq
from integration.quotation_helpers import make_quotation, make_supplier
from procurepilot_api.modules.rfq.guardrail_evaluation import compute_guardrail_evaluation

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")


def _snapshot(conn: psycopg.Connection, tenant_id: object, rfq_id: object):  # noqa: ANN202
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("set local role service_role")
        snapshot = compute_guardrail_evaluation(cur, tenant_id=tenant_id, rfq_id=rfq_id)
        cur.execute("reset role")
    return snapshot


def test_a_linked_upload_in_review_holds_the_guardrail_until_it_is_settled() -> None:
    with round1_rfq() as fixture:
        ws = fixture.workspace
        with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
            with conn.cursor() as cur:
                reset_role(cur)
                cur.execute(
                    "insert into auto_preparation_guardrail (tenant_id,created_by_membership_id,"
                    "max_order_value_amount,max_order_value_currency,min_response_count,"
                    "max_price_variance_pct,enabled,default_branch_id) "
                    "values (%s,%s,100000,'SAR',1,0.5,true,%s)",
                    (ws.tenant_id, ws.membership_id, fixture.branch_id),
                )
            before = _snapshot(conn, ws.tenant_id, fixture.rfq_id)
            assert before is not None and not before.responses_pending
            assert before.total_response_count == 2

            with conn.cursor() as cur:
                supplier = make_supplier(cur, ws, name="خضار القصيم")
                quote = make_quotation(cur, ws, supplier_id=supplier, status="in_review")
                act_as(cur, ws)
                cur.execute("select link_quotation_to_rfq(%s, %s)", (quote, fixture.rfq_id))
                reset_role(cur)

            pending = _snapshot(conn, ws.tenant_id, fixture.rfq_id)
            assert pending is not None
            assert pending.total_response_count == 3
            assert pending.responses_pending is True

            with conn.cursor() as cur:
                cur.execute("update quotation set status = 'refused' where id = %s", (quote,))
            settled = _snapshot(conn, ws.tenant_id, fixture.rfq_id)
            assert settled is not None and settled.responses_pending is False
            conn.rollback()
