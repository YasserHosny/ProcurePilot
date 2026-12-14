"""PPS-242: an RFQ recipient shows «Delivered» or «Bounced» from the mail provider's events.

Events arrive through `record_rfq_delivery_event`, which only the API's service connection may
call. Each RFQ email carries its recipient's id as a Mailgun variable, echoed in the event; the
event is kept against that recipient, and counts only while the recipient's current email has the
event's message id.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from integration.catalogue_helpers import TEST_DATABASE_URL
from integration.test_rfq_line_order import OrderWorkspace, _lines, workspace  # noqa: F401
from integration.test_rfq_service_e2e import _member, _seed_rfq_and_responses, _seed_tenant
from procurepilot_api.config import get_settings
from procurepilot_api.modules.rfq import service as rfq_service_module
from procurepilot_api.modules.rfq.delivery import DeliveryEvent, record_delivery_event
from procurepilot_api.modules.rfq.service import RfqService
from procurepilot_api.shared.mailer import FakeMailer

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL is not set")

_NOW = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)


def _connect() -> psycopg.Connection:
    return psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None)


def _sent_rfq(label: str) -> tuple[UUID, UUID, UUID, UUID, dict[str, UUID]]:
    """A sent RFQ whose two recipients carry Mailgun-style message ids, by supplier name."""
    with _connect() as conn, conn.cursor() as cur:
        tenant_id, user_id, membership_id = _seed_tenant(cur, email_suffix=label)
        rfq_id, _r1, _r2, _branch = _seed_rfq_and_responses(cur, tenant_id, membership_id)
        cur.execute(
            "select s.name, r.id from rfq_recipient r join supplier s on s.id = r.supplier_id"
            " where r.rfq_id = %s",
            (rfq_id,),
        )
        recipients = {name: recipient_id for name, recipient_id in cur.fetchall()}
        for recipient_id in recipients.values():
            cur.execute(
                "update rfq_recipient set outbound_message_id = %s, sent_at = now() where id = %s",
                (f"<{label}-{recipient_id.hex[:12]}@mg.example>", recipient_id),
            )
    return tenant_id, user_id, membership_id, rfq_id, recipients


def _message_id(recipient_id: UUID) -> str:
    with _connect() as conn:
        row = conn.execute(
            "select outbound_message_id from rfq_recipient where id = %s", (recipient_id,)
        ).fetchone()
    assert row is not None
    return str(row[0])


def _record(
    recipient_id: UUID,
    event: str,
    *,
    message_id: str | None = None,
    at: datetime = _NOW,
    event_id: str | None = None,
    reason: str | None = None,
) -> str:
    """Record as the webhook does; the message id defaults to the recipient's current one."""
    message_id = message_id or _message_id(recipient_id)
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("set local role service_role")
        cur.execute(
            "select record_rfq_delivery_event(%s, %s, %s, %s, %s, %s)",
            (recipient_id, message_id, event, at, event_id or str(uuid4()), reason),
        )
        row = cur.fetchone()
    assert row is not None
    return str(row[0])


def _statuses(
    tenant_id: UUID, user_id: UUID, membership_id: UUID, rfq_id: UUID
) -> dict[str, str | None]:
    detail = RfqService(settings=get_settings()).get_detail(
        member=_member(tenant_id, user_id, membership_id), rfq_id=rfq_id
    )
    return {str(r.supplier_name): r.delivery_status for r in detail.recipients}


def test_a_delivered_event_marks_only_its_own_recipient_delivered() -> None:
    tenant_id, user_id, membership_id, rfq_id, recipients = _sent_rfq("dlv-one")
    # Mailgun reports the message id without its angle brackets.
    message_id = _message_id(recipients["Supplier 1"]).strip("<>")
    assert _record(recipients["Supplier 1"], "delivered", message_id=message_id) == "recorded"

    assert _statuses(tenant_id, user_id, membership_id, rfq_id) == {
        "Supplier 1": "delivered",
        "Supplier 2": None,
    }


def test_a_bounce_wins_over_a_delivery_whichever_arrives_first() -> None:
    tenant_id, user_id, membership_id, rfq_id, recipients = _sent_rfq("dlv-bounce")
    first, second = recipients["Supplier 1"], recipients["Supplier 2"]
    _record(first, "delivered", at=_NOW)
    _record(first, "bounced", at=_NOW + timedelta(minutes=5), reason="mailbox does not exist")
    _record(second, "bounced", at=_NOW)
    _record(second, "delivered", at=_NOW + timedelta(minutes=5))

    assert _statuses(tenant_id, user_id, membership_id, rfq_id) == {
        "Supplier 1": "bounced",
        "Supplier 2": "bounced",
    }


def test_a_repeated_provider_event_is_recorded_once() -> None:
    _tenant, _user, _membership, _rfq, recipients = _sent_rfq("dlv-repeat")
    event_id = f"evt-repeat-{uuid4()}"
    assert _record(recipients["Supplier 1"], "delivered", event_id=event_id) == "recorded"
    assert _record(recipients["Supplier 1"], "delivered", event_id=event_id) == "recorded"

    with _connect() as conn:
        row = conn.execute(
            "select count(*) from rfq_recipient_delivery_event where rfq_recipient_id = %s",
            (recipients["Supplier 1"],),
        ).fetchone()
    assert row == (1,)


def test_an_event_for_an_unknown_recipient_records_nothing() -> None:
    assert _record(uuid4(), "delivered", message_id="x@mg.example") == "ignored"


def test_an_event_for_an_earlier_email_of_the_recipient_does_not_count() -> None:
    tenant_id, user_id, membership_id, rfq_id, recipients = _sent_rfq("dlv-earlier")
    _record(recipients["Supplier 1"], "bounced", message_id="earlier@mg.example")

    assert _statuses(tenant_id, user_id, membership_id, rfq_id)["Supplier 1"] is None


def test_a_delivery_reported_before_the_send_commits_counts_once_it_does() -> None:
    """The send commits after the last recipient; Mailgun may report the first one before, once:
    it never retries a delivery notification."""
    tenant_id, user_id, membership_id, rfq_id, recipients = _sent_rfq("dlv-early")
    recipient_id = recipients["Supplier 1"]
    message_id = _message_id(recipient_id)
    with _connect() as conn:
        conn.execute(
            "update rfq_recipient set outbound_message_id = null where id = %s", (recipient_id,)
        )
    with _connect() as sending:
        sending.execute(
            "update rfq_recipient set outbound_message_id = %s where id = %s",
            (message_id, recipient_id),
        )
        # The send has written the id but not committed it; the one notification arrives now.
        assert _record(recipient_id, "delivered", message_id=message_id) == "recorded"
        assert _statuses(tenant_id, user_id, membership_id, rfq_id)["Supplier 1"] is None

    assert _statuses(tenant_id, user_id, membership_id, rfq_id)["Supplier 1"] == "delivered"


def test_a_forged_message_id_does_not_copy_another_workspaces_event() -> None:
    """A member can write their own recipient's message id; the recipient id still decides."""
    _tenant, _user, _membership, _rfq, victim = _sent_rfq("dlv-victim")
    attacker_tenant, _u, _m, _r, attacker = _sent_rfq("dlv-attacker")
    victim_message = _message_id(victim["Supplier 1"])
    with _connect() as conn:
        conn.execute(
            "update rfq_recipient set outbound_message_id = %s where id = %s",
            (victim_message, attacker["Supplier 1"]),
        )

    assert _record(victim["Supplier 1"], "bounced", reason="No such mailbox") == "recorded"
    with _connect() as conn:
        row = conn.execute(
            "select count(*) from rfq_recipient_delivery_event where tenant_id = %s",
            (attacker_tenant,),
        ).fetchone()
    assert row == (0,)


def test_an_unknown_event_type_is_refused() -> None:
    _tenant, _user, _membership, _rfq, recipients = _sent_rfq("dlv-opened")
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        _record(recipients["Supplier 1"], "opened")


def test_a_resent_email_starts_without_a_delivery_status() -> None:
    tenant_id, user_id, membership_id, rfq_id, recipients = _sent_rfq("dlv-resend")
    _record(recipients["Supplier 1"], "bounced")
    with _connect() as conn:
        conn.execute(
            "update rfq_recipient set outbound_message_id = %s where id = %s",
            (f"<resent-{uuid4()}@mg.example>", recipients["Supplier 1"]),
        )

    assert _statuses(tenant_id, user_id, membership_id, rfq_id)["Supplier 1"] is None


def _claims(tenant_id: UUID, user_id: UUID) -> str:
    return json.dumps(
        {
            "sub": str(user_id),
            "tenant_id": str(tenant_id),
            "role": "authenticated",
            "member_role": "owner",
        }
    )


def test_members_read_their_own_workspace_events_and_write_none() -> None:
    tenant_id, user_id, _membership, _rfq, recipients = _sent_rfq("dlv-rls-a")
    other_tenant, other_user, _m, _r, _recipients = _sent_rfq("dlv-rls-b")
    message_id = _message_id(recipients["Supplier 1"])
    _record(recipients["Supplier 1"], "delivered")

    def count_as(tenant: UUID, user: UUID) -> int:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute("set local role authenticated")
            cur.execute(
                "select set_config('request.jwt.claims', %s, true)", (_claims(tenant, user),)
            )
            cur.execute(
                "select count(*) from rfq_recipient_delivery_event where rfq_recipient_id = %s",
                (recipients["Supplier 1"],),
            )
            row = cur.fetchone()
        assert row is not None
        return int(row[0])

    assert count_as(tenant_id, user_id) == 1
    assert count_as(other_tenant, other_user) == 0

    for statement, params in (
        (
            "select record_rfq_delivery_event(%s, %s, 'delivered', now(), 'x', null)",
            (recipients["Supplier 1"], message_id),
        ),
        (
            "insert into rfq_recipient_delivery_event"
            " (tenant_id, rfq_recipient_id, message_id, event, occurred_at, provider_event_id)"
            " values (%s, %s, %s, 'delivered', now(), %s)",
            (tenant_id, recipients["Supplier 1"], message_id.strip("<>"), str(uuid4())),
        ),
        (
            "delete from rfq_recipient_delivery_event where rfq_recipient_id = %s",
            (recipients["Supplier 1"],),
        ),
    ):
        with _connect() as conn, conn.cursor() as cur:
            cur.execute("set local role authenticated")
            cur.execute(
                "select set_config('request.jwt.claims', %s, true)", (_claims(tenant_id, user_id),)
            )
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute(statement, params)


def test_the_webhook_records_through_the_apis_own_connection() -> None:
    tenant_id, user_id, membership_id, rfq_id, recipients = _sent_rfq("dlv-api")
    event = DeliveryEvent(
        rfq_recipient_id=recipients["Supplier 2"],
        message_id=_message_id(recipients["Supplier 2"]).strip("<>"),
        event="bounced",
        occurred_at=_NOW,
        provider_event_id=f"evt-{uuid4()}",
        reason="No such mailbox",
    )

    assert record_delivery_event(get_settings(), event) == "recorded"
    detail = RfqService(settings=get_settings()).get_detail(
        member=_member(tenant_id, user_id, membership_id), rfq_id=rfq_id
    )
    bounced = next(r for r in detail.recipients if r.supplier_name == "Supplier 2")
    assert (bounced.delivery_status, bounced.delivery_status_at) == ("bounced", _NOW)


def test_each_rfq_email_carries_its_recipient_id_for_the_events(
    workspace: OrderWorkspace,  # noqa: F811 (the fixture imported above)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = RfqService(get_settings())
    rfq, _, recipients, _ = service.create(
        member=workspace.member,
        lines_data=_lines(workspace.products),
        recipient_supplier_ids=list(workspace.suppliers),
        needed_by_date=date.today(),
        idempotency_key=uuid4(),
    )
    FakeMailer.clear()
    monkeypatch.setattr(rfq_service_module, "get_mailer", FakeMailer)
    service.send(member=workspace.member, rfq_id=rfq.id, idempotency_key=uuid4())

    by_message = {m.message_id: m.variables for m in FakeMailer.sent_messages}
    FakeMailer.clear()
    with _connect() as conn:
        stored = conn.execute(
            "select id, outbound_message_id from rfq_recipient where rfq_id = %s", (rfq.id,)
        ).fetchall()
    assert sorted(str(r.id) for r in recipients) == sorted(str(i) for i, _ in stored)
    assert {message: {"rfq_recipient_id": str(i)} for i, message in stored} == by_message


def test_a_reminder_keeps_the_recipients_delivery_status() -> None:
    """The reminder response is merged into RFQ Details, so it carries the status too."""
    _tenant, _user, _membership, rfq_id, recipients = _sent_rfq("dlv-reminder")
    _record(recipients["Supplier 1"], "delivered")
    with _connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        row = rfq_service_module._fetch_reminder_recipient(
            cur, rfq_id=rfq_id, recipient_id=recipients["Supplier 1"]
        )
    assert (row["delivery_status"], row["delivery_status_at"]) == ("delivered", _NOW)
