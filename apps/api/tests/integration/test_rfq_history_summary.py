"""RFQ History rows can be told apart and say when their request was withdrawn.

PPS-248: the list returns the first line's product and the line count.
PPS-249: a converted RFQ reports «request withdrawn» once every request it became is withdrawn.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import psycopg
import pytest

from integration.catalogue_helpers import TEST_DATABASE_URL
from integration.test_rfq_service_e2e import _member, _seed_rfq_and_responses, _seed_tenant
from procurepilot_api.config import get_settings
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.rfq.schemas import RfqDetail, RfqSummary
from procurepilot_api.modules.rfq.service import RfqService

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL is not set")


def _summary(tenant_id: UUID, user_id: UUID, membership_id: UUID, rfq_id: UUID) -> RfqSummary:
    items = (
        RfqService(settings=get_settings())
        .list_rfqs(member=_member(tenant_id, user_id, membership_id))
        .items
    )
    return next(item for item in items if item.id == rfq_id)


def _detail(tenant_id: UUID, user_id: UUID, membership_id: UUID, rfq_id: UUID) -> RfqDetail:
    return RfqService(settings=get_settings()).get_detail(
        member=_member(tenant_id, user_id, membership_id), rfq_id=rfq_id
    )


def test_the_list_names_the_first_line_in_rfq_order_and_counts_the_lines() -> None:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            tenant_id, user_id, membership_id = _seed_tenant(cur, email_suffix="items-summary")
            rfq_id, _r1, _r2, _branch = _seed_rfq_and_responses(cur, tenant_id, membership_id)
            # Prod2 is the RFQ's first line, whatever order the rows were inserted in.
            cur.execute(
                "update rfq_line l"
                " set position = case wp.tenant_name when 'Prod2' then 0 else 1 end"
                " from workspace_product wp where wp.id = l.workspace_product_id"
                " and l.rfq_id = %s",
                (rfq_id,),
            )
        conn.commit()

    summary = _summary(tenant_id, user_id, membership_id, rfq_id)
    assert summary.item_summary.first_items == ["Prod2"]
    assert summary.item_summary.item_count == 2


def _convert(
    cur: psycopg.Cursor,
    tenant_id: UUID,
    membership_id: UUID,
    branch_id: UUID,
    responses: list[UUID],
) -> list[UUID]:
    request_ids = []
    for response_id in responses:
        request_id = uuid4()
        request_ids.append(request_id)
        cur.execute(
            "insert into purchase_request (id,tenant_id,branch_id,requested_by_membership_id,"
            "required_by_date,status,source_rfq_response_id) "
            "values (%s,%s,%s,%s,current_date+7,'draft',%s)",
            (request_id, tenant_id, branch_id, membership_id, response_id),
        )
    return request_ids


def test_a_converted_rfq_reports_its_request_withdrawn_only_when_every_request_is() -> None:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            tenant_id, user_id, membership_id = _seed_tenant(cur, email_suffix="req-withdrawn")
            rfq_id, resp1_id, resp2_id, branch_id = _seed_rfq_and_responses(
                cur, tenant_id, membership_id
            )
            first, second = _convert(cur, tenant_id, membership_id, branch_id, [resp1_id, resp2_id])
            cur.execute("update rfq set status = 'converted' where id = %s", (rfq_id,))
            cur.execute(
                "update purchase_request set status='withdrawn', withdrawn_at=now() where id=%s",
                (first,),
            )
        conn.commit()

    # One of two requests withdrawn: the RFQ's outcome still stands.
    assert _summary(tenant_id, user_id, membership_id, rfq_id).request_withdrawn is False
    assert _detail(tenant_id, user_id, membership_id, rfq_id).request_withdrawn is False

    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        conn.execute(
            "update purchase_request set status='withdrawn', withdrawn_at=now() where id=%s",
            (second,),
        )

    summary = _summary(tenant_id, user_id, membership_id, rfq_id)
    assert summary.status == "converted"
    assert summary.request_withdrawn is True
    assert _detail(tenant_id, user_id, membership_id, rfq_id).request_withdrawn is True


def test_an_rfq_with_no_request_is_never_reported_withdrawn() -> None:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            tenant_id, user_id, membership_id = _seed_tenant(cur, email_suffix="no-request")
            rfq_id, _r1, _r2, _branch = _seed_rfq_and_responses(cur, tenant_id, membership_id)
        conn.commit()

    assert _summary(tenant_id, user_id, membership_id, rfq_id).request_withdrawn is False
    assert _detail(tenant_id, user_id, membership_id, rfq_id).request_withdrawn is False


def test_a_buyer_who_cannot_see_the_request_is_told_nothing_either_way() -> None:
    """A buyer scoped to another branch reads the RFQ but not its request (review F1)."""
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            tenant_id, user_id, membership_id = _seed_tenant(cur, email_suffix="scoped-withdrawn")
            rfq_id, resp1_id, _r2, branch_id = _seed_rfq_and_responses(
                cur, tenant_id, membership_id
            )
            (request_id,) = _convert(cur, tenant_id, membership_id, branch_id, [resp1_id])
            cur.execute("update rfq set status = 'converted' where id = %s", (rfq_id,))
            cur.execute(
                "update purchase_request set status='withdrawn', withdrawn_at=now() where id=%s",
                (request_id,),
            )
            buyer_user, buyer_membership, other_branch = uuid4(), uuid4(), uuid4()
            cur.execute(
                "insert into auth.users (id,email) values (%s,%s)",
                (buyer_user, f"scoped-{buyer_user}@example.test"),
            )
            cur.execute(
                "insert into membership (id,tenant_id,user_id,email,role) "
                "values (%s,%s,%s,%s,'buyer')",
                (buyer_membership, tenant_id, buyer_user, f"scoped-{buyer_user}@example.test"),
            )
            cur.execute(
                "insert into branch (id, tenant_id, name) values (%s, %s, 'Other branch')",
                (other_branch, tenant_id),
            )
            cur.execute(
                "insert into branch_role_assignment (tenant_id, membership_id, branch_id) "
                "values (%s, %s, %s)",
                (tenant_id, buyer_membership, other_branch),
            )
        conn.commit()

    assert _summary(tenant_id, user_id, membership_id, rfq_id).request_withdrawn is True
    buyer = _member(tenant_id, buyer_user, buyer_membership).model_copy(
        update={"role": MemberRole.buyer}
    )
    summary = next(
        item
        for item in RfqService(settings=get_settings()).list_rfqs(member=buyer).items
        if item.id == rfq_id
    )
    assert summary.status == "converted"
    assert summary.request_withdrawn is None
    detail = RfqService(settings=get_settings()).get_detail(member=buyer, rfq_id=rfq_id)
    assert detail.request_withdrawn is None
