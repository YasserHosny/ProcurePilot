"""PPS-287: a quote that declares its currency in a labelled line ("Currency: Egyptian Pound
(EGP)") and prints bare amounts states its currency; mixed evidence stays unresolved (FR-011)."""

from __future__ import annotations

import pytest

from procurepilot_extraction_worker.azure_di import _parse_invoice_result


def _layout(declaration: str, price: str, amount: str) -> dict:
    header = ["#", "Part number / description", "Manufacturer", "Qty", "Unit price", "Amount"]
    row = ["1", "MAX485CSA+T Single Transmitter/Receiver RS-422/RS-485", "Analog Devices", "250",
           price, amount]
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
