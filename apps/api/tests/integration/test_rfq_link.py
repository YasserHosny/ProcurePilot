"""Spec 026: a member links a quotation to the RFQ it answers (PPS-246).

Schema rules for `rfq_response.source` / `linked_by_membership_id` and the `manual` recipient
status,
and the two SECURITY DEFINER functions `link_quotation_to_rfq` / `unlink_quotation_from_rfq`.
Every test builds an uncommitted tenant and rolls it back.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from uuid import UUID, uuid4

import psycopg
import pytest

from integration.fixtures.rfq_link import (
    LinkWorkspace,
    act_as,
    add_member,
    as_table_owner,
    build_link_workspace,
    make_quotation,
    make_recipient,
)

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is not set; needs a Postgres with the migrations applied",
)


Ws = tuple[psycopg.Cursor, LinkWorkspace]


@pytest.fixture
def ws() -> Iterator[tuple[psycopg.Cursor, LinkWorkspace]]:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            yield cur, build_link_workspace(cur)
        conn.rollback()


def _link(cur: psycopg.Cursor, quotation_id: UUID, rfq_id: UUID) -> dict:
    cur.execute("select link_quotation_to_rfq(%s, %s)", (quotation_id, rfq_id))
    return cur.fetchone()[0]


def _unlink(cur: psycopg.Cursor, quotation_id: UUID) -> dict | None:
    cur.execute("select unlink_quotation_from_rfq(%s)", (quotation_id,))
    return cur.fetchone()[0]


def _refused(
    cur: psycopg.Cursor, call: str, args: tuple, message: str, sqlstate: str = "P0001"
) -> None:
    cur.execute("savepoint refused")
    with pytest.raises(psycopg.Error) as caught:
        cur.execute(call, args)
    cur.execute("rollback to savepoint refused")
    assert caught.value.sqlstate == sqlstate, caught.value
    assert caught.value.diag.message_primary == message


def _response(cur: psycopg.Cursor, quotation_id: UUID) -> tuple | None:
    as_table_owner(cur)
    cur.execute(
        "select resp.id, resp.source, resp.linked_by_membership_id, rec.rfq_id, rec.id, rec.status "
        "from rfq_response resp join rfq_recipient rec on rec.id = resp.rfq_recipient_id "
        "where resp.quotation_id = %s",
        (quotation_id,),
    )
    return cur.fetchone()


def _rfq_status(cur: psycopg.Cursor, rfq_id: UUID) -> str:
    as_table_owner(cur)
    cur.execute("select status from rfq where id = %s", (rfq_id,))
    return cur.fetchone()[0]


def _recipient_count(cur: psycopg.Cursor, rfq_id: UUID, supplier_id: UUID) -> int:
    as_table_owner(cur)
    cur.execute(
        "select count(*) from rfq_recipient where rfq_id = %s and supplier_id = %s",
        (rfq_id, supplier_id),
    )
    return cur.fetchone()[0]


# --- schema (T002) -----------------------------------------------------------------------------


def test_an_emailed_reply_reads_as_email_thread(ws: Ws) -> None:
    cur, w = ws
    as_table_owner(cur)
    cur.execute(
        "select source, linked_by_membership_id from rfq_response where id = %s",
        (w.wafra_email_response_id,),
    )
    assert cur.fetchone() == ("email_thread", None)


@pytest.mark.parametrize(
    ("source", "with_actor"),
    [("upload", False), ("member_link", False), ("email_thread", True)],
)
def test_source_and_actor_must_agree(ws: Ws, source: str, with_actor: bool) -> None:
    cur, w = ws
    as_table_owner(cur)
    cur.execute("savepoint bad")
    with pytest.raises(psycopg.errors.CheckViolation):
        cur.execute(
            "insert into rfq_response (tenant_id,rfq_recipient_id,quotation_id,source,"
            "linked_by_membership_id) values (%s,%s,%s,%s,%s)",
            (
                w.tenant_id,
                w.dhahabi_recipient_id,
                w.dhahabi_upload_id,
                source,
                w.owner_membership_id if with_actor else None,
            ),
        )
    cur.execute("rollback to savepoint bad")


def test_a_quotation_answers_one_rfq(ws: Ws) -> None:
    cur, w = ws
    as_table_owner(cur)
    other_recipient = make_recipient(cur, w.tenant_id, w.other_rfq_id, w.wafra_id)
    cur.execute("savepoint dup")
    with pytest.raises(psycopg.errors.UniqueViolation):
        cur.execute(
            "insert into rfq_response (tenant_id,rfq_recipient_id,quotation_id) values (%s,%s,%s)",
            (w.tenant_id, other_recipient, w.wafra_email_quote_id),
        )
    cur.execute("rollback to savepoint dup")


def test_a_manual_recipient_was_never_emailed(ws: Ws) -> None:
    cur, w = ws
    as_table_owner(cur)
    cur.execute(
        "insert into rfq_recipient (tenant_id,rfq_id,supplier_id,status) "
        "values (%s,%s,%s,'manual')",
        (w.tenant_id, w.rfq_id, w.qassim_id),
    )
    cur.execute("savepoint emailed")
    with pytest.raises(psycopg.errors.CheckViolation):
        cur.execute(
            "update rfq_recipient set outbound_message_id = 'x@example.test' "
            "where rfq_id = %s and supplier_id = %s",
            (w.rfq_id, w.qassim_id),
        )
    cur.execute("rollback to savepoint emailed")


def test_the_linking_member_belongs_to_the_tenant(ws: Ws) -> None:
    cur, w = ws
    other = build_link_workspace(cur, "other")
    as_table_owner(cur)
    cur.execute("savepoint foreign_member")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        cur.execute(
            "insert into rfq_response (tenant_id,rfq_recipient_id,quotation_id,source,"
            "linked_by_membership_id) values (%s,%s,%s,'member_link',%s)",
            (w.tenant_id, w.dhahabi_recipient_id, w.dhahabi_upload_id, other.owner_membership_id),
        )
    cur.execute("rollback to savepoint foreign_member")


# --- link (T004) ---------------------------------------------------------------------------------


def test_linking_an_upload_to_a_recipient_reuses_the_recipient(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    result = _link(cur, w.dhahabi_upload_id, w.rfq_id)
    assert result["rfq_recipient_id"] == str(w.dhahabi_recipient_id)
    assert result["recipient_added"] is False
    assert result["moved_from_rfq_id"] is None
    response = _response(cur, w.dhahabi_upload_id)
    assert response[0] == UUID(result["rfq_response_id"])
    assert response[1:4] == ("member_link", w.owner_membership_id, w.rfq_id)
    assert _recipient_count(cur, w.rfq_id, w.dhahabi_id) == 1
    assert _rfq_status(cur, w.rfq_id) == "responded"


def test_the_first_reply_marks_a_sent_rfq_responded(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    _link(cur, w.dhahabi_upload_id, w.other_rfq_id)
    assert _rfq_status(cur, w.other_rfq_id) == "responded"


def test_a_late_reply_links_but_the_rfq_stays_sent(ws: Ws) -> None:
    cur, w = ws
    as_table_owner(cur)
    cur.execute("update rfq set needed_by_date = current_date - 1 where id = %s", (w.other_rfq_id,))
    act_as(cur, w)
    _link(cur, w.dhahabi_upload_id, w.other_rfq_id)
    assert _response(cur, w.dhahabi_upload_id)[3] == w.other_rfq_id
    assert _rfq_status(cur, w.other_rfq_id) == "sent"


def test_a_supplier_not_sent_the_rfq_is_added_manually(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    result = _link(cur, w.qassim_upload_id, w.rfq_id)
    assert result["recipient_added"] is True
    as_table_owner(cur)
    cur.execute(
        "select status, outbound_message_id, sent_at, reminder_count from rfq_recipient "
        "where id = %s",
        (UUID(result["rfq_recipient_id"]),),
    )
    assert cur.fetchone() == ("manual", None, None, 0)


def test_relinking_to_the_same_rfq_changes_nothing(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    first = _link(cur, w.dhahabi_upload_id, w.rfq_id)
    act_as(cur, w)
    second = _link(cur, w.dhahabi_upload_id, w.rfq_id)
    assert first["changed"] is True
    assert second["rfq_response_id"] == first["rfq_response_id"]
    assert second["recipient_added"] is False
    assert second["changed"] is False


def test_moving_a_link_cleans_up_the_rfq_it_left(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    _link(cur, w.qassim_upload_id, w.other_rfq_id)
    assert _rfq_status(cur, w.other_rfq_id) == "responded"
    act_as(cur, w)
    moved = _link(cur, w.qassim_upload_id, w.rfq_id)
    assert moved["moved_from_rfq_id"] == str(w.other_rfq_id)
    assert _response(cur, w.qassim_upload_id)[3] == w.rfq_id
    # The manual recipient on the RFQ left behind had no other reply: removed; no reply left: sent.
    assert _recipient_count(cur, w.other_rfq_id, w.qassim_id) == 0
    assert _rfq_status(cur, w.other_rfq_id) == "sent"


def test_unlinking_the_last_reply_returns_the_rfq_to_sent(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    _link(cur, w.dhahabi_upload_id, w.other_rfq_id)
    act_as(cur, w)
    result = _unlink(cur, w.dhahabi_upload_id)
    assert result["rfq_id"] == str(w.other_rfq_id)
    assert result["recipient_removed"] is False  # الذهبي was sent the RFQ: the recipient stays
    assert _response(cur, w.dhahabi_upload_id) is None
    assert _recipient_count(cur, w.other_rfq_id, w.dhahabi_id) == 1
    assert _rfq_status(cur, w.other_rfq_id) == "sent"


def test_unlinking_keeps_an_rfq_with_other_replies_responded(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    _link(cur, w.qassim_upload_id, w.rfq_id)
    act_as(cur, w)
    result = _unlink(cur, w.qassim_upload_id)
    assert result["recipient_removed"] is True
    assert _rfq_status(cur, w.rfq_id) == "responded"  # الوفرة's emailed reply is still there


def test_unlinking_a_quotation_without_a_link_returns_null(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    assert _unlink(cur, w.dhahabi_upload_id) is None


def _events(cur: psycopg.Cursor, w: LinkWorkspace) -> list[tuple[str, UUID, dict]]:
    as_table_owner(cur)
    cur.execute(
        "select action, actor_membership_id, target from audit_event "
        "where tenant_id = %s and action like 'rfq.%%' order by id",
        (w.tenant_id,),
    )
    return cur.fetchall()


def _jobs(cur: psycopg.Cursor, w: LinkWorkspace) -> list[dict]:
    as_table_owner(cur)
    cur.execute(
        "select payload from ingestion_jobs where tenant_id = %s and job_type = 'guardrail_eval' "
        "order by created_at, id",
        (w.tenant_id,),
    )
    return [payload for (payload,) in cur.fetchall()]


def test_a_direct_call_writes_its_own_audit_events(ws: Ws) -> None:
    # The functions are exposed to members; calling one directly must skip nothing (FR-010).
    cur, w = ws
    act_as(cur, w)
    _link(cur, w.qassim_upload_id, w.rfq_id)
    events = _events(cur, w)
    assert [(action, actor) for action, actor, _ in events] == [
        ("rfq.recipient_added_manually", w.owner_membership_id),
        ("rfq.response_linked", w.owner_membership_id),
    ]
    assert events[1][2]["quotation_id"] == str(w.qassim_upload_id)
    assert events[1][2]["supplier_id"] == str(w.qassim_id)
    act_as(cur, w)
    _link(cur, w.qassim_upload_id, w.rfq_id)  # no change: no event
    assert len(_events(cur, w)) == 2


def test_a_reply_leaving_an_rfq_queues_its_guardrail_with_the_change(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    _link(cur, w.dhahabi_upload_id, w.other_rfq_id)
    assert _jobs(cur, w) == []  # a new pending reply only holds the guardrail back
    act_as(cur, w)
    _link(cur, w.dhahabi_upload_id, w.rfq_id)
    assert _jobs(cur, w) == [{"rfq_id": str(w.other_rfq_id)}]
    assert _events(cur, w)[-1][2]["from_rfq_id"] == str(w.other_rfq_id)
    act_as(cur, w)
    _unlink(cur, w.dhahabi_upload_id)
    # One transaction: both jobs share created_at, so compare without order.
    assert sorted(job["rfq_id"] for job in _jobs(cur, w)) == sorted(
        [str(w.other_rfq_id), str(w.rfq_id)]
    )
    action, _actor, target = _events(cur, w)[-1]
    assert action == "rfq.response_unlinked"
    assert target["recipient_removed"] is False


# --- refusals (T004) -----------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["draft", "converted", "cancelled"])
def test_only_sent_or_responded_rfqs_can_be_linked(ws: Ws, status: str) -> None:
    cur, w = ws
    as_table_owner(cur)
    cur.execute(
        "update rfq set status = %s, cancelled_at = case when %s = 'cancelled' then now() end "
        "where id = %s",
        (status, status, w.other_rfq_id),
    )
    act_as(cur, w)
    _refused(
        cur,
        "select link_quotation_to_rfq(%s, %s)",
        (w.dhahabi_upload_id, w.other_rfq_id),
        "rfq_not_linkable",
    )


@pytest.mark.parametrize("status", ["reviewed", "refused"])
def test_a_decided_quotation_keeps_its_link(ws: Ws, status: str) -> None:
    cur, w = ws
    act_as(cur, w)
    _link(cur, w.dhahabi_upload_id, w.rfq_id)
    as_table_owner(cur)
    cur.execute("update quotation set status = %s where id = %s", (status, w.dhahabi_upload_id))
    act_as(cur, w)
    _refused(
        cur,
        "select link_quotation_to_rfq(%s, %s)",
        (w.dhahabi_upload_id, w.other_rfq_id),
        "quotation_not_editable",
    )
    _refused(
        cur,
        "select unlink_quotation_from_rfq(%s)",
        (w.dhahabi_upload_id,),
        "quotation_not_editable",
    )


def test_a_quotation_without_a_supplier_cannot_be_linked(ws: Ws) -> None:
    cur, w = ws
    as_table_owner(cur)
    quotation_id = make_quotation(cur, w.tenant_id, w.owner_membership_id, None, "in_review")
    act_as(cur, w)
    _refused(
        cur, "select link_quotation_to_rfq(%s, %s)", (quotation_id, w.rfq_id), "supplier_required"
    )


def test_an_emailed_reply_cannot_be_moved_or_removed(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    _refused(
        cur,
        "select link_quotation_to_rfq(%s, %s)",
        (w.wafra_email_quote_id, w.other_rfq_id),
        "link_from_email_thread",
    )
    _refused(
        cur,
        "select unlink_quotation_from_rfq(%s)",
        (w.wafra_email_quote_id,),
        "link_from_email_thread",
    )


def test_a_link_a_request_was_prepared_from_cannot_be_removed(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    result = _link(cur, w.dhahabi_upload_id, w.rfq_id)
    as_table_owner(cur)
    cur.execute(
        "insert into purchase_request (tenant_id,branch_id,requested_by_membership_id,"
        "required_by_date,"
        "status,source_rfq_response_id) values (%s,%s,%s,current_date + 7,'draft',%s)",
        (w.tenant_id, w.branch_id, w.owner_membership_id, UUID(result["rfq_response_id"])),
    )
    act_as(cur, w)
    _refused(cur, "select unlink_quotation_from_rfq(%s)", (w.dhahabi_upload_id,), "link_in_use")
    _refused(
        cur,
        "select link_quotation_to_rfq(%s, %s)",
        (w.dhahabi_upload_id, w.other_rfq_id),
        "link_in_use",
    )


# --- who may link (T004) ------------------------------------------------------------------------


def test_a_buyer_links_to_an_rfq_they_created(ws: Ws) -> None:
    cur, w = ws
    buyer_user, buyer_membership = add_member(cur, w, "buyer")
    as_table_owner(cur)
    cur.execute(
        "update rfq set created_by_membership_id = %s where id = %s", (buyer_membership, w.rfq_id)
    )
    act_as(cur, w, buyer_user, "buyer")
    _link(cur, w.dhahabi_upload_id, w.rfq_id)
    assert _response(cur, w.dhahabi_upload_id)[2] == buyer_membership


def test_a_buyer_cannot_link_to_another_members_rfq(ws: Ws) -> None:
    cur, w = ws
    buyer_user, _ = add_member(cur, w, "buyer")
    act_as(cur, w, buyer_user, "buyer")
    _refused(
        cur,
        "select link_quotation_to_rfq(%s, %s)",
        (w.dhahabi_upload_id, w.rfq_id),
        "rfq_not_found",
        "P0002",
    )


@pytest.mark.parametrize("role", ["approver", "viewer", "branch_manager"])
def test_other_roles_cannot_link(ws: Ws, role: str) -> None:
    cur, w = ws
    user_id, _ = add_member(cur, w, role)
    act_as(cur, w, user_id, role)
    _refused(
        cur,
        "select link_quotation_to_rfq(%s, %s)",
        (w.dhahabi_upload_id, w.rfq_id),
        "not_authorized",
        "42501",
    )
    _refused(
        cur,
        "select unlink_quotation_from_rfq(%s)",
        (w.dhahabi_upload_id,),
        "not_authorized",
        "42501",
    )


def test_the_role_comes_from_the_live_membership_not_the_claim(ws: Ws) -> None:
    cur, w = ws
    viewer_user, _ = add_member(cur, w, "viewer")
    act_as(cur, w, viewer_user, "owner")  # a stale "owner" claim
    _refused(
        cur,
        "select link_quotation_to_rfq(%s, %s)",
        (w.dhahabi_upload_id, w.rfq_id),
        "not_authorized",
        "42501",
    )


def test_another_tenants_rfq_or_quotation_is_not_found(ws: Ws) -> None:
    cur, w = ws
    other = build_link_workspace(cur, "other")
    act_as(cur, w)
    _refused(
        cur,
        "select link_quotation_to_rfq(%s, %s)",
        (w.dhahabi_upload_id, other.rfq_id),
        "rfq_not_found",
        "P0002",
    )
    _refused(
        cur,
        "select link_quotation_to_rfq(%s, %s)",
        (other.dhahabi_upload_id, w.rfq_id),
        "quotation_not_found",
        "P0002",
    )
    _refused(
        cur,
        "select unlink_quotation_from_rfq(%s)",
        (other.dhahabi_upload_id,),
        "quotation_not_found",
        "P0002",
    )
    assert _response(cur, other.dhahabi_upload_id) is None


def test_anon_cannot_call_either_function(ws: Ws) -> None:
    cur, w = ws
    as_table_owner(cur)
    cur.execute("set local role anon")
    for call, args in (
        ("select link_quotation_to_rfq(%s, %s)", (w.dhahabi_upload_id, w.rfq_id)),
        ("select unlink_quotation_from_rfq(%s)", (w.dhahabi_upload_id,)),
    ):
        cur.execute("savepoint anon_call")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(call, args)
        cur.execute("rollback to savepoint anon_call")


# --- keyed retries and supplier corrections (US1 review: F3, F4, D1) ---------------------------


def test_a_replayed_link_key_returns_its_first_result_without_moving_back(ws: Ws) -> None:
    cur, w = ws
    key = uuid4()
    act_as(cur, w)
    cur.execute("select link_quotation_to_rfq(%s, %s, %s)", (w.dhahabi_upload_id, w.rfq_id, key))
    first = cur.fetchone()[0]
    act_as(cur, w)
    _link(cur, w.dhahabi_upload_id, w.other_rfq_id)  # a later move, without the key
    events = len(_events(cur, w))
    act_as(cur, w)
    cur.execute("select link_quotation_to_rfq(%s, %s, %s)", (w.dhahabi_upload_id, w.rfq_id, key))
    assert cur.fetchone()[0] == first
    assert first["rfq_id"] == str(w.rfq_id)
    assert _response(cur, w.dhahabi_upload_id)[3] == w.other_rfq_id  # not moved back
    assert len(_events(cur, w)) == events


def test_a_replayed_unlink_key_does_not_remove_a_newer_link(ws: Ws) -> None:
    cur, w = ws
    key = uuid4()
    act_as(cur, w)
    _link(cur, w.dhahabi_upload_id, w.rfq_id)
    act_as(cur, w)
    cur.execute("select unlink_quotation_from_rfq(%s, %s)", (w.dhahabi_upload_id, key))
    first = cur.fetchone()[0]
    act_as(cur, w)
    _link(cur, w.dhahabi_upload_id, w.other_rfq_id)
    act_as(cur, w)
    cur.execute("select unlink_quotation_from_rfq(%s, %s)", (w.dhahabi_upload_id, key))
    assert cur.fetchone()[0] == first
    assert _response(cur, w.dhahabi_upload_id)[3] == w.other_rfq_id


def test_a_key_belongs_to_one_workspace(ws: Ws) -> None:
    cur, w = ws
    other = build_link_workspace(cur, "other")
    key = uuid4()
    act_as(cur, w)
    cur.execute("select link_quotation_to_rfq(%s, %s, %s)", (w.dhahabi_upload_id, w.rfq_id, key))
    act_as(cur, other)
    cur.execute(
        "select link_quotation_to_rfq(%s, %s, %s)", (other.dhahabi_upload_id, other.rfq_id, key)
    )
    assert cur.fetchone()[0]["rfq_id"] == str(other.rfq_id)


def test_changing_a_linked_quotes_supplier_unlinks_it(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    _link(cur, w.qassim_upload_id, w.rfq_id)
    act_as(cur, w)
    cur.execute(
        "update quotation set supplier_id = %s where id = %s", (w.dhahabi_id, w.qassim_upload_id)
    )
    assert cur.rowcount == 1
    assert _response(cur, w.qassim_upload_id) is None
    assert _recipient_count(cur, w.rfq_id, w.qassim_id) == 0  # the manual recipient went too
    action, actor, target = _events(cur, w)[-1]
    assert (action, actor) == ("rfq.response_unlinked", w.owner_membership_id)
    assert target["reason"] == "supplier_changed"
    assert {"rfq_id": str(w.rfq_id)} in _jobs(cur, w)


def test_an_emailed_replys_supplier_is_fixed(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    _refused(
        cur,
        "update quotation set supplier_id = %s where id = %s",
        (w.dhahabi_id, w.wafra_email_quote_id),
        "supplier_fixed_by_rfq_reply",
    )


def test_a_supplier_change_keeps_a_link_a_request_uses(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    result = _link(cur, w.dhahabi_upload_id, w.rfq_id)
    as_table_owner(cur)
    cur.execute(
        "insert into purchase_request (tenant_id,branch_id,requested_by_membership_id,"
        "required_by_date,status,source_rfq_response_id) values (%s,%s,%s,current_date + 7,"
        "'draft',%s)",
        (w.tenant_id, w.branch_id, w.owner_membership_id, UUID(result["rfq_response_id"])),
    )
    act_as(cur, w)
    _refused(
        cur,
        "update quotation set supplier_id = %s where id = %s",
        (w.qassim_id, w.dhahabi_upload_id),
        "link_in_use",
    )


def test_other_quotation_updates_are_untouched(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    _link(cur, w.dhahabi_upload_id, w.rfq_id)
    act_as(cur, w)
    cur.execute(
        "update quotation set reviewer_notes = 'checked' where id = %s", (w.dhahabi_upload_id,)
    )
    assert _response(cur, w.dhahabi_upload_id) is not None


def test_members_cannot_read_or_write_link_keys(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        cur.execute("select count(*) from rfq_link_request")


# --- second review (Antigravity): key reuse, supplier-change authority ---------------------------


@pytest.mark.parametrize("reuse", ["unlink_then_link", "other_quotation", "other_rfq"])
def test_a_key_reused_for_another_call_is_refused(ws: Ws, reuse: str) -> None:
    cur, w = ws
    key = uuid4()
    act_as(cur, w)
    if reuse == "unlink_then_link":
        cur.execute("select unlink_quotation_from_rfq(%s, %s)", (w.dhahabi_upload_id, key))
        call = (w.dhahabi_upload_id, w.rfq_id, key)
    else:
        cur.execute(
            "select link_quotation_to_rfq(%s, %s, %s)", (w.dhahabi_upload_id, w.rfq_id, key)
        )
        call = (
            (w.qassim_upload_id, w.rfq_id, key)
            if reuse == "other_quotation"
            else (w.dhahabi_upload_id, w.other_rfq_id, key)
        )
    act_as(cur, w)
    _refused(cur, "select link_quotation_to_rfq(%s, %s, %s)", call, "idempotency_key_reused")


def test_a_replay_still_checks_the_callers_role(ws: Ws) -> None:
    cur, w = ws
    key = uuid4()
    act_as(cur, w)
    cur.execute("select link_quotation_to_rfq(%s, %s, %s)", (w.dhahabi_upload_id, w.rfq_id, key))
    viewer, _ = add_member(cur, w, "viewer")
    act_as(cur, w, viewer, "viewer")
    _refused(
        cur,
        "select link_quotation_to_rfq(%s, %s, %s)",
        (w.dhahabi_upload_id, w.rfq_id, key),
        "not_authorized",
        "42501",
    )


def test_only_the_rfqs_creator_or_an_owner_unlinks_by_changing_the_supplier(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    _link(cur, w.qassim_upload_id, w.rfq_id)  # the owner created the RFQ
    buyer, _ = add_member(cur, w, "buyer")
    act_as(cur, w, buyer, "buyer")
    _refused(
        cur,
        "update quotation set supplier_id = %s where id = %s",
        (w.dhahabi_id, w.qassim_upload_id),
        "link_not_yours",
    )
    assert _response(cur, w.qassim_upload_id) is not None


def test_an_authorized_quotes_link_survives_a_supplier_update(ws: Ws) -> None:
    cur, w = ws
    act_as(cur, w)
    _link(cur, w.qassim_upload_id, w.rfq_id)
    as_table_owner(cur)
    cur.execute("update quotation set status = 'reviewed' where id = %s", (w.qassim_upload_id,))
    act_as(cur, w)
    _refused(
        cur,
        "update quotation set supplier_id = %s where id = %s",
        (w.dhahabi_id, w.qassim_upload_id),
        "quotation_not_editable",
    )
