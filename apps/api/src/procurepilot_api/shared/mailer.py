import os
import uuid
from email.utils import formataddr
from typing import Protocol

import httpx
from pydantic import BaseModel

from procurepilot_api.config import get_settings


class SendResult(BaseModel):
    message_id: str


class Mailer(Protocol):
    """Sends one email.

    `from_address` is the sender; left out, the mail goes from `noreply@` the sending domain,
    which is right for mail nobody should answer. A caller that passes one must pass an address
    on the sending domain: Mailgun does not send from a domain it does not own.

    `variables` are Mailgun custom variables: not shown to the recipient, echoed back in the
    events Mailgun posts for the message (the RFQ delivery webhook reads `rfq_recipient_id`).
    """

    def send(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        headers: dict[str, str] | None = None,
        html: str | None = None,
        from_name: str | None = None,
        from_address: str | None = None,
        variables: dict[str, str] | None = None,
    ) -> SendResult: ...


class FakeMessage(BaseModel):
    to: str
    subject: str
    body: str
    headers: dict[str, str] | None
    message_id: str
    html: str | None = None
    from_name: str | None = None
    from_address: str | None = None
    variables: dict[str, str] | None = None


class FakeMailer:
    sent_messages: list[FakeMessage] = []

    def send(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        headers: dict[str, str] | None = None,
        html: str | None = None,
        from_name: str | None = None,
        from_address: str | None = None,
        variables: dict[str, str] | None = None,
    ) -> SendResult:
        # Deterministic-enough fake Message-ID
        msg_id = f"fake-{uuid.uuid4().hex}@stub.mail"
        self.sent_messages.append(
            FakeMessage(
                to=to,
                subject=subject,
                body=body,
                headers=headers,
                message_id=msg_id,
                html=html,
                from_name=from_name,
                from_address=from_address,
                variables=variables,
            )
        )
        return SendResult(message_id=msg_id)

    @classmethod
    def clear(cls) -> None:
        cls.sent_messages.clear()


class MailgunMailer:
    def __init__(self) -> None:
        settings = get_settings()
        if settings.mailgun_api_key:
            self.api_key = settings.mailgun_api_key.get_secret_value()
        else:
            self.api_key = ""
        self.domain = settings.mailgun_sending_domain or ""
        self.api_url = f"https://api.mailgun.net/v3/{self.domain}/messages"

    def send(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        headers: dict[str, str] | None = None,
        html: str | None = None,
        from_name: str | None = None,
        from_address: str | None = None,
        variables: dict[str, str] | None = None,
    ) -> SendResult:
        if not self.api_key or not self.domain:
            raise RuntimeError("Mailgun credentials not configured")

        data = {
            "from": formataddr(
                (from_name or "ProcurePilot", from_address or f"noreply@{self.domain}"),
                charset="utf-8",
            ),
            "to": [to],
            "subject": subject,
            "text": body,
        }
        if html is not None:
            data["html"] = html

        if headers:
            for k, v in headers.items():
                data[f"h:{k}"] = v
        for k, v in (variables or {}).items():
            data[f"v:{k}"] = v

        response = httpx.post(
            self.api_url,
            auth=("api", self.api_key),
            data=data,
            timeout=10.0,
        )
        response.raise_for_status()

        result_json = response.json()
        return SendResult(message_id=result_json.get("id", str(uuid.uuid4())))


def get_mailer() -> Mailer:
    """Return the configured mailer.

    RFQ_MAILER_MODE=stub (default in tests/CI) -> FakeMailer.
    RFQ_MAILER_MODE=mailgun -> MailgunMailer.
    Mirrors get_intent_provider's own convention exactly.
    """
    mode = os.environ.get("RFQ_MAILER_MODE", "stub")
    if mode == "mailgun":
        return MailgunMailer()
    return FakeMailer()
