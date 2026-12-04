"""PPS-247 / ADR-029: a submitted purchase order records its savings without anyone clicking.

PPS-250: «Record outcome» corrects such a saving while it is pending."""

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from integration.catalogue_helpers import TEST_DATABASE_URL
from integration.smart_compare_helpers import (
    SmartCompareContext,
    add_costed_offer,
    committed_smart_context,
    member_from_workspace,
    settings_for_test_db,
)
from integration.test_order_tracking import _base_order_payload, _setup_approved_request
from procurepilot_api import db
from procurepilot_api.deps import CurrentMember
from procurepilot_api.errors import ConflictError
from procurepilot_api.modules.analyst.intent import FakeIntentProvider
from procurepilot_api.modules.analyst.service import AnalystService
from procurepilot_api.modules.offers.supplier_iq import SupplierIqService
from procurepilot_api.modules.orders.schemas import PurchaseOrderCreate, PurchaseOrderDraftUpdate
from procurepilot_api.modules.orders.service import OrdersService
from procurepilot_api.modules.savings.evidence import EvidenceService
from procurepilot_api.modules.savings.schemas import (
    Money,
    PurchaseOutcomeCreate,
    PurchaseOutcomePrefillLine,
    SavingRecord,
)
from procurepilot_api.modules.savings.service import SavingsService

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")


@dataclass
class OrderCase:
    member: CurrentMember
    orders: OrdersService
    savings: SavingsService
    payload: PurchaseOrderCreate
    request_landed_cost_id: UUID
    context: SmartCompareContext
    order_numbers: dict[UUID, str] = field(default_factory=dict)

    def create(self) -> UUID:
        payload = self.payload.model_copy(update={"order_number": f"PO-{uuid4().hex[:12]}"})
        order, created = self.orders.create_order(
            bearer_token="test", member=self.member, payload=payload, idempotency_key=uuid4()
        )
        assert created
        self.order_numbers[order.id] = payload.order_number
        return order.id

    def submit(self, order_id: UUID) -> None:
        self.orders.submit_order(
            bearer_token="test", member=self.member, order_id=order_id, idempotency_key=uuid4()
        )

    def withdraw(self, order_id: UUID) -> None:
        self.orders.withdraw_order(
            bearer_token="test", member=self.member, order_id=order_id, idempotency_key=uuid4()
        )

    def edit(self, order_id: UUID) -> None:
        """Save the draft again, with the order number it already has."""
        payload = PurchaseOrderDraftUpdate.model_validate(
            self.payload.model_dump(mode="json") | {"order_number": self.order_numbers[order_id]}
        )
        self.orders.update_draft_order(
            bearer_token="test",
            member=self.member,
            order_id=order_id,
            payload=payload,
            idempotency_key=uuid4(),
        )

    def cancel(self, order_id: UUID) -> None:
        self.orders.cancel_order(
            bearer_token="test", member=self.member, order_id=order_id, idempotency_key=uuid4()
        )

    def verify(self, saving_id: UUID) -> None:
        self.savings.verify_saving(member=self.member, saving_id=saving_id)

    def ledger(self) -> set[UUID]:
        return {item.id for item in self.savings.list_savings(member=self.member, limit=100).items}

    def report(self, reader: str, branch_id: UUID | None = None) -> set[UUID]:
        """Ids from a reporting reader for today, as the export worker calls it."""
        claims = {
            "sub": str(self.member.user_id),
            "tenant_id": str(self.member.tenant_id),
            "role": "authenticated",
            "member_role": self.member.role.value,
        }
        column = {"savings": "saving_id", "purchases": "purchase_record_id"}[reader]
        today = datetime.now(UTC).date()
        with db.connect(TEST_DATABASE_URL or "") as conn:
            conn.execute("set local role authenticated")
            conn.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims),))
            rows = conn.execute(
                f"select {column} from reporting_{reader}_for_period(%s, %s, %s, null, %s)",  # noqa: S608
                # The database's day (UTC), not this machine's: they differ after local midnight.
                (self.member.tenant_id, today, today, branch_id),
            ).fetchall()
        return {row[0] for row in rows}

    def audited(self, order_id: UUID) -> list[str]:
        with db.connect(TEST_DATABASE_URL or "") as conn:
            rows = conn.execute(
                "select action from audit_event where tenant_id = %s and target->>'id' = %s "
                "and action like 'savings.%%' order by occurred_at, id",
                (self.member.tenant_id, str(order_id)),
            ).fetchall()
        return [row[0] for row in rows]

    def reversals(self, saving_id: UUID) -> list[tuple[str, UUID, UUID]]:
        with db.connect(TEST_DATABASE_URL or "") as conn:
            rows = conn.execute(
                "select reason, purchase_order_id, reversed_by from saving_reversal "
                "where tenant_id = %s and saving_record_id = %s",
                (self.member.tenant_id, saving_id),
            ).fetchall()
        return [tuple(row) for row in rows]

    def recorded_savings(self, order_id: UUID) -> list[SavingRecord]:
        prefill = self.savings.purchase_prefill(member=self.member, purchase_order_id=order_id)
        return [
            self.savings.get_saving(member=self.member, saving_id=line.recorded_saving_id)
            for line in prefill.lines
            if line.recorded_saving_id is not None
        ]


@pytest.fixture
def case(monkeypatch: pytest.MonkeyPatch) -> Iterator[OrderCase]:
    settings = settings_for_test_db(monkeypatch)
    with committed_smart_context(f"pps247-{uuid4().hex[:12]}") as context:
        with db.connect(TEST_DATABASE_URL or "") as conn:
            request_id, request_line_id = _setup_approved_request(
                conn, context.workspace, context.product_id
            )
            offer = add_costed_offer(
                context, supplier_id=context.supplier_ids[0], amount=Decimal("12.5000")
            )
            conn.execute("update purchase_request set status='approved' where id=%s", (request_id,))
            conn.execute(
                "update purchase_request_line set estimated_unit_price_source_landed_cost_id=%s "
                "where id=%s",
                (offer.landed_cost_id, request_line_id),
            )
            conn.commit()
        yield OrderCase(
            member_from_workspace(context.workspace),
            OrdersService(settings),
            SavingsService(settings),
            PurchaseOrderCreate.model_validate(
                _base_order_payload(
                    context.supplier_ids[0], request_id, request_line_id, context.product_id
                )
            ),
            offer.landed_cost_id,
            context,
        )


def test_submitting_an_order_records_a_pending_saving_for_each_line(case: OrderCase) -> None:
    order_id = case.create()

    case.submit(order_id)

    savings = case.recorded_savings(order_id)
    assert [(saving.status, saving.actual_value) for saving in savings] == [
        ("pending", Money(amount=Decimal("62.50"), currency="USD"))
    ]
    assert savings[0].recorded_by == case.member.membership_id


def test_withdrawing_reverses_the_automatic_savings_and_resubmitting_records_fresh_ones(
    case: OrderCase,
) -> None:
    order_id = case.create()
    case.submit(order_id)
    [first] = case.recorded_savings(order_id)

    case.withdraw(order_id)

    assert first.id not in case.ledger()

    case.submit(order_id)

    [second] = case.recorded_savings(order_id)
    assert second.id != first.id
    assert second.status == "pending"
    assert case.ledger() == {second.id}


def test_cancelling_reverses_the_order_savings_and_keeps_them_in_history(case: OrderCase) -> None:
    pending_order, verified_order = case.create(), case.create()
    case.submit(pending_order)
    case.submit(verified_order)
    [pending] = case.recorded_savings(pending_order)
    [verified] = case.recorded_savings(verified_order)
    case.verify(verified.id)

    case.cancel(pending_order)
    case.cancel(verified_order)

    assert case.ledger() == set()
    assert case.savings.get_saving(member=case.member, saving_id=verified.id).status == "verified"
    assert case.savings.get_saving(member=case.member, saving_id=pending.id).status == "pending"


def test_a_verified_saving_blocks_withdrawing(case: OrderCase) -> None:
    order_id = case.create()
    case.submit(order_id)
    [saving] = case.recorded_savings(order_id)
    case.verify(saving.id)

    with pytest.raises(ConflictError) as raised:
        case.withdraw(order_id)

    assert raised.value.details == {"reason": "order_has_evidence"}
    assert case.ledger() == {saving.id}


def test_a_reversed_saving_cannot_be_verified(case: OrderCase) -> None:
    order_id = case.create()
    case.submit(order_id)
    [saving] = case.recorded_savings(order_id)
    case.cancel(order_id)

    with pytest.raises(ConflictError):
        case.verify(saving.id)


def _outcome(
    line: PurchaseOutcomePrefillLine, *, quantity: str, total: str
) -> PurchaseOutcomeCreate:
    """What «Record outcome» sends for `line`, with the figures the buyer entered."""
    total_paid = Money(amount=Decimal(total), currency=line.total_paid.currency)
    return PurchaseOutcomeCreate(
        workspace_product_id=line.workspace_product_id,
        purchase_order_line_id=line.purchase_order_line_id,
        quantity=Decimal(quantity),
        base_unit=line.base_unit,
        unit_price=Money(
            amount=(total_paid.amount / Decimal(quantity)).quantize(Decimal("0.0001")),
            currency=total_paid.currency,
        ),
        total_paid=total_paid,
        delivery_result="partially_delivered",
        corrects_saving_id=line.recorded_saving_id if line.correction else None,
    )


def test_record_outcome_corrects_an_automatic_pending_saving(case: OrderCase) -> None:
    """PPS-250: the delivered figures replace the ones recorded on submit. The automatic saving is
    reversed, not changed, and the ledger counts the line once."""
    order_id = case.create()
    case.submit(order_id)
    [automatic] = case.recorded_savings(order_id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    assert (line.recordable, line.reason, line.correction) == (True, None, True)
    assert line.recorded_saving_id == automatic.id

    outcome, created = case.savings.record_purchase(
        member=case.member,
        payload=_outcome(line, quantity="4", total="48.00"),
        idempotency_key=uuid4(),
    )

    assert created
    assert outcome.reversed_saving_id == automatic.id
    assert outcome.purchase_record.recording_source == "manual"
    assert outcome.saving_record.actual_value == Money(amount=Decimal("48.00"), currency="USD")
    assert case.ledger() == {outcome.saving_record.id}
    assert case.reversals(automatic.id) == [("corrected", order_id, case.member.membership_id)]
    # The original stays in the history, unchanged.
    original = case.savings.get_saving(member=case.member, saving_id=automatic.id)
    assert (original.status, original.actual_value) == (automatic.status, automatic.actual_value)
    assert case.audited(order_id)[-1] == "savings.saving_corrected"
    [corrected] = case.savings.purchase_prefill(
        member=case.member, purchase_order_id=order_id
    ).lines
    assert (corrected.reason, corrected.correction) == ("already_recorded", False)
    assert corrected.recorded_saving_id == outcome.saving_record.id


def test_replaying_a_correction_returns_the_same_outcome(case: OrderCase) -> None:
    order_id = case.create()
    case.submit(order_id)
    [automatic] = case.recorded_savings(order_id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    key = uuid4()
    payload = _outcome(line, quantity="4", total="48.00")

    first, _ = case.savings.record_purchase(
        member=case.member, payload=payload, idempotency_key=key
    )
    replay, created = case.savings.record_purchase(
        member=case.member, payload=payload, idempotency_key=key
    )

    assert not created
    assert replay.saving_record.id == first.saving_record.id
    assert replay.reversed_saving_id == automatic.id
    assert len(case.reversals(automatic.id)) == 1


def test_a_verified_automatic_saving_cannot_be_corrected(case: OrderCase) -> None:
    order_id = case.create()
    case.submit(order_id)
    [automatic] = case.recorded_savings(order_id)
    case.verify(automatic.id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    assert (line.recordable, line.reason, line.correction) == (False, "already_recorded", False)

    with pytest.raises(ConflictError) as raised:
        case.savings.record_purchase(
            member=case.member, payload=_outcome(line, quantity="4", total="48.00")
        )

    assert raised.value.details == {"reason": "purchase_order_line_already_recorded"}
    assert case.ledger() == {automatic.id}
    assert case.reversals(automatic.id) == []


def test_a_corrected_line_cannot_be_recorded_again(case: OrderCase) -> None:
    order_id = case.create()
    case.submit(order_id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    corrected, _ = case.savings.record_purchase(
        member=case.member, payload=_outcome(line, quantity="4", total="48.00")
    )
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines

    with pytest.raises(ConflictError) as raised:
        case.savings.record_purchase(
            member=case.member, payload=_outcome(line, quantity="3", total="30.00")
        )

    assert raised.value.details == {"reason": "purchase_order_line_already_recorded"}
    assert case.ledger() == {corrected.saving_record.id}


def test_an_automatic_saving_is_corrected_only_when_the_outcome_names_it(case: OrderCase) -> None:
    """A caller that doesn't know the line was recorded on submit gets «already recorded», as
    before PPS-250, rather than silently replacing the saving."""
    order_id = case.create()
    case.submit(order_id)
    [automatic] = case.recorded_savings(order_id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    payload = _outcome(line, quantity="4", total="48.00").model_copy(
        update={"corrects_saving_id": None}
    )

    with pytest.raises(ConflictError) as raised:
        case.savings.record_purchase(member=case.member, payload=payload)

    assert raised.value.details == {"reason": "purchase_order_line_already_recorded"}
    assert case.ledger() == {automatic.id}


def test_a_stale_form_does_not_correct_the_saving_of_a_resubmitted_order(case: OrderCase) -> None:
    """The form was opened before the order was withdrawn and submitted again: the line now has a
    newer automatic saving, which the stale figures must not replace."""
    order_id = case.create()
    case.submit(order_id)
    [stale] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    case.withdraw(order_id)
    case.submit(order_id)
    [fresh] = case.recorded_savings(order_id)

    with pytest.raises(ConflictError) as raised:
        case.savings.record_purchase(
            member=case.member,
            payload=_outcome(stale, quantity="4", total="48.00"),
            idempotency_key=uuid4(),
        )

    assert raised.value.details == {"reason": "saving_changed"}
    assert case.ledger() == {fresh.id}
    assert case.reversals(fresh.id) == []


def test_a_stale_correction_is_not_answered_with_another_lines_outcome(case: OrderCase) -> None:
    """A key already used for another outcome is not a replay of this correction."""
    first, second = case.create(), case.create()
    case.submit(first)
    case.submit(second)
    [first_line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=first).lines
    [stale] = case.savings.purchase_prefill(member=case.member, purchase_order_id=second).lines
    key = uuid4()
    case.savings.record_purchase(
        member=case.member,
        payload=_outcome(first_line, quantity="4", total="48.00"),
        idempotency_key=key,
    )
    case.withdraw(second)
    case.submit(second)

    with pytest.raises(ConflictError) as raised:
        case.savings.record_purchase(
            member=case.member,
            payload=_outcome(stale, quantity="4", total="48.00"),
            idempotency_key=key,
        )

    assert raised.value.details == {"reason": "idempotency_key_reused"}


def test_a_key_reused_for_another_line_corrects_nothing(case: OrderCase) -> None:
    first, second = case.create(), case.create()
    case.submit(first)
    case.submit(second)
    [first_line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=first).lines
    [second_line] = case.savings.purchase_prefill(
        member=case.member, purchase_order_id=second
    ).lines
    key = uuid4()
    case.savings.record_purchase(
        member=case.member,
        payload=_outcome(first_line, quantity="4", total="48.00"),
        idempotency_key=key,
    )

    with pytest.raises(ConflictError) as raised:
        case.savings.record_purchase(
            member=case.member,
            payload=_outcome(second_line, quantity="4", total="48.00"),
            idempotency_key=key,
        )

    assert raised.value.details == {"reason": "idempotency_key_reused"}
    assert second_line.recorded_saving_id in case.ledger()


def test_a_correction_is_replayed_after_its_order_is_cancelled(case: OrderCase) -> None:
    """The response was lost and the order cancelled before the retry: the retry still gets the
    outcome that was recorded."""
    order_id = case.create()
    case.submit(order_id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    key = uuid4()
    payload = _outcome(line, quantity="4", total="48.00")
    first, _ = case.savings.record_purchase(
        member=case.member, payload=payload, idempotency_key=key
    )
    case.cancel(order_id)

    replay, created = case.savings.record_purchase(
        member=case.member, payload=payload, idempotency_key=key
    )

    assert not created
    assert replay.saving_record.id == first.saving_record.id
    # Recorded, but the cancellation reversed it: the client must not report it as counting.
    assert first.saving_current
    assert not replay.saving_current


def test_an_outcome_from_an_order_line_is_dated_by_the_order(case: OrderCase) -> None:
    """The browser sends local midnight (Cairo is UTC+2, the day before in UTC); the corrected
    purchase keeps the order date, as the automatic one had, so bill matching dates it the same."""
    order_id = case.create()
    case.submit(order_id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    cairo_midnight = datetime.combine(
        case.payload.order_date, time(), tzinfo=timezone(timedelta(hours=2))
    )

    outcome, _ = case.savings.record_purchase(
        member=case.member,
        payload=_outcome(line, quantity="4", total="48.00").model_copy(
            update={"ordered_at": cairo_midnight}
        ),
    )

    assert outcome.purchase_record.ordered_at == datetime.combine(
        case.payload.order_date, time(), tzinfo=UTC
    )


def test_a_delivery_in_the_first_hours_of_the_order_date_is_accepted(case: OrderCase) -> None:
    """01:00 in Cairo on the order date is 23:00 UTC the day before: still not before the order."""
    order_id = case.create()
    case.submit(order_id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    cairo = timezone(timedelta(hours=2))
    delivered = datetime.combine(case.payload.order_date, time(1), tzinfo=cairo)

    outcome, created = case.savings.record_purchase(
        member=case.member,
        payload=_outcome(line, quantity="4", total="48.00").model_copy(
            update={
                "ordered_at": datetime.combine(case.payload.order_date, time(), tzinfo=cairo),
                "delivered_at": delivered,
            }
        ),
    )

    assert created
    assert outcome.purchase_record.ordered_at <= outcome.purchase_record.delivered_at


def test_a_saving_for_a_product_archived_since_can_be_corrected(case: OrderCase) -> None:
    order_id = case.create()
    case.submit(order_id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    with db.connect(TEST_DATABASE_URL or "") as conn:
        conn.execute(
            "update workspace_product set status = 'archived' where id = %s",
            (line.workspace_product_id,),
        )
        conn.commit()

    outcome, created = case.savings.record_purchase(
        member=case.member, payload=_outcome(line, quantity="4", total="48.00")
    )

    assert created
    assert case.ledger() == {outcome.saving_record.id}


def test_cancelling_reverses_a_corrected_saving(case: OrderCase) -> None:
    order_id = case.create()
    case.submit(order_id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    corrected, _ = case.savings.record_purchase(
        member=case.member, payload=_outcome(line, quantity="4", total="48.00")
    )

    case.cancel(order_id)

    assert case.ledger() == set()
    assert case.reversals(corrected.saving_record.id) == [
        ("order_cancelled", order_id, case.member.membership_id)
    ]


def test_reports_leave_out_a_cancelled_orders_purchases_and_savings(case: OrderCase) -> None:
    kept, cancelled = case.create(), case.create()
    case.submit(kept)
    case.submit(cancelled)
    [kept_saving] = case.recorded_savings(kept)
    [cancelled_saving] = case.recorded_savings(cancelled)
    case.verify(kept_saving.id)
    case.verify(cancelled_saving.id)

    case.cancel(cancelled)

    assert case.report("savings") == {kept_saving.id}
    assert case.report("purchases") == {kept_saving.purchase_record_id}


def test_recording_and_reversing_an_orders_savings_are_audited(case: OrderCase) -> None:
    order_id = case.create()

    case.submit(order_id)
    case.cancel(order_id)

    assert case.audited(order_id) == [
        "savings.order_savings_recorded",
        "savings.order_savings_reversed",
    ]


def test_a_withdrawn_order_can_be_edited_and_submitted_again(case: OrderCase) -> None:
    order_id = case.create()
    case.submit(order_id)
    case.withdraw(order_id)

    case.edit(order_id)
    case.submit(order_id)

    [saving] = case.recorded_savings(order_id)
    assert case.ledger() == {saving.id}


def test_an_automatic_saving_traces_to_the_compared_offer_and_the_order_date(
    case: OrderCase,
) -> None:
    """Reports attribute a saving to a branch through its landed cost, and bill matching dates a
    purchase by when it was ordered, not when the order was submitted."""
    order_id = case.create()
    case.submit(order_id)
    [saving] = case.recorded_savings(order_id)

    purchase = (
        EvidenceService(case.savings._settings)
        .get_evidence(member=case.member, saving_id=saving.id)
        .purchase_record
    )

    assert purchase.landed_cost_id == case.request_landed_cost_id
    assert purchase.ordered_at is not None
    assert purchase.ordered_at.date() == case.payload.order_date


def test_the_analyst_counts_only_verified_savings_never_the_amount_paid(case: OrderCase) -> None:
    """A pending saving is a purchase still awaiting verification: the analyst must not report its
    amount paid (USD 62.50 here) as money saved."""
    order_id = case.create()
    case.submit(order_id)

    conversation = AnalystService(
        settings=case.savings._settings, intent_provider=FakeIntentProvider()
    ).ask(
        member=case.member,
        question_text="How much have we spent?",  # all time: orders are dated 2026-09-30
        idempotency_key=uuid4(),
        bearer_token="unused-in-this-path",
    )

    assert "Total savings: USD 0.00 across 0 record(s)" in conversation.turns[0].answer_text

    # A second order has the first one's price as its baseline, so its saving has a delta.
    second_order = case.create()
    case.submit(second_order)
    [saving] = case.recorded_savings(second_order)
    case.verify(saving.id)
    assert saving.delta is not None and saving.delta.amount != saving.actual_value.amount
    answer = (
        AnalystService(settings=case.savings._settings, intent_provider=FakeIntentProvider())
        .ask(
            member=case.member,
            question_text="How much have we spent?",  # all time: orders are dated 2026-09-30
            idempotency_key=uuid4(),
            bearer_token="unused-in-this-path",
        )
        .turns[0]
        .answer_text
    )
    assert f"Total savings: USD {saving.delta.amount:,.2f} across 1 record(s)" in answer


def test_a_report_puts_an_orders_saving_in_its_own_requests_branch_only(case: OrderCase) -> None:
    """A newer request from another branch, priced from the same compared offer, must not pull the
    saving into that branch's report too."""
    order_id = case.create()
    case.submit(order_id)
    [saving] = case.recorded_savings(order_id)
    case.verify(saving.id)
    with db.connect(TEST_DATABASE_URL or "") as conn:
        own_branch = conn.execute(
            "select pr.branch_id from purchase_request pr where pr.id = %s",
            (case.payload.source_request_id,),
        ).fetchone()[0]
        other_request, other_line = _setup_approved_request(
            conn, case.context.workspace, case.context.product_id
        )
        conn.execute(
            "update purchase_request_line set estimated_unit_price_source_landed_cost_id = %s "
            "where id = %s",
            (case.request_landed_cost_id, other_line),
        )
        conn.execute(
            "update purchase_request set created_at = now() + interval '1 day' where id = %s",
            (other_request,),
        )
        other_branch = conn.execute(
            "select branch_id from purchase_request where id = %s", (other_request,)
        ).fetchone()[0]
        conn.commit()

    assert case.report("savings", own_branch) == {saving.id}
    assert case.report("savings", other_branch) == set()
    assert case.report("purchases", other_branch) == set()


def test_supplier_iq_counts_an_orders_saving_only_once_verified(case: OrderCase) -> None:
    order_id = case.create()
    case.submit(order_id)
    [saving] = case.recorded_savings(order_id)
    iq = SupplierIqService(case.savings._settings)

    def savings_sample() -> int:
        scorecard = iq.get_scorecard(member=case.member, supplier_id=case.payload.supplier_id)
        return scorecard.metrics["savings_contribution"].sample_count

    assert savings_sample() == 0
    case.verify(saving.id)
    assert savings_sample() == 1


def _evidence_reversal(case: OrderCase, saving_id: UUID) -> object:
    return (
        EvidenceService(case.savings._settings)
        .get_evidence(member=case.member, saving_id=saving_id)
        .reversal
    )


@pytest.mark.parametrize(
    ("ending", "reason"), [("cancel", "order_cancelled"), ("withdraw", "order_withdrawn")]
)
def test_a_reversed_savings_evidence_shows_its_reversal(
    case: OrderCase, ending: str, reason: str
) -> None:
    """PPS-254: an old link to the evidence of a saving its order reversed shows why and when."""
    order_id = case.create()
    case.submit(order_id)
    [saving] = case.recorded_savings(order_id)
    assert _evidence_reversal(case, saving.id) is None

    getattr(case, ending)(order_id)

    reversal = _evidence_reversal(case, saving.id)
    assert reversal is not None
    assert (
        reversal.reason,
        reversal.purchase_order_id,
        reversal.order_number,
        reversal.reversed_by,
        reversal.replaced_by_saving_id,
    ) == (reason, order_id, case.order_numbers[order_id], case.member.membership_id, None)
    assert reversal.reversed_at is not None


def test_a_corrected_savings_evidence_names_the_saving_that_replaced_it(case: OrderCase) -> None:
    order_id = case.create()
    case.submit(order_id)
    [automatic] = case.recorded_savings(order_id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    outcome, _created = case.savings.record_purchase(
        member=case.member,
        payload=_outcome(line, quantity="4", total="48.00"),
        idempotency_key=uuid4(),
    )

    reversal = _evidence_reversal(case, automatic.id)

    assert reversal is not None
    assert (reversal.reason, reversal.replaced_by_saving_id) == (
        "corrected",
        outcome.saving_record.id,
    )
    assert _evidence_reversal(case, outcome.saving_record.id) is None


def test_a_corrected_saving_still_names_its_replacement_after_the_order_is_cancelled(
    case: OrderCase,
) -> None:
    """Cancelling reverses the replacement too; the original's evidence keeps pointing at it."""
    order_id = case.create()
    case.submit(order_id)
    [automatic] = case.recorded_savings(order_id)
    [line] = case.savings.purchase_prefill(member=case.member, purchase_order_id=order_id).lines
    outcome, _created = case.savings.record_purchase(
        member=case.member,
        payload=_outcome(line, quantity="4", total="48.00"),
        idempotency_key=uuid4(),
    )

    case.cancel(order_id)

    reversal = _evidence_reversal(case, automatic.id)
    assert reversal is not None
    assert (reversal.reason, reversal.replaced_by_saving_id) == (
        "corrected",
        outcome.saving_record.id,
    )
    replacement = _evidence_reversal(case, outcome.saving_record.id)
    assert replacement is not None
    assert (replacement.reason, replacement.replaced_by_saving_id) == ("order_cancelled", None)


def test_the_analyst_counts_only_sent_orders_as_spend(case: OrderCase) -> None:
    """PPS-256: a draft hasn't been sent to the supplier and a cancelled order won't be paid."""
    case.create()  # a draft
    cancelled = case.create()
    case.submit(cancelled)
    case.cancel(cancelled)
    sent = case.create()
    case.submit(sent)

    answer = (
        AnalystService(settings=case.savings._settings, intent_provider=FakeIntentProvider())
        .ask(
            member=case.member,
            question_text="How much have we spent?",  # all time: orders are dated 2026-09-30
            idempotency_key=uuid4(),
            bearer_token="unused-in-this-path",
        )
        .turns[0]
        .answer_text
    )

    total = case.payload.total
    assert f"Total spend: {total.currency} {total.amount:,.2f} across 1 record(s)" in answer


@pytest.mark.parametrize("status", ["confirmed", "partially_received", "received", "closed"])
def test_an_order_stays_in_spend_after_it_is_submitted(case: OrderCase, status: str) -> None:
    sent = case.create()
    case.submit(sent)
    with db.connect(TEST_DATABASE_URL or "") as conn:
        # Only the status matters to spend; the confirmation and receipt that move it are not.
        conn.execute("set local session_replication_role = replica")
        conn.execute("update purchase_order set status = %s where id = %s", (status, sent))

    answer = (
        AnalystService(settings=case.savings._settings, intent_provider=FakeIntentProvider())
        .ask(
            member=case.member,
            question_text="How much have we spent?",  # all time: orders are dated 2026-09-30
            idempotency_key=uuid4(),
            bearer_token="unused-in-this-path",
        )
        .turns[0]
        .answer_text
    )

    total = case.payload.total
    assert f"Total spend: {total.currency} {total.amount:,.2f} across 1 record(s)" in answer
