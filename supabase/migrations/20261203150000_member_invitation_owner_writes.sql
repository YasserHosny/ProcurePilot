-- 20261203150000_member_invitation_owner_writes.sql — PPS-258
--
-- Invitations are issued, re-sent and revoked by a workspace owner. The API's invitation routes
-- already require the owner role and write member_invitation through PostgREST with the caller's
-- own token. This migration makes the database hold the same rule for the client roles, with the
-- role read from the live membership (current_membership_role, as 20260927000000 and
-- 20261203120000 do) rather than the token's member_role claim.
--
--   1. The single tenant-wide policy becomes one policy per command, each requiring an active
--      owner of the workspace. An invitation's issuer is always the caller's own membership, and
--      a new invitation starts pending.
--   2. `authenticated` keeps SELECT; INSERT and UPDATE become column grants (the columns the API
--      writes: issue sends tenant_id, email, display_name, role, token_hash, invited_by,
--      expires_at, status; re-send rotates token_hash and expires_at; revoke sets status). No
--      client role can change an invitation's tenant, address, role or issuer once written, or
--      delete one.
--   3. accept_member_invitation turns an invitation into a membership only while its issuer is
--      still an active owner of the workspace; otherwise it returns NULL, as for a revoked or
--      expired invitation.
--   4. When an owner is demoted or removed, their pending invitations are revoked in the same
--      transaction, so no one re-sends a link that acceptance would refuse.
--
-- Not changed: service_role grants (the API marks invitations accepted or expired with it),
-- member_invitation_for_token, and rows already stored.

-- ---------------------------------------------------------------------------
-- 1. Policies
-- ---------------------------------------------------------------------------
drop policy member_invitation_isolation on member_invitation;

create policy member_invitation_owner_select on member_invitation
  for select to authenticated
  using (
    tenant_id = current_tenant_id()
    and current_membership_role() = 'owner'
  );

create policy member_invitation_owner_insert on member_invitation
  for insert to authenticated
  with check (
    tenant_id = current_tenant_id()
    and current_membership_role() = 'owner'
    and invited_by = current_membership_id()
    and status = 'pending'
  );

create policy member_invitation_owner_update on member_invitation
  for update to authenticated
  using (
    tenant_id = current_tenant_id()
    and current_membership_role() = 'owner'
  )
  with check (
    tenant_id = current_tenant_id()
    and current_membership_role() = 'owner'
    and status in ('pending', 'revoked')
  );

-- ---------------------------------------------------------------------------
-- 2. Grants
-- ---------------------------------------------------------------------------
revoke insert, update, delete on member_invitation from authenticated;

grant insert (
  tenant_id, email, display_name, role, token_hash, invited_by, expires_at, status
) on member_invitation to authenticated;

grant update (token_hash, expires_at, status) on member_invitation to authenticated;

-- ---------------------------------------------------------------------------
-- 3. Acceptance re-checks the issuer
-- ---------------------------------------------------------------------------
-- Body as before, plus the issuer check. CREATE OR REPLACE keeps the function's owner and its
-- EXECUTE grants (20261018000004 revoked it from public, anon and authenticated).
create or replace function accept_member_invitation(p_token_hash text, p_user_id uuid, p_email text)
returns uuid
language plpgsql
security definer
set search_path = public
as $$
declare
  invitation   member_invitation%rowtype;
  existing_id  uuid;
  new_id       uuid;
  has_active   boolean;
begin
  select * into invitation
    from member_invitation
   where token_hash = p_token_hash
   for update;

  if not found then
    return null;
  end if;

  if invitation.status in ('revoked', 'expired') or invitation.expires_at <= now() then
    return null;
  end if;

  if not exists (
    select 1 from membership
     where id = invitation.invited_by
       and tenant_id = invitation.tenant_id
       and role = 'owner'
       and status = 'active'
  ) then
    return null;
  end if;

  if lower(invitation.email) <> lower(p_email) then
    raise exception 'invitation was issued to a different address'
      using errcode = 'insufficient_privilege';
  end if;

  select exists (
    select 1 from membership
     where user_id = p_user_id and is_active_workspace and status = 'active'
  ) into has_active;

  select id into existing_id
    from membership
   where tenant_id = invitation.tenant_id and user_id = p_user_id;

  if existing_id is not null then
    update member_invitation set status = 'accepted' where id = invitation.id;
    return existing_id;
  end if;

  if invitation.status = 'accepted' then
    return null;
  end if;

  insert into membership (tenant_id, user_id, email, role, is_active_workspace)
  values (invitation.tenant_id, p_user_id, p_email, invitation.role, not has_active)
  on conflict (tenant_id, user_id) do update set status = 'active'
  returning id into new_id;

  update member_invitation set status = 'accepted' where id = invitation.id;

  return new_id;
end;
$$;

-- ---------------------------------------------------------------------------
-- 4. A former owner's pending invitations are revoked
-- ---------------------------------------------------------------------------
-- SECURITY DEFINER so the revocation does not depend on the caller's own invitation rights.
create or replace function revoke_former_owner_invitations()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  update member_invitation
     set status = 'revoked'
   where tenant_id = new.tenant_id
     and invited_by = new.id
     and status = 'pending';
  return null;
end;
$$;

revoke execute on function revoke_former_owner_invitations() from public, anon, authenticated;

create trigger membership_revoke_former_owner_invitations
  after update of role, status on membership
  for each row
  when (
    old.role = 'owner' and old.status = 'active'
    and (new.role <> 'owner' or new.status <> 'active')
  )
  execute function revoke_former_owner_invitations();
