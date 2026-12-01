"""Which address an RFQ email goes out from.

The workspace's inbound address is the sender only when Mailgun can send from it, that is when its
domain is the sending domain. Otherwise the caller keeps the default `noreply@` sender.
"""

import pytest

from procurepilot_api.modules.rfq.service import _workspace_sender

SENDING_DOMAIN = "mail.example.test"


def test_inbound_address_on_the_sending_domain_is_the_sender() -> None:
    assert _workspace_sender(f"sanad@{SENDING_DOMAIN}", SENDING_DOMAIN) == f"sanad@{SENDING_DOMAIN}"


def test_domain_comparison_ignores_case_and_surrounding_space() -> None:
    assert (
        _workspace_sender("sanad@Mail.Example.TEST", f" {SENDING_DOMAIN} ")
        == "sanad@Mail.Example.TEST"
    )


@pytest.mark.parametrize(
    ("reply_to", "sending_domain"),
    [
        ("sanad@ingest.example.test", SENDING_DOMAIN),  # inbound domain is not the sending domain
        (f"sanad@sub.{SENDING_DOMAIN}", SENDING_DOMAIN),  # a subdomain is a different domain
        (f"sanad@{SENDING_DOMAIN}", None),  # no sending domain configured
        (f"sanad@{SENDING_DOMAIN}", ""),
        (None, SENDING_DOMAIN),  # ingestion disabled: no inbound address to send from
    ],
)
def test_otherwise_the_default_sender_is_kept(
    reply_to: str | None, sending_domain: str | None
) -> None:
    assert _workspace_sender(reply_to, sending_domain) is None
