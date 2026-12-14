"""A request prepared from an RFQ names it by its number, never by a UUID fragment (PPS-297)."""

from __future__ import annotations

from uuid import uuid4

from postgrest.exceptions import APIError

from procurepilot_api.modules.requests import service


class _Query:
    def __init__(self, rows: list[dict[str, object]] | None) -> None:
        self._rows = rows

    def select(self, *_: object) -> _Query:
        return self

    def in_(self, *_: object) -> _Query:
        return self

    def execute(self) -> _Query:
        if self._rows is None:
            raise APIError({"message": "boom"})
        return self

    @property
    def data(self) -> list[dict[str, object]]:
        return self._rows or []


class _Client:
    def __init__(self, rows: list[dict[str, object]] | None) -> None:
        self._rows = rows
        self.tables: list[str] = []

    def table(self, name: str) -> _Query:
        self.tables.append(name)
        return _Query(self._rows)


def _group_row(rfq_id: str, number: int | None) -> dict[str, object]:
    return {
        "id": str(uuid4()),
        "request_group_id": "g-1",
        "created_at": "2026-12-01T10:00:00Z",
        "supplier_name": "Arkan",
        "request_group": {
            "id": str(uuid4()),
            "rfq_id": rfq_id,
            "rfq_reference_number": number,
            "combined_total_amount": "55465.00",
            "combined_total_currency": "EGP",
            "best_single_total_amount": "56950.00",
            "best_single_total_currency": "EGP",
            "saving_amount": "1485.00",
            "saving_currency": "EGP",
        },
    }


def test_numbers_come_back_keyed_by_rfq_id() -> None:
    rfq_id = str(uuid4())
    client = _Client([{"id": rfq_id, "reference_number": 2}])

    assert service._rfq_reference_numbers(client, [rfq_id, rfq_id, None]) == {rfq_id: 2}
    assert client.tables == ["rfq"]


def test_a_reader_who_cannot_see_the_rfq_gets_no_number() -> None:
    # RLS returns no row to approvers and branch managers: no number, and no error.
    assert service._rfq_reference_numbers(_Client([]), [str(uuid4())]) == {}


def test_a_failed_lookup_does_not_break_the_request_read() -> None:
    assert service._rfq_reference_numbers(_Client(None), [str(uuid4())]) == {}


def test_no_ids_cost_no_query() -> None:
    client = _Client([])

    assert service._rfq_reference_numbers(client, [None]) == {}
    assert client.tables == []


def test_group_summary_carries_the_number() -> None:
    rfq_id = str(uuid4())
    row = _group_row(rfq_id, 2)

    summary = service._request_group_summaries([row])[str(row["id"])]

    assert summary.rfq_reference_number == 2
    assert str(summary.rfq_id) == rfq_id


def test_group_summary_without_a_number_stays_empty() -> None:
    row = _group_row(str(uuid4()), None)

    assert service._request_group_summaries([row])[str(row["id"])].rfq_reference_number is None
