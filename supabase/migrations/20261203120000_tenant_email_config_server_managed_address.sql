-- 20261203120000_tenant_email_config_server_managed_address.sql — PPS-239
--
-- tenant_email_config.forwarding_address is server-managed. The API mints it from the workspace
-- slug and its configured ingestion domain (modules/ingestion/service.py) and never takes it from
-- a request. This migration makes the database hold the same line for the client roles.
--
--   1. Addresses are unique whatever their case. This step comes first: it is the only one that
--      depends on stored data, so if it fails nothing else in this file has been applied.
--   2. Inserting the row moves to `ingestion_app`, a role only the API can become (the pattern
--      20261120000100 set with `feedback_app`). The database does not know the deployment's
--      ingestion domain, so the whole address can only be trusted from the API's own write.
--   3. `authenticated` keeps SELECT and DELETE, loses INSERT, and its table-wide UPDATE becomes a
--      column grant: enabled, domain_allowlist, daily_limit, spf_dkim_required, updated_at.
--      No client role can change forwarding_address, tenant_id or created_by, or write id,
--      daily_count, daily_count_date or created_at. The daily counter is advanced by the inbound
--      webhook on the API's own connection, not as a client role.
--
-- Not changed: the select, update and delete policies, the service_role grants, and rows already
-- stored (a policy is not applied to existing rows).

-- ---------------------------------------------------------------------------
-- 1. Case-insensitive uniqueness
-- ---------------------------------------------------------------------------
-- This fails, with nothing else applied, if two stored addresses differ only by case. The API
-- cannot have written such a pair: there is one row per workspace and the local part is the
-- workspace's unique lower-case slug. The unique index also serves the lookup the plain index
-- was created for.
create unique index tenant_email_config_address_lower_key
  on tenant_email_config (lower(forwarding_address));
drop index tenant_email_config_address_lookup_idx;

-- ---------------------------------------------------------------------------
-- 2. The role
-- ---------------------------------------------------------------------------
do $$
begin
  create role ingestion_app nologin;
exception when duplicate_object then null;
end
$$;

comment on role ingestion_app is
  'The API''s own role for creating a workspace''s tenant_email_config row. Member of
   authenticated; never granted to authenticator, so PostgREST cannot reach it. 20261203120000.';

-- Member of authenticated: it keeps the SELECT grant, the select policy and the tenant helper
-- functions the insert and its RETURNING rely on.
grant authenticated to ingestion_app;
-- The connection user the API logs in as must be able to `set role ingestion_app`.
grant ingestion_app to postgres;

-- ---------------------------------------------------------------------------
-- 3. Grants
-- ---------------------------------------------------------------------------
revoke insert, update on tenant_email_config from authenticated;

grant update (
  enabled, domain_allowlist, daily_limit, spf_dkim_required, updated_at
) on tenant_email_config to authenticated;

-- What the API's first write sends; everything else comes from column defaults.
grant insert (
  tenant_id, forwarding_address, enabled, domain_allowlist, daily_limit, spf_dkim_required,
  created_by
) on tenant_email_config to ingestion_app;

-- The insert policy follows the grant to ingestion_app. It still checks tenant and owner, the
-- owner role now from the live membership rather than the token claim (current_membership_role,
-- 20260927000000), and also that the row is created by the caller's own membership and that the
-- address's local part is the workspace's slug (lower-case and unique, 20260819000003; not
-- client-writable, 20261018000012).
drop policy tenant_email_config_owner_insert on tenant_email_config;
create policy tenant_email_config_owner_insert on tenant_email_config
  for insert to ingestion_app
  with check (
    tenant_id = current_tenant_id()
    and current_membership_role() = 'owner'
    and created_by = current_membership_id()
    and split_part(forwarding_address, '@', 1) = (select t.slug from tenant t where t.id = tenant_id)
  );

comment on column tenant_email_config.forwarding_address is
  'Server-managed: minted by the API as <tenant.slug>@<ingestion domain> and inserted as
   ingestion_app. No client role can set or change it, and it is unique whatever its case.
   20261203120000.';
