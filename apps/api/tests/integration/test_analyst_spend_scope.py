"""PPS-272: the analyst's spend and savings cover the period and product the question names,
over every matching order."""

# ruff: noqa: F811  (`case` is the order fixture imported from test_saving_on_submit)

from datetime import UTC, date, datetime, timedelta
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


def _today() -> date:
    """The workspace's day: the fixture's workspace reports in UTC."""
    return datetime.now(UTC).date()


def _last_month(today: date) -> date:
    return today.replace(day=1) - timedelta(days=1)


def _order(case: OrderCase, ordered: date, *, product: UUID | None = None) -> UUID:
    """A submitted order dated `ordered`, for `product` instead of the request's when given."""
    line = case.payload.lines[0]
    if product is not None:
        line = line.model_copy(
            update={"workspace_product_id": product, "source_request_line_id": None}
        )
    update: dict[str, object] = {
        "order_number": f"PO-{uuid4().hex[:12]}",
        "order_date": ordered,
        "lines": [line],
    }
    if product is not None:
        update["source_request_id"] = None  # a manual order, not from the approved request
    payload = case.payload.model_copy(update=update)
    order, created = case.orders.create_order(
        bearer_token="test",
        member=case.member,
        payload=PurchaseOrderCreate.model_validate(payload.model_dump(mode="json")),
        idempotency_key=uuid4(),
    )
    assert created
    case.order_numbers[order.id] = payload.order_number
    case.submit(order.id)
    return order.id


class _ProductIntent:
    """Classifies every question as spend for one product, as the model would for a product named
    by its id."""

    method = "bedrock"
    model_version = "test-product-intent"

    def __init__(self, product_id: UUID) -> None:
        self._product_id = product_id

    def classify(
        self,
        *,
        question: str,
        prior_turn_context: PriorTurnContext | None = None,
        today: date | None = None,
    ) -> IntentResult:
        return IntentResult(
            category=AnalystCategory.spend_savings,
            entities=IntentEntities(product_id=str(self._product_id)),
        )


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


def test_this_months_spend_leaves_out_last_months_orders(case: OrderCase) -> None:
    today = _today()
    _order(case, today)
    _order(case, _last_month(today))

    this_month = _ask(case, "How much have we spent this month?")
    last_month = _ask(case, "How much did we spend last month?")
    all_time = _ask(case, "How much have we spent?")

    assert this_month.startswith(f"All suppliers · {today:%B %Y}: ")
    assert _spend(case, 1) in this_month
    assert _spend(case, 1) in last_month
    assert all_time.startswith("All suppliers · All time: ")
    assert _spend(case, 2) in all_time


def test_a_saving_falls_in_the_month_of_its_orders_date(case: OrderCase) -> None:
    """Verified today, on an order placed last month: it is last month's saving."""
    today = _today()
    _order(case, _last_month(today) - timedelta(days=31))  # the next order's baseline
    ordered_last_month = _order(case, _last_month(today))
    [saving] = case.recorded_savings(ordered_last_month)
    case.verify(saving.id)

    # Nothing was ordered this month, so there is nothing to total.
    assert "No spend or savings records" in _ask(case, "Our savings this month?")
    assert "across 1 record(s)." in _ask(case, "Our savings last month?")


def test_a_product_question_counts_only_that_products_order_lines(case: OrderCase) -> None:
    product = case.payload.lines[0].workspace_product_id
    assert product is not None
    with db.connect(TEST_DATABASE_URL or "") as conn, conn.cursor() as cur:
        other = make_workspace_product(cur, case.context.workspace, name="Other product")
    today = _today()
    _order(case, today)
    _order(case, today, product=other)

    answer = _ask(case, "How much have we spent on this product?", _ProductIntent(product))

    assert _spend(case, 1) in answer


def _copy_order(template: UUID, times: int, **columns: str) -> None:
    """`times` more sent orders like `template`, with SQL `columns` overridden; only their headers
    matter to spend."""
    with db.connect(TEST_DATABASE_URL or "") as conn:
        names = [
            row[0]
            for row in conn.execute(
                "select column_name from information_schema.columns "
                "where table_schema = 'public' and table_name = 'purchase_order' "
                "order by ordinal_position"
            ).fetchall()
        ]

        def copy(column: str) -> str:
            if column in columns:
                return columns[column]
            if column == "id":
                return "gen_random_uuid()"
            if column == "order_number":
                return "order_number || '-' || g"
            if "idempotency_key" in column:
                return "null"
            return column

        conn.execute("set local session_replication_role = replica")
        conn.execute(
            f"insert into purchase_order ({', '.join(names)}) "  # noqa: S608
            f"select {', '.join(copy(c) for c in names)} "
            "from purchase_order, generate_series(1, %s) g where id = %s",
            (times, template),
        )


def test_spend_totals_every_matching_order_not_the_first_500(case: OrderCase) -> None:
    template = _order(case, _today())
    _copy_order(template, 500)

    answer = _ask(case, "How much have we spent this month?")

    assert _spend(case, 501) in answer


def test_a_currency_older_than_the_newest_500_orders_is_still_totalled(case: OrderCase) -> None:
    """Only the citations are capped: older SAR orders behind 500 newer USD ones still count, so
    the answer shows both currencies instead of a USD-only total."""
    template = _order(case, _today())
    _copy_order(template, 500)
    _copy_order(
        template,
        2,
        total_currency="'SAR'",
        tax_currency="'SAR'",
        order_date="order_date - 400",
        order_number="order_number || '-sar-' || g",
    )

    answer = _ask(case, "How much have we spent?")

    assert "Records span multiple currencies (SAR, USD)" in answer
    assert "SAR: spend 125.0000" in answer
