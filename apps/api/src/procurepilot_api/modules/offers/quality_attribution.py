"""Which supplier a delivery incident counts against (PPS-277).

An incident is reported on a purchase request. It counts against the supplier of the order placed
from that request (`purchase_order.source_request_id`, any order not draft or cancelled), and
against none when orders from more than one supplier were placed from it (a split request can't
say whose delivery the incident was about) or when no order was. The supplier whose quote priced the
request is not used: it may not be the one that delivered.

Supplier IQ v1's quality metric and the supplier quality alert both count this set. Supplier IQ v2
keeps its own, stricter rule (received or closed orders, windowed by order date).
"""

# Incidents reported in [window_start, window_end) attributed to `supplier_id`.
QUALITY_ISSUES_SQL = """
select dqi.id, dqi.created_at
from delivery_quality_issue dqi
where dqi.created_at >= %(window_start)s
  and dqi.created_at < %(window_end)s
  and exists (
    select 1 from purchase_order po
    where po.tenant_id = dqi.tenant_id
      and po.source_request_id = dqi.purchase_request_id
      and po.supplier_id = %(supplier_id)s
      and po.status not in ('draft', 'cancelled')
  )
  and not exists (
    select 1 from purchase_order other
    where other.tenant_id = dqi.tenant_id
      and other.source_request_id = dqi.purchase_request_id
      and other.supplier_id <> %(supplier_id)s
      and other.status not in ('draft', 'cancelled')
  )
order by dqi.created_at, dqi.id
"""
