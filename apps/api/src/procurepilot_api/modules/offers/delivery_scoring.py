"""How well a supplier delivered, from what arrived (PPS-251).

Since PPS-247 a submitted order records its purchases as «ordered», and «Record outcome» is no
longer how a delivery gets its outcome. Delivery is scored from delivery receipts instead:

- An order earns the share of its ordered quantity received by its expected date, averaged over
  its lines (a line's share is capped at 1). A receipt after the expected date counts as not
  received.
- Only receipts dated today or earlier count; a receipt dated later doesn't count yet.
- An order is scored once it is due (expected date before today) or all of it has arrived by
  receipts dated today or earlier; otherwise it isn't scored yet, whatever its status.
- An order with no receipts keeps any delivery outcome recorded by hand on its lines (orders from
  before PPS-247), whatever its status or expected date: a person settled it.
- An order belongs to a window when it was placed, was due or had a receipt in it, or an outcome on
  one of its lines was recorded in it.
- A purchase recorded by hand outside any order keeps its recorded outcome.

Supplier IQ's fulfilment and quality metrics and the supplier dispute alert all count this set. A
delivery is disputed when its recorded outcome, or one recorded on any of its order's lines, is.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

ONE = Decimal("1")
ZERO = Decimal("0")


@dataclass(frozen=True)
class ScoredDelivery:
    kind: Literal["purchase_order", "purchase_record"]
    id: UUID
    score: Decimal
    disputed: bool = False
    # What the score was computed from: the receipt lines, or the purchase records with the
    # recorded outcomes. A purchase record scored on its own is `id` itself.
    source_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class DeliverySources:
    """The rows `score_deliveries` reads, loaded together by `load_delivery_sources`."""

    orders: list[dict[str, object]] = field(default_factory=list)
    receipts: list[dict[str, object]] = field(default_factory=list)
    purchases: list[dict[str, object]] = field(default_factory=list)


def recorded_outcome_score(result: str) -> Decimal:
    """A delivery outcome recorded by hand, as a score."""
    return {
        "delivered": ONE,
        "partially_delivered": Decimal("0.5"),
    }.get(result, ZERO)


def score_deliveries(
    *,
    orders: Iterable[dict[str, object]],
    receipts: Iterable[dict[str, object]],
    purchases: Iterable[dict[str, object]],
    today: date,
) -> list[ScoredDelivery]:
    """Score the supplier's deliveries; see the module docstring for the rule.

    `orders` has one row per order line (id, expected_delivery_date, status, line_id,
    ordered_quantity), `receipts` one per receipt line (id, purchase_order_id,
    purchase_order_line_id, received_quantity, receipt_date), and `purchases` the current purchase
    records (id, purchase_order_id, purchase_order_line_id, delivery_result).
    """
    headers: dict[UUID, dict[str, object]] = {}
    lines: dict[UUID, list[tuple[UUID, Decimal]]] = defaultdict(list)
    for row in orders:
        order_id = row["id"]
        headers.setdefault(order_id, row)
        if row.get("line_id") is not None:
            lines[order_id].append((row["line_id"], Decimal(str(row["ordered_quantity"]))))

    received: dict[UUID, list[tuple[Decimal, date]]] = defaultdict(list)
    receipt_ids: dict[UUID, list[UUID]] = defaultdict(list)
    for row in receipts:
        if row["receipt_date"] > today:
            continue
        receipt_ids[row["purchase_order_id"]].append(row["id"])
        received[row["purchase_order_line_id"]].append(
            (Decimal(str(row["received_quantity"])), row["receipt_date"])
        )

    recorded: dict[UUID, list[tuple[UUID, str]]] = defaultdict(list)
    scored: list[ScoredDelivery] = []
    for row in purchases:
        result = str(row["delivery_result"])
        if result == "ordered":
            continue
        order_id = row.get("purchase_order_id")
        if order_id is None:
            scored.append(
                ScoredDelivery(
                    "purchase_record",
                    row["id"],
                    recorded_outcome_score(result),
                    disputed=result == "disputed",
                )
            )
        else:
            recorded[order_id].append((row["id"], result))

    for order_id, header in headers.items():
        due = header.get("expected_delivery_date")
        order_lines = [(line_id, qty) for line_id, qty in lines[order_id] if qty > 0]
        if not order_lines:
            continue
        outcomes = recorded[order_id]
        if not receipt_ids[order_id] and outcomes:
            results = [result for _, result in outcomes]
            score = sum(map(recorded_outcome_score, results), ZERO) / Decimal(len(results))
            source_ids = tuple(record_id for record_id, _ in outcomes)
        else:
            overdue = due is not None and due < today
            arrived = all(
                sum((qty for qty, _ in received[line_id]), ZERO) >= ordered
                for line_id, ordered in order_lines
            )
            # Not the status: a receipt dated later can already have set it to received or closed.
            if not (overdue or arrived):
                continue
            shares = []
            for line_id, ordered in order_lines:
                on_time = sum(
                    (qty for qty, on in received[line_id] if due is None or on <= due), ZERO
                )
                shares.append(min(ONE, on_time / ordered))
            score = sum(shares, ZERO) / Decimal(len(shares))
            source_ids = tuple(receipt_ids[order_id])
        scored.append(
            ScoredDelivery(
                "purchase_order",
                order_id,
                score,
                disputed=any(result == "disputed" for _, result in outcomes),
                source_ids=source_ids,
            )
        )
    return scored


# One statement, so orders, receipts and outcomes come from one snapshot: a receipt or a cancel
# committed between separate reads could otherwise drop or misscore an order. An order counts when
# it was placed, was due, or had a receipt in the window, or when an outcome on one of its lines was
# recorded in it; then all its receipts and its lines' current outcomes up to the window end count.
DELIVERY_SOURCES_SQL = """
with window_purchases as (
  select pr.id, pol.purchase_order_id, pr.purchase_order_line_id,
         pr.delivery_result::text as delivery_result
  from current_purchase_record pr
  left join purchase_order_line pol
    on pol.tenant_id = pr.tenant_id and pol.id = pr.purchase_order_line_id
  where pr.supplier_id = %(supplier_id)s
    and pr.recorded_at >= %(window_start)s
    and pr.recorded_at < %(window_end)s
),
orders as (
  select po.id, po.tenant_id, po.expected_delivery_date, po.status::text as status, po.order_date
  from purchase_order po
  where po.supplier_id = %(supplier_id)s
    and po.status not in ('draft', 'cancelled')
    and (
      (po.order_date >= %(window_start)s and po.order_date < %(window_end)s)
      or (po.expected_delivery_date >= %(window_start)s
          and po.expected_delivery_date < %(window_end)s)
      or exists (
        select 1 from delivery_receipt dr
        where dr.tenant_id = po.tenant_id and dr.purchase_order_id = po.id
          and dr.receipt_date >= %(window_start)s and dr.receipt_date < %(window_end)s
      )
      or po.id in (
        select purchase_order_id from window_purchases
        where purchase_order_id is not null and delivery_result <> 'ordered'
      )
    )
),
purchases as (
  select id, purchase_order_id, purchase_order_line_id, delivery_result
  from window_purchases
  where purchase_order_id is null
  union all
  select pr.id, o.id, pr.purchase_order_line_id, pr.delivery_result::text
  from orders o
  join purchase_order_line pol
    on pol.tenant_id = o.tenant_id and pol.purchase_order_id = o.id
  join current_purchase_record pr
    on pr.tenant_id = pol.tenant_id and pr.purchase_order_line_id = pol.id
  where pr.recorded_at < %(window_end)s
)
select
  (select coalesce(jsonb_agg(jsonb_build_object(
            'id', o.id, 'expected_delivery_date', o.expected_delivery_date, 'status', o.status,
            'line_id', pol.id, 'ordered_quantity', pol.ordered_quantity::text)
          order by o.order_date, o.id, pol.line_number), '[]'::jsonb)
   from orders o
   join purchase_order_line pol
     on pol.tenant_id = o.tenant_id and pol.purchase_order_id = o.id) as orders,
  (select coalesce(jsonb_agg(jsonb_build_object(
            'id', drl.id, 'purchase_order_id', drl.purchase_order_id,
            'purchase_order_line_id', drl.purchase_order_line_id,
            'received_quantity', drl.received_quantity::text, 'receipt_date', dr.receipt_date)
          order by dr.receipt_date, drl.id), '[]'::jsonb)
   from orders o
   join delivery_receipt_line drl
     on drl.tenant_id = o.tenant_id and drl.purchase_order_id = o.id
   join delivery_receipt dr
     on dr.tenant_id = drl.tenant_id and dr.id = drl.delivery_receipt_id) as receipts,
  (select coalesce(jsonb_agg(to_jsonb(p) order by p.id), '[]'::jsonb) from purchases p)
    as purchases
"""

_UUID_FIELDS = ("id", "line_id", "purchase_order_id", "purchase_order_line_id")


def rows_from_json(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """Delivery source rows read as JSON, with their ids, dates and quantities typed again."""
    parsed = []
    for row in rows:
        row = dict(row)
        for key in _UUID_FIELDS:
            if row.get(key) is not None:
                row[key] = UUID(str(row[key]))
        for key in ("expected_delivery_date", "receipt_date"):
            if row.get(key) is not None:
                row[key] = date.fromisoformat(str(row[key]))
        for key in ("ordered_quantity", "received_quantity"):
            if row.get(key) is not None:
                row[key] = Decimal(str(row[key]))
        parsed.append(row)
    return parsed


def load_delivery_sources(
    conn: psycopg.Connection, *, supplier_id: UUID, window_start: date, window_end: date
) -> DeliverySources:
    """The rows behind the supplier's deliveries in [window_start, window_end), as the
    connection's workspace sees them."""
    params = {"supplier_id": supplier_id, "window_start": window_start, "window_end": window_end}
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(DELIVERY_SOURCES_SQL, params)
        row = cur.fetchone()
    assert row is not None
    return DeliverySources(
        orders=rows_from_json(row["orders"]),
        receipts=rows_from_json(row["receipts"]),
        purchases=rows_from_json(row["purchases"]),
    )


def load_scored_deliveries(
    conn: psycopg.Connection,
    *,
    supplier_id: UUID,
    window_start: date,
    window_end: date,
    today: date,
) -> list[ScoredDelivery]:
    """The supplier's scored deliveries in [window_start, window_end)."""
    sources = load_delivery_sources(
        conn, supplier_id=supplier_id, window_start=window_start, window_end=window_end
    )
    return score_deliveries(
        orders=sources.orders, receipts=sources.receipts, purchases=sources.purchases, today=today
    )
