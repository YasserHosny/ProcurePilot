-- 20261203170000_ledger_api_role.sql — PPS-252
--
-- The ledger tables are written only by the API. An order's status change carries effects the API
-- applies in the same transaction: recording or reversing its savings (ADR-029), releasing the
-- source request (ADR-025) and the audit event. A member's own token used directly against
-- PostgREST gets `authenticated`, which until now could also write these tables and so skip them:
-- submit without recording, forge `purchase_record.recording_source`, insert a purchase without its
-- saving, or race a verify against a withdraw.
--
--   1. `ledger_app`, a role only the API can become (the pattern 20261120000100 set with
--      `feedback_app`, and 20261203120000 with `ingestion_app`).
--   2. `authenticated` keeps SELECT and loses INSERT, UPDATE and DELETE on purchase_order,
--      purchase_order_line, purchase_record, saving_record and saving_reversal. `ledger_app` gets
--      exactly the writes `authenticated` had.
--
-- Not changed: the policies (they apply to `ledger_app` through its membership of `authenticated`,
-- so tenant, role and state checks are as before), the triggers, the service_role grants and the
-- stored rows. saving_reversal is still written only by the purchase_order_reverses_savings
-- trigger, now as `ledger_app`.

-- ---------------------------------------------------------------------------
-- 1. The role
-- ---------------------------------------------------------------------------
do $$
begin
  create role ledger_app nologin;
exception when duplicate_object then null;
end
$$;

comment on role ledger_app is
  'The API''s own role for writing orders and savings (purchase_order, purchase_order_line,
   purchase_record, saving_record, saving_reversal). Member of authenticated; never granted to
   authenticator, so PostgREST cannot reach it. 20261203170000, PPS-252.';

-- Member of authenticated: it keeps the SELECT grants, the policies and the tenant helper
-- functions the writes and their RETURNING rely on.
grant authenticated to ledger_app;
-- The connection user the API logs in as must be able to `set role ledger_app`.
grant ledger_app to postgres;

-- ---------------------------------------------------------------------------
-- 2. Grants
-- ---------------------------------------------------------------------------
revoke insert, update, delete on
  purchase_order,
  purchase_order_line,
  purchase_record,
  saving_record,
  saving_reversal
from authenticated;

-- What authenticated could write before (20261018000005, 20261203140000), now only the API.
grant insert, update on purchase_order to ledger_app;
grant insert, update, delete on purchase_order_line to ledger_app;
grant insert on purchase_record to ledger_app;
grant insert, update on saving_record to ledger_app;
grant insert on saving_reversal to ledger_app;
