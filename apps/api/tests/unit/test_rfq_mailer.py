from collections.abc import Iterator
from email.utils import parseaddr

import httpx
import pytest

from procurepilot_api.config import get_settings
from procurepilot_api.shared import mailer as mailer_module
from procurepilot_api.shared.mailer import FakeMailer, MailgunMailer

SENDING_DOMAIN = "mail.example.test"


def test_fake_mailer_returns_message_id() -> None:
    mailer = FakeMailer()
    result = mailer.send(
        to="supplier@example.com",
        subject="RFQ 123",
        body="Please quote.",
        headers={"In-Reply-To": "foo"},
    )
    assert result.message_id is not None
    assert result.message_id.startswith("fake-")


def test_fake_mailer_records_the_sender_address() -> None:
    FakeMailer.clear()
    mailer = FakeMailer()
    mailer.send(to="a@example.com", subject="s", body="b")
    mailer.send(to="a@example.com", subject="s", body="b", from_address=f"sanad@{SENDING_DOMAIN}")
    assert [m.from_address for m in FakeMailer.sent_messages] == [
        None,
        f"sanad@{SENDING_DOMAIN}",
    ]
    FakeMailer.clear()


@pytest.fixture
def posted(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, object]]:
    """A configured MailgunMailer whose HTTP call is captured instead of sent."""
    monkeypatch.setenv("MAILGUN_API_KEY", "not-a-real-key")
    monkeypatch.setenv("MAILGUN_SENDING_DOMAIN", SENDING_DOMAIN)
    get_settings.cache_clear()
    captured: dict[str, object] = {}

    def fake_post(url: str, **kwargs: object) -> httpx.Response:
        captured.update(kwargs["data"])  # type: ignore[call-overload]
        return httpx.Response(
            200, json={"id": f"<1@{SENDING_DOMAIN}>"}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(mailer_module.httpx, "post", fake_post)
    yield captured
    get_settings.cache_clear()


def test_mailgun_mailer_defaults_to_the_noreply_sender(posted: dict[str, object]) -> None:
    MailgunMailer().send(to="supplier@example.com", subject="s", body="b")
    assert parseaddr(str(posted["from"])) == ("ProcurePilot", f"noreply@{SENDING_DOMAIN}")


def test_mailgun_mailer_sends_from_the_address_the_caller_passes(
    posted: dict[str, object],
) -> None:
    MailgunMailer().send(
        to="supplier@example.com",
        subject="s",
        body="b",
        from_name="Sanad Restaurants",
        from_address=f"sanad@{SENDING_DOMAIN}",
    )
    assert parseaddr(str(posted["from"])) == ("Sanad Restaurants", f"sanad@{SENDING_DOMAIN}")


def test_mailgun_mailer_sends_variables_that_mailgun_echoes_in_events(
    posted: dict[str, object],
) -> None:
    MailgunMailer().send(
        to="supplier@example.com", subject="s", body="b", variables={"rfq_recipient_id": "r-1"}
    )
    assert posted["v:rfq_recipient_id"] == "r-1"


def test_fake_mailer_records_the_variables() -> None:
    FakeMailer.clear()
    FakeMailer().send(to="a@example.com", subject="s", body="b", variables={"k": "v"})
    assert FakeMailer.sent_messages[0].variables == {"k": "v"}
    FakeMailer.clear()
