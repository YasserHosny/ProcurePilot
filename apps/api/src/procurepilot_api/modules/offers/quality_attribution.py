"""Which supplier a delivery incident counts against (PPS-277).

An incident is reported on a purchase request. It counts against the supplier of the order placed
from that request (`purchase_order.source_request_id`), and against none when orders from more
than one supplier were placed from it (a split request can't say whose delivery the incident was
about) or when no order was. An order counts unless it is a draft, or cancelled with nothing
received on it by today: one cancelled after a partial delivery still delivered. The supplier
whose quote priced the request is not used: it may not be the one that delivered.

Supplier IQ v1's quality metric and the supplier quality alert both count this set. The negotiation
brief's service-risk rate keeps its own rule on purpose: incidents on received or closed orders
divided by those orders, both windowed by order date (`load_service_risk_evidence`, PPS-283). The
Supplier IQ v2 risk score doesn't count incidents.
"""


def order_counts(alias: str) -> str:
    """SQL: the order `alias` counts towards attributing an incident (PPS-277, PPS-283)."""
    return f"""(
      {alias}.status <> 'draft'
      and (
        {alias}.status <> 'cancelled'
        or exists (
          select 1 from delivery_receipt_line drl
          join delivery_receipt dr
            on dr.tenant_id = drl.tenant_id and dr.id = drl.delivery_receipt_id
          where drl.tenant_id = {alias}.tenant_id
            and drl.purchase_order_id = {alias}.id
            and drl.received_quantity > 0
            -- a receipt dated later hasn't arrived yet (as in delivery_scoring, PPS-251)
            and dr.receipt_date <= (clock_timestamp() at time zone 'utc')::date
        )
      )
    )"""


# Incidents reported in [window_start, window_end) attributed to `supplier_id`.
QUALITY_ISSUES_SQL = f"""
select dqi.id, dqi.created_at
from delivery_quality_issue dqi
where dqi.created_at >= %(window_start)s
  and dqi.created_at < %(window_end)s
  and exists (
    select 1 from purchase_order po
    where po.tenant_id = dqi.tenant_id
      and po.source_request_id = dqi.purchase_request_id
      and po.supplier_id = %(supplier_id)s
      and {order_counts("po")}
  )
  and not exists (
    select 1 from purchase_order other
    where other.tenant_id = dqi.tenant_id
      and other.source_request_id = dqi.purchase_request_id
      and other.supplier_id <> %(supplier_id)s
      and {order_counts("other")}
  )
order by dqi.created_at, dqi.id
"""
