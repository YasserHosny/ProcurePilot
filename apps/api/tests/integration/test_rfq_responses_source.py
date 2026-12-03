"""Spec 026 US2 (T024): RFQ Responses say how each reply arrived (PPS-246).

An emailed reply reads `email_thread`; a linked upload reads `member_link` and names the member who
linked it (their display name, else the part of their email before the @, never the address).
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import psycopg
import pytest

from integration.catalogue_helpers import delete_committed_workspaces
from integration.fixtures.rfq_link import LinkWorkspace, as_table_owner, build_link_workspace
from procurepilot_api.config import get_settings
from procurepilot_api.deps import CurrentMember
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.rfq.link_service import RfqLinkService
from procurepilot_api.modules.rfq.service import RfqService

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is not set; needs a Postgres with the migrations applied",
)


@pytest.fixture
def committed() -> Iterator[LinkWorkspace]:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            workspace = build_link_workspace(cur, "responses-source")
        conn.commit()
    try:
        yield workspace
    finally:
        delete_committed_workspaces([workspace.tenant_id])


def _owner(w: LinkWorkspace) -> CurrentMember:
    return CurrentMember(
        membership_id=w.owner_membership_id,
        tenant_id=w.tenant_id,
        user_id=w.owner_user_id,
        email="owner@example.test",
        role=MemberRole.owner,
    )


def _sources(w: LinkWorkspace) -> dict[str, tuple[str, str | None]]:
    listed = RfqService(get_settings()).list_responses(member=_owner(w), rfq_id=w.rfq_id)
    return {str(item.quotation_id): (item.source, item.linked_by_name) for item in listed.items}


def test_each_reply_says_how_it_arrived(committed: LinkWorkspace) -> None:
    w = committed
    RfqLinkService(get_settings()).link(
        member=_owner(w), quotation_id=w.dhahabi_upload_id, rfq_id=w.rfq_id
    )
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            as_table_owner(cur)
            cur.execute("select email from membership where id = %s", (w.owner_membership_id,))
            local_part = cur.fetchone()[0].split("@")[0]
    assert _sources(w) == {
        str(w.wafra_email_quote_id): ("email_thread", None),
        str(w.dhahabi_upload_id): ("member_link", local_part),
    }


def test_a_linked_reply_names_the_member_by_their_display_name(committed: LinkWorkspace) -> None:
    w = committed
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            as_table_owner(cur)
            cur.execute(
                "update membership set display_name = 'سارة العتيبي' where id = %s",
                (w.owner_membership_id,),
            )
        conn.commit()
    RfqLinkService(get_settings()).link(
        member=_owner(w), quotation_id=w.dhahabi_upload_id, rfq_id=w.rfq_id
    )
    assert _sources(w)[str(w.dhahabi_upload_id)] == ("member_link", "سارة العتيبي")
