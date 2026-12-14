"""PPS-242: the mail provider's delivery events for RFQ emails.

Mailgun posts each event for the sending domain, signed with the account's webhook signing key.
Each RFQ email carries its recipient's id as a Mailgun variable (`rfq_recipient_id`), echoed in
the event. «delivered» and a permanent failure («bounced») are recorded against that recipient
with the event's message id, and count while its current email has that id; everything else is
acknowledged and dropped.
Opens are not tracked (owner decision 2026-12-07): pixels are blocked by some clients and fetched
by others.

Mailgun retries an event until it gets a 200 (or a 406), so an event that is valid but not ours
(other mail, an ignored type) is acknowledged. It never retries a delivery notification, so one
that arrives before the send has committed the message id is stored all the same: it counts once
the send commits.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from procurepilot_api import db
from procurepilot_api.config import Settings, get_settings
from procurepilot_api.errors import UnprocessableEntityError
from procurepilot_api.modules.ingestion.webhook_security import verify_mailgun_signature
from procurepilot_api.shared.rate_limit import limiter

router = APIRouter(tags=["rfq"])


class DeliveryEvent(BaseModel):
    rfq_recipient_id: UUID
    message_id: str
    event: Literal["delivered", "bounced"]
    occurred_at: datetime
    provider_event_id: str
    reason: str | None = None


def _events_limit() -> str:
    return get_settings().rate_limit_mail_events_webhook


def parse_mailgun_event(event_data: dict[str, Any]) -> DeliveryEvent | None:
    """The event to record, or None for one we don't record."""
    name = event_data.get("event")
    if name == "delivered":
        event: Literal["delivered", "bounced"] = "delivered"
    elif name == "failed" and event_data.get("severity") == "permanent":
        event = "bounced"
    else:
        return None

    variables = event_data.get("user-variables")
    try:
        recipient_id = UUID(str((variables or {}).get("rfq_recipient_id") or ""))
    except (AttributeError, ValueError):
        return None  # not an RFQ email

    message = event_data.get("message")
    headers = message.get("headers") if isinstance(message, dict) else None
    message_id = str((headers or {}).get("message-id") or "").strip().strip("<>")
    event_id = str(event_data.get("id") or "").strip()
    timestamp = event_data.get("timestamp")
    if not message_id or not event_id or not isinstance(timestamp, int | float):
        return None

    reason = None
    if event == "bounced":
        status = event_data.get("delivery-status")
        if isinstance(status, dict):
            reason = str(status.get("description") or status.get("message") or "").strip() or None
        reason = reason or (str(event_data.get("reason") or "").strip() or None)

    return DeliveryEvent(
        rfq_recipient_id=recipient_id,
        message_id=message_id,
        event=event,
        occurred_at=datetime.fromtimestamp(timestamp, tz=UTC),
        provider_event_id=event_id,
        reason=reason[:500] if reason else None,
    )


def record_delivery_event(settings: Settings, event: DeliveryEvent) -> str:
    """Record the event: 'recorded', or 'ignored' when no RFQ recipient has its id.

    The webhook has no member, so it runs as service_role, the only role that may call
    record_rfq_delivery_event (migration 20261207100000).
    """
    with db.connect(settings.database_url.get_secret_value()) as conn:
        with conn.cursor() as cur:
            cur.execute("set local role service_role")
            cur.execute(
                "select record_rfq_delivery_event(%s, %s, %s, %s, %s, %s)",
                (
                    event.rfq_recipient_id,
                    event.message_id,
                    event.event,
                    event.occurred_at,
                    event.provider_event_id,
                    event.reason,
                ),
            )
            row = cur.fetchone()
            outcome = str(row[0]) if row else "ignored"
            if outcome == "recorded" and event.event == "bounced":
                # PPS-244: a guardrail waits for every supplier but one whose email bounced, so a
                # bounce can be what it was waiting for: evaluate the RFQ now, not at its date.
                cur.execute(
                    """
                    insert into ingestion_jobs (tenant_id, job_type, payload)
                    select rec.tenant_id, 'guardrail_eval',
                           jsonb_build_object('rfq_id', rec.rfq_id::text)
                    from rfq_recipient rec
                    join rfq r on r.tenant_id = rec.tenant_id and r.id = rec.rfq_id
                    where rec.id = %s and r.status = 'responded'
                      and exists (
                        select 1 from auto_preparation_guardrail g
                        where g.tenant_id = rec.tenant_id and g.enabled
                      )
                    """,
                    (event.rfq_recipient_id,),
                )
        conn.commit()
    return outcome


@router.post("/webhooks/mailgun/events")
@limiter.limit(_events_limit)
async def mailgun_events_webhook(request: Request) -> dict[str, str]:
    """Public: called by Mailgun, not a member. The signature is the security boundary."""
    settings = get_settings()
    try:
        body = json.loads(await request.body())
    except ValueError as exc:
        raise UnprocessableEntityError(details={"reason": "invalid_json"}) from exc
    if not isinstance(body, dict):
        raise UnprocessableEntityError(details={"reason": "invalid_json"})

    signature = body.get("signature")
    signature = signature if isinstance(signature, dict) else {}
    verify_mailgun_signature(
        settings,
        timestamp=str(signature.get("timestamp") or ""),
        token=str(signature.get("token") or ""),
        signature=str(signature.get("signature") or ""),
    )

    event_data = body.get("event-data")
    event = parse_mailgun_event(event_data if isinstance(event_data, dict) else {})
    if event is None:
        return {"status": "ignored"}
    outcome = await run_in_threadpool(record_delivery_event, settings, event)
    return {"status": "recorded" if outcome == "recorded" else "ignored"}
