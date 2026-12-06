-- 20261206190000_audit_events_not_through_the_data_api.sql — PPS-279
--
-- A workspace's audit events are recorded by the API, never by a direct call through the Data API.
-- Eight API paths read audit events back: as idempotency receipts (request-group approval, request
-- submit, withdraw and approval decision, RFQ reminder, quotation archive) or as state (quotation
-- archive or restore, match correction and resolution). record_audit_event was callable with a
-- member's token through PostgREST, so a member could record a receipt for their own idempotency
-- key and get «success» without the transition happening (PPS-259 bound the actor, not the action).
--
-- record_audit_event now refuses an event for a workspace when the session logged in as
-- `authenticator` (PostgREST's login role; the API's own connection logs in as postgres) and the
-- call is direct, not from inside another database function or trigger. Those wrappers
-- (link_quotation_to_rfq, unlink_quotation_from_rfq, quotation_supplier_change_unlinks,
-- set_tenant_currency, set_tenant_default_locale, the bill-match triggers) record fixed actions and
-- stay allowed; members cannot create functions. Pre-sign-in events, which name no workspace, still
-- come through the anon key. The API records every workspace event over its own connection
-- (shared/audit.py), so every reader is unchanged.
--
-- Otherwise as in 20261206100000 (PPS-259).

create or replace function record_audit_event(
  p_action              text,
  p_outcome             audit_outcome,
  p_tenant_id           uuid  default null,
  p_actor_membership_id uuid  default null,
  p_actor_email         text  default null,
  p_target              jsonb default null,
  p_trace_id            text  default null
)
returns bigint
language plpgsql
security definer
set search_path = public
as $$
declare
  claims jsonb := nullif(current_setting('request.jwt.claims', true), '')::jsonb;
  claim_tenant uuid := current_tenant_id();
  caller_user uuid := nullif(claims ->> 'sub', '')::uuid;
  event_tenant uuid;
  actor_membership uuid := p_actor_membership_id;
  actor_email text := p_actor_email;
  new_id bigint;
  call_stack text;
begin
  -- A caller holding a tenant claim may only write events for THAT tenant. Passing NULL is
  -- allowed and means a system or pre-authentication event. Anything else is an attempt to
  -- write into another workspace's history and is refused outright.
  if p_tenant_id is not null and claim_tenant is not null and p_tenant_id <> claim_tenant then
    raise exception 'cannot record an audit event for another workspace'
      using errcode = 'insufficient_privilege';
  end if;

  -- An anon or authenticated caller with no tenant claim cannot name a workspace either: that
  -- is the public anon key, and it must not be able to file events under any tenant id.
  if p_tenant_id is not null and claim_tenant is null
     and coalesce(current_setting('role', true), 'none') in ('anon', 'authenticated') then
    raise exception 'cannot record an audit event for a workspace without its claim'
      using errcode = 'insufficient_privilege';
  end if;

  event_tenant := coalesce(p_tenant_id, claim_tenant);

  -- A workspace's events are recorded by the API over its own connection, never by a direct call
  -- through the Data API (PostgREST logs in as `authenticator`), so a member's token cannot write
  -- an event the API later reads back as a receipt or as state (PPS-279). A call from inside a
  -- database function or trigger (link_quotation_to_rfq, set_tenant_currency, ...) records the
  -- fixed action that function names, and stays allowed. Pre-sign-in events name no workspace.
  get diagnostics call_stack = pg_context;
  if event_tenant is not null
     and session_user = 'authenticator'
     and position(E'\n' in call_stack) = 0 then
    raise exception 'a workspace audit event is recorded by the API, not through the Data API'
      using errcode = 'insufficient_privilege';
  end if;

  -- A member's session records events as that member (PPS-259).
  if caller_user is not null then
    if p_actor_membership_id is not null then
      select m.id, m.email into actor_membership, actor_email
      from membership m
      where m.id = p_actor_membership_id
        and m.user_id = caller_user
        and m.tenant_id is not distinct from event_tenant;
      if not found then
        raise exception 'an audit event''s actor must be the member recording it'
          using errcode = 'insufficient_privilege';
      end if;
    else
      select m.id, m.email into actor_membership, actor_email
      from membership m
      where m.user_id = caller_user and m.tenant_id is not distinct from event_tenant
      order by (m.status = 'active') desc, m.id
      limit 1;
      if not found then
        actor_membership := null;
        actor_email := nullif(claims ->> 'email', '');
      end if;
    end if;
  end if;

  insert into audit_event (
    tenant_id, actor_membership_id, actor_email, action, target, outcome, trace_id
  )
  values (
    event_tenant,
    actor_membership,
    actor_email,
    p_action,
    p_target,
    p_outcome,
    p_trace_id
  )
  returning id into new_id;

  return new_id;
end;
$$;
