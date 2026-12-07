"""PPS-244: a guardrail waits for every supplier the RFQ was sent to, or for its needed-by date.

Recipients the RFQ was emailed to and who haven't replied are awaited; a failed send or a bounced
email can't be replied to, so neither is awaited. Once the needed-by date has passed the guardrail
no longer waits, and a periodic sweep queues one evaluation for each such RFQ.
"""

from __future__ import annotations

import os
import sys
import uuid
from datetime import date, timedelta

import psycopg
import pytest
from psycopg.rows import dict_row

sys.path.append(os.path.dirname(__file__))

from test_rfq_guardrail_deferred import (  # noqa: E402
    _complete_response,
    _event_response_id,
    _make_fixture,
    _member,
    _set_response_prices_on_fixture,
    _thread_local_requests_client,
    _wire_quotation_lifecycle_services,
)

from procurepilot_api.config import Settings, get_settings
from procurepilot_api.modules.ingestion.guardrail_jobs import (
    enqueue_past_due_guardrail_evaluations,
)
from procurepilot_api.modules.ingestion.orchestrator import _evaluate_guardrails_for_rfq
from procurepilot_api.modules.rfq.guardrail_evaluation import compute_guardrail_evaluation
from procurepilot_api.modules.rfq.service import RfqService

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL is not set")


def _connect(settings: Settings) -> psycopg.Connection:
    return psycopg.connect(settings.database_url.get_secret_value(), prepare_threshold=None)


def _settled_rfq(monkeypatch: pytest.MonkeyPatch) -> tuple[uuid.UUID, ...]:
    """Two replies, both matched; response A is the cheaper one, so the guardrail would fire."""
    settings = get_settings()
    tenant_id, user_id, membership_id, rfq_id, response_a, response_b = _make_fixture()
    _complete_response(settings, tenant_id=tenant_id, rfq_id=rfq_id, response_id=response_b)
    _set_response_prices_on_fixture(settings, response_a, (14, 25), response_b, (16, 30))
    _thread_local_requests_client(monkeypatch, tenant_id, user_id)
    _wire_quotation_lifecycle_services(
        monkeypatch, tenant_id=tenant_id, user_id=user_id, membership_id=membership_id
    )
    return tenant_id, user_id, membership_id, rfq_id, response_a, response_b


def _add_recipient(
    settings: Settings, tenant_id: uuid.UUID, rfq_id: uuid.UUID, status: str
) -> uuid.UUID:
    """A third supplier the RFQ went to, who hasn't replied."""
    supplier_id, recipient_id = uuid.uuid4(), uuid.uuid4()
    with _connect(settings) as conn:
        conn.execute(
            "insert into supplier (id,tenant_id,name,contact_email) values (%s,%s,%s,%s)",
            (supplier_id, tenant_id, "Supplier 3", "s3@example.com"),
        )
        conn.execute(
            "insert into rfq_recipient (id,tenant_id,rfq_id,supplier_id,status,outbound_message_id,"
            "sent_at,failure_reason) values (%s,%s,%s,%s,%s,%s,now(),%s)",
            (
                recipient_id,
                tenant_id,
                rfq_id,
                supplier_id,
                status,
                f"<{recipient_id}@mg.example>" if status == "sent" else None,
                "delivery_error" if status == "failed" else None,
            ),
        )
    return recipient_id


def _snapshot(settings: Settings, tenant_id: uuid.UUID, rfq_id: uuid.UUID):  # noqa: ANN202
    with _connect(settings) as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("set local role service_role")
        return compute_guardrail_evaluation(cur, tenant_id=tenant_id, rfq_id=rfq_id)


def _evaluate(settings: Settings, tenant_id: uuid.UUID, rfq_id: uuid.UUID) -> None:
    with _connect(settings) as conn:
        _evaluate_guardrails_for_rfq(settings, conn, tenant_id=tenant_id, rfq_id=rfq_id)
        conn.commit()


def test_an_unanswered_supplier_holds_the_guardrail(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    tenant_id, user_id, membership_id, rfq_id, _a, _b = _settled_rfq(monkeypatch)
    _add_recipient(settings, tenant_id, rfq_id, "sent")

    snapshot = _snapshot(settings, tenant_id, rfq_id)
    assert snapshot is not None
    assert (snapshot.awaiting_replies, snapshot.awaiting_reply_count, snapshot.recipient_count) == (
        True,
        1,
        3,
    )
    assert snapshot.decisions == {}

    _evaluate(settings, tenant_id, rfq_id)
    assert _event_response_id(settings, tenant_id) is None

    responses = RfqService(settings).list_responses(
        member=_member(tenant_id, user_id, membership_id), rfq_id=rfq_id
    )
    evaluations = [e for r in responses.items for e in r.guardrail_evaluations]
    assert evaluations
    assert {(e.reason, e.awaiting_reply_count, e.recipient_count) for e in evaluations} == {
        ("awaiting_replies", 1, 3)
    }


@pytest.mark.parametrize("status", ["failed", "bounced"])
def test_a_supplier_who_cannot_reply_is_not_awaited(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    settings = get_settings()
    tenant_id, _u, _m, rfq_id, response_a, _b = _settled_rfq(monkeypatch)
    recipient_id = _add_recipient(
        settings, tenant_id, rfq_id, "failed" if status == "failed" else "sent"
    )
    if status == "bounced":
        with _connect(settings) as conn:
            conn.execute(
                "insert into rfq_recipient_delivery_event (tenant_id, rfq_recipient_id, message_id,"
                " event, occurred_at, provider_event_id) values (%s,%s,%s,'bounced',now(),%s)",
                (tenant_id, recipient_id, f"{recipient_id}@mg.example", f"evt-{uuid.uuid4()}"),
            )

    snapshot = _snapshot(settings, tenant_id, rfq_id)
    assert snapshot is not None and snapshot.awaiting_replies is False

    _evaluate(settings, tenant_id, rfq_id)
    assert _event_response_id(settings, tenant_id) == response_a


def test_the_guardrail_stops_waiting_once_the_needed_by_date_has_passed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    tenant_id, _u, _m, rfq_id, response_a, _b = _settled_rfq(monkeypatch)
    _add_recipient(settings, tenant_id, rfq_id, "sent")
    with _connect(settings) as conn:
        conn.execute(
            "update rfq set needed_by_date = %s where id = %s",
            (date.today() - timedelta(days=1), rfq_id),
        )

    snapshot = _snapshot(settings, tenant_id, rfq_id)
    assert snapshot is not None
    assert (snapshot.rfq_status, snapshot.awaiting_replies) == ("responded", False)

    _evaluate(settings, tenant_id, rfq_id)
    assert _event_response_id(settings, tenant_id) == response_a


def _due_jobs(settings: Settings, tenant_id: uuid.UUID, rfq_id: uuid.UUID) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            "select count(*) from ingestion_jobs where tenant_id = %s"
            " and job_type = 'guardrail_eval' and payload->>'rfq_id' = %s",
            (tenant_id, str(rfq_id)),
        ).fetchone()
    assert row is not None
    return int(row[0])


def test_the_sweep_queues_one_evaluation_for_each_past_due_rfq(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    tenant_id, _u, _m, rfq_id, _a, _b = _settled_rfq(monkeypatch)
    _add_recipient(settings, tenant_id, rfq_id, "sent")

    enqueue_past_due_guardrail_evaluations(settings)
    assert _due_jobs(settings, tenant_id, rfq_id) == 0  # not due yet

    with _connect(settings) as conn:
        conn.execute(
            "update rfq set needed_by_date = %s where id = %s",
            (date.today() - timedelta(days=1), rfq_id),
        )
    enqueue_past_due_guardrail_evaluations(settings)
    enqueue_past_due_guardrail_evaluations(settings)
    assert _due_jobs(settings, tenant_id, rfq_id) == 1


def test_the_sweep_skips_an_rfq_with_no_supplier_left_to_wait_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    tenant_id, _u, _m, rfq_id, _a, _b = _settled_rfq(monkeypatch)
    with _connect(settings) as conn:
        conn.execute(
            "update rfq set needed_by_date = %s where id = %s",
            (date.today() - timedelta(days=1), rfq_id),
        )
    enqueue_past_due_guardrail_evaluations(settings)
    assert _due_jobs(settings, tenant_id, rfq_id) == 0


def test_a_buyer_can_prepare_from_an_rfq_past_its_needed_by_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preparing past the date gives a draft required by today, not a refusal (the guardrail's path;
    the Compare screen disables manual preparation after the date)."""
    settings = get_settings()
    tenant_id, user_id, membership_id, rfq_id, response_a, _b = _settled_rfq(monkeypatch)
    with _connect(settings) as conn:
        conn.execute(
            "update rfq set needed_by_date = %s where id = %s",
            (date.today() - timedelta(days=3), rfq_id),
        )
        branch_id = conn.execute(
            "select id from branch where tenant_id = %s limit 1", (tenant_id,)
        ).fetchone()[0]

    result = RfqService(settings).prepare_request(
        bearer_token="unused-token",
        member=_member(tenant_id, user_id, membership_id),
        rfq_id=rfq_id,
        rfq_response_id=response_a,
        branch_id=branch_id,
        required_by_date=date.today(),
        idempotency_key=uuid.uuid4(),
    )
    with _connect(settings) as conn:
        row = conn.execute(
            "select required_by_date from purchase_request where id = %s",
            (result.purchase_request_id,),
        ).fetchone()
    assert row == (date.today(),)


@pytest.mark.parametrize(("event", "queued"), [("bounced", 1), ("delivered", 0)])
def test_a_bounce_re_evaluates_the_rfq_at_once(
    monkeypatch: pytest.MonkeyPatch, event: str, queued: int
) -> None:
    """The last awaited supplier bounced: the guardrail needn't wait for the date (review F2)."""
    from datetime import UTC, datetime

    from procurepilot_api.modules.rfq.delivery import DeliveryEvent, record_delivery_event

    settings = get_settings()
    tenant_id, _u, _m, rfq_id, _a, _b = _settled_rfq(monkeypatch)
    recipient_id = _add_recipient(settings, tenant_id, rfq_id, "sent")

    outcome = record_delivery_event(
        settings,
        DeliveryEvent(
            rfq_recipient_id=recipient_id,
            message_id=f"{recipient_id}@mg.example",
            event=event,
            occurred_at=datetime.now(UTC),
            provider_event_id=f"evt-{uuid.uuid4()}",
        ),
    )
    assert outcome == "recorded"
    assert _due_jobs(settings, tenant_id, rfq_id) == queued
