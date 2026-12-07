from __future__ import annotations

import hashlib
import json
import logging
import os
from uuid import UUID, uuid4, uuid5

import psycopg
from psycopg.rows import dict_row
from supabase import Client, create_client

from procurepilot_api import db
from procurepilot_api.config import Settings
from procurepilot_api.modules.ingestion.email_parser import (
    EmailParseError,
    InboundEmail,
    ParsedAttachment,
    parse_email,
)
from procurepilot_api.modules.ingestion.extraction import enqueue_extraction as _enqueue_extraction
from procurepilot_api.modules.ingestion.extraction import release_failed_enqueue
from procurepilot_api.modules.ingestion.matcher import match_supplier
from procurepilot_api.modules.rfq.auto_prepared_email import render_auto_prepared_email
from procurepilot_api.modules.rfq.guardrail_evaluation import compute_guardrail_evaluation
from procurepilot_api.modules.rfq.guardrails import AutoPreparationGuardrail
from procurepilot_api.shared.audit import AuditEventCreate, AuditOutcome, get_audit_writer
from procurepilot_api.shared.i18n import t
from procurepilot_api.shared.logging import get_trace_id
from procurepilot_api.shared.mailer import FakeMailer, MailgunMailer
from procurepilot_api.shared.storage_keys import display_filename, safe_object_name

logger = logging.getLogger(__name__)

# R4.3 Phase 6 (T035): namespace for the deterministic idempotency key a guardrail firing
# passes through to RfqService.prepare_request() -> RequestsService.create_request().
GUARDRAIL_PREPARE_NAMESPACE = UUID("2f6f9f0a-2f0e-4c9e-9a5a-2b6e6d3a2f8a")

# T011 (research R4, R2, spec.md acceptance scenarios 1-5): the email-ingestion orchestrator.
# Runs inside the worker (T012), never inline in the webhook request — the webhook (T014) only
# validates, rate-limits, and enqueues.
#
# Schema realities this orchestrator works within, found and documented during implementation
# rather than assumed from the spec docs:
# - `quotation.document_id` is a single required FK — there is no document<->quotation join
#   table, so one quotation can only ever have ONE primary document under the current schema,
#   and `extraction_job` enforces a unique active job per quotation.
#   spec.md acceptance scenario 2 ("each attachment produces a separate document record linked
#   to the same quotation") is only partly deliverable as a result: every attachment is uploaded
#   and stored as its own `document` row (for audit/replay, closing the data-loss gap), but only
#   the primary (first) attachment is wired to a quotation via `quotation.document_id` and queued
#   for extraction. This remains a real, deliberately-scoped product limitation — secondary
#   attachments are preserved in storage and the document table, but are not linked to the
#   quotation and do not produce extraction results, pending a bigger design decision
#   (either a join table, or one quotation per attachment).
# - Storage path reuses the EXISTING `document.storage_path` shape
#   (`tenants/{tenant_id}/quotations/{document_id}/{filename}`), not the
#   `{tenant_id}/ingestion/email/...` shape data-model.md proposed — the `document` table's own
#   `document_storage_path_tenant_prefixed` CHECK constraint only allows the former, and widening
#   it for no functional reason (source_channel already distinguishes provenance) would be
#   invasive for no benefit.


def process_inbound_email(
    settings: Settings,
    *,
    tenant_id: UUID,
    raw_email_bytes: bytes,
    raw_email_ref: str | None,
) -> dict[str, object]:
    try:
        email_data = parse_email(raw_email_bytes)
    except EmailParseError as exc:
        logger.error("Failed to parse inbound email for tenant %s: %s", tenant_id, exc)
        return {"status": "rejected", "reason": str(exc)}

    with db.connect(settings.database_url.get_secret_value()) as conn:
        _act_as_tenant(conn, tenant_id)

        log_id = _insert_email_log_row(
            conn, tenant_id=tenant_id, email_data=email_data, raw_email_ref=raw_email_ref
        )
        if log_id is None:
            conn.commit()
            _record_audit(
                tenant_id=tenant_id,
                action="email_duplicate",
                target={"message_id": email_data.message_id},
                outcome="success",
            )
            return {"status": "duplicate", "message_id": email_data.message_id}

        try:
            rejection = _validate_content(settings, email_data)
            if rejection is not None:
                _mark_log_terminal(conn, log_id, status="rejected", error_message=rejection)
                conn.commit()
                _record_audit(
                    tenant_id=tenant_id,
                    action="email_rejected",
                    target={"message_id": email_data.message_id, "reason": rejection},
                    outcome="refused",
                )
                return {"status": "rejected", "reason": rejection}

            supplier_id, match_method = match_supplier(
                conn,
                tenant_id=tenant_id,
                from_address=email_data.from_address,
                from_domain=email_data.from_domain,
                in_reply_to=email_data.in_reply_to,
                references=email_data.references,
            )

            from procurepilot_api.modules.rfq.response_matching import match_rfq_response

            matched_rfq_recipient_id = None
            matched_rfq_id = None

            with conn.cursor(row_factory=dict_row) as service_cur:
                service_cur.execute("set local role service_role")
                service_cur.execute(
                    """
                    select id, outbound_message_id, rfq_id, supplier_id
                    from rfq_recipient
                    where tenant_id = %s and outbound_message_id is not null
                    """,
                    (tenant_id,),
                )
                open_recipients = service_cur.fetchall()

                matched_rfq_recipient_id = match_rfq_response(
                    in_reply_to=email_data.in_reply_to,
                    references=email_data.references,
                    open_recipients=open_recipients,
                )

                if matched_rfq_recipient_id:
                    for rec in open_recipients:
                        if rec["id"] == matched_rfq_recipient_id:
                            matched_rfq_id = rec["rfq_id"]
                            # We know exactly which supplier the RFQ was sent to.
                            supplier_id = rec["supplier_id"]
                            match_method = "rfq_reply"
                            break

            _act_as_tenant(conn, tenant_id)

            document_id, mime_type, filename = _store_primary_document(
                settings, conn, tenant_id=tenant_id, email_data=email_data
            )

            quotation_id = _insert_quotation(
                conn,
                tenant_id=tenant_id,
                document_id=document_id,
                supplier_id=supplier_id,
                ingestion_email_id=log_id,
            )

            job_id = _insert_extraction_job(conn, tenant_id=tenant_id, quotation_id=quotation_id)

            if matched_rfq_recipient_id and matched_rfq_id:
                with conn.cursor() as service_cur:
                    service_cur.execute("set local role service_role")
                    service_cur.execute(
                        """
                        insert into rfq_response (tenant_id, rfq_recipient_id, quotation_id)
                        values (%s, %s, %s)
                        """,
                        (tenant_id, matched_rfq_recipient_id, quotation_id),
                    )
                    service_cur.execute(
                        """
                        update rfq
                        set status = 'responded'
                        where tenant_id = %s and id = %s and status = 'sent'
                          and needed_by_date >= current_date
                        """,
                        (tenant_id, matched_rfq_id),
                    )
                    service_cur.execute(
                        "select record_audit_event(%s, 'success'::audit_outcome, "
                        "%s, null, %s, %s::jsonb, null)",
                        (
                            "rfq.response_received",
                            tenant_id,
                            "ingestion-worker@procurepilot.local",
                            json.dumps(
                                {
                                    "rfq_id": str(matched_rfq_id),
                                    "rfq_recipient_id": str(matched_rfq_recipient_id),
                                    "quotation_id": str(quotation_id),
                                }
                            ),
                        ),
                    )
                _act_as_tenant(conn, tenant_id)

            _mark_log_completed(
                conn,
                log_id,
                quotation_id=quotation_id,
                supplier_id=supplier_id,
                match_method=match_method,
                attachment_count=len(email_data.attachments),
            )
            conn.commit()
        except Exception as exc:
            conn.rollback()
            safe_reason = " ".join(str(exc).split())[:500] or "Inbound email processing failed"
            try:
                _act_as_tenant(conn, tenant_id)
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        insert into ingestion_email_log
                          (tenant_id, message_id, from_address, from_domain, subject,
                           in_reply_to, references_list, raw_email_ref, attachment_count,
                           status, error_message, processed_at)
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'failed', %s, now())
                        on conflict (tenant_id, message_id) do update
                        set status = 'failed', error_message = excluded.error_message,
                            processed_at = now()
                        where ingestion_email_log.status = 'failed'
                        """,
                        (
                            tenant_id,
                            email_data.message_id,
                            email_data.from_address,
                            email_data.from_domain,
                            email_data.subject,
                            email_data.in_reply_to,
                            email_data.references,
                            raw_email_ref,
                            len(email_data.attachments),
                            safe_reason,
                        ),
                    )
                conn.commit()
            except Exception:
                logger.exception(
                    "Could not persist failed inbound email log for tenant %s message %s",
                    tenant_id,
                    email_data.message_id,
                )
            raise

    try:
        _enqueue_extraction(
            settings,
            job_id=job_id,
            tenant_id=tenant_id,
            quotation_id=quotation_id,
            document_id=document_id,
        )
    except Exception:
        logger.exception("Failed to enqueue extraction for quotation %s", quotation_id)
        # The quotation and document are already durably created; releasing the job puts the
        # quotation back to pending so POST /quotations/{id}/extract can queue it again, the same
        # recovery a manually-uploaded quotation gets (extraction/service.py's compensation).
        try:
            with db.connect(settings.database_url.get_secret_value()) as conn:
                _act_as_tenant(conn, tenant_id)
                release_failed_enqueue(conn, job_id=job_id, quotation_id=quotation_id)
                conn.commit()
        except Exception:
            logger.exception("Could not release failed extraction job %s", job_id)

    _record_audit(
        tenant_id=tenant_id,
        action="email_received",
        target={
            "message_id": email_data.message_id,
            "quotation_id": str(quotation_id),
            "attachment_count": len(email_data.attachments),
        },
        outcome="success",
    )
    _record_audit(
        tenant_id=tenant_id,
        action="email_supplier_matched" if supplier_id else "email_supplier_unmatched",
        target={"quotation_id": str(quotation_id), "match_method": match_method},
        outcome="success",
    )

    if supplier_id is None:
        with db.connect(settings.database_url.get_secret_value()) as conn:
            _act_as_tenant(conn, tenant_id)
            _insert_unmatched_review_task(conn, tenant_id=tenant_id, quotation_id=quotation_id)
            conn.commit()

    return {
        "status": "completed",
        "quotation_id": str(quotation_id),
        "document_id": str(document_id),
        "supplier_id": str(supplier_id) if supplier_id else None,
        "match_method": match_method,
    }


def _act_as_tenant(conn: psycopg.Connection, tenant_id: UUID) -> None:
    with conn.cursor() as cur:
        cur.execute("set local role authenticated")
        cur.execute(
            "select set_config('request.jwt.claims', %s, true)",
            (json.dumps({"tenant_id": str(tenant_id), "role": "authenticated"}),),
        )


def _guardrail_cost_centre(
    cur: psycopg.Cursor, *, tenant_id: UUID, guardrail: AutoPreparationGuardrail
) -> UUID | None:
    """The guardrail's default cost centre, if it is still active and still on the guardrail's
    default branch. It was checked when the guardrail was saved, but a cost centre can be
    archived or moved to another branch later; preparing without one beats charging the draft
    to the wrong place, and the owner reviews the draft before it goes anywhere."""
    if guardrail.default_cost_centre_id is None:
        return None
    cur.execute(
        "select 1 from cost_centre where tenant_id = %s and id = %s and branch_id = %s "
        "and not is_archived",
        (tenant_id, guardrail.default_cost_centre_id, guardrail.default_branch_id),
    )
    if cur.fetchone() is None:
        logger.warning(
            "Guardrail %s default cost centre is archived or no longer on its branch",
            guardrail.id,
        )
        return None
    return guardrail.default_cost_centre_id


def _email_guardrail_owner(
    settings: Settings,
    *,
    to: str,
    workspace_name: str,
    supplier_name: str | None,
    locale: str,
    purchase_request_id: UUID,
) -> str:
    """Email the guardrail's owner that a draft request is waiting, through the same mailer
    RFQs and invitations use. Phone push is not used: its sender is still a stub that never
    delivers (devices/push_job.py). Returns the delivery outcome, which is also logged."""
    mode = os.environ.get("RFQ_MAILER_MODE", settings.rfq_mailer_mode)
    if mode == "mailgun" and not (settings.mailgun_api_key and settings.mailgun_sending_domain):
        logger.warning(
            "auto-prepared request owner email not sent: Mailgun is not configured",
            extra={"purchase_request_id": str(purchase_request_id)},
        )
        return "not_configured"
    origin = settings.web_origin or settings.api_cors_origins[0]
    rendered = render_auto_prepared_email(
        workspace_name=workspace_name,
        supplier_name=supplier_name or t("requests.autoPrepared.unknownSupplier", locale),
        request_url=f"{origin.rstrip('/')}/requests/{purchase_request_id}",
        locale=locale,
    )
    try:
        mailer = MailgunMailer() if mode == "mailgun" else FakeMailer()
        mailer.send(
            to=to,
            subject=rendered.subject,
            body=rendered.text,
            html=rendered.html,
            from_name=rendered.from_name,
        )
    except Exception:
        logger.exception(
            "auto-prepared request owner email failed",
            extra={"purchase_request_id": str(purchase_request_id)},
        )
        return "failed"
    logger.info(
        "auto-prepared request owner emailed",
        extra={"purchase_request_id": str(purchase_request_id), "mailer_mode": mode},
    )
    return "sent"


def _evaluate_guardrails_for_rfq(
    settings: Settings,
    conn: psycopg.Connection,
    *,
    tenant_id: UUID,
    rfq_id: UUID,
) -> None:
    """T035 (R4.3 Phase 6, ADR-019): at match-decision time, check whether an enabled guardrail's
    conditions are now met and, if exactly one is, auto-prepare a draft purchase request by
    calling the SAME `RfqService.prepare_request()` a human's manual preparation uses -- acting
    as the guardrail's own creator (an owner). Never creates, submits, or transmits anything
    beyond that draft; never bypasses the approval queue."""
    advisory_key = f"{tenant_id}:{rfq_id}"
    committed = False
    try:
        with conn.cursor() as cur:
            cur.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (advisory_key,))
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("set local role service_role")
            snapshot = compute_guardrail_evaluation(cur, tenant_id=tenant_id, rfq_id=rfq_id)
            if (
                snapshot is None
                or snapshot.rfq_status == "converted"
                or snapshot.responses_pending
                or snapshot.awaiting_replies
            ):
                return
            fires = [
                (g, snapshot.decisions[g.id])
                for g in snapshot.guardrails
                if snapshot.decisions[g.id].fired
            ]
            if len(fires) != 1:
                # More than one guardrail firing for the same response is ambiguous -- the same
                # "don't guess when the outcome isn't singular" principle as a tie between
                # responses.
                return
            guardrail, decision = fires[0]
            winning_response_id = decision.winning_response_id

            # The transaction-level advisory lock acquired before any reads serializes evaluators
            # for this tenant/RFQ while prepare_request() uses its own connection to update the RFQ.
            # Being transaction-scoped (pg_advisory_xact_lock), it holds across the evaluation,
            # draft preparation, and the insertion of event and audit rows. When conn.commit()
            # finishes the transaction, the lock is atomically released by PostgreSQL. If the
            # evaluation returns early or raises, the outer finally rolls back the transaction,
            # releasing the lock immediately without leaking a session-level lock under a
            # transaction-mode pooler (e.g. Supavisor).
            cur.execute(
                "select 1 from auto_preparation_event where tenant_id = %s and guardrail_id = %s "
                "and rfq_response_id = %s",
                (tenant_id, guardrail.id, winning_response_id),
            )
            if cur.fetchone():
                return
            cur.execute(
                "select user_id, email from membership where id = %s and tenant_id = %s",
                (guardrail.created_by_membership_id, tenant_id),
            )
            member_row = cur.fetchone()
            if not member_row:
                logger.error("Guardrail %s creator membership no longer exists", guardrail.id)
                return

            from procurepilot_api.deps import CurrentMember
            from procurepilot_api.modules.rfq.service import RfqService

            # Acting as the guardrail's own creator (an owner), not an anonymous system actor --
            # but there is no real, signed user session to authenticate the PostgREST call
            # RfqService.prepare_request() -> RequestsService.create_request() makes. Minting a
            # synthetic per-user JWT was tried and doesn't work against this stack's JWKS (its
            # HS256 key carries no `kid`, so PostgREST can't match a hand-signed token to it).
            # The service-role key is this app's own existing credential for exactly this kind of
            # system-initiated write -- it authenticates the PostgREST call itself (bypassing RLS,
            # like `set local role service_role` does at the raw-SQL layer elsewhere in this file),
            # while every actual field value (tenant_id, requested_by_membership_id, branch_id...)
            # still comes from the `member`/`payload` this function constructs, not from the token.
            token = settings.supabase_service_role_key.get_secret_value()

            member = CurrentMember(
                user_id=member_row["user_id"],
                tenant_id=tenant_id,
                membership_id=guardrail.created_by_membership_id,
                email=member_row["email"],
                role="owner",
            )
            cost_centre_id = _guardrail_cost_centre(cur, tenant_id=tenant_id, guardrail=guardrail)
            supplier_id = next(
                (
                    candidate.supplier_id
                    for candidate in snapshot.candidates
                    if candidate.rfq_response_id == winning_response_id
                ),
                None,
            )
            # Deterministic per (tenant, rfq, guardrail): a retry over the same RFQ+guardrail
            # combination must replay, not duplicate -- prepare_request()/create_request() already
            # handle idempotent replay given a stable key, so derive one instead of a fresh uuid4().
            idem_key = uuid5(GUARDRAIL_PREPARE_NAMESPACE, f"{tenant_id}:{rfq_id}:{guardrail.id}")
            result = RfqService(settings).prepare_request(
                bearer_token=token,
                member=member,
                rfq_id=rfq_id,
                rfq_response_id=winning_response_id,
                branch_id=guardrail.default_branch_id,
                cost_centre_id=cost_centre_id,
                required_by_date=snapshot.needed_by_date,
                idempotency_key=idem_key,
            )
            cur.execute(
                "insert into auto_preparation_event "
                "(tenant_id, guardrail_id, rfq_response_id, purchase_request_id, rfq_id, "
                "supplier_id) values (%s, %s, %s, %s, %s, %s)",
                (
                    tenant_id,
                    guardrail.id,
                    winning_response_id,
                    result.purchase_request_id,
                    rfq_id,
                    supplier_id,
                ),
            )
            cur.execute(
                "select t.name as workspace_name, "
                "coalesce(m.preferred_locale, t.default_locale) as locale, "
                "(select s.name from supplier s where s.tenant_id = t.id and s.id = %s) "
                "as supplier_name "
                "from tenant t join membership m on m.tenant_id = t.id and m.id = %s "
                "where t.id = %s",
                (supplier_id, guardrail.created_by_membership_id, tenant_id),
            )
            notice = cur.fetchone()
            cur.execute(
                "select record_audit_event(%s, 'success'::audit_outcome, %s, null, %s, "
                "%s::jsonb, null)",
                (
                    "rfq.auto_prepared",
                    tenant_id,
                    "ingestion-worker@procurepilot.local",
                    json.dumps(
                        {
                            "rfq_id": str(rfq_id),
                            "guardrail_id": str(guardrail.id),
                            "rfq_response_id": str(winning_response_id),
                            "purchase_request_id": str(result.purchase_request_id),
                        }
                    ),
                ),
            )
            conn.commit()
            committed = True
            # Finding 38a: tell the guardrail's owner, after the draft is committed. A failed
            # email never undoes the preparation; the request page and list mark it either way.
            if notice is not None:
                _email_guardrail_owner(
                    settings,
                    to=str(member_row["email"]),
                    workspace_name=str(notice["workspace_name"]),
                    supplier_name=notice["supplier_name"],
                    locale=str(notice["locale"]),
                    purchase_request_id=result.purchase_request_id,
                )
    finally:
        if not committed:
            try:
                conn.rollback()
            except Exception:
                logger.exception(
                    "Failed to rollback guardrail evaluation transaction for RFQ %s", rfq_id
                )


def _validate_content(settings: Settings, email_data: InboundEmail) -> str | None:
    if not email_data.attachments and not email_data.body_text:
        return "empty_email_no_content"

    total_bytes = sum(a.size_bytes for a in email_data.attachments)
    if total_bytes > settings.ingestion_max_email_bytes:
        return "email_too_large"

    for attachment in email_data.attachments:
        if attachment.size_bytes > settings.ingestion_max_attachment_bytes:
            return "attachment_too_large"
        if attachment.content_type_mismatch:
            return "attachment_content_type_mismatch"

    return None


def _insert_email_log_row(
    conn: psycopg.Connection,
    *,
    tenant_id: UUID,
    email_data: InboundEmail,
    raw_email_ref: str | None,
) -> UUID | None:
    """Returns the new row's id, or None if this message_id was already processed for this
    tenant (R4) — the unique constraint is the authoritative dedup check, not a pre-check
    query, so a race between two webhook deliveries of the same email can never both succeed."""
    try:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                insert into ingestion_email_log
                  (tenant_id, message_id, from_address, from_domain, subject, in_reply_to,
                   references_list, status, attachment_count, raw_email_ref)
                values (%(tenant_id)s, %(message_id)s, %(from_address)s, %(from_domain)s,
                        %(subject)s, %(in_reply_to)s, %(references_list)s, 'processing',
                        %(attachment_count)s, %(raw_email_ref)s)
                returning id
                """,
                {
                    "tenant_id": tenant_id,
                    "message_id": email_data.message_id,
                    "from_address": email_data.from_address,
                    "from_domain": email_data.from_domain,
                    "subject": email_data.subject,
                    "in_reply_to": email_data.in_reply_to,
                    "references_list": email_data.references,
                    "attachment_count": len(email_data.attachments),
                    "raw_email_ref": raw_email_ref,
                },
            )
            row = cur.fetchone()
        return UUID(str(row["id"]))
    except psycopg.errors.UniqueViolation:
        conn.rollback()
        _act_as_tenant(conn, tenant_id)
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "select id, status from ingestion_email_log "
                "where tenant_id = %s and message_id = %s for update",
                (tenant_id, email_data.message_id),
            )
            existing = cur.fetchone()
            if existing is None:
                return None
            if existing["status"] == "failed":
                cur.execute(
                    "update ingestion_email_log set status = 'processing', error_message = null, "
                    "processed_at = null where id = %s returning id",
                    (existing["id"],),
                )
                return UUID(str(cur.fetchone()["id"]))
        return None


def _mark_log_terminal(
    conn: psycopg.Connection, log_id: UUID, *, status: str, error_message: str
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            update ingestion_email_log
            set status = %s, error_message = %s, processed_at = now()
            where id = %s
            """,
            (status, error_message, log_id),
        )


def _mark_log_completed(
    conn: psycopg.Connection,
    log_id: UUID,
    *,
    quotation_id: UUID,
    supplier_id: UUID | None,
    match_method: str | None,
    attachment_count: int,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            update ingestion_email_log
            set status = 'completed',
                processed_at = now(),
                quotation_id = %s,
                supplier_id = %s,
                match_method = %s,
                attachment_count = %s
            where id = %s
            """,
            (quotation_id, supplier_id, match_method, attachment_count, log_id),
        )


def _primary_content(email_data: InboundEmail) -> tuple[bytes, str, str]:
    """Returns (content, mime_type, filename) for whichever attachment (the first) or the body
    text becomes the quotation's one primary document."""
    if email_data.attachments:
        attachment: ParsedAttachment = email_data.attachments[0]
        return attachment.content, attachment.declared_content_type, attachment.filename
    body = (email_data.body_text or "").encode("utf-8")
    return body, "text/plain", "email-body.txt"


def _store_primary_document(
    settings: Settings,
    conn: psycopg.Connection,
    *,
    tenant_id: UUID,
    email_data: InboundEmail,
) -> tuple[UUID, str, str]:
    content, mime_type, filename = _primary_content(email_data)
    document_id = uuid4()
    storage_path = f"tenants/{tenant_id}/quotations/{document_id}/{safe_object_name(filename)}"
    bucket = settings.quotation_documents_bucket

    client = create_client(
        settings.supabase_url, settings.supabase_service_role_key.get_secret_value()
    )
    client.storage.from_(bucket).upload(
        storage_path, content, {"content-type": mime_type, "upsert": "true"}
    )

    content_hash = hashlib.sha256(content).hexdigest()
    with conn.cursor() as cur:
        # `document.created_by` is NOT NULL — there is no human actor for a system-ingested
        # document, so it is attributed to whichever member configured email ingestion for this
        # tenant (tenant_email_config.created_by), the closest real accountable party.
        cur.execute(
            """
            insert into document
              (id, tenant_id, storage_bucket, storage_path, mime_type, content_hash,
               source_channel, status, created_by, original_filename)
            values (%s, %s, %s, %s, %s, %s, 'email', 'uploaded',
                    (select created_by from tenant_email_config where tenant_id = %s), %s)
            """,
            (
                document_id,
                tenant_id,
                bucket,
                storage_path,
                mime_type,
                content_hash,
                tenant_id,
                display_filename(filename, fallback="email-attachment"),
            ),
        )

    _store_secondary_documents(
        settings,
        conn,
        client=client,
        tenant_id=tenant_id,
        attachments=email_data.attachments[1:],
    )

    return document_id, mime_type, filename


def _store_secondary_documents(
    settings: Settings,
    conn: psycopg.Connection,
    *,
    client: Client,
    tenant_id: UUID,
    attachments: list[ParsedAttachment],
) -> None:
    bucket = settings.quotation_documents_bucket
    for attachment in attachments:
        try:
            document_id = uuid4()
            storage_name = safe_object_name(attachment.filename)
            storage_path = f"tenants/{tenant_id}/quotations/{document_id}/{storage_name}"
            client.storage.from_(bucket).upload(
                storage_path,
                attachment.content,
                {"content-type": attachment.declared_content_type, "upsert": "true"},
            )
            content_hash = hashlib.sha256(attachment.content).hexdigest()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        insert into document
                          (id, tenant_id, storage_bucket, storage_path, mime_type, content_hash,
                           source_channel, status, created_by, original_filename)
                        values (%s, %s, %s, %s, %s, %s, 'email', 'uploaded',
                                (select created_by from tenant_email_config
                                 where tenant_id = %s), %s)
                        """,
                        (
                            document_id,
                            tenant_id,
                            bucket,
                            storage_path,
                            attachment.declared_content_type,
                            content_hash,
                            tenant_id,
                            display_filename(attachment.filename, fallback="email-attachment"),
                        ),
                    )
        except Exception:
            logger.warning(
                "Failed to store secondary attachment %s for tenant %s; continuing",
                attachment.filename,
                tenant_id,
                exc_info=True,
            )


def _insert_quotation(
    conn: psycopg.Connection,
    *,
    tenant_id: UUID,
    document_id: UUID,
    supplier_id: UUID | None,
    ingestion_email_id: UUID,
) -> UUID:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            insert into quotation
              (tenant_id, document_id, supplier_id, status, source, ingestion_email_id)
            values (%s, %s, %s, 'extracting', 'email', %s)
            returning id
            """,
            (tenant_id, document_id, supplier_id, ingestion_email_id),
        )
        row = cur.fetchone()
    return UUID(str(row["id"]))


def _insert_extraction_job(
    conn: psycopg.Connection, *, tenant_id: UUID, quotation_id: UUID
) -> UUID:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            insert into extraction_job (tenant_id, quotation_id, status)
            values (%s, %s, 'queued')
            returning id
            """,
            (tenant_id, quotation_id),
        )
        row = cur.fetchone()
    return UUID(str(row["id"]))


def _insert_unmatched_review_task(
    conn: psycopg.Connection, *, tenant_id: UUID, quotation_id: UUID
) -> None:
    # No review_task_reason value names "supplier unmatched" specifically; 'review_required' is
    # the closest existing generic fit and adding a new enum value for one reason string is not
    # worth another migration.
    with conn.cursor() as cur:
        cur.execute(
            """
            insert into review_task (tenant_id, quotation_id, status, priority, reason)
            values (%s, %s, 'open', 'normal', 'review_required')
            on conflict do nothing
            """,
            (tenant_id, quotation_id),
        )


def _record_audit(
    *, tenant_id: UUID, action: str, target: dict[str, object], outcome: AuditOutcome
) -> None:
    try:
        get_audit_writer().record(
            AuditEventCreate(
                tenant_id=tenant_id,
                actor_email="ingestion-worker@procurepilot.local",
                action=action,
                target=target,
                outcome=outcome,
                trace_id=get_trace_id(),
            )
        )
    except Exception:
        logger.exception("Failed to record ingestion audit event: %s", action)
