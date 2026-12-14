"""PPS-148 (ADR-019 amendment): a guardrail holds when splitting the RFQ is cheaper enough.

The best single reply's landed total is compared with a split that takes each RFQ product at its
lowest landed cost across the settled replies. If the split saves more than the guardrail's
threshold (a share of the single total), the guardrail holds; supplier terms, mixed currencies or
a missing landed cost make the comparison unreliable, and then it doesn't hold.
"""

from decimal import Decimal
from uuid import UUID, uuid4

from procurepilot_api.modules.rfq.guardrails import SplitHold, split_hold

RICE, OIL = uuid4(), uuid4()
A, B = uuid4(), uuid4()


def _costs(**by_response: dict[UUID, str]) -> dict[UUID, dict[UUID, tuple[Decimal, str]]]:
    return {
        {"a": A, "b": B}[name]: {
            product: (Decimal(amount), "SAR") for product, amount in costs.items()
        }
        for name, costs in by_response.items()
    }


# A is the cheapest single reply (SAR 4,137); B is cheaper on rice, so a split costs 4,063.
SPLIT_CHEAPER = _costs(
    a={RICE: "2175", OIL: "1962"},
    b={RICE: "2101", OIL: "2046"},
)


def _hold(threshold: str | None, costs=SPLIT_CHEAPER, terms_apply: bool = False):  # noqa: ANN001, ANN202
    return split_hold(
        threshold_pct=None if threshold is None else Decimal(threshold),
        winner_response_id=A,
        landed_by_response=costs,
        product_ids={RICE, OIL},
        terms_apply=terms_apply,
    )


def test_a_split_that_saves_more_than_the_threshold_holds() -> None:
    assert _hold("0.0100") == SplitHold(
        single_total=Decimal("4137"),
        split_total=Decimal("4063"),
        saving=Decimal("74"),
        currency="SAR",
        saving_pct=Decimal("74") / Decimal("4137"),
    )


def test_a_saving_at_or_below_the_threshold_does_not_hold() -> None:
    assert _hold("0.0200") is None  # 74 is 1.79% of 4,137
    exactly_one_percent = _costs(a={RICE: "600", OIL: "400"}, b={RICE: "590", OIL: "410"})
    assert _hold("0.0100", costs=exactly_one_percent) is None  # saves 10 of 1,000


def test_no_threshold_means_off() -> None:
    assert _hold(None) is None


def test_a_zero_threshold_holds_for_any_saving() -> None:
    assert _hold("0") is not None


def test_supplier_terms_make_the_comparison_unreliable() -> None:
    assert _hold("0.0100", terms_apply=True) is None


def test_no_hold_when_the_winner_is_cheapest_on_every_line() -> None:
    costs = _costs(a={RICE: "2000", OIL: "1900"}, b={RICE: "2101", OIL: "2046"})
    assert _hold("0", costs=costs) is None


def test_no_hold_when_the_winner_lacks_a_landed_cost() -> None:
    costs = _costs(a={RICE: "2175"}, b={RICE: "2101", OIL: "2046"})
    assert _hold("0.0100", costs=costs) is None


def test_no_hold_across_currencies() -> None:
    costs = SPLIT_CHEAPER | {B: {RICE: (Decimal("560"), "USD"), OIL: (Decimal("2046"), "SAR")}}
    assert _hold("0.0100", costs=costs) is None
