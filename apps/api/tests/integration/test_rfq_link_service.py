"""Spec 026: RfqLinkService — link, unlink, the RFQ picker and the quotation's link (PPS-246).

The service calls the definer functions as the member, maps their errors to the API's, records the
audit events in the same transaction, and re-queues the guardrail for an RFQ a link left.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from uuid import UUID

import psycopg
import pytest

from integration.catalogue_helpers import delete_committed_workspaces
from integration.fixtures.rfq_link import (
    LinkWorkspace,
    add_member,
    as_table_owner,
    build_link_workspace,
    make_quotation,
)
from procurepilot_api.config import get_settings
from procurepilot_api.deps import CurrentMember
from procurepilot_api.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    UnprocessableEntityError,
)
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.rfq import link_service
from procurepilot_api.modules.rfq.link_service import RfqLinkService

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is not set; needs a Postgres with the migrations applied",
)


@pytest.fixture
def committed() -> Iterator[LinkWorkspace]:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            workspaces = [build_link_workspace(cur, "svc"), build_link_workspace(cur, "svc-other")]
        conn.commit()
    workspaces[0].members["_other_tenant"] = (workspaces[1].tenant_id, workspaces[1].rfq_id)
    try:
        yield workspaces[0]
    finally:
        delete_committed_workspaces([w.tenant_id for w in workspaces])


@pytest.fixture
def requeued(monkeypatch: pytest.MonkeyPatch) -> list[UUID]:
    calls: list[UUID] = []

    def _record(_settings: object, *, tenant_id: UUID, rfq_id: UUID) -> None:
        calls.append(rfq_id)

    monkeypatch.setattr(link_service, "enqueue_guardrail_evaluation_for_rfq", _record)
    return calls


def _owner(w: LinkWorkspace) -> CurrentMember:
    return CurrentMember(
        membership_id=w.owner_membership_id,
        tenant_id=w.tenant_id,
        user_id=w.owner_user_id,
        email="owner@example.test",
        role=MemberRole.owner,
    )


def _member(w: LinkWorkspace, role: str) -> CurrentMember:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            user_id, membership_id = add_member(cur, w, role)
        conn.commit()
    return CurrentMember(
        membership_id=membership_id,
        tenant_id=w.tenant_id,
        user_id=user_id,
        email=f"{role}@example.test",
        role=MemberRole(role),
    )


def _sql(query: str, args: tuple = ()) -> list[tuple]:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            as_table_owner(cur)
            cur.execute(query, args)
            rows = cur.fetchall() if cur.description else []
        conn.commit()
    return rows


def _audit(w: LinkWorkspace) -> list[tuple[str, dict]]:
    return [
        (action, target)
        for action, target in _sql(
            "select action, target from audit_event where tenant_id = %s and action like 'rfq.%%' "
            "order by id",
            (w.tenant_id,),
        )
    ]


@pytest.fixture
def service() -> RfqLinkService:
    return RfqLinkService(get_settings())


# --- link ----------------------------------------------------------------------------------------


def test_link_returns_the_link_and_records_it(
    committed: LinkWorkspace, service: RfqLinkService
) -> None:
    w = committed
    link = service.link(member=_owner(w), quotation_id=w.dhahabi_upload_id, rfq_id=w.rfq_id)
    assert link.rfq_id == w.rfq_id
    assert link.reference_number > 0
    assert link.sent_at is not None
    assert link.source == "member_link"
    assert link.editable is True
    assert link.recipient_added is False
    assert _audit(w) == [
        (
            "rfq.response_linked",
            {
                "rfq_id": str(w.rfq_id),
                "rfq_recipient_id": str(w.dhahabi_recipient_id),
                "quotation_id": str(w.dhahabi_upload_id),
                "supplier_id": str(w.dhahabi_id),
            },
        )
    ]


def test_linking_a_new_supplier_records_the_recipient_too(
    committed: LinkWorkspace, service: RfqLinkService
) -> None:
    w = committed
    link = service.link(member=_owner(w), quotation_id=w.qassim_upload_id, rfq_id=w.rfq_id)
    assert link.recipient_added is True
    assert [action for action, _ in _audit(w)] == [
        "rfq.recipient_added_manually",
        "rfq.response_linked",
    ]


def test_a_repeated_link_writes_no_second_event(
    committed: LinkWorkspace, service: RfqLinkService
) -> None:
    w = committed
    first = service.link(member=_owner(w), quotation_id=w.dhahabi_upload_id, rfq_id=w.rfq_id)
    second = service.link(member=_owner(w), quotation_id=w.dhahabi_upload_id, rfq_id=w.rfq_id)
    assert second == first
    assert len(_audit(w)) == 1


def test_moving_a_link_records_where_from_and_requeues_the_old_rfq(
    committed: LinkWorkspace, service: RfqLinkService, requeued: list[UUID]
) -> None:
    w = committed
    service.link(member=_owner(w), quotation_id=w.dhahabi_upload_id, rfq_id=w.other_rfq_id)
    service.link(member=_owner(w), quotation_id=w.dhahabi_upload_id, rfq_id=w.rfq_id)
    action, target = _audit(w)[-1]
    assert action == "rfq.response_linked"
    assert target["from_rfq_id"] == str(w.other_rfq_id)
    assert requeued == [w.other_rfq_id]


# --- unlink --------------------------------------------------------------------------------------


def test_unlink_records_it_and_requeues_the_rfq(
    committed: LinkWorkspace, service: RfqLinkService, requeued: list[UUID]
) -> None:
    w = committed
    service.link(member=_owner(w), quotation_id=w.qassim_upload_id, rfq_id=w.rfq_id)
    service.unlink(member=_owner(w), quotation_id=w.qassim_upload_id)
    action, target = _audit(w)[-1]
    assert action == "rfq.response_unlinked"
    assert target == {
        "rfq_id": str(w.rfq_id),
        "rfq_recipient_id": target["rfq_recipient_id"],
        "quotation_id": str(w.qassim_upload_id),
        "recipient_removed": True,
    }
    assert requeued == [w.rfq_id]
    events = len(_audit(w))
    service.unlink(member=_owner(w), quotation_id=w.qassim_upload_id)  # nothing to remove
    assert len(_audit(w)) == events
    assert requeued == [w.rfq_id]


# --- errors --------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["draft", "converted", "cancelled"])
def test_an_rfq_that_cant_be_linked_is_a_conflict(
    committed: LinkWorkspace, service: RfqLinkService, status: str
) -> None:
    w = committed
    _sql(
        "update rfq set status = %s, cancelled_at = case when %s = 'cancelled' then now() end "
        "where id = %s",
        (status, status, w.other_rfq_id),
    )
    with pytest.raises(ConflictError) as caught:
        service.link(member=_owner(w), quotation_id=w.dhahabi_upload_id, rfq_id=w.other_rfq_id)
    assert caught.value.details == {"reason": "rfq_not_linkable", "status": status}


def test_refusals_map_to_api_errors(committed: LinkWorkspace, service: RfqLinkService) -> None:
    w = committed
    owner = _owner(w)
    with pytest.raises(ConflictError) as caught:
        service.link(member=owner, quotation_id=w.wafra_email_quote_id, rfq_id=w.other_rfq_id)
    assert caught.value.details == {"reason": "link_from_email_thread"}

    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            as_table_owner(cur)
            no_supplier = make_quotation(cur, w.tenant_id, w.owner_membership_id, None, "in_review")
        conn.commit()
    with pytest.raises(UnprocessableEntityError) as caught:
        service.link(member=owner, quotation_id=no_supplier, rfq_id=w.rfq_id)
    assert caught.value.details == {"reason": "supplier_required"}

    _sql("update quotation set status = 'reviewed' where id = %s", (w.dhahabi_upload_id,))
    with pytest.raises(ConflictError) as caught:
        service.link(member=owner, quotation_id=w.dhahabi_upload_id, rfq_id=w.rfq_id)
    assert caught.value.details == {"reason": "quotation_not_editable"}


def test_another_tenants_rfq_is_not_found(
    committed: LinkWorkspace, service: RfqLinkService
) -> None:
    w = committed
    _other_tenant, other_rfq = w.members["_other_tenant"]
    with pytest.raises(NotFoundError) as caught:
        service.link(member=_owner(w), quotation_id=w.dhahabi_upload_id, rfq_id=other_rfq)
    assert caught.value.details == {"resource": "rfq"}


def test_a_viewer_is_refused(committed: LinkWorkspace, service: RfqLinkService) -> None:
    w = committed
    with pytest.raises(PermissionDeniedError):
        service.link(member=_member(w, "viewer"), quotation_id=w.dhahabi_upload_id, rfq_id=w.rfq_id)


def test_a_failed_audit_write_rolls_the_link_back(
    committed: LinkWorkspace, service: RfqLinkService, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = committed
    monkeypatch.setattr(link_service, "_AUDIT_SQL", "select 1 / 0, %s, %s, %s, %s, %s")
    with pytest.raises(ServiceUnavailableError):
        service.link(member=_owner(w), quotation_id=w.dhahabi_upload_id, rfq_id=w.rfq_id)
    assert _sql(
        "select count(*) from rfq_response where quotation_id = %s", (w.dhahabi_upload_id,)
    ) == [(0,)]


# --- the RFQ picker ------------------------------------------------------------------------------


def test_linkable_lists_open_rfqs_and_suggests_the_only_one_awaiting_this_supplier(
    committed: LinkWorkspace, service: RfqLinkService
) -> None:
    w = committed
    owner = _owner(w)
    both = service.linkable(member=owner, supplier_id=w.dhahabi_id)
    assert {item.rfq_id for item in both} == {w.rfq_id, w.other_rfq_id}
    assert all(item.supplier_is_recipient and not item.supplier_has_reply for item in both)
    assert not any(item.suggested for item in both)  # two RFQs await الذهبي: no suggestion
    assert all(item.item_summary.item_count == 1 for item in both)
    assert both[0].item_summary.first_items == ["أرز بسمتي"]

    service.link(member=owner, quotation_id=w.dhahabi_upload_id, rfq_id=w.rfq_id)
    after = {item.rfq_id: item for item in service.linkable(member=owner, supplier_id=w.dhahabi_id)}
    assert after[w.rfq_id].supplier_has_reply is True
    assert after[w.other_rfq_id].suggested is True
    assert after[w.rfq_id].suggested is False


def test_linkable_marks_a_supplier_the_rfqs_werent_sent_to(
    committed: LinkWorkspace, service: RfqLinkService
) -> None:
    w = committed
    items = service.linkable(member=_owner(w), supplier_id=w.qassim_id)
    assert len(items) == 2
    assert not any(item.supplier_is_recipient or item.suggested for item in items)


def test_linkable_leaves_out_rfqs_that_cant_be_linked_and_keeps_late_ones(
    committed: LinkWorkspace, service: RfqLinkService
) -> None:
    w = committed
    # A sent RFQ past its needed-by date reads «expired» (ADR-026) and stays linkable.
    _sql("update rfq set needed_by_date = current_date - 1 where id = %s", (w.other_rfq_id,))
    _sql("update rfq set status = 'converted' where id = %s", (w.rfq_id,))
    items = service.linkable(member=_owner(w), supplier_id=w.dhahabi_id)
    assert [(item.rfq_id, item.effective_status) for item in items] == [(w.other_rfq_id, "expired")]


def test_a_buyer_sees_only_their_own_rfqs(
    committed: LinkWorkspace, service: RfqLinkService
) -> None:
    w = committed
    buyer = _member(w, "buyer")
    assert service.linkable(member=buyer, supplier_id=w.dhahabi_id) == []
    _sql(
        "update rfq set created_by_membership_id = %s where id = %s",
        (buyer.membership_id, w.rfq_id),
    )
    assert [item.rfq_id for item in service.linkable(member=buyer, supplier_id=w.dhahabi_id)] == [
        w.rfq_id
    ]


# --- the quotation's link ------------------------------------------------------------------------


def test_quotation_link_says_whether_it_can_be_changed(
    committed: LinkWorkspace, service: RfqLinkService
) -> None:
    w = committed
    owner = _owner(w)
    assert service.quotation_link(member=owner, quotation_id=w.dhahabi_upload_id) is None

    emailed = service.quotation_link(member=owner, quotation_id=w.wafra_email_quote_id)
    assert emailed is not None
    assert (emailed.source, emailed.editable) == ("email_thread", False)

    service.link(member=owner, quotation_id=w.dhahabi_upload_id, rfq_id=w.rfq_id)
    assert service.quotation_link(member=owner, quotation_id=w.dhahabi_upload_id).editable is True
    _sql("update quotation set status = 'reviewed' where id = %s", (w.dhahabi_upload_id,))
    assert service.quotation_link(member=owner, quotation_id=w.dhahabi_upload_id).editable is False
