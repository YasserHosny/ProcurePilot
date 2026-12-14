"""Argument parsing, token, link and status helpers of the platform-invitation CLI (PPS-310)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from procurepilot_api.modules.tenants.invitations import hash_platform_invitation_token
from procurepilot_api.modules.tenants.models import SignupRequest
from procurepilot_api.workers.platform_invitation_cli import (
    MAX_TTL_DAYS,
    build_parser,
    effective_status,
    new_token,
    signup_link,
)


def test_create_takes_an_email_and_leaves_defaults_for_the_caller() -> None:
    args = build_parser().parse_args(["create", "Owner@Example.test"])
    assert (args.command, args.email) == ("create", "Owner@Example.test")
    assert args.days is None
    assert args.replace is False
    assert args.base_url is None
    assert args.created_by is None


def test_create_accepts_days_replace_base_url_and_created_by() -> None:
    args = build_parser().parse_args(
        [
            "create",
            "a@b.test",
            "--days",
            "14",
            "--replace",
            "--base-url",
            "https://app.example.test",
            "--created-by",
            "yasser",
        ]
    )
    assert (args.days, args.replace, args.base_url, args.created_by) == (
        14,
        True,
        "https://app.example.test",
        "yasser",
    )


@pytest.mark.parametrize("days", ["0", "-1", str(MAX_TTL_DAYS + 1), "soon", "1.5"])
def test_days_outside_the_allowed_range_are_refused(days: str) -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["create", "a@b.test", "--days", days])


def test_revoke_takes_an_email() -> None:
    args = build_parser().parse_args(["revoke", "a@b.test"])
    assert (args.command, args.email) == ("revoke", "a@b.test")


def test_list_has_an_all_flag_defaulting_off() -> None:
    assert build_parser().parse_args(["list"]).all is False
    assert build_parser().parse_args(["list", "--all"]).all is True


def test_a_subcommand_and_an_email_are_required() -> None:
    for argv in ([], ["create"], ["revoke"], ["resend", "a@b.test"]):
        with pytest.raises(SystemExit):
            build_parser().parse_args(argv)


def test_tokens_are_unique_and_long_enough_for_sign_up() -> None:
    first, second = new_token(), new_token()
    assert first != second
    request = SignupRequest(
        invitation_token=first,
        email="a@b.test",
        password="correct-horse-battery",
        business_name="Nuvara Group",
        region="EG",
        currency="EGP",
        tax_model="eg_vat",
    )
    assert request.invitation_token == first


def test_only_a_hash_of_the_token_is_what_gets_stored() -> None:
    token = new_token()
    stored = hash_platform_invitation_token(token)
    assert token not in stored
    assert len(stored) == 64


def test_the_link_opens_the_sign_up_page_with_the_token() -> None:
    link = signup_link("https://procurepilot.example.test/", "abc-_123")
    assert link == "https://procurepilot.example.test/onboarding/signup?token=abc-_123"


@pytest.mark.parametrize("base", [None, "", "   "])
def test_no_link_without_a_web_address(base: str | None) -> None:
    assert signup_link(base, "abc") is None


def test_a_pending_invitation_past_its_expiry_reads_as_expired() -> None:
    now = datetime(2026, 12, 14, tzinfo=UTC)
    assert effective_status("pending", now + timedelta(days=1), now=now) == "pending"
    assert effective_status("pending", now, now=now) == "expired"
    assert effective_status("spent", now - timedelta(days=30), now=now) == "spent"
    assert effective_status("revoked", now + timedelta(days=1), now=now) == "revoked"
