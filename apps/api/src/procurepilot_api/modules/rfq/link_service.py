"""Link a quotation to the RFQ it answers (spec 026, PPS-246, ADR-028).

The writes go through the SECURITY DEFINER functions link_quotation_to_rfq and
unlink_quotation_from_rfq (migration 20261203100000), called as the member. They do the reply, the
recipient, the RFQ status, the audit events and the guardrail re-evaluation job in one transaction,
under the quotation's and the RFQ's locks; this service maps their refusals to the API's errors and
reads the link back.
"""

import uuid

import psycopg
from psycopg.rows import dict_row

from procurepilot_api.config import Settings
from procurepilot_api.deps import CurrentMember
from procurepilot_api.errors import (
    AppError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableEntityError,
)
from procurepilot_api.modules.rfq.schemas import LinkableRfq, RfqLink
from procurepilot_api.modules.rfq.service import _EFFECTIVE_STATUS_SQL, _authenticated_db

_EDITABLE_QUOTATION_STATUSES = ("pending", "extracting", "extracted", "in_review")

_CONFLICTS = {
    "rfq_not_linkable",
    "quotation_not_editable",
    "link_from_email_thread",
    "link_in_use",
    "idempotency_key_reused",
}

_LINK_SQL = """
select rec.rfq_id, r.reference_number, resp.source, q.status::text as quotation_status,
       (select max(sent.sent_at) from rfq_recipient sent
        where sent.tenant_id = r.tenant_id and sent.rfq_id = r.id) as sent_at,
       (current_membership_role() = 'owner'
        or (current_membership_role() = 'buyer'
            and r.created_by_membership_id = current_membership_id())) as can_act
from rfq_response resp
join rfq_recipient rec on rec.tenant_id = resp.tenant_id and rec.id = resp.rfq_recipient_id
join rfq r on r.tenant_id = rec.tenant_id and r.id = rec.rfq_id
join quotation q on q.tenant_id = resp.tenant_id and q.id = resp.quotation_id
where resp.quotation_id = %s
"""

_LINKABLE_SQL = f"""
select r.id as rfq_id, r.reference_number, r.needed_by_date,
       {_EFFECTIVE_STATUS_SQL} as effective_status,
       (select max(sent.sent_at) from rfq_recipient sent
        where sent.tenant_id = r.tenant_id and sent.rfq_id = r.id) as sent_at,
       rec.id is not null as supplier_is_recipient,
       exists (select 1 from rfq_response resp
               where resp.tenant_id = r.tenant_id and resp.rfq_recipient_id = rec.id)
         as supplier_has_reply,
       array(select coalesce(wp.tenant_name, cp.name)
             from rfq_line l
             join workspace_product wp
               on wp.tenant_id = l.tenant_id and wp.id = l.workspace_product_id
             left join canonical_product cp on cp.id = wp.canonical_product_id
             where l.tenant_id = r.tenant_id and l.rfq_id = r.id
             order by l.position, l.created_at, l.id
             limit 3) as first_items,
       (select count(*) from rfq_line l where l.tenant_id = r.tenant_id and l.rfq_id = r.id)
         as item_count
from rfq r
left join rfq_recipient rec
  on rec.tenant_id = r.tenant_id and rec.rfq_id = r.id and rec.supplier_id = %s
where r.status in ('sent', 'responded')
  and current_membership_role() in ('owner', 'buyer')
  and (current_membership_role() = 'owner'
       or r.created_by_membership_id = current_membership_id())
order by sent_at desc nulls last, r.reference_number desc
"""


def _app_error(exc: psycopg.Error) -> AppError | None:
    """The definer functions' refusals as API errors; anything else stays a database error."""
    message = exc.diag.message_primary or ""
    if isinstance(exc, psycopg.errors.InsufficientPrivilege) and message == "not_authorized":
        return PermissionDeniedError(details={"reason": "not_authorized"})
    if isinstance(exc, psycopg.errors.NoDataFound) and message.endswith("_not_found"):
        return NotFoundError(details={"resource": message.removesuffix("_not_found")})
    if isinstance(exc, psycopg.errors.RaiseException):
        if message == "rfq_not_linkable":
            return ConflictError(details={"reason": message, "status": exc.diag.message_detail})
        if message in _CONFLICTS:
            return ConflictError(details={"reason": message})
        if message == "supplier_required":
            return UnprocessableEntityError(details={"reason": message})
    return None


def _call(cur: psycopg.Cursor, query: str, args: tuple) -> dict | None:
    try:
        cur.execute(query, args)
    except psycopg.Error as exc:
        mapped = _app_error(exc)
        if mapped is None:
            raise
        raise mapped from exc
    row = cur.fetchone()
    return row["result"] if row else None


def _read_link(cur: psycopg.Cursor, quotation_id: uuid.UUID) -> RfqLink | None:
    cur.execute(_LINK_SQL, (quotation_id,))
    row = cur.fetchone()
    if row is None:
        return None
    return RfqLink(
        rfq_id=row["rfq_id"],
        reference_number=row["reference_number"],
        sent_at=row["sent_at"],
        source=row["source"],
        # The same rules as unlink: a member link, on a quote in review, for a member who may act
        # on the RFQ (owner, or the buyer who created it).
        editable=row["source"] == "member_link"
        and row["quotation_status"] in _EDITABLE_QUOTATION_STATUSES
        and bool(row["can_act"]),
    )


def _link_to(cur: psycopg.Cursor, quotation_id: uuid.UUID, rfq_id: uuid.UUID) -> RfqLink:
    """The member link a call made to `rfq_id`: what a replay returns even after a later move."""
    cur.execute(
        """
        select r.reference_number, q.status::text as quotation_status,
               (select max(sent.sent_at) from rfq_recipient sent
                where sent.tenant_id = r.tenant_id and sent.rfq_id = r.id) as sent_at
        from rfq r, quotation q
        where r.id = %s and q.id = %s
        """,
        (rfq_id, quotation_id),
    )
    row = cur.fetchone()
    assert row is not None
    return RfqLink(
        rfq_id=rfq_id,
        reference_number=row["reference_number"],
        sent_at=row["sent_at"],
        source="member_link",
        editable=row["quotation_status"] in _EDITABLE_QUOTATION_STATUSES,
    )


class RfqLinkService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def link(
        self,
        *,
        member: CurrentMember,
        quotation_id: uuid.UUID,
        rfq_id: uuid.UUID,
        idempotency_key: uuid.UUID | None = None,
    ) -> RfqLink:
        """Link the quotation to the RFQ, or move its member link there. Relinking is a no-op.

        A replayed key returns the RFQ its first call linked, without changing anything.
        """
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                result = _call(
                    cur,
                    "select link_quotation_to_rfq(%s, %s, %s) as result",
                    (quotation_id, rfq_id, idempotency_key),
                )
                assert result is not None
                link = _link_to(cur, quotation_id, uuid.UUID(result["rfq_id"]))
                conn.commit()
        return link.model_copy(update={"recipient_added": bool(result["recipient_added"])})

    def unlink(
        self,
        *,
        member: CurrentMember,
        quotation_id: uuid.UUID,
        idempotency_key: uuid.UUID | None = None,
    ) -> None:
        """Remove the quotation's member link. A quotation with no link is left as it is."""
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                _call(
                    cur,
                    "select unlink_quotation_from_rfq(%s, %s) as result",
                    (quotation_id, idempotency_key),
                )
                conn.commit()

    def quotation_link(self, *, member: CurrentMember, quotation_id: uuid.UUID) -> RfqLink | None:
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                return _read_link(cur, quotation_id)

    def linkable(self, *, member: CurrentMember, supplier_id: uuid.UUID) -> list[LinkableRfq]:
        """RFQs a quote from this supplier can be linked to, for the caller (owner, or creator)."""
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("select 1 from supplier where id = %s", (supplier_id,))
                if cur.fetchone() is None:
                    raise NotFoundError(details={"resource": "supplier"})
                cur.execute(_LINKABLE_SQL, (supplier_id,))
                rows = cur.fetchall()
        items = [
            LinkableRfq(
                rfq_id=row["rfq_id"],
                reference_number=row["reference_number"],
                sent_at=row["sent_at"],
                needed_by_date=row["needed_by_date"],
                effective_status=row["effective_status"],
                item_summary={"first_items": row["first_items"], "item_count": row["item_count"]},
                supplier_is_recipient=row["supplier_is_recipient"],
                supplier_has_reply=row["supplier_has_reply"],
            )
            for row in rows
        ]
        awaiting = [
            item for item in items if item.supplier_is_recipient and not item.supplier_has_reply
        ]
        if len(awaiting) == 1:
            awaiting[0].suggested = True
        return items


def get_rfq_link_service() -> RfqLinkService:
    from procurepilot_api.config import get_settings

    return RfqLinkService(get_settings())
