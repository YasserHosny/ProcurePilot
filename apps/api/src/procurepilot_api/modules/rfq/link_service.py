"""Link a quotation to the RFQ it answers (spec 026, PPS-246).

The writes go through the SECURITY DEFINER functions link_quotation_to_rfq and
unlink_quotation_from_rfq (migration 20261203100000), called as the member. They do the reply, the
recipient and the RFQ status under the RFQ's preparation lock; this service maps their errors to
the API's, records the audit events in the same transaction, and re-queues the guardrail for an
RFQ a link left.
"""

import json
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
from procurepilot_api.modules.ingestion.guardrail_jobs import enqueue_guardrail_evaluation_for_rfq
from procurepilot_api.modules.rfq.schemas import LinkableRfq, RfqLink
from procurepilot_api.modules.rfq.service import _EFFECTIVE_STATUS_SQL, _authenticated_db

_AUDIT_SQL = "select record_audit_event(%s, 'success'::audit_outcome, %s, %s, %s, %s::jsonb, null)"

_EDITABLE_QUOTATION_STATUSES = ("pending", "extracting", "extracted", "in_review")

_CONFLICTS = {"rfq_not_linkable", "quotation_not_editable", "link_from_email_thread", "link_in_use"}

_LINK_SQL = """
select rec.rfq_id, r.reference_number, resp.source, q.status::text as quotation_status,
       (select max(sent.sent_at) from rfq_recipient sent
        where sent.tenant_id = r.tenant_id and sent.rfq_id = r.id) as sent_at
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


def _audit(cur: psycopg.Cursor, member: CurrentMember, action: str, target: dict) -> None:
    cur.execute(
        _AUDIT_SQL,
        (action, member.tenant_id, member.membership_id, member.email, json.dumps(target)),
    )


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
        editable=row["source"] == "member_link"
        and row["quotation_status"] in _EDITABLE_QUOTATION_STATUSES,
    )


class RfqLinkService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def link(self, *, member: CurrentMember, quotation_id: uuid.UUID, rfq_id: uuid.UUID) -> RfqLink:
        """Link the quotation to the RFQ, or move its member link there. Relinking is a no-op."""
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                result = _call(
                    cur, "select link_quotation_to_rfq(%s, %s) as result", (quotation_id, rfq_id)
                )
                assert result is not None
                if result["changed"]:
                    cur.execute("select supplier_id from quotation where id = %s", (quotation_id,))
                    supplier_id = cur.fetchone()["supplier_id"]
                    target = {
                        "rfq_id": str(rfq_id),
                        "rfq_recipient_id": result["rfq_recipient_id"],
                        "quotation_id": str(quotation_id),
                        "supplier_id": str(supplier_id),
                    }
                    if result["recipient_added"]:
                        _audit(cur, member, "rfq.recipient_added_manually", target)
                    if result["moved_from_rfq_id"]:
                        target["from_rfq_id"] = result["moved_from_rfq_id"]
                    _audit(cur, member, "rfq.response_linked", target)
                link = _read_link(cur, quotation_id)
                conn.commit()
        assert link is not None
        if result["changed"] and result["moved_from_rfq_id"]:
            enqueue_guardrail_evaluation_for_rfq(
                self.settings,
                tenant_id=member.tenant_id,
                rfq_id=uuid.UUID(result["moved_from_rfq_id"]),
            )
        return link.model_copy(update={"recipient_added": bool(result["recipient_added"])})

    def unlink(self, *, member: CurrentMember, quotation_id: uuid.UUID) -> None:
        """Remove the quotation's member link. A quotation with no link is left as it is."""
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                result = _call(
                    cur, "select unlink_quotation_from_rfq(%s) as result", (quotation_id,)
                )
                if result is not None:
                    _audit(
                        cur,
                        member,
                        "rfq.response_unlinked",
                        {
                            "rfq_id": result["rfq_id"],
                            "rfq_recipient_id": result["rfq_recipient_id"],
                            "quotation_id": str(quotation_id),
                            "recipient_removed": result["recipient_removed"],
                        },
                    )
                conn.commit()
        if result is not None:
            # A pending reply is gone: the RFQ it left may now satisfy a guardrail.
            enqueue_guardrail_evaluation_for_rfq(
                self.settings, tenant_id=member.tenant_id, rfq_id=uuid.UUID(result["rfq_id"])
            )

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
