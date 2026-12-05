-- 20261206100000_audit_event_actor_is_the_caller.sql — PPS-259
--
-- An audit event's actor is the member who recorded it. Every API path records events through
-- record_audit_event (security definer), passing the actor itself; nothing bound that actor to the
-- caller, and `authenticated` could also insert into audit_event directly with any actor. A member's
-- own token could therefore file an event under another member's name, and the
-- audit_event_webhook_delivery trigger would forward it.
--
-- 1. `authenticated` no longer inserts into audit_event directly; record_audit_event, which runs as
--    its owner, is the way in for every API path. (Two privileged writers insert directly and are
--    unchanged: set_active_workspace, a definer function, and the operator script invite_member.py.)
-- 2. For a member's session (a token with a `sub`), record_audit_event binds the actor to the
--    caller: a given actor_membership_id must be one of the caller's own memberships in the event's
--    workspace (active or not, so an owner's audit of their own removal still records), an omitted
--    one is the caller's membership there, and actor_email is that membership's address, whatever
--    was passed (the API takes a member's email from the membership too). Another member's id is
--    refused. Worker and service sessions (no `sub`, or no claims at all) pass their own actor or
--    none, as before.

-- Not changed: reads (every member reads the workspace's log), the tenant checks, append-only
-- (no UPDATE or DELETE for anyone), and events with no workspace from anon (pre-sign-in events).

revoke insert on audit_event from authenticated;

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
