-- 20261203180000_ledger_revoke_client_writes.sql — PPS-252, step 2 of 2
--
-- The ledger tables are written only by the API. Step 1 (20261203170000) created `ledger_app`, the
-- role the API writes them as, and the API switched to it. This step takes the writes from
-- `authenticated`, the role a member's own token gets against PostgREST, so a direct write can no
-- longer skip what the API does with an order's status change: recording or reversing its savings
-- (ADR-029), releasing the source request (ADR-025) and the audit event. It also closes a forged
-- `purchase_record.recording_source`, a purchase written without its saving, and races between
-- direct writes and the API.
--
-- Apply only once every running API writes as `ledger_app` (step 1's release); an older image
-- writes as `authenticated` and would lose its order and savings writes.
--
-- Not changed: SELECT for `authenticated`, the policies, the triggers, the service_role grants and
-- the stored rows.

revoke insert, update, delete on
  purchase_order,
  purchase_order_line,
  purchase_record,
  saving_record,
  saving_reversal
from authenticated;
