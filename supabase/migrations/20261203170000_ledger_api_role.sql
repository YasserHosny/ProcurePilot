-- 20261203170000_ledger_api_role.sql — PPS-252, step 1 of 2
--
-- The ledger tables are to be written only by the API. An order's status change carries effects the
-- API applies in the same transaction: recording or reversing its savings (ADR-029), releasing the
-- source request (ADR-025) and the audit event. A member's own token used directly against
-- PostgREST gets `authenticated`, which can still write these tables and so skip them.
--
-- This step is additive: it creates `ledger_app`, a role only the API can become (the pattern
-- 20261120000100 set with `feedback_app`, and 20261203120000 with `ingestion_app`), and gives it the
-- writes `authenticated` has on purchase_order, purchase_order_line, purchase_record, saving_record
-- and saving_reversal. The API switches to it in the same release. Nothing is revoked here, so the
-- previous API image, which writes as `authenticated`, keeps working while it is replaced and after
-- an image rollback. Step 2, a later migration, revokes those writes from `authenticated` once every
-- running API writes as `ledger_app`.
--
-- Not changed: the policies (they apply to `ledger_app` through its membership of `authenticated`),
-- the triggers, the service_role grants and the stored rows.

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
-- The writes authenticated has (20261018000005, 20261203140000); step 2 takes them from it.
grant insert, update on purchase_order to ledger_app;
grant insert, update, delete on purchase_order_line to ledger_app;
grant insert on purchase_record to ledger_app;
grant insert, update on saving_record to ledger_app;
grant insert on saving_reversal to ledger_app;
