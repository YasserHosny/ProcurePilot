from __future__ import annotations

import json
import logging
from uuid import UUID

from procurepilot_api import db
from procurepilot_api.config import Settings

logger = logging.getLogger(__name__)


def enqueue_guardrail_evaluation(
    settings: Settings, *, tenant_id: UUID, quotation_id: UUID
) -> None:
    """Best-effort enqueue after a match decision is durably created."""
    try:
        with db.connect(settings.database_url.get_secret_value()) as conn:
            with conn.cursor() as cur:
                cur.execute("set local role service_role")
                cur.execute(
                    """
                    insert into ingestion_jobs (tenant_id, job_type, payload)
                    select %s, 'guardrail_eval', %s::jsonb
                    where exists (
                      select 1 from rfq_response
                      where tenant_id = %s and quotation_id = %s
                    )
                    """,
                    (
                        tenant_id,
                        json.dumps({"quotation_id": str(quotation_id)}),
                        tenant_id,
                        quotation_id,
                    ),
                )
            conn.commit()
    except Exception:
        logger.exception(
            "Failed to enqueue guardrail evaluation for quotation %s", quotation_id
        )


def enqueue_past_due_guardrail_evaluations(settings: Settings) -> int:
    """PPS-244: queue one guardrail evaluation for each RFQ whose needed-by date has passed.

    A guardrail waits until every supplier the RFQ was sent to has replied, or the needed-by date
    has passed (ADR-019). Nothing else re-evaluates on that date, so a periodic sweep does: for an
    open RFQ in a workspace with an enabled guardrail, past its date, with a supplier still unheard
    from, it queues an evaluation keyed by the RFQ, once (none queued since the date passed).
    Returns how many it queued; failures are logged, not raised.
    """
    try:
        with db.connect(settings.database_url.get_secret_value()) as conn:
            with conn.cursor() as cur:
                # Two workers sweeping at once would both pass the "none queued" check below.
                cur.execute(
                    "select pg_advisory_xact_lock(hashtextextended('guardrail-due-sweep', 0))"
                )
                cur.execute("set local role service_role")
                cur.execute(
                    """
                    insert into ingestion_jobs (tenant_id, job_type, payload)
                    select r.tenant_id, 'guardrail_eval', jsonb_build_object('rfq_id', r.id::text)
                    from rfq r
                    where r.status = 'responded'
                      and r.needed_by_date < current_date
                      and exists (
                        select 1 from auto_preparation_guardrail g
                        where g.tenant_id = r.tenant_id and g.enabled
                      )
                      and exists (
                        select 1 from rfq_recipient rec
                        where rec.tenant_id = r.tenant_id and rec.rfq_id = r.id
                          and rec.status = 'sent'
                          and not exists (
                            select 1 from rfq_response resp
                            where resp.tenant_id = rec.tenant_id
                              and resp.rfq_recipient_id = rec.id
                          )
                      )
                      and not exists (
                        select 1 from ingestion_jobs j
                        where j.tenant_id = r.tenant_id and j.job_type = 'guardrail_eval'
                          and j.payload->>'rfq_id' = r.id::text
                          and j.created_at >= r.needed_by_date + 1
                      )
                    """
                )
                queued = cur.rowcount
            conn.commit()
        if queued:
            logger.info(
                "Queued %s guardrail evaluations for RFQs past their needed-by date", queued
            )
        return queued
    except Exception:
        logger.exception("Failed to queue guardrail evaluations for past-due RFQs")
        return 0
