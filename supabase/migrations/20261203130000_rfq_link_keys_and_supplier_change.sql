-- 20261203130000_rfq_link_keys_and_supplier_change.sql — spec 026 US1 follow-up (PPS-246, ADR-028).
--
-- From the local review of the US1 diff:
--
-- 1. Keyed retries. PUT/DELETE /quotations/{id}/rfq-link take an Idempotency-Key, as every mutation
--    does, but the link functions ignored it: a delayed retry of an earlier request could move a link
--    back or remove a newer one. rfq_link_request keeps each key's first result; the keyed overloads
--    link_quotation_to_rfq(quotation, rfq, key) and unlink_quotation_from_rfq(quotation, key) return
--    it on a replay without changing anything. The table is for these functions only: RLS is on and
--    forced, its policy pins the tenant, and no client role has a grant on it.
-- 2. A supplier correction on a linked quotation (FR-013, R6). Changing quotation.supplier_id now
--    removes a member link in the same statement (with its manual recipient and the RFQ's reply
--    state, an audit event and a guardrail re-evaluation). It is refused for a reply that came in the
--    RFQ's email thread (the thread fixes the supplier), a link a request was prepared from, an
--    authorized quotation, and a member who may not act on the RFQ (owner or its creator).
--
-- A key replays only for the same action, quotation and RFQ; another use is refused
-- (idempotency_key_reused), and the caller's role is checked before any replay.
--
-- Forward-only.

-- 1. Keyed retries ------------------------------------------------------------------------------

create table rfq_link_request (
  tenant_id       uuid not null references tenant(id) on delete cascade,
  idempotency_key uuid not null,
  action          text not null check (action in ('link', 'unlink')),
  quotation_id    uuid not null,
  result          jsonb,
  created_at      timestamptz not null default now(),
  primary key (tenant_id, idempotency_key)
);

comment on table rfq_link_request is
  'First result of each keyed link/unlink call (spec 026), returned on a replay. Written and read only
   by link_quotation_to_rfq / unlink_quotation_from_rfq.';

alter table rfq_link_request enable row level security;
alter table rfq_link_request force row level security;

create policy rfq_link_request_tenant on rfq_link_request
  for all to authenticated
  using (tenant_id = current_tenant_id())
  with check (tenant_id = current_tenant_id());

revoke all on rfq_link_request from public, anon, authenticated;
grant select, insert, update, delete on rfq_link_request to service_role;

create or replace function link_quotation_to_rfq(
  p_quotation_id uuid, p_rfq_id uuid, p_idempotency_key uuid
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
declare
  v_tenant uuid := public.current_tenant_id();
  v_prior public.rfq_link_request%rowtype;
  v_result jsonb;
begin
  -- The caller's role is checked before a replay, as on a first call.
  if v_tenant is null or public.current_membership_id() is null
     or coalesce(public.current_membership_role(), '') not in ('owner', 'buyer') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;
  if p_idempotency_key is not null then
    perform pg_advisory_xact_lock(
      hashtextextended('rfq-link-key:' || v_tenant::text || ':' || p_idempotency_key::text, 0)
    );
    select * into v_prior
    from public.rfq_link_request k
    where k.tenant_id = v_tenant and k.idempotency_key = p_idempotency_key;
    if found then
      if v_prior.action <> 'link' or v_prior.quotation_id <> p_quotation_id
         or v_prior.result->>'rfq_id' is distinct from p_rfq_id::text then
        raise exception 'idempotency_key_reused' using errcode = 'P0001';
      end if;
      return v_prior.result;
    end if;
  end if;

  v_result := public.link_quotation_to_rfq(p_quotation_id, p_rfq_id)
    || jsonb_build_object('rfq_id', p_rfq_id);

  if p_idempotency_key is not null then
    insert into public.rfq_link_request (tenant_id, idempotency_key, action, quotation_id, result)
    values (v_tenant, p_idempotency_key, 'link', p_quotation_id, v_result);
  end if;
  return v_result;
end;
$$;

create or replace function unlink_quotation_from_rfq(p_quotation_id uuid, p_idempotency_key uuid)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
declare
  v_tenant uuid := public.current_tenant_id();
  v_prior public.rfq_link_request%rowtype;
  v_result jsonb;
begin
  if v_tenant is null or public.current_membership_id() is null
     or coalesce(public.current_membership_role(), '') not in ('owner', 'buyer') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;
  if p_idempotency_key is not null then
    perform pg_advisory_xact_lock(
      hashtextextended('rfq-link-key:' || v_tenant::text || ':' || p_idempotency_key::text, 0)
    );
    select * into v_prior
    from public.rfq_link_request k
    where k.tenant_id = v_tenant and k.idempotency_key = p_idempotency_key;
    if found then
      if v_prior.action <> 'unlink' or v_prior.quotation_id <> p_quotation_id then
        raise exception 'idempotency_key_reused' using errcode = 'P0001';
      end if;
      return v_prior.result;
    end if;
  end if;

  v_result := public.unlink_quotation_from_rfq(p_quotation_id);

  if p_idempotency_key is not null then
    insert into public.rfq_link_request (tenant_id, idempotency_key, action, quotation_id, result)
    values (v_tenant, p_idempotency_key, 'unlink', p_quotation_id, v_result);
  end if;
  return v_result;
end;
$$;

revoke all on function link_quotation_to_rfq(uuid, uuid, uuid) from public, anon;
revoke all on function unlink_quotation_from_rfq(uuid, uuid) from public, anon;
grant execute on function link_quotation_to_rfq(uuid, uuid, uuid) to authenticated;
grant execute on function unlink_quotation_from_rfq(uuid, uuid) to authenticated;

-- 2. A supplier correction on a linked quotation ------------------------------------------------

create or replace function quotation_supplier_change_unlinks()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
declare
  v_old record;
  -- Inside a definer body current_setting('role') is still the caller's (20261018000004). Only a
  -- client session carries member claims; server-side updates (workers, service_role) don't.
  v_client boolean := coalesce(current_setting('role', true), '') in ('authenticated', 'anon');
  v_member uuid;
  v_role text;
  v_email text;
  v_removed boolean;
begin
  if new.supplier_id is not distinct from old.supplier_id then
    return new;
  end if;

  select resp.id, resp.source, rec.id as recipient_id, rec.rfq_id, r.created_by_membership_id
    into v_old
  from public.rfq_response resp
  join public.rfq_recipient rec
    on rec.tenant_id = resp.tenant_id and rec.id = resp.rfq_recipient_id
  join public.rfq r on r.tenant_id = rec.tenant_id and r.id = rec.rfq_id
  where resp.tenant_id = old.tenant_id and resp.quotation_id = old.id;
  if not found then
    return new;
  end if;

  if v_old.source = 'email_thread' then
    raise exception 'supplier_fixed_by_rfq_reply' using errcode = 'P0001';
  end if;
  -- The same rules as unlink_quotation_from_rfq: the link is fixed once the quotation is
  -- authorized, and a member may only remove a link on an RFQ they may act on (ADR-026).
  if old.status::text not in ('pending', 'extracting', 'extracted', 'in_review') then
    raise exception 'quotation_not_editable' using errcode = 'P0001';
  end if;
  if v_client then
    v_member := public.current_membership_id();
    v_role := public.current_membership_role();
    if coalesce(v_role, '') not in ('owner', 'buyer')
       or (v_role <> 'owner' and v_old.created_by_membership_id is distinct from v_member) then
      raise exception 'link_not_yours' using errcode = 'P0001';
    end if;
  end if;
  if exists (
    select 1 from public.purchase_request pr
    where pr.tenant_id = old.tenant_id and pr.source_rfq_response_id = v_old.id
  ) or exists (
    select 1 from public.auto_preparation_event e
    where e.tenant_id = old.tenant_id and e.rfq_response_id = v_old.id
  ) then
    raise exception 'link_in_use' using errcode = 'P0001';
  end if;

  perform public.rfq_link_lock(old.tenant_id, v_old.rfq_id);
  delete from public.rfq_response resp where resp.tenant_id = old.tenant_id and resp.id = v_old.id;
  v_removed := public.rfq_link_cleanup(old.tenant_id, v_old.rfq_id, v_old.recipient_id);
  perform public.rfq_link_requeue_guardrail(old.tenant_id, v_old.rfq_id);

  select m.email into v_email
  from public.membership m
  where m.tenant_id = old.tenant_id and m.id = v_member;
  perform public.record_audit_event(
    'rfq.response_unlinked', 'success'::public.audit_outcome, old.tenant_id, v_member, v_email,
    jsonb_build_object(
      'rfq_id', v_old.rfq_id,
      'rfq_recipient_id', v_old.recipient_id,
      'quotation_id', old.id,
      'recipient_removed', v_removed,
      'reason', 'supplier_changed'
    ),
    null
  );
  return new;
end;
$$;

comment on function quotation_supplier_change_unlinks() is
  'BEFORE UPDATE OF supplier_id on quotation: a member link is removed with the change (spec 026
   FR-013); an emailed RFQ reply''s supplier, and a link a request was prepared from, can''t change.
   20261203130000.';

revoke all on function quotation_supplier_change_unlinks() from public, anon, authenticated;

create trigger quotation_supplier_change_unlinks
  before update of supplier_id on quotation
  for each row
  execute function quotation_supplier_change_unlinks();
