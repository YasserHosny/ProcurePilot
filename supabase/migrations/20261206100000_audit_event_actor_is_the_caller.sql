-- 20261206100000_audit_event_actor_is_the_caller.sql — PPS-259
--
-- An audit event's actor is the member who recorded it. Every API path records events through
-- record_audit_event (security definer), passing the actor itself; nothing bound that actor to the
-- caller, and `authenticated` could also insert into audit_event directly with any actor. A member's
-- own token could therefore file an event under another member's name, and the
-- audit_event_webhook_delivery trigger would forward it.
--
-- 1. `authenticated` no longer inserts into audit_event directly; record_audit_event, which runs as
--    its owner, is the only way in. No application code inserts directly.
-- 2. For a member's session (a token with a `sub`), record_audit_event binds the actor: an omitted
--    actor_membership_id is the caller's live membership (current_membership_id()) and an omitted
--    actor_email the caller's own (the token's email claim, else the membership's); a given one
--    that is none of the caller's addresses (the token's, the sign-in account's in auth.users, the
--    membership's) is refused. Worker and service sessions (no `sub`) pass their own actor
--    or none, as before.
--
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
  claim_tenant uuid := current_tenant_id();
  claim_email text := lower(nullif(
    nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'email', ''
  ));
  caller_membership uuid;
  caller_email text;
  account_email text;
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

  -- A member's session records events as that member (PPS-259).
  if current_user_id() is not null then
    caller_membership := current_membership_id();
    select lower(m.email) into caller_email from membership m where m.id = caller_membership;
    select lower(u.email) into account_email from auth.users u where u.id = current_user_id();
    if p_actor_membership_id is not null
       and p_actor_membership_id is distinct from caller_membership then
      raise exception 'an audit event''s actor must be the member recording it'
        using errcode = 'insufficient_privilege';
    end if;
    if p_actor_email is not null
       and lower(p_actor_email) is distinct from claim_email
       and lower(p_actor_email) is distinct from caller_email
       and lower(p_actor_email) is distinct from account_email then
      raise exception 'an audit event''s actor email must be the member recording it'
        using errcode = 'insufficient_privilege';
    end if;
    actor_membership := coalesce(p_actor_membership_id, caller_membership);
    actor_email := coalesce(p_actor_email, claim_email, caller_email);
  end if;

  insert into audit_event (
    tenant_id, actor_membership_id, actor_email, action, target, outcome, trace_id
  )
  values (
    coalesce(p_tenant_id, claim_tenant),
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
