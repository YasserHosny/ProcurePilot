"""One uncommitted tenant for spec 026 (link an uploaded quotation to its RFQ).

Everything is written in the caller's transaction; the test rolls it back.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import psycopg


@dataclass
class LinkWorkspace:
    tenant_id: UUID
    owner_user_id: UUID
    owner_membership_id: UUID
    rfq_id: UUID
    other_rfq_id: UUID
    # الذهبي and الوفرة were sent the RFQ; خضار القصيم was not.
    dhahabi_id: UUID
    wafra_id: UUID
    qassim_id: UUID
    dhahabi_recipient_id: UUID
    wafra_recipient_id: UUID
    # Uploaded quotes in review, not linked.
    dhahabi_upload_id: UUID
    qassim_upload_id: UUID
    # الوفرة's reply arrived in the RFQ's email thread.
    wafra_email_quote_id: UUID
    wafra_email_response_id: UUID
    branch_id: UUID
    members: dict[str, tuple[UUID, UUID]] = field(default_factory=dict)

    def claims(self, user_id: UUID | None = None, role: str = "owner") -> str:
        return json.dumps(
            {
                "sub": str(user_id or self.owner_user_id),
                "tenant_id": str(self.tenant_id),
                "role": "authenticated",
                "member_role": role,
            }
        )


def act_as(
    cur: psycopg.Cursor, ws: LinkWorkspace, user_id: UUID | None = None, role: str = "owner"
) -> None:
    cur.execute("set local role authenticated")
    cur.execute("select set_config('request.jwt.claims', %s, true)", (ws.claims(user_id, role),))


def as_table_owner(cur: psycopg.Cursor) -> None:
    cur.execute("reset role")
    cur.execute("select set_config('request.jwt.claims', '{}', true)")


def add_member(cur: psycopg.Cursor, ws: LinkWorkspace, role: str) -> tuple[UUID, UUID]:
    user_id, membership_id = uuid4(), uuid4()
    email = f"link-{role}-{user_id.hex[:10]}@example.test"
    as_table_owner(cur)
    cur.execute("insert into auth.users (id,email) values (%s,%s)", (user_id, email))
    cur.execute(
        "insert into membership (id,tenant_id,user_id,email,role,is_active_workspace) "
        "values (%s,%s,%s,%s,%s,true)",
        (membership_id, ws.tenant_id, user_id, email, role),
    )
    ws.members[role] = (user_id, membership_id)
    return user_id, membership_id


def make_quotation(
    cur: psycopg.Cursor, tenant_id: UUID, membership_id: UUID, supplier_id: UUID | None, status: str
) -> UUID:
    document_id, quotation_id = uuid4(), uuid4()
    cur.execute(
        "insert into document (id,tenant_id,storage_bucket,storage_path,mime_type,created_by) "
        "values (%s,%s,'quotation-documents',%s,'image/jpeg',%s)",
        (
            document_id,
            tenant_id,
            f"tenants/{tenant_id}/quotations/{document_id}/q.jpg",
            membership_id,
        ),
    )
    cur.execute(
        "insert into quotation (id,tenant_id,document_id,supplier_id,status) "
        "values (%s,%s,%s,%s,%s)",
        (quotation_id, tenant_id, document_id, supplier_id, status),
    )
    return quotation_id


def make_rfq(
    cur: psycopg.Cursor,
    tenant_id: UUID,
    membership_id: UUID,
    product_id: UUID,
    status: str = "sent",
) -> UUID:
    rfq_id = uuid4()
    cur.execute(
        "insert into rfq (id,tenant_id,created_by_membership_id,status,needed_by_date,"
        "idempotency_key,cancelled_at) values (%s,%s,%s,%s,current_date + 7,%s,"
        "case when %s = 'cancelled' then now() end)",
        (rfq_id, tenant_id, membership_id, status, uuid4(), status),
    )
    cur.execute(
        "insert into rfq_line (tenant_id,rfq_id,workspace_product_id,quantity) "
        "values (%s,%s,%s,10)",
        (tenant_id, rfq_id, product_id),
    )
    return rfq_id


def make_recipient(
    cur: psycopg.Cursor, tenant_id: UUID, rfq_id: UUID, supplier_id: UUID, status: str = "sent"
) -> UUID:
    recipient_id = uuid4()
    sent = status == "sent"
    cur.execute(
        "insert into rfq_recipient "
        "(id,tenant_id,rfq_id,supplier_id,status,outbound_message_id,sent_at) "
        "values (%s,%s,%s,%s,%s,%s,case when %s then now() - interval '2 days' end)",
        (
            recipient_id,
            tenant_id,
            rfq_id,
            supplier_id,
            status,
            f"msg-{recipient_id.hex[:10]}@example.test" if sent else None,
            sent,
        ),
    )
    return recipient_id


def build_link_workspace(cur: psycopg.Cursor, label: str = "link") -> LinkWorkspace:
    as_table_owner(cur)
    tenant_id, user_id, membership_id, invitation_id = uuid4(), uuid4(), uuid4(), uuid4()
    email = f"{label}-owner-{user_id.hex[:10]}@example.test"
    cur.execute(
        "insert into supported_region (code,label_en,label_ar) "
        "values ('SA','Saudi Arabia','السعودية') "
        "on conflict do nothing"
    )
    cur.execute(
        "insert into supported_currency (code,label_en,label_ar) "
        "values ('SAR','Saudi riyal','ريال') "
        "on conflict do nothing"
    )
    cur.execute(
        "insert into supported_tax_model (code,label_en,label_ar,region_code) "
        "values ('sa_vat','KSA VAT','ض','SA') on conflict do nothing"
    )
    cur.execute(
        "insert into supported_base_unit (code,label_en,label_ar,dimension,is_enabled) "
        "values ('kilogram','Kilogram','كغ','mass',true) on conflict do nothing"
    )
    cur.execute("insert into auth.users (id,email) values (%s,%s)", (user_id, email))
    cur.execute(
        "insert into platform_invitation (id,email,token_hash,expires_at) "
        "values (%s,%s,%s, now() + interval '7 days')",
        (invitation_id, email, f"hash-{label}-{invitation_id}"),
    )
    cur.execute(
        "insert into tenant (id,name,slug,region,currency,tax_model,platform_invitation_id) "
        "values (%s,%s,%s,'SA','SAR','sa_vat',%s)",
        (tenant_id, f"{label} restaurants", f"{label}-{tenant_id.hex[:8]}", invitation_id),
    )
    cur.execute(
        "insert into membership (id,tenant_id,user_id,email,role,is_active_workspace) "
        "values (%s,%s,%s,%s,'owner',true)",
        (membership_id, tenant_id, user_id, email),
    )
    suppliers = []
    for name in ("الذهبي للتموين", "الوفرة للمواد الغذائية", "خضار القصيم الطازجة"):
        supplier_id = uuid4()
        cur.execute(
            "insert into supplier (id,tenant_id,name,contact_email) values (%s,%s,%s,%s)",
            (supplier_id, tenant_id, name, f"s-{supplier_id.hex[:8]}@example.test"),
        )
        suppliers.append(supplier_id)
    dhahabi, wafra, qassim = suppliers
    canonical_id, product_id = uuid4(), uuid4()
    cur.execute(
        "insert into canonical_product (id,name,base_unit) values (%s,'أرز بسمتي','kilogram')",
        (canonical_id,),
    )
    cur.execute(
        "insert into workspace_product (id,tenant_id,canonical_product_id,tenant_name) "
        "values (%s,%s,%s,'أرز بسمتي')",
        (product_id, tenant_id, canonical_id),
    )
    rfq_id = make_rfq(cur, tenant_id, membership_id, product_id)
    other_rfq_id = make_rfq(cur, tenant_id, membership_id, product_id)
    dhahabi_recipient = make_recipient(cur, tenant_id, rfq_id, dhahabi)
    wafra_recipient = make_recipient(cur, tenant_id, rfq_id, wafra)
    make_recipient(cur, tenant_id, other_rfq_id, dhahabi)
    dhahabi_upload = make_quotation(cur, tenant_id, membership_id, dhahabi, "in_review")
    qassim_upload = make_quotation(cur, tenant_id, membership_id, qassim, "in_review")
    wafra_email_quote = make_quotation(cur, tenant_id, membership_id, wafra, "in_review")
    wafra_response = uuid4()
    cur.execute(
        "insert into rfq_response (id,tenant_id,rfq_recipient_id,quotation_id) "
        "values (%s,%s,%s,%s)",
        (wafra_response, tenant_id, wafra_recipient, wafra_email_quote),
    )
    cur.execute("update rfq set status = 'responded' where id = %s", (rfq_id,))
    branch_id = uuid4()
    cur.execute(
        "insert into branch (id,tenant_id,name) values (%s,%s,'فرع العليا')", (branch_id, tenant_id)
    )
    return LinkWorkspace(
        tenant_id=tenant_id,
        owner_user_id=user_id,
        owner_membership_id=membership_id,
        rfq_id=rfq_id,
        other_rfq_id=other_rfq_id,
        dhahabi_id=dhahabi,
        wafra_id=wafra,
        qassim_id=qassim,
        dhahabi_recipient_id=dhahabi_recipient,
        wafra_recipient_id=wafra_recipient,
        dhahabi_upload_id=dhahabi_upload,
        qassim_upload_id=qassim_upload,
        wafra_email_quote_id=wafra_email_quote,
        wafra_email_response_id=wafra_response,
        branch_id=branch_id,
    )
