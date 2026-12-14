-- 20261205100000_order_evidence_api_writes.sql — PPS-265
--
-- A member's supplier confirmations and delivery receipts are written only through the API, as
-- `ledger_app`, the role PPS-252 created for orders and savings (20261203170000, 20261203180000).
-- The API records them in OrdersService.record_confirmation / record_receipt inside its
-- `ledger_app` transaction, with what goes with them: the order's status moves on and the event is
-- audited; accounting sync later runs the three-way match on the stored evidence. A member's own
-- token used directly against PostgREST gets `authenticated`, which could still insert them and
-- skip the status and the audit, and the evidence would then block withdrawing the order or
-- editing its draft lines. `service_role` keeps its INSERT, for server-side jobs.
--
-- One step, not two as in PPS-252: every running API already writes these tables as `ledger_app`
-- (since #650), inheriting the INSERT through `authenticated`. Granting it to `ledger_app` and
-- revoking it from `authenticated` in the same transaction leaves the API's writes untouched.
--
-- Not changed: SELECT for `authenticated`, the policies (they apply to `ledger_app` through its
-- membership of `authenticated`, tenant check included), the append-only revokes, the
-- service_role grants and the stored rows.

grant insert on
  supplier_confirmation,
  supplier_confirmation_line,
  delivery_receipt,
  delivery_receipt_line
to ledger_app;

revoke insert on
  supplier_confirmation,
  supplier_confirmation_line,
  delivery_receipt,
  delivery_receipt_line
from authenticated;
