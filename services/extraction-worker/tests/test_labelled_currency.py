"""PPS-287: a quote that declares its currency in a labelled line ("Currency: Egyptian Pound
(EGP)") and prints bare amounts states its currency; mixed evidence stays unresolved (FR-011)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from procurepilot_extraction_worker.azure_di import _parse_invoice_result


def _layout(declaration: str, price: str, amount: str) -> dict:
    header = ["#", "Part number / description", "Manufacturer", "Qty", "Unit price", "Amount"]
    row = [
        "1",
        "MAX485CSA+T Single Transmitter/Receiver RS-422/RS-485",
        "Analog Devices",
        "250",
        price,
        amount,
    ]
    cells = [
        {"rowIndex": r, "columnIndex": c, "content": text, "rowSpan": 1, "columnSpan": 1}
        for r, values in enumerate([header, row])
        for c, text in enumerate(values)
    ]
    content = f"Ramses Components\nQUOTATION\nDate: 07/12/2026\n{declaration}\n"
    return {
        "content": content,
        "paragraphs": [{"content": line} for line in content.splitlines() if line],
        "pages": [],
        "tables": [{"rowCount": 2, "columnCount": len(header), "cells": cells}],
        "documents": [],
    }


@pytest.mark.parametrize(
    "declaration",
    [
        "Currency: Egyptian Pound (EGP)",
        "Currency: EGP",
        "العملة: جنيه مصري",
    ],
)
def test_labelled_currency_prices_bare_amounts(declaration: str) -> None:
    result = _parse_invoice_result(_layout(declaration, "141.22", "35,305.00"), "layout:test")

    assert result.header["currency"].value == "EGP"
    assert result.lines[0].fields["unit_price"].value == {"amount": "141.22", "currency": "EGP"}


def test_labelled_currency_beside_other_currency_amounts_stays_unresolved() -> None:
    result = _parse_invoice_result(
        _layout("Currency: EGP", "$ 141.22", "$ 35,305.00"), "layout:test"
    )

    assert "currency" not in result.header
    assert result.lines[0].fields["unit_price"].value["currency"] is None


def test_label_reads_only_its_own_value_not_the_next_cell() -> None:
    """Azure joins cells with spaces: «Currency: EGP» followed by a cell «Euro pallets» is EGP."""
    layout = _layout("Quotation No: RC-Q-26-1209", "141.22", "35,305.00")
    meta = [
        {"rowIndex": 0, "columnIndex": c, "content": text, "rowSpan": 1, "columnSpan": 1}
        for c, text in enumerate(["Currency: EGP", "Euro pallets 120 x 80 cm"])
    ]
    layout["tables"].insert(0, {"rowCount": 1, "columnCount": 2, "cells": meta})

    result = _parse_invoice_result(layout, "layout:test")

    assert result.header["currency"].value == "EGP"
    assert result.lines[0].fields["unit_price"].value == {"amount": "141.22", "currency": "EGP"}


@pytest.mark.parametrize(
    "total",
    [
        # Azure's own currency metadata on a bare amount disagrees with the declaration.
        NS(content="100.00", confidence=0.9, value_currency=NS(amount=100.0, currency_code="SAR")),
        # The amount itself is printed in another currency.
        NS(content="100.00 SAR", confidence=0.9),
    ],
)
def test_invoice_fields_disagreeing_with_the_declaration_stay_unresolved(total: NS) -> None:
    result = _parse_invoice_result(
        {
            "content": "Ramses Components\nCurrency: EGP\n",
            "paragraphs": [],
            "pages": [],
            "tables": [],
            "documents": [NS(fields={"InvoiceTotal": total})],
        },
        "invoice:test",
    )

    assert "currency" not in result.header
    assert result.stated_total.value["currency"] is None


def test_invoice_conflict_with_the_declaration_survives_the_layout_table_merge() -> None:
    """The table alone reads EGP from the label, but Azure's invoice total says SAR: mixed."""
    layout = _layout("Currency: EGP", "141.22", "35,305.00")
    layout["documents"] = [
        NS(
            fields={
                "InvoiceTotal": NS(
                    content="35,305.00",
                    confidence=0.9,
                    value_currency=NS(amount=35305.0, currency_code="SAR"),
                )
            }
        )
    ]

    result = _parse_invoice_result(layout, "invoice:test")

    assert "currency" not in result.header
    assert result.lines[0].fields["unit_price"].value["currency"] is None


def test_unsupported_azure_currency_code_leaves_the_currency_unresolved() -> None:
    """A code the workspace cannot store (CHF) must not reach the quotation as its currency."""
    result = _parse_invoice_result(
        {
            "content": "Ramses Components\n",
            "paragraphs": [],
            "pages": [],
            "tables": [],
            "documents": [
                NS(
                    fields={
                        "InvoiceTotal": NS(
                            content="100.00",
                            confidence=0.9,
                            value_currency=NS(amount=100.0, currency_code="CHF"),
                        )
                    }
                )
            ],
        },
        "invoice:test",
    )

    assert "currency" not in result.header
    assert result.stated_total.value["currency"] is None
