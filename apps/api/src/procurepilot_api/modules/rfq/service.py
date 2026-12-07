import base64
import json
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import httpx
import psycopg
from psycopg.rows import dict_row

from procurepilot_api import db
from procurepilot_api.config import Settings
from procurepilot_api.deps import CurrentMember
from procurepilot_api.errors import (  # noqa: E501
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ReminderDeliveryFailedError,
    ServiceUnavailableError,
    UnprocessableEntityError,
)
from procurepilot_api.modules.requests.schemas import (
    PurchaseRequestCreate,
    PurchaseRequestLineInput,
)
from procurepilot_api.modules.requests.service import RequestsService
from procurepilot_api.modules.requests.valuation import estimate_from_source_response
from procurepilot_api.modules.rfq.email import (
    RenderedRfqEmail,
    RfqEmailLine,
    render_reminder_email,
    render_rfq_email,
)
from procurepilot_api.modules.rfq.guardrail_evaluation import compute_guardrail_evaluation
from procurepilot_api.modules.rfq.guardrails import explain_guardrail_evaluations
from procurepilot_api.modules.rfq.schemas import (
    AutoPreparationGuardrail,
    GuardrailCreateInput,
    GuardrailUpdateInput,
    Rfq,
    RfqDetail,
    RfqGuardrailEvaluation,
    RfqLine,
    RfqList,
    RfqPrepareRequestResponse,
    RfqProductLandedCost,
    RfqRecipient,
    RfqReminderPreview,
    RfqResponseComparison,
    RfqResponseComparisonList,
    RfqSummary,
)
from procurepilot_api.shared.i18n import t
from procurepilot_api.shared.mailer import get_mailer

logger = logging.getLogger(__name__)

# Read-time expiry only: stored lifecycle states are never rewritten by a read.
_EFFECTIVE_STATUS_SQL = (
    "case when r.status = 'sent' and r.needed_by_date < current_date "
    "then 'expired' else r.status end"
)

# PPS-249: a converted RFQ stays converted (ADR-023); this says every request it became, for a
# split the whole group, has since been withdrawn. NULL when the caller can see none of them: a
# buyer scoped to another branch reads the RFQ but not its request, so can't be told either way.
# Visibility is all or nothing, since every request of a split shares one branch and requester.
_REQUEST_WITHDRAWN_SQL = """(
    CASE WHEN r.status <> 'converted' THEN false ELSE (
        SELECT CASE WHEN count(*) = 0 THEN NULL ELSE bool_and(pr.status = 'withdrawn') END
        FROM purchase_request pr
        JOIN rfq_response resp ON resp.id = pr.source_rfq_response_id
        JOIN rfq_recipient rec ON rec.id = resp.rfq_recipient_id
        WHERE rec.tenant_id = r.tenant_id AND rec.rfq_id = r.id
    ) END
)"""

# PPS-242: a recipient's delivery status, the latest event for its current email with a bounce
# before a delivery. Shared by RFQ Details and the reminder response, so a reminder keeps it.
_RECIPIENT_DELIVERY_COLUMNS = (
    "delivery.event as delivery_status, delivery.occurred_at as delivery_status_at"
)
_RECIPIENT_DELIVERY_JOIN = """
    left join lateral (
      select e.event, e.occurred_at
      from rfq_recipient_delivery_event e
      where e.tenant_id = r.tenant_id
        and e.rfq_recipient_id = r.id
        and e.message_id = btrim(r.outbound_message_id, '<> ')
      order by e.event = 'bounced' desc, e.occurred_at desc
      limit 1
    ) delivery on true
"""

_LIST_SORT_SQL = {
    "created_desc": "r.created_at DESC, r.id DESC",
    "created_asc": "r.created_at ASC, r.id ASC",
    "needed_asc": "r.needed_by_date ASC, r.id ASC",
    "needed_desc": "r.needed_by_date DESC, r.id DESC",
    "reference_desc": "r.reference_number DESC, r.id DESC",
    "reference_asc": "r.reference_number ASC, r.id ASC",
}


@contextmanager
def _authenticated_db(settings: Settings, member: CurrentMember) -> Iterator[psycopg.Connection]:
    try:
        with db.connect(settings.database_url.get_secret_value()) as conn:
            with conn.cursor() as cur:
                claims = {
                    "sub": str(member.user_id),
                    "tenant_id": str(member.tenant_id),
                    "role": "authenticated",
                    "member_role": member.role.value,
                }
                cur.execute("set local role authenticated")
                cur.execute(
                    "select set_config('request.jwt.claims', %s, true)",
                    (json.dumps(claims),),
                )
            yield conn
    except psycopg.Error as exc:
        raise ServiceUnavailableError(details={"dependency": "database"}) from exc


def _validate_needed_by(needed_by_date: date) -> None:
    """A supplier email must never ask for a date that has passed. Callers run this after their
    idempotent replay lookup: a retry of a save that committed yesterday must get its RFQ back."""
    if needed_by_date < date.today():
        raise UnprocessableEntityError(
            details={"reason": "needed_by_in_past", "field": "needed_by_date"}
        )


def _validate_rfq_lines(lines_data: list) -> None:
    """A supplier email must never ask for one product twice."""
    seen: set[uuid.UUID] = set()
    for line in lines_data:
        if line.workspace_product_id in seen:
            raise UnprocessableEntityError(
                details={
                    "reason": "duplicate_product",
                    "workspace_product_id": str(line.workspace_product_id),
                }
            )
        seen.add(line.workspace_product_id)


def lock_rfq_for_preparation(
    cur: psycopg.Cursor, *, tenant_id: uuid.UUID, rfq_id: uuid.UUID
) -> str | None:
    """Serialise every preparation of one RFQ — a single-supplier request or a split (spec 024
    research R4) — and return its effective status, or None when the caller cannot see it.

    The transaction-scoped advisory lock is held until the caller's transaction ends, so the
    preparation that converts the RFQ commits before another can read its status.
    """
    cur.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"rfq-prepare:{tenant_id}:{rfq_id}",),
    )
    cur.execute(
        f"select {_EFFECTIVE_STATUS_SQL} as status from rfq r where r.id = %s and r.tenant_id = %s",
        (rfq_id, tenant_id),
    )
    row = cur.fetchone()
    if row is None:
        return None
    return str(row["status"] if isinstance(row, dict) else row[0])


def mark_converted(
    cur: psycopg.Cursor, *, rfq_id: uuid.UUID, purchase_request_id: uuid.UUID
) -> None:
    """Close an RFQ after a preparation (20261019000001): rfq_update matches only the RFQ's
    creator, so any other owner or buyer goes through the mark_rfq_converted definer, which checks
    the request came from this RFQ."""
    cur.execute("select mark_rfq_converted(%s, %s)", (rfq_id, purchase_request_id))


class RfqService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _fetch_created(
        self, cur: psycopg.Cursor, rfq_id: uuid.UUID
    ) -> tuple[Rfq, list[RfqLine], list[RfqRecipient], list[dict]]:
        """Re-fetch an already-created RFQ for idempotent replay -- the exact shape
        create() would have returned the first time, minus rejected_recipients, which
        isn't persisted (the original response already told the caller about those;
        a replay's job is returning the same *created* result, not re-deriving
        rejections that were never stored)."""
        cur.execute("select * from rfq where id = %s", (rfq_id,))
        rfq = Rfq(**cur.fetchone())
        cur.execute(
            "select * from rfq_line where rfq_id = %s order by position, created_at, id", (rfq_id,)
        )
        lines = [RfqLine(**r) for r in cur.fetchall()]
        cur.execute(
            "select * from rfq_recipient where rfq_id = %s order by created_at, id", (rfq_id,)
        )
        recipients = [RfqRecipient(**r) for r in cur.fetchall()]
        return rfq, lines, recipients, []

    def create(
        self,
        *,
        member: CurrentMember,
        lines_data: list,
        recipient_supplier_ids: list[uuid.UUID],
        needed_by_date: date,
        idempotency_key: uuid.UUID,
        tenant_terms: str | None = None,
    ) -> tuple[Rfq, list[RfqLine], list[RfqRecipient], list[dict]]:
        _validate_rfq_lines(lines_data)
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                # True idempotent replay: a retry with the same key after the original
                # request already committed must return the SAME rfq, never insert a
                # second one -- the advisory lock below only protects against two
                # concurrent callers racing with the same key, it is not itself replay
                # safety (the lock releases at commit; a retry after that would sail
                # straight through and create a duplicate without this check).
                cur.execute(
                    "select id from rfq where tenant_id = %s and idempotency_key = %s",
                    (member.tenant_id, idempotency_key),
                )
                existing = cur.fetchone()
                if existing is not None:
                    return self._fetch_created(cur, existing["id"])
                _validate_needed_by(needed_by_date)

                cur.execute(
                    "select pg_try_advisory_xact_lock(%s)",
                    (idempotency_key.int & 0x7FFFFFFFFFFFFFFF,),
                )
                if not cur.fetchone()["pg_try_advisory_xact_lock"]:
                    raise UnprocessableEntityError(
                        details={"idempotency_key": "concurrent request"}
                    )

                rejected_recipients, valid_supplier_ids = _validate_recipients(
                    cur, recipient_supplier_ids
                )

                rfq_id = uuid.uuid4()
                cur.execute(
                    """
                    insert into rfq (
                        id, tenant_id, created_by_membership_id, status, needed_by_date,
                        idempotency_key, tenant_terms
                    )
                    values (%s, %s, %s, 'draft', %s, %s, %s)
                    returning id, tenant_id, created_by_membership_id, status,
                              needed_by_date, idempotency_key, tenant_terms, created_at,
                              reference_number
                    """,
                    (
                        rfq_id,
                        member.tenant_id,
                        member.membership_id,
                        needed_by_date,
                        idempotency_key,
                        tenant_terms,
                    ),
                )
                rfq_row = cur.fetchone()
                rfq = Rfq(**rfq_row)

                created_lines = []
                for position, line_data in enumerate(lines_data):
                    line_id = uuid.uuid4()
                    cur.execute(
                        """
                        insert into rfq_line (
                            id, tenant_id, rfq_id, workspace_product_id, quantity, position
                        )
                        values (%s, %s, %s, %s, %s, %s)
                        returning id, tenant_id, rfq_id, workspace_product_id, quantity,
                                  position, created_at
                        """,
                        (
                            line_id,
                            member.tenant_id,
                            rfq_id,
                            line_data.workspace_product_id,
                            line_data.quantity,
                            position,
                        ),
                    )
                    created_lines.append(RfqLine(**cur.fetchone()))

                created_recipients = []
                for supplier_id in valid_supplier_ids:
                    rec_id = uuid.uuid4()
                    cur.execute(
                        """
                        insert into rfq_recipient (id, tenant_id, rfq_id, supplier_id, status)
                        values (%s, %s, %s, %s, 'draft')
                        returning *
                        """,
                        (rec_id, member.tenant_id, rfq_id, supplier_id),
                    )
                    created_recipients.append(RfqRecipient(**cur.fetchone()))

                conn.commit()
                return rfq, created_lines, created_recipients, rejected_recipients

    def get_detail(self, *, member: CurrentMember, rfq_id: uuid.UUID) -> RfqDetail:
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"select r.id, r.tenant_id, r.created_by_membership_id, "
                    f"{_EFFECTIVE_STATUS_SQL} as status, r.needed_by_date, "
                    "r.tenant_terms, r.idempotency_key, r.created_at, r.cancelled_at, "
                    f"r.reference_number, {_REQUEST_WITHDRAWN_SQL} as request_withdrawn "
                    "from rfq r where r.id = %s",
                    (rfq_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise NotFoundError(details={"resource": "rfq"})
                cur.execute(
                    """select l.*, wp.tenant_name as product_name, cp.variant as product_variant
                       from rfq_line l
                       left join workspace_product wp
                         on wp.id = l.workspace_product_id and wp.tenant_id = l.tenant_id
                       left join canonical_product cp on cp.id = wp.canonical_product_id
                       where l.rfq_id = %s
                       order by l.position, l.created_at, l.id""",
                    (rfq_id,),
                )
                lines = [RfqLine(**item) for item in cur.fetchall()]
                cur.execute(
                    """select r.*, s.name as supplier_name,
                              s.contact_email as supplier_contact_email,
                              (select count(*) from rfq_response resp
                               where resp.tenant_id = r.tenant_id
                                 and resp.rfq_recipient_id = r.id) as response_count,
                              """
                    + _RECIPIENT_DELIVERY_COLUMNS
                    + """
                       from rfq_recipient r
                       left join supplier s on s.id = r.supplier_id and s.tenant_id = r.tenant_id
                       """
                    + _RECIPIENT_DELIVERY_JOIN
                    + """
                       where r.rfq_id = %s
                       order by r.created_at, r.id""",
                    (rfq_id,),
                )
                now = datetime.now(UTC)
                recipients = []
                for item in cur.fetchall():
                    recipient = RfqRecipient(**item)
                    reason = _reminder_reason(
                        member=member,
                        created_by_membership_id=row["created_by_membership_id"],
                        effective_status=str(row["status"]),
                        needed_by_date=row["needed_by_date"],
                        recipient=recipient,
                        now=now,
                    )
                    recipient.can_remind = reason is None
                    recipient.remind_blocked_reason = reason
                    recipients.append(recipient)
                cur.execute(
                    """select coalesce(array_agg(pr.id order by pr.created_at,pr.id), '{}')
                              as converted_purchase_request_ids,
                              (select g.id from purchase_request_group g where g.rfq_id=%s)
                              as request_group_id
                       from purchase_request pr
                       join rfq_response resp on resp.id=pr.source_rfq_response_id
                       join rfq_recipient rec on rec.id=resp.rfq_recipient_id
                       where rec.rfq_id=%s""",
                    (rfq_id, rfq_id),
                )
                conversion = cur.fetchone()
                if row["status"] != "converted":
                    conversion = {"converted_purchase_request_ids": [], "request_group_id": None}
                request_withdrawn = row.pop("request_withdrawn")
                return RfqDetail(
                    rfq=Rfq(**row),
                    lines=lines,
                    recipients=recipients,
                    request_withdrawn=request_withdrawn,
                    **conversion,
                )

    def cancel(self, *, member: CurrentMember, rfq_id: uuid.UUID) -> Rfq:
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                # Share preparation's lock so cancellation cannot interleave with conversion.
                lock_rfq_for_preparation(cur, tenant_id=member.tenant_id, rfq_id=rfq_id)
                cur.execute("select * from rfq where id = %s", (rfq_id,))
                row = cur.fetchone()
                if row is None:
                    raise NotFoundError(details={"resource": "rfq"})
                if row["status"] == "cancelled":
                    return Rfq(**row)
                if row["status"] == "converted":
                    raise ConflictError(details={"resource": "rfq", "reason": "not_cancellable"})
                if (
                    member.role != "owner"
                    and row["created_by_membership_id"] != member.membership_id
                ):
                    raise PermissionDeniedError(
                        details={"resource": "rfq", "reason": "not_creator"}
                    )
                cur.execute("select cancel_rfq(%s) as cancelled", (rfq_id,))
                changed = cur.fetchone()["cancelled"]
                cur.execute("select * from rfq where id = %s", (rfq_id,))
                row = cur.fetchone()
                if not changed:
                    raise ConflictError(details={"resource": "rfq", "reason": "not_cancellable"})
                cur.execute(
                    "select record_audit_event(%s, 'success'::audit_outcome, "
                    "%s, %s, %s, %s::jsonb, null)",
                    (
                        "rfq.cancelled",
                        member.tenant_id,
                        member.membership_id,
                        member.email,
                        json.dumps({"rfq_id": str(rfq_id)}),
                    ),
                )
                conn.commit()
                return Rfq(**row)

    def update_draft(
        self,
        *,
        member: CurrentMember,
        rfq_id: uuid.UUID,
        lines_data: list,
        recipient_supplier_ids: list[uuid.UUID],
        needed_by_date: date,
        tenant_terms: str | None,
        idempotency_key: uuid.UUID,
    ) -> tuple[Rfq, list[RfqLine], list[RfqRecipient], list[dict]]:
        _validate_rfq_lines(lines_data)
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                row = _lock_rfq_for_creator(cur, member, rfq_id)
                if row["last_update_idempotency_key"] == idempotency_key:
                    # Replay of an already-applied PUT (lost response): return the stored
                    # result without re-creating lines/recipients or auditing again.
                    rfq, lines, recipients, _ = self._fetch_created(cur, rfq_id)
                    return rfq, lines, recipients, []
                _validate_needed_by(needed_by_date)
                if row["status"] != "draft":
                    from procurepilot_api.errors import ConflictError

                    raise ConflictError(details={"resource": "rfq", "reason": "not_draft"})
                rejected, valid_supplier_ids = _validate_recipients(cur, recipient_supplier_ids)
                try:
                    cur.execute("delete from rfq_line where rfq_id = %s", (rfq_id,))
                    cur.execute("delete from rfq_recipient where rfq_id = %s", (rfq_id,))
                except psycopg.errors.ForeignKeyViolation as exc:
                    from procurepilot_api.errors import ConflictError

                    raise ConflictError(
                        details={"resource": "rfq", "reason": "has_responses"}
                    ) from exc
                cur.execute(
                    "update rfq set needed_by_date = %s, tenant_terms = %s, "
                    "last_update_idempotency_key = %s where id = %s returning *",
                    (needed_by_date, tenant_terms, idempotency_key, rfq_id),
                )
                rfq = Rfq(**cur.fetchone())
                lines = []
                for position, item in enumerate(lines_data):
                    cur.execute(
                        "insert into rfq_line "
                        "(tenant_id,rfq_id,workspace_product_id,quantity,position) "
                        "values (%s,%s,%s,%s,%s) returning *",
                        (
                            member.tenant_id,
                            rfq_id,
                            item.workspace_product_id,
                            item.quantity,
                            position,
                        ),
                    )
                    lines.append(RfqLine(**cur.fetchone()))
                recipients = []
                for supplier_id in valid_supplier_ids:
                    cur.execute(
                        "insert into rfq_recipient "
                        "(tenant_id,rfq_id,supplier_id,status) "
                        "values (%s,%s,%s,'draft') returning *",
                        (member.tenant_id, rfq_id, supplier_id),
                    )
                    recipients.append(RfqRecipient(**cur.fetchone()))
                cur.execute(
                    "select record_audit_event(%s, 'success'::audit_outcome, "
                    "%s, %s, %s, %s::jsonb, null)",
                    (
                        "rfq.draft_updated",
                        member.tenant_id,
                        member.membership_id,
                        member.email,
                        json.dumps({"rfq_id": str(rfq_id)}),
                    ),
                )
                conn.commit()
                return rfq, lines, recipients, rejected

    def send(
        self,
        *,
        member: CurrentMember,
        rfq_id: uuid.UUID,
        idempotency_key: uuid.UUID,
    ) -> tuple[Rfq, list[RfqRecipient]]:
        # TODO(PPS-174): add durable outbox send record
        mailer = get_mailer()
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "select pg_try_advisory_xact_lock(%s)",
                    (idempotency_key.int & 0x7FFFFFFFFFFFFFFF,),
                )
                if not cur.fetchone()["pg_try_advisory_xact_lock"]:
                    raise UnprocessableEntityError(
                        details={"idempotency_key": "concurrent request"}
                    )

                rfq_row = _lock_rfq_for_sender(cur, member, rfq_id)
                rfq = Rfq(**rfq_row)
                if rfq.status not in ("draft", "sent", "responded"):
                    raise ConflictError(details={"resource": "rfq", "reason": "not_sendable"})
                if rfq.needed_by_date < date.today():
                    raise UnprocessableEntityError(
                        details={"reason": "needed_by_in_past", "field": "needed_by_date"}
                    )

                cur.execute(
                    "select * from rfq_line where rfq_id = %s order by position, created_at, id",
                    (rfq_id,),
                )
                line_rows = cur.fetchall()
                lines = [RfqLine(**r) for r in line_rows]
                if not lines:
                    raise UnprocessableEntityError(details={"reason": "nothing_to_send"})

                # Supplier emails use each supplier's preferred language, falling back
                # to the workspace default, independently of the sender's UI language.
                cur.execute(
                    "select t.name, t.slug, t.default_locale from tenant t where t.id = %s",
                    (member.tenant_id,),
                )
                tenant_row = cur.fetchone()
                cur.execute(
                    """select l.workspace_product_id, wp.tenant_name, cp.base_unit,
                              pd.pack_count, pd.unit_size
                       from rfq_line l join workspace_product wp on wp.id = l.workspace_product_id
                       left join canonical_product cp on cp.id = wp.canonical_product_id
                       left join (
                         select workspace_product_id, min(pack_count) as pack_count,
                                min(unit_size) as unit_size
                         from pack_definition group by workspace_product_id
                         having count(*) = 1
                       ) pd on pd.workspace_product_id = wp.id
                       where l.rfq_id = %s""",
                    (rfq_id,),
                )
                product_by_id = {r["workspace_product_id"]: r for r in cur.fetchall()}

                cur.execute(
                    "select * from rfq_recipient where rfq_id = %s "
                    "and status in ('draft', 'failed') "
                    "order by created_at, id",
                    (rfq_id,),
                )
                recipient_rows = cur.fetchall()
                candidate_recipients = [RfqRecipient(**r) for r in recipient_rows]

                supplier_ids = [r.supplier_id for r in candidate_recipients]
                suppliers_by_id: dict[uuid.UUID, dict] = {}
                if supplier_ids:
                    cur.execute(
                        "select id, contact_email, preferred_locale "
                        "from supplier where id = any(%s)",
                        (supplier_ids,),
                    )
                    suppliers_by_id = {s["id"]: s for s in cur.fetchall()}

                deliverable_count = sum(
                    1
                    for r in candidate_recipients
                    if bool((suppliers_by_id.get(r.supplier_id) or {}).get("contact_email"))
                )
                if deliverable_count == 0:
                    raise UnprocessableEntityError(details={"reason": "nothing_to_send"})

                cur.execute(
                    "select * from tenant_email_config where tenant_id = %s",
                    (member.tenant_id,),
                )
                email_config_row = cur.fetchone()
                reply_to = None
                if email_config_row and email_config_row["enabled"]:
                    reply_to = email_config_row["forwarding_address"]
                from_address = _workspace_sender(
                    reply_to,
                    tenant_slug=tenant_row["slug"],
                    ingestion_domain=self.settings.ingestion_email_domain,
                    sending_domain=self.settings.mailgun_sending_domain,
                )

                any_sent = False

                for recipient in candidate_recipients:
                    supp_row = suppliers_by_id.get(recipient.supplier_id)
                    if not supp_row or not supp_row.get("contact_email"):
                        cur.execute(
                            "update rfq_recipient set status = 'failed', "
                            "failure_reason = 'missing_contact_email' where id = %s",
                            (recipient.id,),
                        )
                        continue

                    contact_email = supp_row["contact_email"]
                    locale = supp_row["preferred_locale"] or tenant_row["default_locale"]
                    email_lines = []
                    for line in lines:
                        product = product_by_id.get(line.workspace_product_id)
                        email_lines.append(
                            RfqEmailLine(
                                product_name=(
                                    product["tenant_name"]
                                    if product
                                    else t("rfq.email.unknownProduct", locale)
                                ),
                                quantity=line.quantity,
                                unit_code=product["base_unit"] if product else "each",
                                pack_count=product["pack_count"] if product else None,
                                unit_size=product["unit_size"] if product else None,
                            )
                        )
                    rendered = render_rfq_email(
                        tenant_name=tenant_row["name"],
                        locale=locale,
                        needed_by=rfq.needed_by_date,
                        lines=email_lines,
                        tenant_terms=rfq.tenant_terms,
                        reply_to=reply_to,
                    )

                    send_kwargs = {
                        "to": contact_email,
                        "subject": rendered.subject,
                        "body": rendered.text,
                        "html": rendered.html,
                        "from_name": rendered.from_name,
                        # PPS-242: echoed in Mailgun's events, which the delivery webhook
                        # matches to this recipient (modules/rfq/delivery.py).
                        "variables": {"rfq_recipient_id": str(recipient.id)},
                    }
                    if reply_to:
                        send_kwargs["headers"] = {"Reply-To": reply_to}
                    if from_address:
                        send_kwargs["from_address"] = from_address

                    try:
                        res = mailer.send(**send_kwargs)
                    except (httpx.HTTPError, RuntimeError):
                        logger.exception(
                            "RFQ recipient email delivery failed",
                            extra={"rfq_id": str(rfq_id), "recipient_id": str(recipient.id)},
                        )
                        cur.execute(
                            """
                            update rfq_recipient
                            set status = 'failed',
                                failure_reason = 'delivery_error',
                                send_attempts = send_attempts + 1,
                                last_attempt_at = now()
                            where id = %s
                            """,
                            (recipient.id,),
                        )
                        continue

                    cur.execute(
                        """
                        update rfq_recipient
                        set status = 'sent',
                            outbound_message_id = %s,
                            sent_at = now(),
                            failure_reason = null,
                            send_attempts = send_attempts + 1,
                            last_attempt_at = now()
                        where id = %s
                        """,
                        (res.message_id, recipient.id),
                    )
                    any_sent = True

                # Fetch all recipients to return
                cur.execute(
                    "select * from rfq_recipient where rfq_id = %s order by created_at, id",
                    (rfq_id,),
                )
                all_recipients = [RfqRecipient(**r) for r in cur.fetchall()]

                if any_sent and rfq.status == "draft":
                    cur.execute(
                        "update rfq set status = 'sent' where id = %s returning *", (rfq_id,)
                    )
                    rfq = Rfq(**cur.fetchone())

                    # Record audit event
                    cur.execute(
                        "select record_audit_event(%s, 'success'::audit_outcome, "
                        "%s, %s, %s, %s::jsonb, null)",
                        (
                            "rfq.sent",
                            member.tenant_id,
                            member.membership_id,
                            member.email,
                            json.dumps({"rfq_id": str(rfq_id)}),
                        ),
                    )

                conn.commit()
                return rfq, all_recipients

    def get_reminder_preview(
        self,
        *,
        member: CurrentMember,
        rfq_id: uuid.UUID,
        recipient_id: uuid.UUID,
    ) -> RfqReminderPreview:
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                rfq_row = _reminder_rfq_row(cur, member, rfq_id, lock=False)
                recipient_row = _fetch_reminder_recipient(
                    cur, rfq_id=rfq_id, recipient_id=recipient_id
                )
                recipient = RfqRecipient(**recipient_row)
                reason = _reminder_reason(
                    member=member,
                    created_by_membership_id=rfq_row["created_by_membership_id"],
                    effective_status=str(rfq_row["effective_status"]),
                    needed_by_date=rfq_row["needed_by_date"],
                    recipient=recipient,
                    now=datetime.now(UTC),
                )
                rendered, _reply_to = _render_reminder(
                    cur, member=member, rfq_row=rfq_row, recipient_row=recipient_row
                )
                return RfqReminderPreview(
                    subject=rendered.subject,
                    body_text=rendered.text,
                    locale=rendered.locale,
                    allowed=reason is None,
                    blocked_reason=reason,
                )

    def send_reminder(
        self,
        *,
        member: CurrentMember,
        rfq_id: uuid.UUID,
        recipient_id: uuid.UUID,
        idempotency_key: uuid.UUID,
    ) -> RfqRecipient:
        mailer = get_mailer()
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "select pg_try_advisory_xact_lock(hashtextextended(%s, 0)) as locked",
                    (f"rfq-reminder:{idempotency_key}",),
                )
                if not cur.fetchone()["locked"]:
                    raise UnprocessableEntityError(
                        details={"idempotency_key": "concurrent request"}
                    )

                rfq_row = _reminder_rfq_row(cur, member, rfq_id, lock=True)
                recipient_row = _fetch_reminder_recipient(
                    cur, rfq_id=rfq_id, recipient_id=recipient_id
                )

                existing = _find_reminder_event(cur, member.tenant_id, idempotency_key)
                if existing is not None:
                    target = existing["target"] or {}
                    if target.get("rfq_id") != str(rfq_id) or target.get("recipient_id") != str(
                        recipient_id
                    ):
                        raise ConflictError(
                            details={
                                "resource": "rfq_reminder",
                                "reason": "idempotency_key_reused",
                            }
                        )
                    replay_row = _fetch_reminder_recipient(
                        cur, rfq_id=rfq_id, recipient_id=recipient_id
                    )
                    return _reminder_recipient_response(member, rfq_row, replay_row)

                recipient = RfqRecipient(**recipient_row)
                reason = _reminder_reason(
                    member=member,
                    created_by_membership_id=rfq_row["created_by_membership_id"],
                    effective_status=str(rfq_row["effective_status"]),
                    needed_by_date=rfq_row["needed_by_date"],
                    recipient=recipient,
                    now=datetime.now(UTC),
                )
                if reason is not None:
                    raise UnprocessableEntityError(details={"reason": reason})

                rendered, reply_to = _render_reminder(
                    cur, member=member, rfq_row=rfq_row, recipient_row=recipient_row
                )
                outbound_id = recipient.outbound_message_id or ""
                headers = {"In-Reply-To": outbound_id, "References": outbound_id}
                if reply_to:
                    headers["Reply-To"] = reply_to
                send_kwargs = {
                    "to": recipient.supplier_contact_email or "",
                    "subject": rendered.subject,
                    "body": rendered.text,
                    "html": rendered.html,
                    "from_name": rendered.from_name,
                    "headers": headers,
                }
                cur.execute("select slug from tenant where id = %s", (member.tenant_id,))
                from_address = _workspace_sender(
                    reply_to,
                    tenant_slug=cur.fetchone()["slug"],
                    ingestion_domain=self.settings.ingestion_email_domain,
                    sending_domain=self.settings.mailgun_sending_domain,
                )
                if from_address:
                    send_kwargs["from_address"] = from_address
                try:
                    mailer.send(**send_kwargs)
                except (httpx.HTTPError, RuntimeError) as exc:
                    logger.exception(
                        "RFQ reminder delivery failed",
                        extra={
                            "rfq_id": str(rfq_id),
                            "recipient_id": str(recipient_id),
                        },
                    )
                    raise ReminderDeliveryFailedError(
                        details={"reason": "reminder_delivery_failed"}
                    ) from exc

                cur.execute(
                    "update rfq_recipient "
                    "set reminder_count = reminder_count + 1, last_reminder_at = clock_timestamp() "
                    "where id = %s and rfq_id = %s returning *",
                    (recipient_id, rfq_id),
                )
                updated = cur.fetchone()
                response_row = _fetch_reminder_recipient(
                    cur, rfq_id=rfq_id, recipient_id=recipient_id
                )
                response = _reminder_recipient_response(member, rfq_row, response_row)
                cur.execute(
                    "select record_audit_event(%s, 'success'::audit_outcome, "
                    "%s, %s, %s, %s::jsonb, null)",
                    (
                        "rfq.reminder_sent",
                        member.tenant_id,
                        member.membership_id,
                        member.email,
                        json.dumps(
                            {
                                "rfq_id": str(rfq_id),
                                "recipient_id": str(recipient_id),
                                "idempotency_key": str(idempotency_key),
                                "reminder_count": updated["reminder_count"],
                                "can_remind": response.can_remind,
                                "remind_blocked_reason": response.remind_blocked_reason,
                            }
                        ),
                    ),
                )
                conn.commit()
                return response

    def list_responses(
        self,
        *,
        member: CurrentMember,
        rfq_id: uuid.UUID,
    ) -> RfqResponseComparisonList:
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "select id from rfq where id = %s and tenant_id = %s",
                    (rfq_id, member.tenant_id),  # noqa: E501
                )
                if not cur.fetchone():
                    raise NotFoundError(details={"resource": "rfq"})

                cur.execute(
                    """
                    select
                        r.id as response_id,
                        rec.supplier_id,
                        s.name as supplier_name,
                        r.created_at as submitted_at,
                        r.source,
                        coalesce(nullif(linker.display_name, ''), split_part(linker.email, '@', 1))
                          as linked_by_name,
                        q.id as quotation_id,
                        q.status as quotation_status,
                        q.expiry_date as quote_expiry_date,
                        ql.id as ql_id,
                        ql.original_text,
                        ql.quantity,
                        ql.unit_price_amount,
                        ql.unit_price_currency,
                        md.matched_workspace_product_id,
                        wp.tenant_name as product_name,
                        cp.variant as product_variant
                    from rfq_response r
                    join rfq_recipient rec on r.rfq_recipient_id = rec.id
                    left join supplier s
                      on s.id = rec.supplier_id and s.tenant_id = rec.tenant_id
                    join quotation q on r.quotation_id = q.id
                    left join membership linker
                      on linker.tenant_id = r.tenant_id and linker.id = r.linked_by_membership_id
                    left join quotation_line ql on r.quotation_id = ql.quotation_id
                    left join current_match_decision md on ql.id = md.quotation_line_id
                    left join workspace_product wp
                      on wp.id = md.matched_workspace_product_id and wp.tenant_id = ql.tenant_id
                    left join canonical_product cp on cp.id = wp.canonical_product_id
                    -- Lines follow the RFQ's own line order (the product each line matched);
                    -- unmatched lines come last, in the supplier's document order.
                    left join lateral (
                        select min(rl.position) as position
                        from rfq_line rl
                        where rl.rfq_id = rec.rfq_id
                          and rl.workspace_product_id = md.matched_workspace_product_id
                    ) rfq_order on true
                    where r.tenant_id = %s and rec.rfq_id = %s
                    order by r.created_at, r.id, rfq_order.position nulls last,
                             ql.line_number, ql.id
                    """,
                    (member.tenant_id, rfq_id),
                )
                rows = cur.fetchall()

                evaluation_by_response: dict[uuid.UUID, list[RfqGuardrailEvaluation]] = {}
                response_ids = list({row["response_id"] for row in rows})
                snapshot = compute_guardrail_evaluation(
                    cur, tenant_id=member.tenant_id, rfq_id=rfq_id
                )
                if snapshot is not None and snapshot.guardrails:
                    cur.execute(
                        "select guardrail_id, rfq_response_id, purchase_request_id "
                        "from auto_preparation_event "
                        "where tenant_id = %s and rfq_response_id = any(%s)",
                        (member.tenant_id, response_ids),
                    )
                    fired_by_response: dict[uuid.UUID, set[uuid.UUID]] = {}
                    request_by_fired_guardrail: dict[
                        tuple[uuid.UUID, uuid.UUID], uuid.UUID | None
                    ] = {}
                    for event in cur.fetchall():
                        fired_by_response.setdefault(event["rfq_response_id"], set()).add(
                            event["guardrail_id"]
                        )
                        request_by_fired_guardrail[
                            (event["rfq_response_id"], event["guardrail_id"])
                        ] = event["purchase_request_id"]
                    for response_id in response_ids:
                        explanations = explain_guardrail_evaluations(
                            guardrails=snapshot.guardrails,
                            rfq_status=snapshot.rfq_status,
                            total_response_count=snapshot.total_response_count,
                            candidates=snapshot.candidates,
                            recent_average_price_by_product=snapshot.recent_average_price_by_product,
                            response_id=response_id,
                            responses_pending=snapshot.responses_pending,
                            fired_guardrail_ids=fired_by_response.get(response_id, set()),
                            awaiting_replies=snapshot.awaiting_replies,
                        )
                        evaluation_by_response[response_id] = [
                            RfqGuardrailEvaluation(
                                guardrail_id=item.guardrail_id,
                                fired=item.fired,
                                reason=item.reason,
                                purchase_request_id=(
                                    request_by_fired_guardrail.get((response_id, item.guardrail_id))
                                    if item.fired
                                    else None
                                ),
                                **(
                                    {
                                        "awaiting_reply_count": snapshot.awaiting_reply_count,
                                        "recipient_count": snapshot.recipient_count,
                                    }
                                    if item.reason == "awaiting_replies"
                                    else {}
                                ),
                            )
                            for item in explanations
                        ]

                responses_by_id = {}
                for row in rows:
                    resp_id = row["response_id"]
                    if resp_id not in responses_by_id:
                        responses_by_id[resp_id] = {
                            "id": resp_id,
                            "rfq_id": rfq_id,
                            "supplier_id": row["supplier_id"],
                            "supplier_name": row["supplier_name"],
                            "quotation_id": row["quotation_id"],
                            "submitted_at": row["submitted_at"],
                            "source": row["source"],
                            "linked_by_name": row["linked_by_name"],
                            "quotation_status": row["quotation_status"],
                            "quote_expiry_date": row["quote_expiry_date"],
                            "lines": [],
                            "guardrail_evaluations": evaluation_by_response.get(resp_id, []),
                        }

                    if row["ql_id"]:
                        pending = row["matched_workspace_product_id"] is None
                        responses_by_id[resp_id]["lines"].append(
                            {
                                "workspace_product_id": row["matched_workspace_product_id"],
                                "product_name": row["product_name"],
                                "product_variant": row["product_variant"],
                                "original_text": row["original_text"],
                                "quoted_quantity": row["quantity"],
                                "quoted_unit_price_amount": row["unit_price_amount"],
                                "quoted_unit_price_currency": row["unit_price_currency"],
                                "pending_match": pending,
                            }
                        )

                landed_by_response, terms_by_response = _rfq_landed_costs(
                    cur, tenant_id=member.tenant_id, rfq_id=rfq_id
                )
                cur.execute(
                    RFQ_EXPIRED_RESPONSES_SQL, {"tenant_id": member.tenant_id, "rfq_id": rfq_id}
                )
                expired_response_ids = {row["response_id"] for row in cur.fetchall()}
                for resp_id, data in responses_by_id.items():
                    data["rfq_landed_costs"] = landed_by_response.get(resp_id, [])
                    data["supplier_terms_apply"] = terms_by_response.get(resp_id, False)
                    data["quote_expired"] = resp_id in expired_response_ids

                comparisons = [RfqResponseComparison(**data) for data in responses_by_id.values()]
                return RfqResponseComparisonList(items=comparisons)

    def prepare_request(
        self,
        *,
        bearer_token: str,
        member: CurrentMember,
        rfq_id: uuid.UUID,
        rfq_response_id: uuid.UUID,
        branch_id: uuid.UUID,
        cost_centre_id: uuid.UUID | None = None,
        required_by_date: date,
        idempotency_key: uuid.UUID,
    ) -> RfqPrepareRequestResponse:
        # One purchase request per RFQ. The transaction-scoped advisory lock serialises
        # preparations of the same RFQ (manual or guardrail), and the RFQ is marked converted on
        # this same connection before the lock is released, so a second preparation sees
        # 'converted'. The guardrail evaluator's own lock uses a different key.
        with _authenticated_db(self.settings, member) as lock_conn:
            with lock_conn.cursor(row_factory=dict_row) as cur:
                status = lock_rfq_for_preparation(cur, tenant_id=member.tenant_id, rfq_id=rfq_id)
                if status == "cancelled":
                    raise UnprocessableEntityError(details={"reason": "rfq_cancelled"})
                if status == "expired":
                    raise UnprocessableEntityError(details={"reason": "rfq_expired"})
                if status == "converted":
                    # A retry of the preparation that converted it gets that request back -- only a
                    # request with this key that was prepared from one of this RFQ's responses.
                    cur.execute(
                        """
                        select pr.id, pr.status
                        from purchase_request pr
                        join rfq_response resp
                          on resp.tenant_id = pr.tenant_id
                         and resp.id = pr.source_rfq_response_id
                        join rfq_recipient rec
                          on rec.tenant_id = resp.tenant_id and rec.id = resp.rfq_recipient_id
                        where pr.tenant_id = %s and pr.idempotency_key = %s and rec.rfq_id = %s
                        """,
                        (member.tenant_id, str(idempotency_key), rfq_id),
                    )
                    existing = cur.fetchone()
                    if existing is None:
                        from procurepilot_api.errors import ConflictError

                        raise ConflictError(
                            details={"resource": "rfq", "reason": "rfq_already_converted"}
                        )
                    return RfqPrepareRequestResponse(
                        purchase_request_id=existing["id"], status=existing["status"]
                    )
            response = self._prepare_request_locked(
                lock_conn,
                bearer_token=bearer_token,
                member=member,
                rfq_id=rfq_id,
                rfq_response_id=rfq_response_id,
                branch_id=branch_id,
                cost_centre_id=cost_centre_id,
                required_by_date=required_by_date,
                idempotency_key=idempotency_key,
            )
            lock_conn.commit()
        return response

    def _prepare_request_locked(
        self,
        lock_conn: psycopg.Connection,
        *,
        bearer_token: str,
        member: CurrentMember,
        rfq_id: uuid.UUID,
        rfq_response_id: uuid.UUID,
        branch_id: uuid.UUID,
        cost_centre_id: uuid.UUID | None,
        required_by_date: date,
        idempotency_key: uuid.UUID,
    ) -> RfqPrepareRequestResponse:
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    select r.id, r.quotation_id, rfq.needed_by_date
                    from rfq_response r
                    join rfq_recipient rec on r.rfq_recipient_id = rec.id
                    join rfq on rfq.id = rec.rfq_id and rfq.tenant_id = r.tenant_id
                    where r.id = %s and rec.rfq_id = %s and r.tenant_id = %s
                    """,
                    (rfq_response_id, rfq_id, member.tenant_id),
                )
                resp_row = cur.fetchone()
                if not resp_row:
                    raise NotFoundError(details={"resource": "rfq_response"})

                cur.execute(
                    "select status, deleted_at from quotation where id = %s and tenant_id = %s",
                    (resp_row["quotation_id"], member.tenant_id),
                )
                quotation_row = cur.fetchone()
                if quotation_row and quotation_row["deleted_at"] is not None:
                    raise UnprocessableEntityError(details={"reason": "quotation_archived"})
                if quotation_row and quotation_row["status"] == "refused":
                    raise UnprocessableEntityError(details={"reason": "quotation_refused"})

                cur.execute(
                    """
                    select ql.unit_price_amount, ql.unit_price_currency, \
                           md.matched_workspace_product_id
                    from quotation_line ql
                    left join current_match_decision md on ql.id = md.quotation_line_id
                    where ql.quotation_id = %s
                    """,
                    (resp_row["quotation_id"],),
                )
                ql_rows = cur.fetchall()

                if not ql_rows:
                    raise UnprocessableEntityError(details={"reason": "no_quotation_lines"})

                if any(row["matched_workspace_product_id"] is None for row in ql_rows):
                    raise UnprocessableEntityError(details={"reason": "pending_matches"})

                matched_lines = {
                    row["matched_workspace_product_id"]: row
                    for row in ql_rows
                    if row["matched_workspace_product_id"]
                }

                if not matched_lines:
                    raise UnprocessableEntityError(details={"reason": "no_matched_lines"})

                cur.execute(
                    "select workspace_product_id, quantity from rfq_line "
                    "where rfq_id = %s and tenant_id = %s order by position, created_at, id",
                    (rfq_id, member.tenant_id),
                )
                rfq_lines = cur.fetchall()

                pr_lines = []
                for line in rfq_lines:
                    pid = line["workspace_product_id"]
                    if pid in matched_lines:
                        pr_lines.append(
                            PurchaseRequestLineInput(
                                workspace_product_id=pid,
                                quantity=str(line["quantity"]),
                            )
                        )

                if not pr_lines:
                    raise UnprocessableEntityError(
                        details={"reason": "no_pricing_for_rfq_products"}
                    )  # noqa: E501

                request_payload = PurchaseRequestCreate(
                    branch_id=branch_id,
                    cost_centre_id=cost_centre_id,
                    # The RFQ's needed-by date, or today once it has passed: a «responded» RFQ
                    # stays open, and the guardrail fires after the date when a supplier never
                    # replied (PPS-244), but a request can't be required by a past date.
                    required_by_date=max(resp_row["needed_by_date"], datetime.now(UTC).date()),
                    lines=pr_lines,
                )

        # Validate only the products going into this request, using the same effective
        # prices as finalisation (landed estimate when available, quoted price otherwise).
        source_estimates = estimate_from_source_response(
            lock_conn,
            rfq_response_id=rfq_response_id,
            product_ids=[line.workspace_product_id for line in pr_lines],
        )
        currencies = {
            source_estimates[line.workspace_product_id].unit_price_currency
            if line.workspace_product_id in source_estimates
            else matched_lines[line.workspace_product_id]["unit_price_currency"]
            for line in pr_lines
        }
        if len(currencies) > 1:
            raise UnprocessableEntityError(
                details={"reason": "mixed_currencies", "currencies": sorted(currencies)}
            )

        purchase_request, created = RequestsService(self.settings).create_request(
            bearer_token=bearer_token,
            member=member,
            payload=request_payload,
            idempotency_key=idempotency_key,
        )

        # create_request commits independently. If finalisation rolled back on an earlier
        # attempt, the same key returns that unlinked draft and must finish it here.
        # Link, estimates and conversion commit together; a linked replay needs no writes.
        if not created and purchase_request.source_rfq_response_id is None:
            with lock_conn.cursor(row_factory=dict_row) as cur:
                # Submission locks this same row. Re-read under that lock before changing
                # any estimates, and hold it through finalisation so submission cannot race.
                cur.execute(
                    "select status, source_rfq_response_id from purchase_request "
                    "where id = %s and tenant_id = %s for update",
                    (purchase_request.id, member.tenant_id),
                )
                recovered = cur.fetchone()
                if recovered is None:
                    raise NotFoundError(details={"resource": "purchase_request"})
                if recovered["source_rfq_response_id"] is not None:
                    return RfqPrepareRequestResponse(
                        purchase_request_id=purchase_request.id, status=purchase_request.status
                    )
                if recovered["status"] != "draft":
                    raise ConflictError(
                        details={
                            "resource": "purchase_request",
                            "reason": "request_not_recoverable",
                        }
                    )

        if created or purchase_request.source_rfq_response_id is None:
            with lock_conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "select id, workspace_product_id, quantity from purchase_request_line "
                    "where purchase_request_id = %s and tenant_id = %s",
                    (purchase_request.id, member.tenant_id),
                )
                pr_line_rows = cur.fetchall()

                # Same valuation submit uses (per pack, landed charges included), so the
                # estimate cannot change between prepare and submit.
                source_estimates = estimate_from_source_response(
                    lock_conn,
                    rfq_response_id=rfq_response_id,
                    product_ids=list(matched_lines),
                )
                # Prices can change after the preflight read. Reject mixed effective
                # currencies again before writing any estimates or converting the RFQ.
                currencies = {
                    source_estimates[prl["workspace_product_id"]].unit_price_currency
                    if prl["workspace_product_id"] in source_estimates
                    else matched_lines[prl["workspace_product_id"]]["unit_price_currency"]
                    for prl in pr_line_rows
                    if prl["workspace_product_id"] in matched_lines
                }
                if len(currencies) > 1:
                    raise UnprocessableEntityError(
                        details={"reason": "mixed_currencies", "currencies": sorted(currencies)}
                    )
                total_currency = next(iter(currencies), None)
                total_amount = Decimal("0")

                for prl in pr_line_rows:
                    pid = prl["workspace_product_id"]
                    if pid in matched_lines:
                        estimate = source_estimates.get(pid)
                        if estimate is not None:
                            q_amt = estimate.unit_price_amount
                            q_curr = estimate.unit_price_currency
                            landed_id = estimate.source_landed_cost_id
                        else:
                            q_amt = matched_lines[pid]["unit_price_amount"]
                            q_curr = matched_lines[pid]["unit_price_currency"]
                            landed_id = None
                        qty = prl["quantity"]

                        cur.execute(
                            """
                            update purchase_request_line
                            set estimated_unit_price_amount = %s,
                                estimated_unit_price_currency = %s,
                                estimated_unit_price_source_landed_cost_id = %s
                            where id = %s and tenant_id = %s
                            """,
                            (q_amt, q_curr, landed_id, prl["id"], member.tenant_id),
                        )
                        total_amount += q_amt * qty

                cur.execute(
                    """
                    update purchase_request
                    set source_rfq_response_id = %s,
                        estimated_total_amount = %s,
                        estimated_total_currency = %s,
                        has_incomplete_estimate = false
                    where id = %s and tenant_id = %s and status = 'draft'
                    """,
                    (
                        rfq_response_id,
                        total_amount,
                        total_currency,
                        purchase_request.id,
                        member.tenant_id,
                    ),
                )

                # 'converted' is a real, intended terminal RFQ status (spec.md's Key
                # Entities section, FR-017's history view) -- a successful preparation
                # closes the sourcing loop for this RFQ. rfq_update only matches the RFQ's
                # creator, so any other owner or buyer goes through mark_rfq_converted
                # (20261019000001), which checks the request came from this RFQ.
                mark_converted(cur, rfq_id=rfq_id, purchase_request_id=purchase_request.id)

        return RfqPrepareRequestResponse(
            purchase_request_id=purchase_request.id, status=purchase_request.status
        )

    def create_guardrail(
        self,
        *,
        member: CurrentMember,
        payload: GuardrailCreateInput,
    ) -> AutoPreparationGuardrail:
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                _validate_guardrail_destination(
                    cur,
                    tenant_id=member.tenant_id,
                    branch_id=payload.default_branch_id,
                    cost_centre_id=payload.default_cost_centre_id,
                )
                cur.execute(
                    """
                    insert into auto_preparation_guardrail
                    (tenant_id, created_by_membership_id, max_order_value_amount,
                     max_order_value_currency, supplier_allowlist, category_allowlist,
                     min_response_count, max_price_variance_pct, enabled, default_branch_id,
                     default_cost_centre_id)
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    returning *
                    """,
                    (
                        member.tenant_id,
                        member.membership_id,
                        payload.max_order_value_amount,
                        payload.max_order_value_currency,
                        payload.supplier_allowlist,
                        payload.category_allowlist,
                        payload.min_response_count,
                        payload.max_price_variance_pct,
                        payload.enabled,
                        payload.default_branch_id,
                        payload.default_cost_centre_id,
                    ),
                )
                row = cur.fetchone()

                cur.execute(
                    "select record_audit_event(%s, 'success'::audit_outcome, "
                    "%s, %s, %s, %s::jsonb, null)",
                    (
                        "rfq.guardrail_changed",
                        member.tenant_id,
                        member.membership_id,
                        member.email,
                        json.dumps({"guardrail_id": str(row["id"]), "action": "created"}),
                    ),
                )

                conn.commit()
                return AutoPreparationGuardrail.model_validate(row)

    def list_guardrails(
        self,
        *,
        member: CurrentMember,
    ) -> list[AutoPreparationGuardrail]:
        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "select * from auto_preparation_guardrail "
                    "where tenant_id = %s order by created_at desc",
                    (member.tenant_id,),
                )
                rows = cur.fetchall()
                return [AutoPreparationGuardrail.model_validate(r) for r in rows]

    def update_guardrail(
        self,
        *,
        member: CurrentMember,
        guardrail_id: uuid.UUID,
        payload: GuardrailUpdateInput,
    ) -> AutoPreparationGuardrail:
        updates = payload.model_dump(exclude_unset=True)

        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                if not updates:
                    cur.execute(
                        "select * from auto_preparation_guardrail where tenant_id = %s and id = %s",
                        (member.tenant_id, guardrail_id),
                    )
                    row = cur.fetchone()
                    if not row:
                        raise NotFoundError(details={"resource": "auto_preparation_guardrail"})
                    return AutoPreparationGuardrail.model_validate(row)

                if "default_branch_id" in updates or "default_cost_centre_id" in updates:
                    cur.execute(
                        "select default_branch_id, default_cost_centre_id "
                        "from auto_preparation_guardrail where tenant_id = %s and id = %s",
                        (member.tenant_id, guardrail_id),
                    )
                    current = cur.fetchone()
                    if not current:
                        raise NotFoundError(details={"resource": "auto_preparation_guardrail"})
                    _validate_guardrail_destination(
                        cur,
                        tenant_id=member.tenant_id,
                        branch_id=updates.get("default_branch_id", current["default_branch_id"]),
                        cost_centre_id=updates.get(
                            "default_cost_centre_id", current["default_cost_centre_id"]
                        ),
                    )

                set_clauses = [f"{key} = %s" for key in updates]
                values: list[object] = list(updates.values())
                values.extend([member.tenant_id, guardrail_id])

                query = (
                    "update auto_preparation_guardrail "
                    f"set {', '.join(set_clauses)} "
                    "where tenant_id = %s and id = %s returning *"
                )
                cur.execute(query, values)
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(details={"resource": "auto_preparation_guardrail"})

                cur.execute(
                    "select record_audit_event(%s, 'success'::audit_outcome, "
                    "%s, %s, %s, %s::jsonb, null)",
                    (
                        "rfq.guardrail_changed",
                        member.tenant_id,
                        member.membership_id,
                        member.email,
                        json.dumps(
                            {
                                "guardrail_id": str(row["id"]),
                                "action": "updated",
                                "changes": list(updates.keys()),
                            }
                        ),
                    ),
                )

                conn.commit()
                return AutoPreparationGuardrail.model_validate(row)

    def list_rfqs(
        self,
        *,
        member: CurrentMember,
        status: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        q: str | None = None,
        sort: str = "created_desc",
    ) -> RfqList:
        capped_limit = _cap_limit(limit)
        offset = _decode_cursor(cursor)

        query_filters = ["r.tenant_id = %s"]
        params: list[str | uuid.UUID | int] = [member.tenant_id]

        if status is not None:
            if status not in ("draft", "sent", "responded", "expired", "converted", "cancelled"):
                raise UnprocessableEntityError(
                    details={"reason": "invalid_status", "field": "status"}
                )
            query_filters.append(f"({_EFFECTIVE_STATUS_SQL}) = %s")
            params.append(status)

        if sort not in _LIST_SORT_SQL:
            raise UnprocessableEntityError(details={"reason": "invalid_sort", "field": "sort"})

        search = q.strip() if q is not None else ""
        if len(search) > 100:
            raise UnprocessableEntityError(details={"reason": "invalid_query", "field": "q"})
        if search:
            digits = search.lower().removeprefix("rfq-").lstrip("0") or "0"
            reference = int(digits) if digits.isascii() and digits.isdecimal() else 0
            # The database reference is a positive bigint. Oversized numeric searches
            # still search names, without overflowing a bigint bind parameter.
            if reference > 2**63 - 1:
                reference = 0
            pattern = (
                "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            )
            query_filters.append(
                r"""(
                    r.reference_number = %s
                    OR EXISTS (
                        SELECT 1 FROM rfq_recipient search_rr
                        JOIN supplier search_s ON search_s.id = search_rr.supplier_id
                            AND search_s.tenant_id = search_rr.tenant_id
                        WHERE search_rr.rfq_id = r.id AND search_rr.tenant_id = r.tenant_id
                            AND search_s.name ILIKE %s ESCAPE '\'
                    )
                    OR EXISTS (
                        SELECT 1 FROM rfq_line search_rl
                        JOIN workspace_product search_wp
                            ON search_wp.id = search_rl.workspace_product_id
                            AND search_wp.tenant_id = search_rl.tenant_id
                        WHERE search_rl.rfq_id = r.id AND search_rl.tenant_id = r.tenant_id
                            AND search_wp.tenant_name ILIKE %s ESCAPE '\'
                    )
                )"""
            )
            params.extend([reference, pattern, pattern])

        query = f"""
            SELECT
                r.id,
                r.reference_number,
                {_EFFECTIVE_STATUS_SQL} as status,
                r.needed_by_date,
                r.created_at,
                r.cancelled_at,
                r.created_by_membership_id,
                count(*) over () as total,
                (SELECT max(rr_sent.sent_at) FROM rfq_recipient rr_sent
                 WHERE rr_sent.rfq_id = r.id) as sent_at,
                (SELECT count(*) FROM rfq_recipient rr WHERE rr.rfq_id = r.id) as recipient_count,
                (
                    SELECT count(*)
                    FROM rfq_response resp
                    JOIN rfq_recipient rr2 ON resp.rfq_recipient_id = rr2.id
                    WHERE rr2.rfq_id = r.id
                ) as response_count,
                (
                    SELECT coalesce(array_agg(pr.id ORDER BY pr.created_at, pr.id), '{{}}')
                    FROM purchase_request pr
                    JOIN rfq_response resp ON pr.source_rfq_response_id = resp.id
                    JOIN rfq_recipient rr3 ON resp.rfq_recipient_id = rr3.id
                    WHERE rr3.rfq_id = r.id
                ) as converted_purchase_request_ids,
                (
                    SELECT g.id FROM purchase_request_group g
                    WHERE g.tenant_id = r.tenant_id AND g.rfq_id = r.id
                ) as request_group_id,
                array(
                    SELECT coalesce(wp.tenant_name, cp.name)
                    FROM rfq_line l
                    JOIN workspace_product wp
                        ON wp.tenant_id = l.tenant_id AND wp.id = l.workspace_product_id
                    LEFT JOIN canonical_product cp ON cp.id = wp.canonical_product_id
                    WHERE l.tenant_id = r.tenant_id AND l.rfq_id = r.id
                    ORDER BY l.position, l.created_at, l.id
                    LIMIT 1
                ) as first_items,
                (
                    SELECT count(*) FROM rfq_line l
                    WHERE l.tenant_id = r.tenant_id AND l.rfq_id = r.id
                ) as item_count,
                {_REQUEST_WITHDRAWN_SQL} as request_withdrawn
            FROM rfq r
            WHERE {" AND ".join(query_filters)}
            ORDER BY {_LIST_SORT_SQL[sort]}
            LIMIT %s OFFSET %s
        """

        with _authenticated_db(self.settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(query, (*params, capped_limit + 1, offset))
                rows = cur.fetchall()

        has_next = len(rows) > capped_limit
        if has_next:
            rows = rows[:capped_limit]
            next_cursor = _encode_cursor(offset + capped_limit)
        else:
            next_cursor = None

        items = [
            RfqSummary.model_validate(
                {
                    **row,
                    "item_summary": {
                        "first_items": row["first_items"],
                        "item_count": row["item_count"],
                    },
                }
            )
            for row in rows
        ]
        total = rows[0]["total"] if rows else (0 if offset == 0 else None)
        return RfqList(items=items, next_cursor=next_cursor, total=total)


# Prices each reply the way the RFQ split does (services/optimiser repository.py
# read_current_advanced_offers): the reply's latest valid landed cost per product, scaled from its
# normalised base quantity to the RFQ's requested quantity (packs × the latest pack definition's
# base quantity, as build_rfq_split_request sizes the basket).
RFQ_LANDED_COSTS_SQL = """
with responses as (
  select r.id as response_id, r.quotation_id, rec.supplier_id
  from rfq_response r
  join rfq_recipient rec on rec.id = r.rfq_recipient_id and rec.tenant_id = r.tenant_id
  where r.tenant_id = %(tenant_id)s and rec.rfq_id = %(rfq_id)s
),
rfq_products as (
  select rl.workspace_product_id, sum(rl.quantity) as packs, pd.base_quantity
  from rfq_line rl
  left join lateral (
    select base_quantity from pack_definition
    where workspace_product_id = rl.workspace_product_id and tenant_id = rl.tenant_id
    order by created_at desc, id desc limit 1
  ) pd on true
  where rl.rfq_id = %(rfq_id)s and rl.tenant_id = %(tenant_id)s
  group by rl.workspace_product_id, pd.base_quantity
),
ranked as (
  select
    resp.response_id,
    md.matched_workspace_product_id as workspace_product_id,
    lc.total_amount / lc.normalised_base_quantity * (rp.packs * rp.base_quantity)
      as projected_total,
    lc.total_currency,
    row_number() over (
      partition by resp.response_id, md.matched_workspace_product_id
      order by lc.recorded_at desc, lc.id desc
    ) as rn
  from responses resp
  join quotation q on q.id = resp.quotation_id and q.tenant_id = %(tenant_id)s
  join quotation_line ql on ql.quotation_id = q.id and ql.tenant_id = q.tenant_id
  join current_match_decision md on md.quotation_line_id = ql.id
  join rfq_products rp on rp.workspace_product_id = md.matched_workspace_product_id
  join landed_cost lc
    on lc.match_decision_id = md.id and lc.quotation_line_id = ql.id
   and lc.tenant_id = q.tenant_id
  where q.status = 'reviewed'
    and rp.base_quantity is not null
    and lc.normalised_base_quantity > 0
    and (lc.valid_to is null or lc.valid_to >= now())
),
terms as (
  select distinct on (supplier_id)
    supplier_id,
    (delivery_fee_amount is not null
      or minimum_order_value_amount is not null
      or jsonb_array_length(quantity_tiers) > 0) as applies
  from supplier_commercial_term
  where tenant_id = %(tenant_id)s
    and supplier_id in (select supplier_id from responses)
    and effective_from <= now()
    and (effective_to is null or effective_to > now())
  order by supplier_id, effective_from desc, created_at desc, id desc
)
select resp.response_id, coalesce(t.applies, false) as terms_apply,
       rk.workspace_product_id, rk.projected_total, rk.total_currency,
       wp.tenant_name as product_name
from responses resp
left join terms t on t.supplier_id = resp.supplier_id
left join ranked rk on rk.response_id = resp.response_id and rk.rn = 1
left join workspace_product wp
  on wp.id = rk.workspace_product_id and wp.tenant_id = %(tenant_id)s
"""

# Replies with an RFQ product whose landed costs have all lapsed: RFQ_LANDED_COSTS_SQL leaves
# that product out, so the reply cannot be compared on landed cost (PPS-241).
RFQ_EXPIRED_RESPONSES_SQL = """
select distinct r.id as response_id
from rfq_response r
join rfq_recipient rec on rec.id = r.rfq_recipient_id and rec.tenant_id = r.tenant_id
join quotation q on q.id = r.quotation_id and q.tenant_id = r.tenant_id
join quotation_line ql on ql.quotation_id = q.id and ql.tenant_id = q.tenant_id
join current_match_decision md on md.quotation_line_id = ql.id
join landed_cost lc
  on lc.match_decision_id = md.id and lc.quotation_line_id = ql.id and lc.tenant_id = q.tenant_id
where r.tenant_id = %(tenant_id)s and rec.rfq_id = %(rfq_id)s
  and q.status = 'reviewed'
  and md.matched_workspace_product_id in (
    select workspace_product_id from rfq_line
    where rfq_id = %(rfq_id)s and tenant_id = %(tenant_id)s
  )
group by r.id, md.matched_workspace_product_id
having bool_and(lc.valid_to is not null and lc.valid_to < now())
"""

_MONEY_QUANT = Decimal("0.0001")


def _rfq_landed_costs(
    cur: psycopg.Cursor, *, tenant_id: uuid.UUID, rfq_id: uuid.UUID
) -> tuple[dict[uuid.UUID, list[RfqProductLandedCost]], dict[uuid.UUID, bool]]:
    cur.execute(RFQ_LANDED_COSTS_SQL, {"tenant_id": tenant_id, "rfq_id": rfq_id})
    landed: dict[uuid.UUID, list[RfqProductLandedCost]] = {}
    terms: dict[uuid.UUID, bool] = {}
    for row in cur.fetchall():
        terms[row["response_id"]] = bool(row["terms_apply"])
        if row["workspace_product_id"] is None:
            continue
        landed.setdefault(row["response_id"], []).append(
            RfqProductLandedCost(
                workspace_product_id=row["workspace_product_id"],
                product_name=row["product_name"],
                total_amount=Decimal(row["projected_total"]).quantize(
                    _MONEY_QUANT, rounding=ROUND_HALF_UP
                ),
                total_currency=row["total_currency"],
            )
        )
    return landed, terms


def _validate_guardrail_destination(
    cur: psycopg.Cursor,
    *,
    tenant_id: uuid.UUID,
    branch_id: uuid.UUID | None,
    cost_centre_id: uuid.UUID | None,
) -> None:
    """A guardrail's default branch and optional cost centre must be visible to the caller in
    their own workspace (RLS: another tenant's id reads as not found), and the cost centre must
    be an active one assigned to that branch (finding 38b)."""
    if branch_id is None:
        raise UnprocessableEntityError(details={"default_branch_id": "required"})
    cur.execute(
        "select 1 from branch where tenant_id = %s and id = %s",
        (tenant_id, branch_id),
    )
    if cur.fetchone() is None:
        raise NotFoundError(details={"resource": "branch"})
    if cost_centre_id is None:
        return
    cur.execute(
        "select branch_id, is_archived from cost_centre where tenant_id = %s and id = %s",
        (tenant_id, cost_centre_id),
    )
    cost_centre = cur.fetchone()
    if cost_centre is None:
        raise NotFoundError(details={"resource": "cost_centre"})
    if cost_centre["is_archived"]:
        raise UnprocessableEntityError(details={"default_cost_centre_id": "archived"})
    if cost_centre["branch_id"] != branch_id:
        raise UnprocessableEntityError(details={"default_cost_centre_id": "not_in_branch"})


def _lock_rfq_for_creator(cur: psycopg.Cursor, member: CurrentMember, rfq_id: uuid.UUID) -> dict:
    """Load and row-lock an RFQ the caller may mutate, BEFORE any side effect (email, delete).

    RLS makes another tenant's RFQ invisible (404). Within a tenant, `rfq_update` is
    creator-only while `rfq_select` also admits owners/buyers, so a non-creator can read a
    draft but would only fail at the final UPDATE — after suppliers were already emailed.
    Refuse up front instead (403).
    """
    cur.execute("select * from rfq where id = %s", (rfq_id,))
    row = cur.fetchone()
    if row is None:
        raise NotFoundError(details={"resource": "rfq"})
    if row["created_by_membership_id"] != member.membership_id:
        raise PermissionDeniedError(details={"resource": "rfq", "reason": "not_creator"})
    cur.execute("select * from rfq where id = %s for update", (rfq_id,))
    locked = cur.fetchone()
    if locked is None:
        raise NotFoundError(details={"resource": "rfq"})
    return locked


def _lock_rfq_for_sender(cur: psycopg.Cursor, member: CurrentMember, rfq_id: uuid.UUID) -> dict:
    """Load and row-lock an RFQ the caller may send or retry, BEFORE any side effect (email).

    The RFQ's creator or an active owner of the workspace may send (PPS-179). Any other
    member is refused up front (403 not_creator).
    """
    cur.execute("select * from rfq where id = %s", (rfq_id,))
    row = cur.fetchone()
    if row is None:
        raise NotFoundError(details={"resource": "rfq"})
    if member.role != "owner" and row["created_by_membership_id"] != member.membership_id:
        raise PermissionDeniedError(details={"resource": "rfq", "reason": "not_creator"})
    cur.execute("select * from rfq where id = %s for update", (rfq_id,))
    locked = cur.fetchone()
    if locked is None:
        raise NotFoundError(details={"resource": "rfq"})
    return locked


def _reminder_rfq_row(
    cur: psycopg.Cursor, member: CurrentMember, rfq_id: uuid.UUID, *, lock: bool
) -> dict:
    query = f"select r.*, {_EFFECTIVE_STATUS_SQL} as effective_status from rfq r where r.id = %s"
    cur.execute(query, (rfq_id,))
    row = cur.fetchone()
    if row is None:
        raise NotFoundError(details={"resource": "rfq"})
    if member.role != "owner" and row["created_by_membership_id"] != member.membership_id:
        raise PermissionDeniedError(details={"resource": "rfq", "reason": "not_creator"})
    if lock:
        cur.execute("select id from rfq where id = %s for update", (rfq_id,))
        if cur.fetchone() is None:
            raise NotFoundError(details={"resource": "rfq"})
        cur.execute(query, (rfq_id,))
        row = cur.fetchone()
    return row


def _fetch_reminder_recipient(
    cur: psycopg.Cursor, *, rfq_id: uuid.UUID, recipient_id: uuid.UUID
) -> dict:
    cur.execute(
        """select r.*, s.name as supplier_name,
                  s.contact_email as supplier_contact_email,
                  (select count(*) from rfq_response resp
                   where resp.tenant_id = r.tenant_id
                     and resp.rfq_recipient_id = r.id) as response_count,
                  """
        + _RECIPIENT_DELIVERY_COLUMNS
        + """
           from rfq_recipient r
           left join supplier s on s.id = r.supplier_id and s.tenant_id = r.tenant_id
           """
        + _RECIPIENT_DELIVERY_JOIN
        + """
           where r.rfq_id = %s and r.id = %s""",
        (rfq_id, recipient_id),
    )
    row = cur.fetchone()
    if row is None:
        raise NotFoundError(details={"resource": "rfq_recipient"})
    return row


def _reminder_block_reason(
    *,
    effective_status: str,
    needed_by_date: date,
    recipient: RfqRecipient,
    now: datetime,
) -> str | None:
    if effective_status not in ("sent", "responded") or needed_by_date < now.date():
        return "rfq_not_open"
    if recipient.status != "sent" or not recipient.outbound_message_id:
        return "not_delivered"
    if recipient.response_count > 0:
        return "replied"
    # PPS-285: Mailgun refuses an address that bounced before, so a reminder would be wasted. A
    # reply (a quote linked from another channel) still outranks the bounce.
    if recipient.delivery_status == "bounced":
        return "bounced"
    if recipient.sent_at is None or now - recipient.sent_at < timedelta(hours=24):
        return "too_early"
    if recipient.last_reminder_at is not None and now - recipient.last_reminder_at < timedelta(
        hours=24
    ):
        return "cooldown"
    if recipient.reminder_count >= 2:
        return "limit_reached"
    return None


def _reminder_reason(
    *,
    member: CurrentMember,
    created_by_membership_id: uuid.UUID,
    effective_status: str,
    needed_by_date: date,
    recipient: RfqRecipient,
    now: datetime,
) -> str | None:
    if member.role not in ("owner", "buyer"):
        return "not_permitted"
    if member.role == "buyer" and created_by_membership_id != member.membership_id:
        return "not_permitted"
    return _reminder_block_reason(
        effective_status=effective_status,
        needed_by_date=needed_by_date,
        recipient=recipient,
        now=now,
    )


def _reminder_recipient_response(
    member: CurrentMember, rfq_row: dict, recipient_row: dict
) -> RfqRecipient:
    recipient = RfqRecipient(**recipient_row)
    reason = _reminder_reason(
        member=member,
        created_by_membership_id=rfq_row["created_by_membership_id"],
        effective_status=str(rfq_row["effective_status"]),
        needed_by_date=rfq_row["needed_by_date"],
        recipient=recipient,
        now=datetime.now(UTC),
    )
    recipient.can_remind = reason is None
    recipient.remind_blocked_reason = reason
    return recipient


def _workspace_sender(
    reply_to: str | None,
    *,
    tenant_slug: str,
    ingestion_domain: str,
    sending_domain: str | None,
) -> str | None:
    """The address an RFQ email goes out from, or None to keep the mailer's `noreply@` default.

    `reply_to` is the workspace's stored inbound address, set only when email ingestion is
    enabled. A supplier's reply to it is captured, so it is the address they should see as the
    sender: some mail tools ignore `Reply-To` and answer the sender, and a reply to `noreply@`
    matches no workspace and is dropped.

    Two conditions, or the mail keeps `noreply@` and relies on `Reply-To`:

    - The stored address is the one the API mints for this workspace, `{slug}@` the inbound
      domain. A workspace owner can write `tenant_email_config.forwarding_address` through the
      Data API but not `tenant.slug`, so the stored value alone must not choose a sender identity
      on the shared domain.
    - The inbound domain is the sending domain, because Mailgun sends only from that domain.
    """
    if not reply_to or not sending_domain:
        return None
    if reply_to != f"{tenant_slug}@{ingestion_domain}":
        return None
    if ingestion_domain.strip().lower() != sending_domain.strip().lower():
        return None
    return reply_to


def _render_reminder(
    cur: psycopg.Cursor,
    *,
    member: CurrentMember,
    rfq_row: dict,
    recipient_row: dict,
) -> tuple[RenderedRfqEmail, str | None]:
    cur.execute("select name, default_locale from tenant where id = %s", (member.tenant_id,))
    tenant_row = cur.fetchone()
    cur.execute(
        "select contact_email, preferred_locale from supplier where id = %s",
        (recipient_row["supplier_id"],),
    )
    supplier_row = cur.fetchone() or {}
    locale = supplier_row.get("preferred_locale") or tenant_row["default_locale"]
    cur.execute(
        """select l.quantity, wp.tenant_name, cp.base_unit,
                  pd.pack_count, pd.unit_size
           from rfq_line l
           join workspace_product wp on wp.id = l.workspace_product_id
           left join canonical_product cp on cp.id = wp.canonical_product_id
           left join (
             select workspace_product_id, min(pack_count) as pack_count,
                    min(unit_size) as unit_size
             from pack_definition group by workspace_product_id
             having count(*) = 1
           ) pd on pd.workspace_product_id = wp.id
           where l.rfq_id = %s
           order by l.position, l.created_at, l.id""",
        (rfq_row["id"],),
    )
    email_lines = [
        RfqEmailLine(
            product_name=line["tenant_name"] or t("rfq.email.unknownProduct", locale),
            quantity=line["quantity"],
            unit_code=line["base_unit"] or "each",
            pack_count=line["pack_count"],
            unit_size=line["unit_size"],
        )
        for line in cur.fetchall()
    ]
    cur.execute("select * from tenant_email_config where tenant_id = %s", (member.tenant_id,))
    email_config_row = cur.fetchone()
    reply_to = None
    if email_config_row and email_config_row["enabled"]:
        reply_to = email_config_row["forwarding_address"]
    sent_at = recipient_row["sent_at"] or rfq_row["created_at"]
    rendered = render_reminder_email(
        tenant_name=tenant_row["name"],
        locale=locale,
        reference_number=rfq_row["reference_number"],
        sent_date=sent_at.date(),
        needed_by=rfq_row["needed_by_date"],
        lines=email_lines,
        reply_to=reply_to,
    )
    return rendered, reply_to


def _find_reminder_event(
    cur: psycopg.Cursor, tenant_id: uuid.UUID, idempotency_key: uuid.UUID
) -> dict | None:
    cur.execute(
        """select target from audit_event
           where tenant_id = %s and action = 'rfq.reminder_sent'
             and target->>'idempotency_key' = %s
           order by id desc limit 1""",
        (tenant_id, str(idempotency_key)),
    )
    return cur.fetchone()


def _cap_limit(limit: int) -> int:
    return max(1, min(limit, 100))


def _validate_recipients(
    cur: psycopg.Cursor, supplier_ids: list[uuid.UUID]
) -> tuple[list[dict], list[uuid.UUID]]:
    rejected: list[dict] = []
    valid: list[uuid.UUID] = []
    for supplier_id in dict.fromkeys(supplier_ids):
        cur.execute("select id, contact_email from supplier where id = %s", (supplier_id,))
        row = cur.fetchone()
        if row is None:
            rejected.append({"supplier_id": str(supplier_id), "reason": "not_found"})
        elif not row.get("contact_email"):
            rejected.append({"supplier_id": str(supplier_id), "reason": "missing_contact_email"})
        else:
            valid.append(supplier_id)
    return rejected, valid


def _encode_cursor(offset: int) -> str:
    raw = json.dumps({"offset": offset}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_cursor(cursor: str | None) -> int:
    if cursor is None:
        return 0
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        payload = json.loads(raw.decode("utf-8"))
        offset = payload["offset"]
        if type(offset) is not int or not 0 <= offset <= 1_000_000:
            raise ValueError("Invalid cursor offset")
        return offset
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise UnprocessableEntityError(details={"cursor": "invalid_format"}) from exc


def get_rfq_service() -> RfqService:
    from procurepilot_api.config import get_settings

    return RfqService(settings=get_settings())
