-- PPS-271: a workspace switch and its audit event commit together.
--
-- The API moved the active flag through set_active_workspace, then recorded
-- `member.active_workspace_switched` in a separate call naming the TARGET workspace with the
-- caller's token, which still names the workspace being left. record_audit_event accepts only
-- events for the claim's own workspace (20261018000004), so every switch to another workspace
-- failed after the flag had already committed: the request answered 503 and the member's next
-- token refresh landed them in the other workspace unasked.
--
-- set_active_workspace now appends the audit event itself, in the same transaction, under the
-- target workspace and the caller's membership there. If the event can't be written, nothing
-- moves. Signature, grants and the «not found» answer for a non-member target (FR-005) are
-- unchanged, so an API still writing its own event (one release) only fails as before.

create or replace function set_active_workspace(p_tenant_id uuid)
returns boolean
language plpgsql
security definer
set search_path = public
as $$
declare
  caller uuid := current_user_id();
  target uuid;
  target_email text;
begin
  if caller is null then
    raise exception 'not authenticated' using errcode = 'insufficient_privilege';
  end if;

  -- Locked until commit, so a removal of this membership running at the same moment either
  -- waits for the switch or wins first, and then this finds no active membership there.
  select m.id, m.email into target, target_email
    from membership m
   where m.user_id = caller
     and m.tenant_id = p_tenant_id
     and m.status = 'active'
     for update;

  -- Not a member: report it as absent, never as forbidden (FR-005). Whether a workspace exists
  -- is itself information.
  if target is null then
    return false;
  end if;

  update membership set is_active_workspace = false
   where user_id = caller and is_active_workspace;

  update membership set is_active_workspace = true
   where id = target;

  -- Written here, not through record_audit_event: the caller's claim names the workspace being
  -- left, and the event belongs to the workspace joined. The switch and its record stand or fall
  -- together.
  insert into audit_event (tenant_id, actor_membership_id, actor_email, action, target, outcome)
  values (
    p_tenant_id,
    target,
    target_email,
    'member.active_workspace_switched',
    jsonb_build_object('tenant_id', p_tenant_id),
    'success'
  );

  return true;
end;
$$;

comment on function set_active_workspace(uuid) is
  'Moves the caller''s active workspace to p_tenant_id and records member.active_workspace_switched
   in that workspace, in one transaction (PPS-271). Returns false, changing nothing, when the
   caller has no active membership there (FR-005). SECURITY DEFINER; the caller comes from the
   JWT.';
