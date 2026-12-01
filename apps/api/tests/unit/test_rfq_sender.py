"""Which address an RFQ email goes out from.

The workspace's inbound address is the sender only when it is the address the API minted for this
workspace (`{slug}@INGESTION_EMAIL_DOMAIN`) and Mailgun can send from it, that is when the inbound
domain is the sending domain. Otherwise the caller keeps the default `noreply@` sender.
"""

import pytest

from procurepilot_api.modules.rfq.service import _workspace_sender

DOMAIN = "mail.example.test"
OWN = f"sanad@{DOMAIN}"


def _sender(
    reply_to: str | None,
    *,
    tenant_slug: str = "sanad",
    ingestion_domain: str = DOMAIN,
    sending_domain: str | None = DOMAIN,
) -> str | None:
    return _workspace_sender(
        reply_to,
        tenant_slug=tenant_slug,
        ingestion_domain=ingestion_domain,
        sending_domain=sending_domain,
    )


def test_own_inbound_address_on_the_sending_domain_is_the_sender() -> None:
    assert _sender(OWN) == OWN


def test_domain_comparison_ignores_case_and_surrounding_space() -> None:
    assert _sender(OWN, sending_domain=f" {DOMAIN.upper()} ") == OWN


@pytest.mark.parametrize(
    "stored",
    [
        f"rewaq@{DOMAIN}",  # another workspace's address
        f"SANAD@{DOMAIN}",  # a case variant, which inbound lookup treats as the same mailbox
        f"noreply@{DOMAIN}",  # any other identity on the shared domain
        f"sanad@sub.{DOMAIN}",
    ],
)
def test_a_stored_address_the_api_did_not_mint_is_never_the_sender(stored: str) -> None:
    # `tenant_email_config.forwarding_address` is writable by a workspace owner through the Data
    # API, so the stored value alone must not choose the sender identity.
    assert _sender(stored) is None


def test_inbound_domain_other_than_the_sending_domain_keeps_the_default() -> None:
    assert _sender("sanad@ingest.example.test", ingestion_domain="ingest.example.test") is None


@pytest.mark.parametrize("sending_domain", [None, ""])
def test_no_sending_domain_keeps_the_default(sending_domain: str | None) -> None:
    assert _sender(OWN, sending_domain=sending_domain) is None


def test_ingestion_disabled_keeps_the_default() -> None:
    # The callers pass no inbound address when ingestion is disabled.
    assert _sender(None) is None
