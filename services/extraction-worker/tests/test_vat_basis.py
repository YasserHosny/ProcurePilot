from decimal import Decimal

import pytest


@pytest.mark.parametrize(
    "phrase",
    [
        "الأسعار شاملة ضريبة القيمة المضافة 15%",
        "السعر شامل ضريبة القيمة المضافة 15%",
        "شاملة ضريبة القيمة المضافة 15%",
        "شامل ضريبة القيمة المضافة 15%",
        "الأسعار شاملة ضريبة القيمة المضافة ١٥٪",
        "Prices include VAT (15%)",
        "Prices include VAT 15%",
        "prices incl. VAT 15%",
        "inclusive of VAT 15%",
        "VAT inclusive 15%",
        "incl. VAT 15%",
        # PPS-289: the rate before "VAT", as English quotes often print it.
        "All prices include 15% VAT",
        "Prices include 15% VAT",
        "prices incl. 15% VAT",
        "Prices including VAT 15%",
        "including VAT 15%",
        "Prices including 15% VAT",
    ],
)
def test_explicit_price_statements(phrase: str) -> None:
    from procurepilot_extraction_worker.vat_basis import detect_vat_basis

    result = detect_vat_basis(phrase, line_sum=None, stated_total=None)
    assert result is not None
    assert result.prices_include_vat is True
    assert result.rate == Decimal("0.15")
    assert result.evidence == phrase
    assert result.confidence == 0.80


@pytest.mark.parametrize(
    "label",
    [
        "الإجمالي شامل ضريبة القيمة المضافة 15%",
        "Total incl. VAT 15%",
        "Total including VAT 15%",
        "Total including 15% VAT",
    ],
)
@pytest.mark.parametrize(
    "line_sum,stated,expected",
    [
        ("100", "100", True),
        ("100", "115", False),
        ("100", "100.01", True),
        ("100", "114.99", False),
        ("100", "107", None),
        (None, "115", None),
    ],
)
def test_total_label_requires_arithmetic(
    label: str, line_sum: str | None, stated: str, expected: bool | None
) -> None:
    from procurepilot_extraction_worker.vat_basis import detect_vat_basis

    result = detect_vat_basis(
        label, line_sum=Decimal(line_sum) if line_sum else None, stated_total=Decimal(stated)
    )
    if expected is None:
        assert result is None
    else:
        assert result.prices_include_vat is expected
        assert result.rate == Decimal("0.15")


@pytest.mark.parametrize(
    "text",
    [
        "Prices include VAT",
        "VAT inclusive",
        "inclusive of VAT",
        "الأسعار شاملة ضريبة القيمة المضافة",
        "VAT 15%",
        "No tax statement",
        "Prices include VAT 100%",
        "Prices include VAT -15%",
        # PPS-289: a negated statement is not evidence that prices include VAT.
        "Prices do not include VAT 15%",
        "Prices do not include 15% VAT",
        "Prices don't include 15% VAT",
        "not including VAT 15%",
        "not incl. VAT 15%",
        "Prices excluding VAT 15%",
        "excl. VAT 15%",
        "الأسعار غير شاملة ضريبة القيمة المضافة 15%",
    ],
)
def test_missing_or_invalid_rate_or_statement_is_not_guessed(text: str) -> None:
    from procurepilot_extraction_worker.vat_basis import detect_vat_basis

    assert detect_vat_basis(text, line_sum=None, stated_total=None) is None


def test_arabic_negation_words_count_only_as_whole_words() -> None:
    """«لا» inside «والاسعار» is part of a word, not a negation (PPS-289)."""
    from procurepilot_extraction_worker.vat_basis import detect_vat_basis

    result = detect_vat_basis(
        "والاسعار شاملة ضريبة القيمة المضافة 15%", line_sum=None, stated_total=None
    )

    assert result is not None
    assert result.prices_include_vat is True
    assert result.rate == Decimal("0.15")


def test_a_negation_on_another_line_does_not_cancel_a_statement() -> None:
    from procurepilot_extraction_worker.vat_basis import detect_vat_basis

    result = detect_vat_basis(
        "Delivery without charge\nPrices include VAT 15%", line_sum=None, stated_total=None
    )

    assert result is not None
    assert result.prices_include_vat is True


@pytest.mark.parametrize(
    "text",
    [
        "Prices don’t include 15% VAT",
        # A subject-less statement that follows another subject is about that subject.
        "Product prices exclude VAT. Shipping including 15% VAT",
    ],
)
def test_statements_about_something_else_are_not_price_evidence(text: str) -> None:
    from procurepilot_extraction_worker.vat_basis import detect_vat_basis

    assert detect_vat_basis(text, line_sum=None, stated_total=None) is None


def test_a_total_label_with_a_colon_still_needs_arithmetic() -> None:
    from procurepilot_extraction_worker.vat_basis import detect_vat_basis

    result = detect_vat_basis(
        "Total: including 15% VAT", line_sum=Decimal("100"), stated_total=Decimal("115")
    )

    assert result is not None
    assert result.prices_include_vat is False
