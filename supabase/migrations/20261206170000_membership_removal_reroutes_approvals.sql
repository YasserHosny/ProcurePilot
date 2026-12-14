-- 20261206170000_membership_removal_reroutes_approvals.sql — PPS-281
--
-- A removal hands the member's pending approvals to an owner in the removal's own statement
-- (FR-009). The API did this in a second request with the remover's token, which since PPS-278
-- reaches nothing once an owner has removed themselves, so a co-owner who left stranded every
-- request waiting on them.
--
-- Every pending step assigned to the removed member, on a request that isn't closed (withdrawn,
-- rejected, delivered), goes to the longest-standing active owner (oldest membership, then id; owner
-- decision 2026-12-06), never the request's own requester while another owner remains (ADR-024),
-- with source owner_fallback, and is audited as requests.approval_step_escalated, the remover as
-- the actor, as the API recorded it. Security
-- definer: approval_step_guard_client_write leaves server-side writers alone, and the audit row is
-- written directly because record_audit_event refuses a member who has just removed themselves.
-- It fires on any update that leaves the status removed, so retrying a removal re-routes steps an
-- earlier removal left behind. With no other active owner (the owner guard keeps one), steps stay.

create or replace function membership_removal_reroutes_approvals()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  caller uuid := nullif(
    nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub', ''
  )::uuid;
  actor_id uuid;
  actor_mail text;
  step record;
  fallback uuid;
begin
  if caller is not null then
    select m.id, m.email into actor_id, actor_mail
      from public.membership m
     where m.tenant_id = new.tenant_id and m.user_id = caller;
  end if;

  for step in
    select s.id, s.purchase_request_id, pr.requested_by_membership_id
      from public.approval_step s
      join public.purchase_request pr
        on pr.tenant_id = s.tenant_id and pr.id = s.purchase_request_id
     where s.tenant_id = new.tenant_id
       and s.assigned_membership_id = new.id
       and s.status = 'pending'
       and pr.status::text not in ('withdrawn', 'rejected', 'delivered')
       for update of s
  loop
    -- The longest-standing active owner, the request's own requester last (ADR-024: a request
    -- goes to its requester only when they are the only owner left).
    select m.id into fallback
      from public.membership m
     where m.tenant_id = new.tenant_id
       and m.role = 'owner'
       and m.status = 'active'
       and m.id <> new.id
     order by (m.id = step.requested_by_membership_id), m.created_at, m.id
     limit 1;
    continue when fallback is null;

    update public.approval_step
       set assigned_membership_id = fallback,
           source = 'owner_fallback'
     where tenant_id = new.tenant_id and id = step.id and status = 'pending';
    continue when not found;

    insert into public.audit_event (tenant_id, actor_membership_id, actor_email, action, target, outcome)
    values (
      new.tenant_id,
      actor_id,
      actor_mail,
      'requests.approval_step_escalated',
      jsonb_build_object(
        'purchase_request_id', step.purchase_request_id,
        'approval_step_id', step.id,
        'assigned_membership_id', fallback,
        'reason', 'assigned_approver_removed'
      ),
      'success'
    );
  end loop;
  return null;
end;
$$;

revoke execute on function membership_removal_reroutes_approvals() from public;

create trigger membership_removal_reroutes_approvals
  after update of status on membership
  for each row
  when (new.status = 'removed')
  execute function membership_removal_reroutes_approvals();
