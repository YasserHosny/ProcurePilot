from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

GUARDRAIL_VERSION: str = "rfq-guardrail-v1"


# A reply whose prepared prices span currencies matches no guardrail's currency (PPS-300 review).
MIXED_CURRENCIES = "mixed"


@dataclass
class GuardrailCandidateLine:
    workspace_product_id: UUID
    unit_price_amount: Decimal


@dataclass
class GuardrailCandidate:
    rfq_response_id: UUID
    supplier_id: UUID
    currency: str
    total_amount: Decimal
    all_lines_matched: bool
    matched_lines: list[GuardrailCandidateLine]
    captured_at: datetime | None = None
    response_state: str = "active"
    # PPS-300: for some RFQ product every landed cost of this reply is past its `valid_to` (the
    # Compare screen's «expired»). An expired reply can't fire; a person can still prepare from it.
    quote_expired: bool = False


@dataclass
class AutoPreparationGuardrail:
    id: UUID
    tenant_id: UUID
    enabled: bool
    min_response_count: int
    max_order_value_amount: Decimal
    max_order_value_currency: str
    max_price_variance_pct: Decimal
    supplier_allowlist: list[UUID] | None
    category_allowlist: list[str] | None
    default_branch_id: UUID
    created_by_membership_id: UUID
    created_at: datetime | None = None
    default_cost_centre_id: UUID | None = None
    # PPS-148: hold instead of firing when a split saves more than this share; None is off.
    split_hold_threshold_pct: Decimal | None = None


@dataclass
class GuardrailEvaluationInput:
    guardrail: AutoPreparationGuardrail
    rfq_status: str
    total_response_count: int
    candidates: list[GuardrailCandidate]
    recent_average_price_by_product: dict[UUID, Decimal]


@dataclass
class GuardrailDecision:
    fired: bool
    reason: str
    winning_response_id: UUID | None
    guardrail_version: str = GUARDRAIL_VERSION


@dataclass(frozen=True)
class GuardrailExplanation:
    guardrail_id: UUID
    fired: bool
    reason: str


@dataclass(frozen=True)
class SplitHold:
    """PPS-148: why a guardrail held instead of firing: a split saves more than its threshold."""

    single_total: Decimal
    split_total: Decimal
    saving: Decimal
    currency: str
    saving_pct: Decimal


def split_hold(
    *,
    threshold_pct: Decimal | None,
    winner_response_id: UUID,
    landed_by_response: dict[UUID, dict[UUID, tuple[Decimal, str]]],
    product_ids: set[UUID],
    terms_apply: bool,
) -> SplitHold | None:
    """Whether a guardrail about to fire holds because splitting the RFQ is cheaper enough.

    The winner's landed total for the RFQ's products is compared with a split that takes each
    product at its lowest landed cost across the settled replies (`landed_by_response`: reply ->
    product -> (amount, currency), from `current_landed_cost`, as Responses shows). It holds when
    the split saves more than `threshold_pct` of the single total. No threshold means off. Supplier
    terms (a minimum order, a delivery fee), a missing landed cost or mixed currencies make the
    per-line comparison unreliable, and then it doesn't hold (ADR-019, amended for PPS-148).
    """
    if threshold_pct is None or terms_apply or not product_ids:
        return None
    winner = landed_by_response.get(winner_response_id, {})
    if not product_ids <= winner.keys():
        return None
    currencies: set[str] = set()
    single_total = Decimal("0")
    split_total = Decimal("0")
    for product_id in product_ids:
        amount, currency = winner[product_id]
        single_total += amount
        offers = [costs[product_id] for costs in landed_by_response.values() if product_id in costs]
        currencies.update(offer_currency for _, offer_currency in offers)
        split_total += min(offer_amount for offer_amount, _ in offers)
    if len(currencies) != 1 or single_total <= 0:
        return None
    saving = single_total - split_total
    if saving <= threshold_pct * single_total:
        return None
    return SplitHold(
        single_total=single_total,
        split_total=split_total,
        saving=saving,
        currency=currencies.pop(),
        saving_pct=saving / single_total,
    )


def _evaluate_candidate(
    candidate: GuardrailCandidate,
    guardrail: AutoPreparationGuardrail,
    baseline: dict[UUID, Decimal],
) -> str | None:
    if candidate.quote_expired:
        return "quote_expired"
    if not candidate.all_lines_matched:
        return "partial_line_response"
    if candidate.currency != guardrail.max_order_value_currency:
        return "currency_mismatch"
    if guardrail.supplier_allowlist is not None and len(guardrail.supplier_allowlist) > 0:
        if candidate.supplier_id not in guardrail.supplier_allowlist:
            return "supplier_not_allowed"
    if guardrail.category_allowlist is not None and len(guardrail.category_allowlist) > 0:
        return "category_allowlist_unsupported"
    if candidate.total_amount > guardrail.max_order_value_amount:
        return "exceeds_max_order_value"

    for line in candidate.matched_lines:
        if line.workspace_product_id not in baseline:
            return "no_price_history_baseline"
        base_price = baseline[line.workspace_product_id]
        if base_price == Decimal("0"):
            return "no_price_history_baseline"
        variance = abs(line.unit_price_amount - base_price) / base_price
        if variance > guardrail.max_price_variance_pct:
            return "price_variance_exceeded"

    return None


def evaluate_guardrail(input: GuardrailEvaluationInput) -> GuardrailDecision:
    if not input.guardrail.enabled:
        return GuardrailDecision(fired=False, reason="guardrail_disabled", winning_response_id=None)

    if input.rfq_status not in ("sent", "responded"):
        return GuardrailDecision(fired=False, reason="rfq_not_open", winning_response_id=None)

    if input.total_response_count < input.guardrail.min_response_count:
        return GuardrailDecision(
            fired=False, reason="min_response_count_not_met", winning_response_id=None
        )

    eligible_candidates = []
    reasons = []

    for candidate in input.candidates:
        if candidate.quote_expired:
            # Expiry is decisive, whatever else applies (ADR-019, PPS-300).
            reasons.append("quote_expired")
            continue
        if (
            candidate.captured_at is not None
            and input.guardrail.created_at is not None
            and candidate.captured_at < input.guardrail.created_at
        ):
            reasons.append("captured_before_guardrail")
            continue
        reason = _evaluate_candidate(
            candidate, input.guardrail, input.recent_average_price_by_product
        )
        if reason is None:
            eligible_candidates.append(candidate)
        else:
            reasons.append(reason)

    if not eligible_candidates:
        if len(input.candidates) == 1:
            return GuardrailDecision(fired=False, reason=reasons[0], winning_response_id=None)
        return GuardrailDecision(
            fired=False, reason="no_eligible_response", winning_response_id=None
        )

    min_amount = min(c.total_amount for c in eligible_candidates)
    tied_candidates = [c for c in eligible_candidates if c.total_amount == min_amount]

    if len(tied_candidates) > 1:
        return GuardrailDecision(fired=False, reason="tied_responses", winning_response_id=None)

    winning = tied_candidates[0]
    return GuardrailDecision(
        fired=True, reason="guardrail_fired", winning_response_id=winning.rfq_response_id
    )


def explain_guardrail_evaluations(
    *,
    guardrails: list[AutoPreparationGuardrail],
    rfq_status: str,
    total_response_count: int,
    candidates: list[GuardrailCandidate],
    recent_average_price_by_product: dict[UUID, Decimal],
    response_id: UUID,
    responses_pending: bool = False,
    fired_guardrail_ids: set[UUID] | None = None,
    awaiting_replies: bool = False,
    split_holds: dict[UUID, SplitHold] | None = None,
) -> list[GuardrailExplanation]:
    """Explain every enabled guardrail for one response without touching the database.

    The ordering here is deliberate: RFQ-wide blockers hide candidate details, then the
    selected response's own data is explained, and only then do we compare it with its
    eligible peers.
    """
    fired_ids = fired_guardrail_ids or set()
    candidate = next((item for item in candidates if item.rfq_response_id == response_id), None)
    explanations: list[GuardrailExplanation] = []

    def eligible_for_guardrail(guardrail: AutoPreparationGuardrail) -> list[GuardrailCandidate]:
        return [
            item
            for item in candidates
            if item.response_state == "active"
            and not (
                item.captured_at is not None
                and guardrail.created_at is not None
                and item.captured_at < guardrail.created_at
            )
        ]

    independent_decisions = {
        guardrail.id: evaluate_guardrail(
            GuardrailEvaluationInput(
                guardrail=guardrail,
                rfq_status=rfq_status,
                total_response_count=total_response_count,
                candidates=eligible_for_guardrail(guardrail),
                recent_average_price_by_product=recent_average_price_by_product,
            )
        )
        for guardrail in guardrails
        if guardrail.enabled
    }
    ambiguous_guardrail_ids = {
        guardrail_id for guardrail_id, decision in independent_decisions.items() if decision.fired
    }
    if len(ambiguous_guardrail_ids) <= 1:
        ambiguous_guardrail_ids = set()

    for guardrail in guardrails:
        if guardrail.id in fired_ids:
            explanations.append(GuardrailExplanation(guardrail.id, True, "fired"))
            continue
        if rfq_status not in ("sent", "responded"):
            reason = "rfq_converted" if rfq_status == "converted" else "rfq_not_open"
        elif total_response_count < guardrail.min_response_count:
            reason = "min_response_count_not_met"
        elif responses_pending:
            reason = "responses_pending"
        elif awaiting_replies:
            reason = "awaiting_replies"
        elif candidate is None:
            reason = "no_eligible_response"
        elif candidate.response_state == "archived":
            reason = "response_archived"
        elif candidate.response_state == "refused":
            reason = "response_refused"
        elif candidate.quote_expired:
            reason = "quote_expired"
        elif (
            candidate.captured_at is not None
            and guardrail.created_at is not None
            and candidate.captured_at < guardrail.created_at
        ):
            reason = "captured_before_guardrail"
        else:
            candidate_reason = _evaluate_candidate(
                candidate, guardrail, recent_average_price_by_product
            )
            if candidate_reason is not None:
                reason = candidate_reason
            else:
                eligible = [
                    item
                    for item in eligible_for_guardrail(guardrail)
                    if _evaluate_candidate(item, guardrail, recent_average_price_by_product) is None
                ]
                lowest = min((item.total_amount for item in eligible), default=None)
                tied = [item for item in eligible if item.total_amount == lowest]
                if len(tied) > 1:
                    reason = "tied_responses"
                elif lowest is None:
                    reason = "no_eligible_response"
                elif candidate.total_amount != lowest:
                    reason = "not_lowest_price"
                else:
                    reason = "would_fire"
                    if guardrail.id in ambiguous_guardrail_ids:
                        reason = "ambiguous_guardrails"
                    elif guardrail.id in (split_holds or {}):
                        reason = "split_cheaper"
        explanations.append(GuardrailExplanation(guardrail.id, False, reason))

    return explanations
