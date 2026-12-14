"""Manual reminders run against TEST_DATABASE_URL with FakeMailer; no real email is sent."""

import os
from collections.abc import Iterator
from datetime import date, timedelta
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from integration.test_rfq_reply_to import _seed_product, _seed_tenant_and_supplier
from procurepilot_api import db
from procurepilot_api.config import get_settings
from procurepilot_api.deps import CurrentMember, current_member
from procurepilot_api.main import create_app
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.rfq import service as service_module
from procurepilot_api.shared.mailer import FakeMailer

DB = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DB, reason="TEST_DATABASE_URL is required")


@pytest.fixture
def reminder(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[TestClient, str, str, CurrentMember]]:
    with psycopg.connect(DB, prepare_threshold=None) as probe:
        has_columns = probe.execute(
            "select count(*) from information_schema.columns "
            "where table_name = 'rfq_recipient' and column_name = 'reminder_count'"
        ).fetchone()[0]
    if not has_columns:
        pytest.skip("migration 20261104120000_rfq_reminders is not applied to this database")
    monkeypatch.setenv("DATABASE_URL", DB)
    monkeypatch.setenv("RFQ_MAILER_MODE", "stub")
    monkeypatch.setenv("RATE_LIMIT_RFQ_SEND", "10000/minute")
    monkeypatch.setattr(service_module, "get_mailer", FakeMailer)
    get_settings.cache_clear()
    FakeMailer.clear()
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        tenant, user, membership, supplier = _seed_tenant_and_supplier(cur)
        product = _seed_product(cur, tenant)
    member = CurrentMember(
        membership_id=membership,
        tenant_id=tenant,
        user_id=user,
        email="reminder@example.test",
        role=MemberRole.owner,
    )
    app = create_app(get_settings())
    app.dependency_overrides[current_member] = lambda: member
    with TestClient(app) as client:
        created = client.post(
            "/api/v1/rfq",
            json={
                "needed_by_date": str(date.today() + timedelta(days=7)),
                "lines": [{"workspace_product_id": str(product), "quantity": "2"}],
                "recipient_supplier_ids": [str(supplier)],
            },
            headers={"Idempotency-Key": str(uuid4())},
        )
        assert created.status_code == 201, created.text
        rfq = created.json()["rfq"]["id"]
        sent = client.post(f"/api/v1/rfq/{rfq}/send", headers={"Idempotency-Key": str(uuid4())})
        assert sent.status_code == 200, sent.text
        recipient = sent.json()["recipients"][0]["id"]
        with psycopg.connect(DB) as conn:
            conn.execute(
                "update rfq_recipient set sent_at = now() - interval '2 days' where id=%s",
                (recipient,),
            )
        FakeMailer.clear()
        yield client, rfq, recipient, member
    FakeMailer.clear()
    get_settings.cache_clear()


def path(rfq: str, recipient: str) -> str:
    return f"/api/v1/rfq/{rfq}/recipients/{recipient}/reminder"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("update rfq set status='draft' where id=%s", "rfq_not_open"),
        ("update rfq set needed_by_date=current_date-1 where id=%s", "rfq_not_open"),
        (
            "update rfq set status='responded', needed_by_date=current_date-1 where id=%s",
            "rfq_not_open",
        ),
        ("update rfq_recipient set outbound_message_id=null where rfq_id=%s", "not_delivered"),
        ("update rfq_recipient set status='failed' where rfq_id=%s", "not_delivered"),
        ("update rfq_recipient set sent_at=now()-interval '23 hours' where rfq_id=%s", "too_early"),
        (
            "update rfq_recipient set reminder_count=1,last_reminder_at=now()-interval '23 hours' "
            "where rfq_id=%s",
            "cooldown",
        ),
        (
            "update rfq_recipient set reminder_count=2,last_reminder_at=now()-interval '2 days' "
            "where rfq_id=%s",
            "limit_reached",
        ),
        (
            "update rfq_recipient set reminder_count=2,last_reminder_at=now() where rfq_id=%s",
            "cooldown",
        ),
        (
            "update rfq_recipient set sent_at=now(),reminder_count=2,last_reminder_at=now() "
            "where rfq_id=%s",
            "too_early",
        ),
    ],
)
def test_blocking_reason_and_preview(reminder: tuple, change: str, reason: str) -> None:
    client, rfq, recipient, _ = reminder
    with psycopg.connect(DB) as conn:
        conn.execute(change, (rfq,))
    preview = client.get(path(rfq, recipient) + "-preview")
    assert preview.status_code == 200, preview.text
    assert preview.json()["allowed"] is False
    assert preview.json()["blocked_reason"] == reason
    result = client.post(path(rfq, recipient), headers={"Idempotency-Key": str(uuid4())})
    assert result.status_code == 422, result.text
    assert result.json()["details"]["reason"] == reason
    assert not FakeMailer.sent_messages


def _link_whatsapp_quote(
    client: TestClient, rfq: str, recipient: str, member: CurrentMember
) -> None:
    """Link a quote the supplier sent another way (spec 026): it counts as their reply."""
    document, quotation = uuid4(), uuid4()
    with psycopg.connect(DB) as conn:
        supplier = conn.execute(
            "select supplier_id from rfq_recipient where id=%s", (recipient,)
        ).fetchone()[0]
        conn.execute(
            "insert into document (id,tenant_id,storage_bucket,storage_path,mime_type,created_by) "
            "values (%s,%s,'quotation-documents',%s,'image/jpeg',%s)",
            (
                document,
                member.tenant_id,
                f"tenants/{member.tenant_id}/quotations/{document}/whatsapp.jpg",
                member.membership_id,
            ),
        )
        conn.execute(
            "insert into quotation (id,tenant_id,document_id,supplier_id,status) "
            "values (%s,%s,%s,%s,'in_review')",
            (quotation, member.tenant_id, document, supplier),
        )
    linked = client.put(
        f"/api/v1/quotations/{quotation}/rfq-link",
        json={"rfq_id": rfq},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["recipient_added"] is False


def test_a_supplier_whose_quote_was_linked_has_replied(reminder: tuple) -> None:
    """Spec 026: a WhatsApp quote linked to the RFQ counts as the reply; no reminder for it."""
    client, rfq, recipient, member = reminder
    _link_whatsapp_quote(client, rfq, recipient, member)
    preview = client.get(path(rfq, recipient) + "-preview")
    assert preview.json()["blocked_reason"] == "replied"
    detail = client.get(f"/api/v1/rfq/{rfq}").json()
    assert detail["recipients"][0]["remind_blocked_reason"] == "replied"
    assert detail["rfq"]["status"] == "responded"


def test_success_replay_headers_and_detail(reminder: tuple) -> None:
    client, rfq, recipient, _ = reminder
    preview = client.get(path(rfq, recipient) + "-preview")
    assert preview.status_code == 200, preview.text
    assert preview.json()["allowed"] is True
    key = {"Idempotency-Key": str(uuid4())}
    result = client.post(path(rfq, recipient), headers=key)
    assert result.status_code == 200, result.text
    assert result.json()["reminder_count"] == 1
    assert result.json()["last_reminder_at"]
    assert result.json()["can_remind"] is False
    replay = client.post(path(rfq, recipient), headers=key)
    assert replay.json() == result.json()
    assert len(FakeMailer.sent_messages) == 1
    message = FakeMailer.sent_messages[0]
    assert message.subject == preview.json()["subject"]
    assert message.body == preview.json()["body_text"]
    with psycopg.connect(DB) as conn:
        original = conn.execute(
            "select outbound_message_id from rfq_recipient where id=%s", (recipient,)
        ).fetchone()[0]
        assert message.headers["In-Reply-To"] == original
        assert message.headers["References"] == original
    detail = client.get(f"/api/v1/rfq/{rfq}").json()
    assert detail["recipients"][0]["reminder_count"] == 1
    assert detail["recipients"][0]["remind_blocked_reason"] == "cooldown"


SENDING_DOMAIN = "mail.sender.test"


@pytest.mark.parametrize(
    ("enabled", "inbound_domain", "local_part", "from_workspace", "has_reply_to"),
    [
        # The workspace's own inbound address on the sending domain: the supplier sees the
        # address that captures the reply.
        (True, SENDING_DOMAIN, "{slug}", True, True),
        # Mailgun cannot send from another domain: keep noreply@ and rely on Reply-To.
        (True, "ingest.other.test", "{slug}", False, True),
        # A stored address the API did not mint for this workspace (an owner can write the
        # column through the Data API) never becomes the sender identity.
        (True, SENDING_DOMAIN, "other-{slug}", False, True),
        # Ingestion disabled: unchanged, noreply@ and no Reply-To.
        (False, SENDING_DOMAIN, "{slug}", False, False),
    ],
)
def test_reminder_is_sent_from_the_workspace_inbound_address(
    reminder: tuple,
    monkeypatch: pytest.MonkeyPatch,
    enabled: bool,
    inbound_domain: str,
    local_part: str,
    from_workspace: bool,
    has_reply_to: bool,
) -> None:
    client, rfq, recipient, member = reminder
    # _seed_tenant_and_supplier uses the tenant id as the slug.
    forwarding_address = f"{local_part.format(slug=member.tenant_id)}@{inbound_domain}"
    with psycopg.connect(DB) as conn:
        conn.execute(
            "insert into tenant_email_config "
            "(tenant_id, forwarding_address, enabled, created_by) values (%s, %s, %s, %s)",
            (member.tenant_id, forwarding_address, enabled, member.membership_id),
        )
    # The fixture clears the settings cache again on teardown.
    monkeypatch.setenv("MAILGUN_SENDING_DOMAIN", SENDING_DOMAIN)
    monkeypatch.setenv("INGESTION_EMAIL_DOMAIN", inbound_domain)
    get_settings.cache_clear()

    result = client.post(path(rfq, recipient), headers={"Idempotency-Key": str(uuid4())})
    assert result.status_code == 200, result.text

    assert len(FakeMailer.sent_messages) == 1
    message = FakeMailer.sent_messages[0]
    assert message.from_address == (forwarding_address if from_workspace else None)
    assert message.headers.get("Reply-To") == (forwarding_address if has_reply_to else None)
    assert (forwarding_address in message.body) is has_reply_to


def test_cooldown_boundary_and_two_reminders(reminder: tuple) -> None:
    client, rfq, recipient, _ = reminder
    with psycopg.connect(DB) as conn:
        conn.execute(
            "update rfq_recipient set reminder_count=1,last_reminder_at=now()-interval '24 hours' "
            "where id=%s",
            (recipient,),
        )
    result = client.post(path(rfq, recipient), headers={"Idempotency-Key": str(uuid4())})
    assert result.status_code == 200, result.text
    assert result.json()["reminder_count"] == 2
    with psycopg.connect(DB) as conn:
        conn.execute(
            "update rfq_recipient set last_reminder_at=now()-interval '24 hours' where id=%s",
            (recipient,),
        )
    result = client.post(path(rfq, recipient), headers={"Idempotency-Key": str(uuid4())})
    assert result.json()["details"]["reason"] == "limit_reached"
    assert len(FakeMailer.sent_messages) == 1


def test_failure_leaves_counters_unchanged(
    reminder: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, rfq, recipient, _ = reminder

    def fail(self: FakeMailer, **kwargs: object) -> None:
        raise RuntimeError("test delivery failure")

    monkeypatch.setattr(FakeMailer, "send", fail)
    result = client.post(path(rfq, recipient), headers={"Idempotency-Key": str(uuid4())})
    assert result.status_code == 503, result.text
    assert result.json()["code"] == "reminder_delivery_failed"
    with psycopg.connect(DB) as conn:
        assert conn.execute(
            "select reminder_count,last_reminder_at from rfq_recipient where id=%s", (recipient,)
        ).fetchone() == (0, None)


def test_missing_idempotency_key(reminder: tuple) -> None:
    client, rfq, recipient, _ = reminder
    assert client.post(path(rfq, recipient)).status_code == 422
    assert not FakeMailer.sent_messages


def test_cooldown_starts_when_the_mail_is_sent(
    reminder: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    client, rfq, recipient, _ = reminder
    original_send = FakeMailer.send

    def slow_send(self: FakeMailer, **kwargs: object) -> object:
        time.sleep(1.2)
        return original_send(self, **kwargs)

    monkeypatch.setattr(FakeMailer, "send", slow_send)
    with psycopg.connect(DB) as conn:
        before = conn.execute("select clock_timestamp()").fetchone()[0]
    result = client.post(path(rfq, recipient), headers={"Idempotency-Key": str(uuid4())})
    assert result.status_code == 200, result.text
    with psycopg.connect(DB) as conn:
        recorded = conn.execute(
            "select last_reminder_at from rfq_recipient where id=%s", (recipient,)
        ).fetchone()[0]
    assert (recorded - before).total_seconds() >= 1.0


def test_replay_returns_the_current_recipient_state(reminder: tuple) -> None:
    client, rfq, recipient, _ = reminder
    first_key = {"Idempotency-Key": str(uuid4())}
    assert client.post(path(rfq, recipient), headers=first_key).status_code == 200
    with psycopg.connect(DB) as conn:
        conn.execute(
            "update rfq_recipient set last_reminder_at=now()-interval '25 hours' where id=%s",
            (recipient,),
        )
    assert (
        client.post(path(rfq, recipient), headers={"Idempotency-Key": str(uuid4())}).status_code
        == 200
    )
    with psycopg.connect(DB) as conn:
        conn.execute(
            "update rfq_recipient set last_reminder_at=now()-interval '25 hours' where id=%s",
            (recipient,),
        )
    replay = client.post(path(rfq, recipient), headers=first_key)
    assert replay.status_code == 200, replay.text
    current = client.get(f"/api/v1/rfq/{rfq}").json()["recipients"][0]
    assert replay.json()["reminder_count"] == current["reminder_count"] == 2
    assert replay.json()["remind_blocked_reason"] == current["remind_blocked_reason"]
    assert replay.json()["can_remind"] == current["can_remind"]
    assert len(FakeMailer.sent_messages) == 2


def _delivery_event(recipient: str, event: str) -> None:
    """A Mailgun event for the recipient's current email (PPS-242), as the webhook records it."""
    with db.connect(DB) as conn:
        conn.execute(
            "insert into rfq_recipient_delivery_event"
            " (tenant_id, rfq_recipient_id, message_id, event, occurred_at, provider_event_id)"
            " select tenant_id, id, btrim(outbound_message_id, '<> '), %s, now(), %s"
            " from rfq_recipient where id = %s",
            (event, f"evt-{uuid4()}", recipient),
        )


def test_a_bounced_recipient_is_not_offered_a_reminder(reminder: tuple) -> None:
    """Mailgun refuses an address that bounced before, so a reminder would be wasted (PPS-285)."""
    client, rfq, recipient, _ = reminder
    _delivery_event(recipient, "bounced")

    preview = client.get(path(rfq, recipient) + "-preview")
    assert (preview.json()["allowed"], preview.json()["blocked_reason"]) == (False, "bounced")
    result = client.post(path(rfq, recipient), headers={"Idempotency-Key": str(uuid4())})
    assert result.status_code == 422, result.text
    assert result.json()["details"]["reason"] == "bounced"
    assert not FakeMailer.sent_messages
    detail = client.get(f"/api/v1/rfq/{rfq}").json()["recipients"][0]
    assert (detail["can_remind"], detail["remind_blocked_reason"]) == (False, "bounced")


def test_a_delivered_recipient_can_still_be_reminded(reminder: tuple) -> None:
    client, rfq, recipient, _ = reminder
    _delivery_event(recipient, "delivered")

    result = client.post(path(rfq, recipient), headers={"Idempotency-Key": str(uuid4())})
    assert result.status_code == 200, result.text
    assert len(FakeMailer.sent_messages) == 1


def test_a_supplier_who_replied_after_a_bounce_has_replied(reminder: tuple) -> None:
    """A reply outranks the bounce: the buyer isn't told to send a new RFQ (PPS-285 review)."""
    client, rfq, recipient, member = reminder
    _delivery_event(recipient, "bounced")
    _link_whatsapp_quote(client, rfq, recipient, member)

    assert client.get(path(rfq, recipient) + "-preview").json()["blocked_reason"] == "replied"
    detail = client.get(f"/api/v1/rfq/{rfq}").json()["recipients"][0]
    assert (detail["delivery_status"], detail["remind_blocked_reason"]) == ("bounced", "replied")
