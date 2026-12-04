"""Spec 026 US1: the link endpoints (PPS-246).

PUT/DELETE /quotations/{id}/rfq-link, GET /rfq/linkable and QuotationDetail.rfq_link, against a real
database. The member comes from a dependency override, as in the other API tests.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg
import pytest
from httpx import ASGITransport, AsyncClient

from integration.catalogue_helpers import delete_committed_workspaces
from integration.fixtures.rfq_link import (
    LinkWorkspace,
    add_member,
    as_table_owner,
    build_link_workspace,
)
from procurepilot_api.deps import CurrentMember, current_member
from procurepilot_api.main import app
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.quotations.review_service import get_quotation_review_service
from procurepilot_api.modules.quotations.schemas import QuotationDetail
from procurepilot_api.modules.quotations.service import get_quotation_service

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is not set; needs a Postgres with the migrations applied",
)

AUTH = {"Authorization": "Bearer test-token"}


@pytest.fixture
def committed() -> Iterator[tuple[LinkWorkspace, LinkWorkspace]]:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            pair = (build_link_workspace(cur, "api"), build_link_workspace(cur, "api-other"))
        conn.commit()
    try:
        yield pair
    finally:
        delete_committed_workspaces([w.tenant_id for w in pair])
        app.dependency_overrides.clear()


def _act_as(w: LinkWorkspace, role: str = "owner") -> None:
    if role == "owner":
        user_id, membership_id = w.owner_user_id, w.owner_membership_id
    else:
        with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
            with conn.cursor() as cur:
                user_id, membership_id = add_member(cur, w, role)
            conn.commit()
    member = CurrentMember(
        membership_id=membership_id,
        tenant_id=w.tenant_id,
        user_id=user_id,
        email=f"{role}@example.test",
        role=MemberRole(role),
    )
    app.dependency_overrides[current_member] = lambda: member


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def test_put_links_and_returns_the_link(
    committed: tuple[LinkWorkspace, LinkWorkspace], client: AsyncClient
) -> None:
    w, _ = committed
    _act_as(w)
    response = await client.put(
        f"/api/v1/quotations/{w.dhahabi_upload_id}/rfq-link",
        json={"rfq_id": str(w.rfq_id)},
        headers={**AUTH, "Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["rfq_id"] == str(w.rfq_id)
    assert body["source"] == "member_link"
    assert body["editable"] is True
    assert body["recipient_added"] is False
    assert isinstance(body["reference_number"], int)


async def test_put_refusals_use_the_error_envelope(
    committed: tuple[LinkWorkspace, LinkWorkspace], client: AsyncClient
) -> None:
    w, other = committed
    _act_as(w)
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            as_table_owner(cur)
            cur.execute("update rfq set status = 'draft' where id = %s", (w.other_rfq_id,))
        conn.commit()
    draft = await client.put(
        f"/api/v1/quotations/{w.dhahabi_upload_id}/rfq-link",
        json={"rfq_id": str(w.other_rfq_id)},
        headers=AUTH,
    )
    assert draft.status_code == 409
    assert draft.json()["details"] == {"reason": "rfq_not_linkable", "status": "draft"}
    assert draft.json()["trace_id"]

    foreign = await client.put(
        f"/api/v1/quotations/{w.dhahabi_upload_id}/rfq-link",
        json={"rfq_id": str(other.rfq_id)},
        headers=AUTH,
    )
    assert foreign.status_code == 404

    extra = await client.put(
        f"/api/v1/quotations/{w.dhahabi_upload_id}/rfq-link",
        json={"rfq_id": str(w.rfq_id), "supplier_id": str(w.dhahabi_id)},
        headers=AUTH,
    )
    assert extra.status_code == 422


@pytest.mark.parametrize("role", ["viewer", "approver"])
async def test_only_owners_and_buyers_can_link_or_list(
    committed: tuple[LinkWorkspace, LinkWorkspace], client: AsyncClient, role: str
) -> None:
    w, _ = committed
    _act_as(w, role)
    put = await client.put(
        f"/api/v1/quotations/{w.dhahabi_upload_id}/rfq-link",
        json={"rfq_id": str(w.rfq_id)},
        headers=AUTH,
    )
    assert put.status_code == 403
    listing = await client.get(f"/api/v1/rfq/linkable?supplier_id={w.dhahabi_id}", headers=AUTH)
    assert listing.status_code == 403


async def test_linkable_lists_and_suggests(
    committed: tuple[LinkWorkspace, LinkWorkspace], client: AsyncClient
) -> None:
    w, other = committed
    _act_as(w)
    await client.put(
        f"/api/v1/quotations/{w.dhahabi_upload_id}/rfq-link",
        json={"rfq_id": str(w.rfq_id)},
        headers=AUTH,
    )
    response = await client.get(f"/api/v1/rfq/linkable?supplier_id={w.dhahabi_id}", headers=AUTH)
    assert response.status_code == 200
    items = {item["rfq_id"]: item for item in response.json()["items"]}
    assert set(items) == {str(w.rfq_id), str(w.other_rfq_id)}
    assert items[str(w.other_rfq_id)]["suggested"] is True
    assert items[str(w.rfq_id)]["supplier_has_reply"] is True
    assert items[str(w.rfq_id)]["item_summary"] == {"first_items": ["أرز بسمتي"], "item_count": 1}

    unknown = await client.get(f"/api/v1/rfq/linkable?supplier_id={other.dhahabi_id}", headers=AUTH)
    assert unknown.status_code == 404


async def test_delete_removes_the_link(
    committed: tuple[LinkWorkspace, LinkWorkspace], client: AsyncClient
) -> None:
    w, _ = committed
    _act_as(w)
    await client.put(
        f"/api/v1/quotations/{w.qassim_upload_id}/rfq-link",
        json={"rfq_id": str(w.rfq_id)},
        headers=AUTH,
    )
    removed = await client.delete(f"/api/v1/quotations/{w.qassim_upload_id}/rfq-link", headers=AUTH)
    assert removed.status_code == 204
    again = await client.delete(f"/api/v1/quotations/{w.qassim_upload_id}/rfq-link", headers=AUTH)
    assert again.status_code == 204
    emailed = await client.delete(
        f"/api/v1/quotations/{w.wafra_email_quote_id}/rfq-link", headers=AUTH
    )
    assert emailed.status_code == 409
    assert emailed.json()["details"] == {"reason": "link_from_email_thread"}


async def test_quotation_detail_carries_its_rfq_link(
    committed: tuple[LinkWorkspace, LinkWorkspace], client: AsyncClient
) -> None:
    w, _ = committed
    _act_as(w)

    class _Detail:
        """The PostgREST read is out of scope here; the router adds the link to whatever it gets."""

        def get_quotation(self, *, bearer_token: str, quotation_id: UUID) -> QuotationDetail:
            return QuotationDetail.model_validate(
                {
                    "id": quotation_id,
                    "document_id": uuid4(),
                    "status": "in_review",
                    "created_at": datetime.now(UTC),
                    "document": {
                        "id": uuid4(),
                        "storage_bucket": "quotation-documents",
                        "storage_path": "x.jpg",
                        "mime_type": "image/jpeg",
                        "source_channel": "upload",
                        "status": "uploaded",
                        "created_at": datetime.now(UTC),
                        "created_by": w.owner_membership_id,
                    },
                    "lines": [],
                    "field_extractions": [],
                }
            )

    app.dependency_overrides[get_quotation_service] = _Detail
    emailed = await client.get(f"/api/v1/quotations/{w.wafra_email_quote_id}", headers=AUTH)
    assert emailed.status_code == 200, emailed.json()
    assert emailed.json()["rfq_link"]["source"] == "email_thread"
    assert emailed.json()["rfq_link"]["editable"] is False
    unlinked = await client.get(f"/api/v1/quotations/{w.dhahabi_upload_id}", headers=AUTH)
    assert unlinked.json()["rfq_link"] is None


async def test_a_replayed_put_returns_its_first_link(
    committed: tuple[LinkWorkspace, LinkWorkspace], client: AsyncClient
) -> None:
    w, _ = committed
    _act_as(w)
    key = str(uuid4())
    url = f"/api/v1/quotations/{w.dhahabi_upload_id}/rfq-link"
    first = await client.put(
        url, json={"rfq_id": str(w.rfq_id)}, headers={**AUTH, "Idempotency-Key": key}
    )
    moved = await client.put(url, json={"rfq_id": str(w.other_rfq_id)}, headers=AUTH)
    assert moved.json()["rfq_id"] == str(w.other_rfq_id)
    replay = await client.put(
        url, json={"rfq_id": str(w.rfq_id)}, headers={**AUTH, "Idempotency-Key": key}
    )
    assert replay.status_code == 200
    assert replay.json()["rfq_id"] == first.json()["rfq_id"] == str(w.rfq_id)
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        current = conn.execute(
            "select rec.rfq_id from rfq_response resp join rfq_recipient rec "
            "on rec.id = resp.rfq_recipient_id where resp.quotation_id = %s",
            (w.dhahabi_upload_id,),
        ).fetchone()[0]
    assert current == w.other_rfq_id


async def test_a_review_save_keeps_the_rfq_link_in_its_answer(
    committed: tuple[LinkWorkspace, LinkWorkspace], client: AsyncClient
) -> None:
    w, _ = committed
    _act_as(w)
    await client.put(
        f"/api/v1/quotations/{w.dhahabi_upload_id}/rfq-link",
        json={"rfq_id": str(w.rfq_id)},
        headers=AUTH,
    )

    class _Review:
        """The PostgREST write is out of scope; the router adds the link to what it returns."""

        def apply_review_patch(self, **_: object) -> QuotationDetail:
            return QuotationDetail.model_validate(
                {
                    "id": w.dhahabi_upload_id,
                    "document_id": uuid4(),
                    "status": "in_review",
                    "created_at": datetime.now(UTC),
                    "document": {
                        "id": uuid4(),
                        "storage_bucket": "quotation-documents",
                        "storage_path": "x.jpg",
                        "mime_type": "image/jpeg",
                        "source_channel": "upload",
                        "status": "uploaded",
                        "created_at": datetime.now(UTC),
                        "created_by": w.owner_membership_id,
                    },
                    "lines": [],
                    "field_extractions": [],
                }
            )

    app.dependency_overrides[get_quotation_review_service] = _Review
    saved = await client.patch(
        f"/api/v1/quotations/{w.dhahabi_upload_id}", json={"reviewer_notes": "ok"}, headers=AUTH
    )
    assert saved.status_code == 200, saved.json()
    assert saved.json()["rfq_link"]["rfq_id"] == str(w.rfq_id)


async def test_a_supplier_added_by_a_link_is_never_emailed_or_reminded(
    committed: tuple[LinkWorkspace, LinkWorkspace], client: AsyncClient
) -> None:
    """Spec 026 US3 (T027): خضار القصيم wasn't sent the RFQ; linking their quote adds them."""
    w, _ = committed
    _act_as(w)
    linked = await client.put(
        f"/api/v1/quotations/{w.qassim_upload_id}/rfq-link",
        json={"rfq_id": str(w.rfq_id)},
        headers=AUTH,
    )
    assert linked.json()["recipient_added"] is True
    detail = (await client.get(f"/api/v1/rfq/{w.rfq_id}", headers=AUTH)).json()
    qassim = next(r for r in detail["recipients"] if r["supplier_id"] == str(w.qassim_id))
    assert qassim["status"] == "manual"
    assert qassim["response_count"] == 1
    assert qassim["can_remind"] is False

    preview = await client.get(
        f"/api/v1/rfq/{w.rfq_id}/recipients/{qassim['id']}/reminder-preview", headers=AUTH
    )
    assert preview.status_code == 200
    assert preview.json()["allowed"] is False

    sent = await client.post(
        f"/api/v1/rfq/{w.rfq_id}/send", headers={**AUTH, "Idempotency-Key": str(uuid4())}
    )
    assert sent.status_code == 422  # nothing to send: a manual recipient is never emailed
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        status, outbound = conn.execute(
            "select status, outbound_message_id from rfq_recipient where id = %s", (qassim["id"],)
        ).fetchone()
    assert (status, outbound) == ("manual", None)
