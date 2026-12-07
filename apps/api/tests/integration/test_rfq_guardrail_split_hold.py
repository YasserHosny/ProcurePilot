"""PPS-148: a guardrail holds instead of firing when splitting the RFQ is cheaper enough.

Reply 1 is the cheaper single reply (landed 170) but dear on product A; reply 2 is cheap on A and
dear on B (landed 187). A split takes A from reply 2 and B from reply 1: 27 + 20 = 47, saving 123
(72% of 170), far above the default 1% threshold.
"""

from __future__ import annotations

import os
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from integration.test_rfq_responses_landed_cost import (
    _insert_landed_cost,
    _make_document,
    _member,
    _seed_two_product_rfq,
)
from integration.test_rfq_service_e2e import _seed_tenant
from procurepilot_api.config import get_settings
from procurepilot_api.modules.rfq.guardrail_evaluation import compute_guardrail_evaluation
from procurepilot_api.modules.rfq.service import RfqService

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL is not set")


def _connect() -> psycopg.Connection:
    return psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None)


def _rfq_with_a_cheaper_split(threshold: str | None = "0.0100") -> dict[str, UUID]:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("reset role")
        tenant_id, user_id, membership_id = _seed_tenant(
            cur, email_suffix=f"split-hold-{uuid4().hex[:8]}"
        )
        ids = _seed_two_product_rfq(cur, tenant_id=tenant_id, membership_id=membership_id)
        # Both replies quote the RFQ's 3 packs of A, so per-pack and per-base pricing agree.
        cur.execute("update quotation_line set quantity = 3 where id = %s", (ids["ql1_a"],))
        _price_history(cur, tenant_id=tenant_id, membership_id=membership_id, ids=ids)
        d = Decimal
        # (line, decision, quantity, normalised base, unit price, landed total) → projected for
        # the RFQ (A: 3 packs × 5 = 15 base units; B: 10 × 1): reply 1 A 150, B 20; reply 2 A 27,
        # B 160.
        for line, decision, qty, base, price, total in (
            (ids["ql1_a"], ids["md1_a"], d("3"), d("15"), d("10"), d("150")),
            (ids["ql1_b"], ids["md1_b"], d("10"), d("10"), d("2"), d("20")),
            (ids["ql2_a"], ids["md2_a"], d("3"), d("15"), d("9"), d("27")),
            (ids["ql2_b"], ids["md2_b"], d("10"), d("10"), d("16"), d("160")),
        ):
            _insert_landed_cost(
                cur,
                tenant_id=tenant_id,
                quotation_line_id=line,
                match_decision_id=decision,
                quantity=qty,
                normalised_base_quantity=base,
                unit_price_amount=price,
                total_amount=total,
            )
        branch_id = cur.execute(
            "select id from branch where tenant_id = %s limit 1", (tenant_id,)
        ).fetchone()[0]
        guardrail_id = uuid4()
        cur.execute(
            "insert into auto_preparation_guardrail (id,tenant_id,created_by_membership_id,"
            "default_branch_id,max_order_value_amount,max_order_value_currency,"
            "min_response_count,max_price_variance_pct,enabled,split_hold_threshold_pct,created_at)"
            " values (%s,%s,%s,%s,100000,'GBP',1,1,true,%s,now() - interval '1 day')",
            (guardrail_id, tenant_id, membership_id, branch_id, threshold),
        )
    return ids | {
        "tenant_id": tenant_id,
        "user_id": user_id,
        "membership_id": membership_id,
        "guardrail_id": guardrail_id,
    }


def _price_history(
    cur: psycopg.Cursor, *, tenant_id: UUID, membership_id: UUID, ids: dict[str, UUID]
) -> None:
    """A recent quote outside the RFQ, 2 per base unit for both products: the guardrail's
    price-variance baseline."""
    doc_id, quotation_id = uuid4(), uuid4()
    _make_document(cur, tenant_id=tenant_id, membership_id=membership_id, doc_id=doc_id)
    cur.execute(
        "insert into quotation (id,tenant_id,document_id,supplier_id,currency,status) "
        "values (%s,%s,%s,%s,'GBP','reviewed')",
        (quotation_id, tenant_id, doc_id, ids["supp1_id"]),
    )
    for number, product in enumerate((ids["prod_a"], ids["prod_b"]), start=1):
        line_id, decision_id = uuid4(), uuid4()
        cur.execute(
            "insert into quotation_line (id,tenant_id,quotation_id,line_number,original_text,"
            "quantity,unit_price_amount,unit_price_currency)"
            " values (%s,%s,%s,%s,'history',1,2,'GBP')",
            (line_id, tenant_id, quotation_id, number),
        )
        cur.execute(
            "insert into match_decision (id,tenant_id,quotation_line_id,"
            "matched_workspace_product_id,outcome,is_automatic,confidence)"
            " values (%s,%s,%s,%s,'no_match_new_product',true,1)",
            (decision_id, tenant_id, line_id, product),
        )
        _insert_landed_cost(
            cur,
            tenant_id=tenant_id,
            quotation_line_id=line_id,
            match_decision_id=decision_id,
            quantity=Decimal("1"),
            normalised_base_quantity=Decimal("1"),
            unit_price_amount=Decimal("2"),
            total_amount=Decimal("2"),
        )


def _snapshot(ids: dict[str, UUID]):  # noqa: ANN202
    with _connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("set local role service_role")
        return compute_guardrail_evaluation(cur, tenant_id=ids["tenant_id"], rfq_id=ids["rfq_id"])


def test_the_guardrail_holds_when_a_split_is_cheaper_enough() -> None:
    ids = _rfq_with_a_cheaper_split()
    snapshot = _snapshot(ids)
    assert snapshot is not None
    decision = snapshot.decisions[ids["guardrail_id"]]
    assert (decision.fired, decision.reason) == (False, "split_cheaper")
    hold = snapshot.split_holds[ids["guardrail_id"]]
    assert (hold.single_total, hold.split_total, hold.saving, hold.currency) == (
        Decimal("170"),
        Decimal("47"),
        Decimal("123"),
        "GBP",
    )

    responses = RfqService(get_settings()).list_responses(
        member=_member(ids["tenant_id"], ids["user_id"], ids["membership_id"]),
        rfq_id=ids["rfq_id"],
    )
    winner = next(r for r in responses.items if r.id == ids["resp1_id"])
    (evaluation,) = winner.guardrail_evaluations
    assert (
        evaluation.reason,
        evaluation.split_saving_amount,
        evaluation.split_saving_currency,
    ) == (
        "split_cheaper",
        Decimal("123.00"),
        "GBP",
    )
    assert evaluation.split_saving_pct == Decimal("0.7235")


def test_no_threshold_lets_the_guardrail_fire_on_the_best_single_reply() -> None:
    ids = _rfq_with_a_cheaper_split(threshold=None)
    snapshot = _snapshot(ids)
    assert snapshot is not None
    decision = snapshot.decisions[ids["guardrail_id"]]
    assert (decision.fired, decision.winning_response_id) == (True, ids["resp1_id"])
    assert snapshot.split_holds == {}


def test_supplier_terms_skip_the_hold() -> None:
    ids = _rfq_with_a_cheaper_split()
    with _connect() as conn:
        conn.execute(
            "insert into supplier_commercial_term (tenant_id,supplier_id,"
            "minimum_order_value_amount,minimum_order_value_currency,created_by_membership_id)"
            " values (%s,%s,500,'GBP',%s)",
            (ids["tenant_id"], ids["supp2_id"], ids["membership_id"]),
        )
    snapshot = _snapshot(ids)
    assert snapshot is not None
    assert snapshot.decisions[ids["guardrail_id"]].fired is True
    assert snapshot.split_holds == {}


def test_a_new_guardrail_holds_at_one_percent_and_null_turns_it_off() -> None:
    from procurepilot_api.modules.rfq.schemas import GuardrailCreateInput, GuardrailUpdateInput

    ids = _rfq_with_a_cheaper_split()
    branch_id = None
    with _connect() as conn:
        branch_id = conn.execute(
            "select id from branch where tenant_id = %s limit 1", (ids["tenant_id"],)
        ).fetchone()[0]
    member = _member(ids["tenant_id"], ids["user_id"], ids["membership_id"])
    service = RfqService(get_settings())
    created = service.create_guardrail(
        member=member,
        payload=GuardrailCreateInput(
            max_order_value_amount=Decimal("500"),
            max_order_value_currency="GBP",
            max_price_variance_pct=Decimal("0.2"),
            default_branch_id=branch_id,
        ),
    )
    assert created.split_hold_threshold_pct == Decimal("0.0100")

    off = service.update_guardrail(
        member=member,
        guardrail_id=created.id,
        payload=GuardrailUpdateInput.model_validate({"split_hold_threshold_pct": None}),
    )
    assert off.split_hold_threshold_pct is None
    unchanged = service.update_guardrail(
        member=member,
        guardrail_id=created.id,
        payload=GuardrailUpdateInput.model_validate({"enabled": False}),
    )
    assert unchanged.split_hold_threshold_pct is None


def test_no_hold_when_the_split_would_be_refused_for_one_supplier() -> None:
    """Both replies from one supplier: «Split between suppliers» refuses, so nothing holds (F1)."""
    ids = _rfq_with_a_cheaper_split()
    with _connect() as conn:
        # Supplier 2's own send failed, so the guardrail doesn't wait for them (PPS-244).
        conn.execute(
            "update rfq_recipient set status = 'failed', failure_reason = 'delivery_error'"
            " where id = (select rfq_recipient_id from rfq_response where id = %s)",
            (ids["resp2_id"],),
        )
        conn.execute(
            "update rfq_response set rfq_recipient_id ="
            " (select rfq_recipient_id from rfq_response where id = %s) where id = %s",
            (ids["resp1_id"], ids["resp2_id"]),
        )
    snapshot = _snapshot(ids)
    assert snapshot is not None
    assert snapshot.split_holds == {}
    assert snapshot.decisions[ids["guardrail_id"]].fired is True


def test_no_hold_when_the_split_would_be_refused_for_mixed_currencies() -> None:
    """A reply priced partly in another currency: the split refuses it, so nothing holds (F2)."""
    ids = _rfq_with_a_cheaper_split()
    with _connect() as conn:
        conn.execute(
            "update quotation_line set unit_price_currency = 'USD' where id = %s", (ids["ql2_b"],)
        )
    snapshot = _snapshot(ids)
    assert snapshot is not None
    assert snapshot.split_holds == {}


def test_a_hold_on_one_of_two_matching_guardrails_keeps_them_ambiguous() -> None:
    """Two guardrails pick the same reply; only one would hold. Holding it would leave the other
    firing alone, and the worker would prepare a draft the tie left to the buyer (F4)."""
    ids = _rfq_with_a_cheaper_split(threshold="0.9000")
    with _connect() as conn:
        conn.execute(
            "insert into auto_preparation_guardrail (tenant_id,created_by_membership_id,"
            "default_branch_id,max_order_value_amount,max_order_value_currency,"
            "min_response_count,max_price_variance_pct,enabled,split_hold_threshold_pct,created_at)"
            " select tenant_id,created_by_membership_id,default_branch_id,100000,'GBP',1,1,true,"
            "0.0100,created_at from auto_preparation_guardrail where id = %s",
            (ids["guardrail_id"],),
        )
    snapshot = _snapshot(ids)
    assert snapshot is not None
    assert snapshot.split_holds == {}
    assert [d.fired for d in snapshot.decisions.values()] == [True, True]
