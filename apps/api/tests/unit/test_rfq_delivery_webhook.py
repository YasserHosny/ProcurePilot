"""PPS-242: Mailgun's signed delivery events for RFQ emails.

Only «delivered» and a permanent failure («bounced») of an RFQ email (one carrying its recipient's
id as a Mailgun variable) are recorded; a temporary failure is retried by Mailgun and every other
event (opened, clicked, other mail) is ignored. Open tracking is not used.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from procurepilot_api.config import Settings
from procurepilot_api.main import create_app
from procurepilot_api.modules.rfq import delivery
from procurepilot_api.modules.rfq.delivery import DeliveryEvent

_SIGNING_KEY = "test-signing-key"
_URL = "/api/v1/webhooks/mailgun/events"
_RECIPIENT = uuid4()


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> list[DeliveryEvent]:
    monkeypatch.setenv("MAILGUN_SIGNING_KEY", _SIGNING_KEY)
    monkeypatch.setattr(delivery, "get_settings", lambda: Settings())
    events: list[DeliveryEvent] = []

    def record(_settings: Settings, event: DeliveryEvent) -> str:
        events.append(event)
        return "recorded"

    monkeypatch.setattr(delivery, "record_delivery_event", record)
    return events


def _client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _signature(timestamp: str | None = None, token: str = "tok-1") -> dict[str, str]:
    timestamp = timestamp or str(int(time.time()))
    signed = hmac.new(
        _SIGNING_KEY.encode(), f"{timestamp}{token}".encode(), hashlib.sha256
    ).hexdigest()
    return {"timestamp": timestamp, "token": token, "signature": signed}


def _event(**overrides: object) -> dict[str, Any]:
    event: dict[str, Any] = {
        "id": "evt-1",
        "event": "delivered",
        "timestamp": 1765098000.25,
        "message": {"headers": {"message-id": "20261207.abc@mg.example"}},
        "user-variables": {"rfq_recipient_id": str(_RECIPIENT)},
    }
    event.update(overrides)
    return event


def test_a_delivered_event_is_recorded(recorded: list[DeliveryEvent]) -> None:
    response = _client().post(_URL, json={"signature": _signature(), "event-data": _event()})

    assert response.status_code == 200
    assert response.json() == {"status": "recorded"}
    assert recorded == [
        DeliveryEvent(
            rfq_recipient_id=_RECIPIENT,
            message_id="20261207.abc@mg.example",
            event="delivered",
            occurred_at=datetime.fromtimestamp(1765098000.25, tz=UTC),
            provider_event_id="evt-1",
            reason=None,
        )
    ]


def test_a_permanent_failure_is_recorded_as_a_bounce_with_its_reason(
    recorded: list[DeliveryEvent],
) -> None:
    event = _event(
        event="failed",
        severity="permanent",
        reason="bounce",
        **{"delivery-status": {"code": 550, "description": "", "message": "No such mailbox"}},
    )
    response = _client().post(_URL, json={"signature": _signature(), "event-data": event})

    assert response.status_code == 200
    assert [(e.event, e.reason) for e in recorded] == [("bounced", "No such mailbox")]


@pytest.mark.parametrize(
    "overrides",
    [
        {"event": "failed", "severity": "temporary"},
        {"event": "opened"},
        {"event": "clicked"},
        {"message": {"headers": {}}},
        {"id": ""},
        {"user-variables": {}},
        {"user-variables": {"rfq_recipient_id": "not-a-uuid"}},
    ],
)
def test_other_events_are_acknowledged_and_ignored(
    recorded: list[DeliveryEvent], overrides: dict[str, Any]
) -> None:
    response = _client().post(
        _URL, json={"signature": _signature(), "event-data": _event(**overrides)}
    )

    assert response.status_code == 200
    assert response.json() == {"status": "ignored"}
    assert recorded == []


def test_an_event_for_another_email_is_acknowledged_as_ignored(
    monkeypatch: pytest.MonkeyPatch, recorded: list[DeliveryEvent]
) -> None:
    monkeypatch.setattr(delivery, "record_delivery_event", lambda _s, _e: "ignored")

    response = _client().post(_URL, json={"signature": _signature(), "event-data": _event()})

    assert response.json() == {"status": "ignored"}


@pytest.mark.parametrize(
    "signature",
    [
        {**_signature(), "signature": "0" * 64},
        _signature(timestamp=str(int(time.time()) - 3600)),
        {},
    ],
)
def test_an_unsigned_or_stale_event_is_refused(
    recorded: list[DeliveryEvent], signature: dict[str, str]
) -> None:
    response = _client().post(_URL, json={"signature": signature, "event-data": _event()})

    assert response.status_code == 401
    assert recorded == []


def test_a_body_that_is_not_json_is_refused(recorded: list[DeliveryEvent]) -> None:
    response = _client().post(_URL, content=b"not json", headers={"content-type": "text/plain"})

    assert response.status_code == 422
    assert recorded == []
