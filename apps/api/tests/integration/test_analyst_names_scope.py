"""PPS-273: an analyst question that names a supplier or product answers for that one and says
so; a name that fits several asks which; a name the model saw that fits none says so."""

# ruff: noqa: F811  (`case` is the order fixture imported from test_saving_on_submit)

from datetime import date
from uuid import UUID, uuid4

import pytest

from integration.catalogue_helpers import TEST_DATABASE_URL, make_workspace_product
from integration.test_saving_on_submit import OrderCase, case  # noqa: F401
from procurepilot_api import db
from procurepilot_api.modules.analyst.intent import (
    FakeIntentProvider,
    IntentEntities,
    IntentResult,
    PriorTurnContext,
)
from procurepilot_api.modules.analyst.schemas import AnalystCategory
from procurepilot_api.modules.analyst.service import AnalystService
from procurepilot_api.modules.orders.schemas import PurchaseOrderCreate

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")

DAHABI, WAFRA = "الذهبي للتموين", "الوفرة للمواد الغذائية"


def _name_suppliers(case: OrderCase) -> tuple[UUID, UUID]:
    first, second = case.context.supplier_ids[:2]
    with db.connect(TEST_DATABASE_URL or "") as conn:
        for supplier_id, name in ((first, DAHABI), (second, WAFRA)):
            conn.execute("update supplier set name = %s where id = %s", (name, supplier_id))
    return first, second


def _order(case: OrderCase, *, supplier: UUID | None = None, product: UUID | None = None) -> UUID:
    """A submitted order for the request's supplier and product, or a manual one for others."""
    line = case.payload.lines[0]
    update: dict[str, object] = {
        "order_number": f"PO-{uuid4().hex[:12]}",
        "order_date": date.today(),
    }
    if supplier is not None or product is not None:
        line = line.model_copy(
            update={
                "workspace_product_id": product or line.workspace_product_id,
                "source_request_line_id": None,
            }
        )
        update |= {"source_request_id": None, "supplier_id": supplier or case.payload.supplier_id}
    payload = case.payload.model_copy(update=update | {"lines": [line]})
    order, created = case.orders.create_order(
        bearer_token="test",
        member=case.member,
        payload=PurchaseOrderCreate.model_validate(payload.model_dump(mode="json")),
        idempotency_key=uuid4(),
    )
    assert created
    case.submit(order.id)
    return order.id


class _Intent:
    """Classifies every question as `category`, with the entities a model would extract."""

    method = "bedrock"
    model_version = "test-names-intent"

    def __init__(self, category: AnalystCategory, **entities: str) -> None:
        self._result = IntentResult(category=category, entities=IntentEntities(**entities))

    def classify(
        self,
        *,
        question: str,
        prior_turn_context: PriorTurnContext | None = None,
        today: date | None = None,
    ) -> IntentResult:
        return self._result


def _ask(case: OrderCase, question: str, intent: object | None = None) -> str:
    return (
        AnalystService(
            settings=case.savings._settings, intent_provider=intent or FakeIntentProvider()
        )
        .ask(
            member=case.member,
            question_text=question,
            idempotency_key=uuid4(),
            bearer_token="unused-in-this-path",
        )
        .turns[0]
        .answer_text
    )


def _spend(case: OrderCase, count: int) -> str:
    total = case.payload.total
    return f"Total spend: {total.currency} {total.amount * count:,.2f} across {count} record(s)"


def test_spend_with_a_supplier_named_in_part_covers_only_that_supplier(case: OrderCase) -> None:
    _first, second = _name_suppliers(case)
    _order(case)
    _order(case, supplier=second)

    dahabi = _ask(case, "How much have we spent with الذهبي?")
    everyone = _ask(case, "How much have we spent?")

    assert dahabi.startswith(f"{DAHABI} · All time: ")
    assert _spend(case, 1) in dahabi
    assert everyone.startswith("All suppliers · All time: ")
    assert _spend(case, 2) in everyone


def test_a_product_name_two_products_share_asks_which(case: OrderCase) -> None:
    with db.connect(TEST_DATABASE_URL or "") as conn, conn.cursor() as cur:
        make_workspace_product(cur, case.context.workspace, name="أرز بسمتي (كيس 10 كجم)")
        make_workspace_product(cur, case.context.workspace, name="أرز بسمتي (كيس 5 كجم)")
    _order(case)

    answer = _ask(case, "ما الإنفاق على أرز بسمتي؟ spend")

    assert answer.startswith("«ارز بسمتي» fits 2 products: ")
    assert "«أرز بسمتي (كيس 10 كجم)»" in answer and "«أرز بسمتي (كيس 5 كجم)»" in answer
    assert "Total spend" not in answer


def test_a_supplier_the_model_named_that_is_not_in_the_workspace_is_said_so(
    case: OrderCase,
) -> None:
    _name_suppliers(case)
    _order(case)

    answer = _ask(
        case,
        "How much have we spent with Almarai?",
        _Intent(AnalystCategory.spend_savings, supplier_name="Almarai"),
    )

    assert answer == "No supplier named «Almarai» in this workspace."


def test_an_orders_question_naming_a_supplier_lists_only_its_orders(case: OrderCase) -> None:
    _first, second = _name_suppliers(case)
    _order(case)
    _order(case, supplier=second)

    answer = _ask(case, "What is the status of our purchase orders with الوفرة?")

    assert answer.startswith(f"{WAFRA}: ")
    assert "1 order(s)" in answer


def _conversation(case: OrderCase, *questions: str) -> list[str]:
    """Ask `questions` in one conversation; return each turn's answer."""
    service = AnalystService(settings=case.savings._settings, intent_provider=FakeIntentProvider())
    conversation_id = None
    answers = []
    for question in questions:
        conversation = service.ask(
            member=case.member,
            question_text=question,
            idempotency_key=uuid4(),
            bearer_token="unused-in-this-path",
            conversation_id=conversation_id,
        )
        conversation_id = conversation.id
        answers.append(conversation.turns[-1].answer_text)
    return answers


def test_answering_which_product_keeps_the_supplier_already_named(case: OrderCase) -> None:
    first, second = _name_suppliers(case)
    with db.connect(TEST_DATABASE_URL or "") as conn, conn.cursor() as cur:
        rice_10 = make_workspace_product(cur, case.context.workspace, name="أرز بسمتي (كيس 10 كجم)")
        make_workspace_product(cur, case.context.workspace, name="أرز بسمتي (كيس 5 كجم)")
    _order(case, supplier=first, product=rice_10)
    _order(case, supplier=second, product=rice_10)

    asked, answered = _conversation(
        case, "How much have we spent on أرز بسمتي with الذهبي?", "أرز بسمتي (كيس 10 كجم)"
    )

    assert asked.startswith("«ارز بسمتي» fits 2 products")
    assert answered.startswith(f"{DAHABI} · أرز بسمتي (كيس 10 كجم) · All time: ")
    assert _spend(case, 1) in answered


def test_products_with_the_same_name_are_said_to_be_indistinguishable(case: OrderCase) -> None:
    with db.connect(TEST_DATABASE_URL or "") as conn, conn.cursor() as cur:
        make_workspace_product(cur, case.context.workspace, name="Nitrile Gloves")
        make_workspace_product(cur, case.context.workspace, name="Nitrile Gloves")
    _order(case)

    answer = _ask(case, "How much have we spent on Nitrile Gloves?")

    assert answer.startswith("«Nitrile Gloves» is the name of 2 products in this workspace")
    assert "Total spend" not in answer


def test_two_suppliers_named_in_one_question_are_asked_about_one_at_a_time(
    case: OrderCase,
) -> None:
    _name_suppliers(case)
    _order(case)

    answer = _ask(case, f"How much have we spent with {DAHABI} and {WAFRA}?")

    assert answer == (
        f"The question names 2 suppliers: «{DAHABI}», «{WAFRA}». Ask about one at a time."
    )
