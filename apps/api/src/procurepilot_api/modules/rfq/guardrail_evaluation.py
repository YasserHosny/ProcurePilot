"""Read-only RFQ guardrail evaluation shared by the worker and response API."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg

from procurepilot_api.modules.catalogue.normalisation import normalised_base_quantity
from procurepilot_api.modules.requests.valuation import estimate_from_source_response
from procurepilot_api.modules.rfq.guardrails import (
    MIXED_CURRENCIES,
    AutoPreparationGuardrail,
    GuardrailCandidate,
    GuardrailCandidateLine,
    GuardrailDecision,
    GuardrailEvaluationInput,
    SplitHold,
    evaluate_guardrail,
    split_hold,
)
from procurepilot_api.modules.rfq.landed_costs import (
    rfq_expired_response_ids,
    rfq_landed_costs,
)


@dataclass
class GuardrailEvaluationSnapshot:
    rfq_status: str
    needed_by_date: date
    guardrails: list[AutoPreparationGuardrail]
    total_response_count: int
    candidates: list[GuardrailCandidate]
    recent_average_price_by_product: dict[UUID, Decimal]
    decisions: dict[UUID, GuardrailDecision]
    responses_pending: bool
    # PPS-244: suppliers the RFQ was emailed to who haven't replied, out of those who can reply.
    # Until they all reply or the needed-by date passes, the guardrail waits.
    awaiting_reply_count: int = 0
    recipient_count: int = 0
    awaiting_replies: bool = False
    # PPS-148: guardrails that would have fired but hold, because a split is cheaper enough.
    split_holds: dict[UUID, SplitHold] = field(default_factory=dict)


def compute_guardrail_evaluation(
    cur: psycopg.Cursor[Any],
    *,
    tenant_id: UUID,
    rfq_id: UUID,
) -> GuardrailEvaluationSnapshot | None:
    """Perform all guardrail reads/calculation, without locks or writes."""
    cur.execute(
        "select status, needed_by_date from rfq where id = %s and tenant_id = %s",
        (rfq_id, tenant_id),
    )
    rfq_row = cur.fetchone()
    if not rfq_row:
        return None

    # Match service.py's read-time expiry without importing it (it imports this module).
    rfq_status = rfq_row["status"]
    if rfq_status == "sent" and rfq_row["needed_by_date"] < date.today():
        rfq_status = "expired"

    cur.execute(
        "select id, tenant_id, enabled, min_response_count, max_order_value_amount, "
        "max_order_value_currency, max_price_variance_pct, supplier_allowlist, "
        "category_allowlist, default_branch_id, default_cost_centre_id, created_by_membership_id, "
        "created_at, split_hold_threshold_pct "
        "from auto_preparation_guardrail where tenant_id = %s and enabled = true",
        (tenant_id,),
    )
    guardrails = [AutoPreparationGuardrail(**row) for row in cur.fetchall()]
    if not guardrails:
        return GuardrailEvaluationSnapshot(
            rfq_status=rfq_status,
            needed_by_date=rfq_row["needed_by_date"],
            guardrails=[],
            total_response_count=0,
            candidates=[],
            recent_average_price_by_product={},
            decisions={},
            responses_pending=False,
        )

    cur.execute(
        """
        select count(distinct r.id) as cnt
        from rfq_response r
        join rfq_recipient rec on r.rfq_recipient_id = rec.id
        join quotation q on q.id = r.quotation_id and q.tenant_id = r.tenant_id
        where rec.rfq_id = %s and r.tenant_id = %s
          and q.deleted_at is null and q.status <> 'refused'
        """,
        (rfq_id, tenant_id),
    )
    total_responses = cur.fetchone()["cnt"]

    cur.execute(
        """
        select r.id as response_id, r.created_at as captured_at, rec.supplier_id,
               rec.id as recipient_id,
               q.status as quotation_status, q.deleted_at as quotation_deleted_at,
               ql.id as ql_id, ql.quantity, ql.pack_count, ql.unit_size,
               ql.unit_price_amount, ql.unit_price_currency,
               md.matched_workspace_product_id
        from rfq_response r
        join rfq_recipient rec on r.rfq_recipient_id = rec.id
        join quotation q on r.quotation_id = q.id and q.tenant_id = r.tenant_id
        left join quotation_line ql on r.quotation_id = ql.quotation_id
        left join current_match_decision md on ql.id = md.quotation_line_id
        where r.tenant_id = %s and rec.rfq_id = %s
        """,
        (tenant_id, rfq_id),
    )
    rows = cur.fetchall()

    response_state: dict[UUID, dict[str, object]] = {}
    for row in rows:
        state = response_state.setdefault(
            row["response_id"],
            {
                "status": row["quotation_status"],
                "deleted_at": row["quotation_deleted_at"],
                "line_count": 0,
                "decision_count": 0,
            },
        )
        if row["ql_id"]:
            state["line_count"] = int(state["line_count"]) + 1
            if row["matched_workspace_product_id"]:
                state["decision_count"] = int(state["decision_count"]) + 1

    responses_pending = any(
        state["status"] not in ("refused", "deleted")
        and state["deleted_at"] is None
        and not (state["status"] == "reviewed" and state["line_count"] == state["decision_count"])
        for state in response_state.values()
    )

    # PPS-244: who can still reply. A failed send or a bounced email (PPS-242) can't be answered,
    # so neither is awaited; a manually added supplier has replied by definition. Whether a
    # supplier replied comes from the reply rows read above, not a second query: a reply committed
    # in between would otherwise count as replied without being seen as pending review.
    replied_recipient_ids = {row["recipient_id"] for row in rows}
    cur.execute(
        """
        select rec.id, rec.status,
               exists (select 1 from rfq_recipient_delivery_event e
                       where e.tenant_id = rec.tenant_id and e.rfq_recipient_id = rec.id
                         and e.event = 'bounced'
                         and e.message_id = btrim(rec.outbound_message_id, '<> ')) as bounced
        from rfq_recipient rec
        where rec.tenant_id = %s and rec.rfq_id = %s and rec.status in ('sent', 'manual')
        """,
        (tenant_id, rfq_id),
    )
    reachable = [row for row in cur.fetchall() if not row["bounced"]]
    recipient_count = len(reachable)
    awaiting_reply_count = sum(
        1 for row in reachable if row["status"] == "sent" and row["id"] not in replied_recipient_ids
    )
    awaiting_replies = awaiting_reply_count > 0 and date.today() <= rfq_row["needed_by_date"]

    cur.execute(
        "select workspace_product_id, quantity from rfq_line where tenant_id = %s and rfq_id = %s",
        (tenant_id, rfq_id),
    )
    requested_quantity_by_product: dict[UUID, Decimal] = {}
    for line in cur.fetchall():
        product_id = line["workspace_product_id"]
        requested_quantity_by_product[product_id] = (
            requested_quantity_by_product.get(product_id, Decimal("0")) + line["quantity"]
        )

    matched_product_ids = {
        row["matched_workspace_product_id"]
        for row in rows
        if row["ql_id"] and row["matched_workspace_product_id"]
    }
    base_quantity_by_product: dict[UUID, Decimal] = {}
    if matched_product_ids:
        cur.execute(
            "select workspace_product_id, base_quantity from pack_definition "
            "where tenant_id = %s and workspace_product_id = any(%s)",
            (tenant_id, list(matched_product_ids)),
        )
        for row in cur.fetchall():
            base_quantity_by_product[row["workspace_product_id"]] = row["base_quantity"]

    candidates_by_id: dict[UUID, dict[str, object]] = {}
    workspace_product_ids: set[UUID] = set()
    for row in rows:
        response_id = row["response_id"]
        state = response_state[response_id]
        response_status = (
            "archived"
            if state["deleted_at"] is not None
            else "refused"
            if state["status"] == "refused"
            else "active"
        )
        candidate = candidates_by_id.setdefault(
            response_id,
            {
                "rfq_response_id": response_id,
                "supplier_id": row["supplier_id"],
                "currency": None,
                "total_amount": Decimal("0"),
                "matched_workspace_product_ids_set": set(),
                "matched_lines": [],
                "captured_at": row["captured_at"],
                "response_state": response_status,
            },
        )
        if row["ql_id"] and row["matched_workspace_product_id"] and response_status == "active":
            if candidate["currency"] is None:
                candidate["currency"] = row["unit_price_currency"]
            product_id = row["matched_workspace_product_id"]
            base_quantity = (
                normalised_base_quantity(row["pack_count"], row["unit_size"])
                if row["pack_count"] is not None and row["unit_size"] is not None
                else base_quantity_by_product.get(product_id)
            )
            unit_price = (
                row["unit_price_amount"] / base_quantity
                if base_quantity
                else row["unit_price_amount"]
            )
            candidate["matched_lines"].append(
                GuardrailCandidateLine(
                    workspace_product_id=product_id, unit_price_amount=unit_price
                )
            )
            candidate["matched_workspace_product_ids_set"].add(product_id)
            workspace_product_ids.add(product_id)

    for response_id, candidate in candidates_by_id.items():
        prepared_product_ids = (
            requested_quantity_by_product.keys() & candidate["matched_workspace_product_ids_set"]
        )
        if prepared_product_ids:
            # Preparation copies RFQ pack quantities, not quotation quantities. Reuse its
            # effective per-pack prices and duplicate-product selection, so cap and draft agree.
            estimates = estimate_from_source_response(
                cur.connection,
                rfq_response_id=response_id,
                product_ids=list(prepared_product_ids),
            )
            candidate["total_amount"] = sum(
                (
                    requested_quantity_by_product[product_id] * estimate.unit_price_amount
                    for product_id, estimate in estimates.items()
                    if estimate.unit_price_amount is not None
                ),
                Decimal("0"),
            )
            # The currency preparation would use, not the first line's: prices in two currencies
            # can't be summed or prepared (mixed_currencies), so the reply matches no guardrail.
            currencies = {
                estimate.unit_price_currency
                for estimate in estimates.values()
                if estimate.unit_price_amount is not None and estimate.unit_price_currency
            }
            if len(currencies) == 1:
                candidate["currency"] = currencies.pop()
            elif len(currencies) > 1:
                candidate["currency"] = MIXED_CURRENCIES

    expired_response_ids = rfq_expired_response_ids(cur, tenant_id=tenant_id, rfq_id=rfq_id)
    candidates = [
        GuardrailCandidate(
            rfq_response_id=item["rfq_response_id"],
            supplier_id=item["supplier_id"],
            currency=item["currency"] or "",
            total_amount=item["total_amount"],
            all_lines_matched=(
                item["response_state"] == "active"
                and bool(requested_quantity_by_product)
                and requested_quantity_by_product.keys()
                <= item["matched_workspace_product_ids_set"]
            ),
            matched_lines=item["matched_lines"],
            captured_at=item["captured_at"],
            response_state=item["response_state"],
            quote_expired=item["rfq_response_id"] in expired_response_ids,
        )
        for item in candidates_by_id.values()
    ]

    baseline: dict[UUID, Decimal] = {}
    if workspace_product_ids:
        cur.execute(
            """
            select md.matched_workspace_product_id,
                   avg(lc.total_amount / lc.normalised_base_quantity) as avg_price
            from current_landed_cost lc
            join current_match_decision md on lc.match_decision_id = md.id
            where lc.tenant_id = %s and lc.created_at >= now() - interval '90 days'
              and md.matched_workspace_product_id = any(%s)
              and not exists (
                select 1 from quotation_line candidate_ql
                join rfq_response candidate_response
                  on candidate_response.quotation_id = candidate_ql.quotation_id
                 and candidate_response.tenant_id = candidate_ql.tenant_id
                join rfq_recipient candidate_recipient
                  on candidate_recipient.id = candidate_response.rfq_recipient_id
                 and candidate_recipient.tenant_id = candidate_response.tenant_id
                where candidate_ql.id = lc.quotation_line_id
                  and candidate_recipient.rfq_id = %s
                  and candidate_response.tenant_id = %s
              )
            group by md.matched_workspace_product_id
            """,
            (tenant_id, list(workspace_product_ids), rfq_id, tenant_id),
        )
        for row in cur.fetchall():
            baseline[row["matched_workspace_product_id"]] = row["avg_price"]

    decisions: dict[UUID, GuardrailDecision] = {}
    split_holds: dict[UUID, SplitHold] = {}
    if not responses_pending and not awaiting_replies:
        for guardrail in guardrails:
            decisions[guardrail.id] = evaluate_guardrail(
                GuardrailEvaluationInput(
                    guardrail=guardrail,
                    rfq_status=rfq_status,
                    total_response_count=total_responses,
                    candidates=[item for item in candidates if item.response_state == "active"],
                    recent_average_price_by_product=baseline,
                )
            )
        # Two guardrails firing are ambiguous and neither prepares; holding one of them would leave
        # the other firing alone, so the hold applies only to a single fire.
        if sum(decision.fired for decision in decisions.values()) == 1:
            split_holds = _split_holds(
                cur,
                tenant_id=tenant_id,
                rfq_id=rfq_id,
                guardrails=guardrails,
                decisions=decisions,
                product_ids=set(requested_quantity_by_product),
            )
            for guardrail_id in split_holds:
                decisions[guardrail_id] = GuardrailDecision(
                    fired=False, reason="split_cheaper", winning_response_id=None
                )

    return GuardrailEvaluationSnapshot(
        rfq_status=rfq_status,
        needed_by_date=rfq_row["needed_by_date"],
        guardrails=guardrails,
        total_response_count=total_responses,
        candidates=candidates,
        recent_average_price_by_product=baseline,
        decisions=decisions,
        responses_pending=responses_pending,
        awaiting_reply_count=awaiting_reply_count,
        recipient_count=recipient_count,
        awaiting_replies=awaiting_replies,
        split_holds=split_holds,
    )


def _split_holds(
    cur: psycopg.Cursor[Any],
    *,
    tenant_id: UUID,
    rfq_id: UUID,
    guardrails: list[AutoPreparationGuardrail],
    decisions: dict[UUID, GuardrailDecision],
    product_ids: set[UUID],
) -> dict[UUID, SplitHold]:
    """PPS-148: the guardrails about to fire that hold, because a split is cheaper enough.

    The split is priced over the replies «Split between suppliers» would use (one per supplier,
    the latest reviewed), and only when it would accept them: two suppliers or more, one currency.
    Landed costs come from the same query RFQ Responses shows.
    """
    from procurepilot_api.errors import AppError
    from procurepilot_api.modules.offers.rfq_split import rfq_split_inputs

    try:
        _payload, split = rfq_split_inputs(cur.connection, tenant_id=tenant_id, rfq_id=rfq_id)
    except AppError:
        return {}
    split_response_ids = {UUID(str(response_id)) for response_id in split["rfq_response_ids"]}
    landed, terms = rfq_landed_costs(cur, tenant_id=tenant_id, rfq_id=rfq_id)
    landed_by_response = {
        response_id: {
            cost.workspace_product_id: (cost.total_amount, cost.total_currency) for cost in costs
        }
        for response_id, costs in landed.items()
        if response_id in split_response_ids
    }
    terms_apply = any(terms.get(response_id, False) for response_id in split_response_ids)
    holds: dict[UUID, SplitHold] = {}
    for guardrail in guardrails:
        decision = decisions.get(guardrail.id)
        if decision is None or not decision.fired or decision.winning_response_id is None:
            continue
        hold = split_hold(
            threshold_pct=guardrail.split_hold_threshold_pct,
            winner_response_id=decision.winning_response_id,
            landed_by_response=landed_by_response,
            product_ids=product_ids,
            terms_apply=terms_apply,
        )
        if hold is not None:
            holds[guardrail.id] = hold
    return holds
