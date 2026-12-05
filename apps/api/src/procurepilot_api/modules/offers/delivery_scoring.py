"""How well a supplier delivered, from what arrived (PPS-251).

Since PPS-247 a submitted order records its purchases as «ordered», and «Record outcome» is no
longer how a delivery gets its outcome. Delivery is scored from delivery receipts instead:

- An order earns the share of its ordered quantity received by its expected date, averaged over
  its lines (a line's share is capped at 1). A receipt after the expected date counts as not
  received.
- Only receipts dated today or earlier count; a receipt dated later doesn't count yet.
- An order is scored once it is due (expected date before today), closed, or received by a
  receipt dated today or earlier; an open order without an expected date, or not yet due, is not.
- An order with no receipts keeps any delivery outcome recorded by hand on its lines (orders from
  before PPS-247), whatever its status or expected date: a person settled it.
- A purchase recorded by hand outside any order keeps its recorded outcome.

Supplier IQ's fulfilment and quality metrics and the supplier dispute alert all count this set. A
delivery is disputed when its recorded outcome, or one recorded on any of its order's lines, is.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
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
    ordered_quantity), `receipts` one per receipt line (purchase_order_id,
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
    has_receipts: set[UUID] = set()
    for row in receipts:
        if row["receipt_date"] > today:
            continue
        has_receipts.add(row["purchase_order_id"])
        received[row["purchase_order_line_id"]].append(
            (Decimal(str(row["received_quantity"])), row["receipt_date"])
        )

    recorded: dict[UUID, list[str]] = defaultdict(list)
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
            recorded[order_id].append(result)

    for order_id, header in headers.items():
        due = header.get("expected_delivery_date")
        status = str(header.get("status"))
        order_lines = [(line_id, qty) for line_id, qty in lines[order_id] if qty > 0]
        if not order_lines:
            continue
        outcomes = recorded[order_id]
        if order_id not in has_receipts and outcomes:
            score = sum(map(recorded_outcome_score, outcomes), ZERO) / Decimal(len(outcomes))
        else:
            overdue = due is not None and due < today
            arrived = status == "closed" or (status == "received" and order_id in has_receipts)
            if not (overdue or arrived):
                continue
            shares = []
            for line_id, ordered in order_lines:
                on_time = sum(
                    (qty for qty, on in received[line_id] if due is None or on <= due), ZERO
                )
                shares.append(min(ONE, on_time / ordered))
            score = sum(shares, ZERO) / Decimal(len(shares))
        scored.append(
            ScoredDelivery("purchase_order", order_id, score, disputed="disputed" in outcomes)
        )
    return scored


ORDERS_SQL = """
select po.id, po.expected_delivery_date, po.status::text as status,
       pol.id as line_id, pol.ordered_quantity
from purchase_order po
join purchase_order_line pol
  on pol.tenant_id = po.tenant_id and pol.purchase_order_id = po.id
where po.supplier_id = %(supplier_id)s
  and po.order_date >= %(window_start)s
  and po.order_date < %(window_end)s
  and po.status not in ('draft', 'cancelled')
order by po.order_date, po.id, pol.line_number
"""

# Not filtered on status: the scorer only reads receipts of the orders ORDERS_SQL returned, and an
# order cancelled between the two reads must keep its receipts rather than score as unreceived.
RECEIPTS_SQL = """
select drl.purchase_order_id, drl.purchase_order_line_id, drl.received_quantity, dr.receipt_date
from delivery_receipt_line drl
join delivery_receipt dr
  on dr.tenant_id = drl.tenant_id and dr.id = drl.delivery_receipt_id
join purchase_order po
  on po.tenant_id = drl.tenant_id and po.id = drl.purchase_order_id
where po.supplier_id = %(supplier_id)s
  and po.order_date >= %(window_start)s
  and po.order_date < %(window_end)s
order by dr.receipt_date, drl.id
"""

PURCHASES_SQL = """
select pr.id, pol.purchase_order_id, pr.purchase_order_line_id, pr.delivery_result
from current_purchase_record pr
left join purchase_order_line pol
  on pol.tenant_id = pr.tenant_id and pol.id = pr.purchase_order_line_id
where pr.supplier_id = %(supplier_id)s
  and pr.recorded_at >= %(window_start)s
  and pr.recorded_at < %(window_end)s
order by pr.recorded_at, pr.id
"""


def load_scored_deliveries(
    conn: psycopg.Connection,
    *,
    supplier_id: UUID,
    window_start: date,
    window_end: date,
    today: date,
) -> list[ScoredDelivery]:
    """The supplier's scored deliveries for orders placed, and purchases recorded, in
    [window_start, window_end), as the connection's workspace sees them."""
    params = {"supplier_id": supplier_id, "window_start": window_start, "window_end": window_end}
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(ORDERS_SQL, params)
        orders = [dict(row) for row in cur.fetchall()]
        cur.execute(RECEIPTS_SQL, params)
        receipts = [dict(row) for row in cur.fetchall()]
        cur.execute(PURCHASES_SQL, params)
        purchases = [dict(row) for row in cur.fetchall()]
    return score_deliveries(orders=orders, receipts=receipts, purchases=purchases, today=today)
