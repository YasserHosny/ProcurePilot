"""PPS-300 (ADR-019 amendment): an expired quote can't fire a guardrail.

Compare flags it and the split and landed-cost pricing already skip expired offers; automation must
not prepare a purchase from a stale price either. A person can still prepare from it manually.
"""

from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest

from procurepilot_api.modules.rfq.guardrails import (
    AutoPreparationGuardrail,
    GuardrailCandidate,
    GuardrailCandidateLine,
    GuardrailEvaluationInput,
    evaluate_guardrail,
    explain_guardrail_evaluations,
)

PRODUCT = uuid4()


@pytest.fixture
def guardrail() -> AutoPreparationGuardrail:
    return AutoPreparationGuardrail(
        id=uuid4(),
        tenant_id=uuid4(),
        enabled=True,
        min_response_count=1,
        max_order_value_amount=Decimal("1000.00"),
        max_order_value_currency="SAR",
        max_price_variance_pct=Decimal("0.20"),
        supplier_allowlist=None,
        category_allowlist=None,
        default_branch_id=uuid4(),
        created_by_membership_id=uuid4(),
    )


def _candidate(total: str, *, expired: bool = False) -> GuardrailCandidate:
    return GuardrailCandidate(
        rfq_response_id=uuid4(),
        supplier_id=uuid4(),
        currency="SAR",
        total_amount=Decimal(total),
        all_lines_matched=True,
        matched_lines=[GuardrailCandidateLine(PRODUCT, Decimal("100"))],
        quote_expired=expired,
    )


def _evaluate(guardrail: AutoPreparationGuardrail, *candidates: GuardrailCandidate):  # noqa: ANN202
    return evaluate_guardrail(
        GuardrailEvaluationInput(
            guardrail=guardrail,
            rfq_status="responded",
            total_response_count=len(candidates),
            candidates=list(candidates),
            recent_average_price_by_product={PRODUCT: Decimal("100")},
        )
    )


def test_an_expired_only_reply_does_not_fire(guardrail: AutoPreparationGuardrail) -> None:
    decision = _evaluate(guardrail, _candidate("500", expired=True))
    assert (decision.fired, decision.reason) == (False, "quote_expired")


def test_the_cheapest_reply_is_skipped_when_expired(guardrail: AutoPreparationGuardrail) -> None:
    expired_cheapest = _candidate("400", expired=True)
    valid = _candidate("500")
    decision = _evaluate(guardrail, expired_cheapest, valid)
    assert decision.fired and decision.winning_response_id == valid.rfq_response_id


def test_expiry_outranks_the_reply_s_other_problems(guardrail: AutoPreparationGuardrail) -> None:
    """Say the decisive reason: an expired quote is out whatever else is wrong with it."""
    over_cap = replace(_candidate("5000", expired=True))
    assert _evaluate(guardrail, over_cap).reason == "quote_expired"


def test_responses_explains_why(guardrail: AutoPreparationGuardrail) -> None:
    expired = _candidate("400", expired=True)
    valid = _candidate("500")
    explanations = {
        response_id: explain_guardrail_evaluations(
            guardrails=[guardrail],
            rfq_status="responded",
            total_response_count=2,
            candidates=[expired, valid],
            recent_average_price_by_product={PRODUCT: Decimal("100")},
            response_id=response_id,
        )[0].reason
        for response_id in (expired.rfq_response_id, valid.rfq_response_id)
    }
    assert explanations == {
        expired.rfq_response_id: "quote_expired",
        valid.rfq_response_id: "would_fire",
    }


def test_a_reply_not_known_to_be_expired_stays_eligible(
    guardrail: AutoPreparationGuardrail,
) -> None:
    candidate: GuardrailCandidate = _candidate("500")
    assert candidate.quote_expired is False
    assert _evaluate(guardrail, candidate).fired


def test_expiry_outranks_capture_before_the_guardrail(guardrail: AutoPreparationGuardrail) -> None:
    """Review F3: ADR-019 says the expiry reason comes first."""
    from datetime import UTC, datetime, timedelta

    guardrail.created_at = datetime.now(UTC)
    early = replace(
        _candidate("500", expired=True), captured_at=guardrail.created_at - timedelta(days=1)
    )
    assert _evaluate(guardrail, early).reason == "quote_expired"
    explained = explain_guardrail_evaluations(
        guardrails=[guardrail],
        rfq_status="responded",
        total_response_count=1,
        candidates=[early],
        recent_average_price_by_product={PRODUCT: Decimal("100")},
        response_id=early.rfq_response_id,
    )
    assert explained[0].reason == "quote_expired"
