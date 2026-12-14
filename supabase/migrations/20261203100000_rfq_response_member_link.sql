-- 20261203100000_rfq_response_member_link.sql — spec 026, PPS-246, ADR-028: a member links a
-- quotation to the RFQ it answers (a WhatsApp photo or a PDF received outside the RFQ's email thread).
--
-- Until now only the ingestion worker created an RFQ reply (rfq_response), as service_role, when an
-- inbound email threaded onto an RFQ recipient's message. Client writes on rfq_response were revoked
-- on purpose (20261018000009). This migration adds a second, narrow write path:
--
-- 1. rfq_response.source ('email_thread' | 'member_link') and linked_by_membership_id, so every reply
--    says how it arrived and who linked it. Existing rows are email_thread.
-- 2. One RFQ per quotation: unique (tenant_id, quotation_id). The RFQ-aware matching reader already
--    gives up when a quotation maps to two RFQs (rfq/read_api.py), so a duplicate would silently turn
--    it off.
-- 3. rfq_recipient.status 'manual': a supplier added to an RFQ by linking their quote. Never emailed
--    (no outbound message, no sent_at), never reminded. Send selects only draft/failed recipients and
--    reminders require 'sent', so both skip it without code changes.
-- 4. link_quotation_to_rfq / unlink_quotation_from_rfq, SECURITY DEFINER with a pinned search_path,
--    like cancel_rfq (20261104000300). They are the only way a member creates, moves or removes a
--    reply or a manual recipient. Who may call: an active owner, or the buyer who created the RFQ
--    (ADR-026). Each one, in its own transaction:
--      * locks the quotation row first, so two calls for one quotation, or a call and the quotation's
--        confirmation, run one after the other;
--      * takes the RFQ's preparation lock (the advisory key of rfq/service.py
--        lock_rfq_for_preparation) and the RFQ row lock, so a link can't interleave with prepare,
--        split, or cancel_rfq called directly;
--      * writes its own audit events and, when a reply leaves an RFQ, the guardrail re-evaluation
--        job. Calling a function directly (it is exposed to members) therefore skips nothing, and
--        nothing is left to do after commit.
--    Errors carry a stable message the API maps to its error codes. A repeated link to the same RFQ
--    changes nothing, writes nothing and returns changed = false.
-- 5. The client rfq_recipient insert/update/delete policies keep their rules and gain
--    status <> 'manual', so a manual row can only be made, kept or removed by the functions.
-- 6. Client-role guards (the pattern of rfq_guard_client_update, 20261104000700): a recipient's
--    tenant, RFQ and supplier can't be changed, and neither a recipient nor an RFQ can be deleted
--    while it has a reply. Before, a creator using the database directly could delete or re-point a
--    recipient and so remove or move a reply (emailed or linked) without the checks above.
--
-- Definer functions bypass RLS (see 20260915000005), so every table read here is pinned to the
-- caller's tenant explicitly. Forward-only.

-- 0. Pre-check: a quotation must not already answer two RFQs -------------------------------------

do $$
declare
  v_duplicates bigint;
begin
  select count(*) into v_duplicates
  from (
    select tenant_id, quotation_id from rfq_response
    group by tenant_id, quotation_id having count(*) > 1
  ) d;
  if v_duplicates > 0 then
    raise exception 'rfq_response has % quotation(s) linked to more than one reply; resolve them '
      'before applying 20261203100000', v_duplicates;
  end if;
end;
$$;

-- 1–2. rfq_response: source, actor, one RFQ per quotation ------------------------------------------

alter table rfq_response
  add column source text not null default 'email_thread',
  add column linked_by_membership_id uuid,
  add constraint rfq_response_source_check
    check (source in ('email_thread', 'member_link')),
  add constraint rfq_response_member_link_actor
    check ((source = 'member_link') = (linked_by_membership_id is not null)),
  add constraint rfq_response_linked_by_fkey
    foreign key (tenant_id, linked_by_membership_id) references membership (tenant_id, id),
  add constraint rfq_response_quotation_key unique (tenant_id, quotation_id);

comment on column rfq_response.source is
  'How the reply arrived: email_thread (ingestion matched the RFQ email thread) or member_link '
  '(a member linked the quotation, spec 026). Only member_link replies can be moved or removed.';
comment on column rfq_response.linked_by_membership_id is
  'The member who linked the quotation; set exactly when source = member_link.';

-- 3. rfq_recipient: manual ----------------------------------------------------------------------

alter table rfq_recipient drop constraint rfq_recipient_status_check;
alter table rfq_recipient
  add constraint rfq_recipient_status_check
    check (status in ('draft', 'sent', 'failed', 'manual')),
  add constraint rfq_recipient_manual_unsent
    check (
      status <> 'manual'
      or (outbound_message_id is null and sent_at is null and reminder_count = 0)
    );

-- 4. The functions ------------------------------------------------------------------------------

-- Remove what a reply left behind on an RFQ: a manual recipient with no reply left, and the
-- 'responded' status when no reply remains. Internal: called by the two functions below only.
create or replace function rfq_link_cleanup(p_tenant uuid, p_rfq_id uuid, p_recipient_id uuid)
returns boolean
language plpgsql
set search_path = pg_catalog, public, pg_temp
as $$
declare
  v_removed boolean := false;
begin
  delete from public.rfq_recipient rec
  where rec.tenant_id = p_tenant
    and rec.id = p_recipient_id
    and rec.status = 'manual'
    and not exists (
      select 1 from public.rfq_response resp
      where resp.tenant_id = p_tenant and resp.rfq_recipient_id = rec.id
    );
  v_removed := found;

  update public.rfq r
  set status = 'sent'
  where r.tenant_id = p_tenant
    and r.id = p_rfq_id
    and r.status = 'responded'
    and not exists (
      select 1
      from public.rfq_response resp
      join public.rfq_recipient rec
        on rec.tenant_id = resp.tenant_id and rec.id = resp.rfq_recipient_id
      where resp.tenant_id = p_tenant and rec.rfq_id = p_rfq_id
    );

  return v_removed;
end;
$$;

revoke all on function rfq_link_cleanup(uuid, uuid, uuid) from public, anon, authenticated;

-- The RFQ's preparation lock (the key of rfq/service.py lock_rfq_for_preparation), then its row
-- lock, which cancel_rfq's update also needs. Returns the stored status.
create or replace function rfq_link_lock(p_tenant uuid, p_rfq_id uuid)
returns text
language plpgsql
set search_path = pg_catalog, public, pg_temp
as $$
declare
  v_status text;
begin
  perform pg_advisory_xact_lock(
    hashtextextended('rfq-prepare:' || p_tenant::text || ':' || p_rfq_id::text, 0)
  );
  select r.status into v_status
  from public.rfq r
  where r.tenant_id = p_tenant and r.id = p_rfq_id
  for update;
  return v_status;
end;
$$;

revoke all on function rfq_link_lock(uuid, uuid) from public, anon, authenticated;

-- A reply left an RFQ: a pending reply may have been what held a guardrail back (ADR-019).
create or replace function rfq_link_requeue_guardrail(p_tenant uuid, p_rfq_id uuid)
returns void
language sql
set search_path = pg_catalog, public, pg_temp
as $$
  insert into public.ingestion_jobs (tenant_id, job_type, payload)
  values (p_tenant, 'guardrail_eval', jsonb_build_object('rfq_id', p_rfq_id));
$$;

revoke all on function rfq_link_requeue_guardrail(uuid, uuid) from public, anon, authenticated;

create or replace function link_quotation_to_rfq(p_quotation_id uuid, p_rfq_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
declare
  v_tenant uuid := public.current_tenant_id();
  v_role text := public.current_membership_role();
  v_member uuid := public.current_membership_id();
  v_email text;
  v_rfq record;
  v_quote record;
  v_old record;
  v_status text;
  v_recipient uuid;
  v_added boolean := false;
  v_response uuid;
  v_target jsonb;
begin
  if v_tenant is null or v_member is null or coalesce(v_role, '') not in ('owner', 'buyer') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

  select r.id, r.created_by_membership_id into v_rfq
  from public.rfq r
  where r.tenant_id = v_tenant and r.id = p_rfq_id;
  if not found or (v_role <> 'owner' and v_rfq.created_by_membership_id <> v_member) then
    raise exception 'rfq_not_found' using errcode = 'P0002';
  end if;

  -- The quotation's row lock first: everything below reads a state no other link, unlink or
  -- confirmation of this quotation can change until we commit.
  select q.id, q.supplier_id, q.status into v_quote
  from public.quotation q
  where q.tenant_id = v_tenant and q.id = p_quotation_id and q.deleted_at is null
  for update;
  if not found then
    raise exception 'quotation_not_found' using errcode = 'P0002';
  end if;
  if v_quote.status::text not in ('pending', 'extracting', 'extracted', 'in_review') then
    raise exception 'quotation_not_editable' using errcode = 'P0001';
  end if;

  select resp.id, resp.source, rec.id as recipient_id, rec.rfq_id, r.created_by_membership_id
    into v_old
  from public.rfq_response resp
  join public.rfq_recipient rec
    on rec.tenant_id = resp.tenant_id and rec.id = resp.rfq_recipient_id
  join public.rfq r on r.tenant_id = rec.tenant_id and r.id = rec.rfq_id
  where resp.tenant_id = v_tenant and resp.quotation_id = p_quotation_id;

  if found then
    if v_old.source = 'email_thread' then
      raise exception 'link_from_email_thread' using errcode = 'P0001';
    end if;
    if v_old.rfq_id = p_rfq_id then
      return jsonb_build_object(
        'rfq_response_id', v_old.id,
        'rfq_recipient_id', v_old.recipient_id,
        'recipient_added', false,
        'moved_from_rfq_id', null,
        'changed', false
      );
    end if;
    if v_role <> 'owner' and v_old.created_by_membership_id <> v_member then
      raise exception 'rfq_not_found' using errcode = 'P0002';
    end if;
    if exists (
      select 1 from public.purchase_request pr
      where pr.tenant_id = v_tenant and pr.source_rfq_response_id = v_old.id
    ) or exists (
      select 1 from public.auto_preparation_event e
      where e.tenant_id = v_tenant and e.rfq_response_id = v_old.id
    ) then
      raise exception 'link_in_use' using errcode = 'P0001';
    end if;
  end if;

  if v_quote.supplier_id is null then
    raise exception 'supplier_required' using errcode = 'P0001';
  end if;

  -- Lock both RFQs on a move, in a fixed order, so two moves can't deadlock. The status is read
  -- under the locks: a prepare or a cancel may have just finished.
  if v_old.rfq_id is not null and v_old.rfq_id < p_rfq_id then
    perform public.rfq_link_lock(v_tenant, v_old.rfq_id);
    v_status := public.rfq_link_lock(v_tenant, p_rfq_id);
  elsif v_old.rfq_id is not null then
    v_status := public.rfq_link_lock(v_tenant, p_rfq_id);
    perform public.rfq_link_lock(v_tenant, v_old.rfq_id);
  else
    v_status := public.rfq_link_lock(v_tenant, p_rfq_id);
  end if;
  if v_status is null then
    raise exception 'rfq_not_found' using errcode = 'P0002';
  end if;
  if v_status not in ('sent', 'responded') then
    raise exception 'rfq_not_linkable' using errcode = 'P0001', detail = v_status;
  end if;

  if v_old.id is not null then
    delete from public.rfq_response resp where resp.tenant_id = v_tenant and resp.id = v_old.id;
  end if;

  select rec.id into v_recipient
  from public.rfq_recipient rec
  where rec.tenant_id = v_tenant and rec.rfq_id = p_rfq_id and rec.supplier_id = v_quote.supplier_id;
  if not found then
    insert into public.rfq_recipient (tenant_id, rfq_id, supplier_id, status)
    values (v_tenant, p_rfq_id, v_quote.supplier_id, 'manual')
    returning id into v_recipient;
    v_added := true;
  end if;

  insert into public.rfq_response (
    tenant_id, rfq_recipient_id, quotation_id, source, linked_by_membership_id
  )
  values (v_tenant, v_recipient, p_quotation_id, 'member_link', v_member)
  returning id into v_response;

  -- As the ingestion worker does for an emailed reply.
  update public.rfq r
  set status = 'responded'
  where r.tenant_id = v_tenant
    and r.id = p_rfq_id
    and r.status = 'sent'
    and r.needed_by_date >= current_date;

  if v_old.id is not null then
    perform public.rfq_link_cleanup(v_tenant, v_old.rfq_id, v_old.recipient_id);
    perform public.rfq_link_requeue_guardrail(v_tenant, v_old.rfq_id);
  end if;

  select m.email into v_email from public.membership m where m.tenant_id = v_tenant and m.id = v_member;
  v_target := jsonb_build_object(
    'rfq_id', p_rfq_id,
    'rfq_recipient_id', v_recipient,
    'quotation_id', p_quotation_id,
    'supplier_id', v_quote.supplier_id
  );
  if v_added then
    perform public.record_audit_event(
      'rfq.recipient_added_manually', 'success'::public.audit_outcome, v_tenant, v_member, v_email,
      v_target, null
    );
  end if;
  if v_old.id is not null then
    v_target := v_target || jsonb_build_object('from_rfq_id', v_old.rfq_id);
  end if;
  perform public.record_audit_event(
    'rfq.response_linked', 'success'::public.audit_outcome, v_tenant, v_member, v_email,
    v_target, null
  );

  return jsonb_build_object(
    'rfq_response_id', v_response,
    'rfq_recipient_id', v_recipient,
    'recipient_added', v_added,
    'moved_from_rfq_id', v_old.rfq_id,
    'changed', true
  );
end;
$$;

create or replace function unlink_quotation_from_rfq(p_quotation_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
declare
  v_tenant uuid := public.current_tenant_id();
  v_role text := public.current_membership_role();
  v_member uuid := public.current_membership_id();
  v_email text;
  v_quote record;
  v_old record;
  v_removed boolean;
begin
  if v_tenant is null or v_member is null or coalesce(v_role, '') not in ('owner', 'buyer') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

  select q.id, q.status into v_quote
  from public.quotation q
  where q.tenant_id = v_tenant and q.id = p_quotation_id and q.deleted_at is null
  for update;
  if not found then
    raise exception 'quotation_not_found' using errcode = 'P0002';
  end if;
  if v_quote.status::text not in ('pending', 'extracting', 'extracted', 'in_review') then
    raise exception 'quotation_not_editable' using errcode = 'P0001';
  end if;

  select resp.id, resp.source, rec.id as recipient_id, rec.rfq_id, r.created_by_membership_id
    into v_old
  from public.rfq_response resp
  join public.rfq_recipient rec
    on rec.tenant_id = resp.tenant_id and rec.id = resp.rfq_recipient_id
  join public.rfq r on r.tenant_id = rec.tenant_id and r.id = rec.rfq_id
  where resp.tenant_id = v_tenant and resp.quotation_id = p_quotation_id;
  if not found then
    return null;
  end if;
  if v_old.source = 'email_thread' then
    raise exception 'link_from_email_thread' using errcode = 'P0001';
  end if;
  if v_role <> 'owner' and v_old.created_by_membership_id <> v_member then
    raise exception 'rfq_not_found' using errcode = 'P0002';
  end if;
  if exists (
    select 1 from public.purchase_request pr
    where pr.tenant_id = v_tenant and pr.source_rfq_response_id = v_old.id
  ) or exists (
    select 1 from public.auto_preparation_event e
    where e.tenant_id = v_tenant and e.rfq_response_id = v_old.id
  ) then
    raise exception 'link_in_use' using errcode = 'P0001';
  end if;

  perform public.rfq_link_lock(v_tenant, v_old.rfq_id);
  delete from public.rfq_response resp where resp.tenant_id = v_tenant and resp.id = v_old.id;
  v_removed := public.rfq_link_cleanup(v_tenant, v_old.rfq_id, v_old.recipient_id);
  perform public.rfq_link_requeue_guardrail(v_tenant, v_old.rfq_id);

  select m.email into v_email from public.membership m where m.tenant_id = v_tenant and m.id = v_member;
  perform public.record_audit_event(
    'rfq.response_unlinked', 'success'::public.audit_outcome, v_tenant, v_member, v_email,
    jsonb_build_object(
      'rfq_id', v_old.rfq_id,
      'rfq_recipient_id', v_old.recipient_id,
      'quotation_id', p_quotation_id,
      'recipient_removed', v_removed
    ),
    null
  );

  return jsonb_build_object(
    'rfq_id', v_old.rfq_id,
    'rfq_recipient_id', v_old.recipient_id,
    'recipient_removed', v_removed
  );
end;
$$;

revoke all on function link_quotation_to_rfq(uuid, uuid) from public, anon;
revoke all on function unlink_quotation_from_rfq(uuid) from public, anon;
grant execute on function link_quotation_to_rfq(uuid, uuid) to authenticated;
grant execute on function unlink_quotation_from_rfq(uuid) to authenticated;

-- 5. Client recipient writes can't make, change or remove a manual row --------------------------
-- Same rules as 20261018000009 (insert, delete) and 20261104000200 (update), plus status <> 'manual'.

drop policy rfq_recipient_insert on rfq_recipient;
create policy rfq_recipient_insert on rfq_recipient
  for insert to authenticated
  with check (
    tenant_id = current_tenant_id()
    and status <> 'manual'
    and current_membership_role() in ('owner', 'buyer')
    and exists (
      select 1 from rfq r
      where r.tenant_id = rfq_recipient.tenant_id
        and r.id = rfq_recipient.rfq_id
        and r.created_by_membership_id = current_membership_id()
    )
  );

drop policy rfq_recipient_update on rfq_recipient;
create policy rfq_recipient_update on rfq_recipient
  for update to authenticated
  using (
    tenant_id = current_tenant_id()
    and status <> 'manual'
    and current_membership_role() in ('owner', 'buyer')
    and exists (
      select 1 from rfq r
      where r.tenant_id = rfq_recipient.tenant_id
        and r.id = rfq_recipient.rfq_id
        and (r.created_by_membership_id = current_membership_id()
             or current_membership_role() = 'owner')
    )
  )
  with check (
    tenant_id = current_tenant_id()
    and status <> 'manual'
    and current_membership_role() in ('owner', 'buyer')
    and exists (
      select 1 from rfq r
      where r.tenant_id = rfq_recipient.tenant_id
        and r.id = rfq_recipient.rfq_id
        and (r.created_by_membership_id = current_membership_id()
             or current_membership_role() = 'owner')
    )
  );

drop policy rfq_recipient_delete on rfq_recipient;
create policy rfq_recipient_delete on rfq_recipient
  for delete to authenticated
  using (
    tenant_id = current_tenant_id()
    and status <> 'manual'
    and current_membership_role() in ('owner', 'buyer')
    and exists (
      select 1 from rfq r
      where r.tenant_id = rfq_recipient.tenant_id
        and r.id = rfq_recipient.rfq_id
        and r.created_by_membership_id = current_membership_id()
    )
  );

-- 6. Client-role guards: a reply can't be removed or moved by deleting or re-pointing what it hangs on

create or replace function rfq_recipient_guard_client_write()
returns trigger
language plpgsql
set search_path = pg_catalog, public, pg_temp
as $$
begin
  if current_user not in ('authenticated', 'anon') then
    return coalesce(new, old);
  end if;

  if tg_op = 'UPDATE' then
    if new.tenant_id <> old.tenant_id or new.rfq_id <> old.rfq_id
       or new.supplier_id <> old.supplier_id then
      raise exception 'a recipient''s RFQ and supplier can''t be changed' using errcode = '42501';
    end if;
    return new;
  end if;

  if exists (
    select 1 from public.rfq_response resp
    where resp.tenant_id = old.tenant_id and resp.rfq_recipient_id = old.id
  ) then
    raise exception 'a recipient with a reply can''t be deleted' using errcode = '42501';
  end if;
  return old;
end;
$$;

comment on function rfq_recipient_guard_client_write() is
  'BEFORE UPDATE OR DELETE guard on rfq_recipient for client roles (authenticated, anon): the
   tenant, RFQ and supplier are fixed, and a recipient with a reply is never deleted. Replies are
   moved or removed only by unlink_quotation_from_rfq / link_quotation_to_rfq. 20261203100000.';

create trigger rfq_recipient_guard_client_write
  before update or delete on rfq_recipient
  for each row
  execute function rfq_recipient_guard_client_write();

-- Deleting an RFQ cascades to its recipients and replies as the table owner, past the guard above,
-- so the RFQ delete is guarded too.
create or replace function rfq_guard_client_delete()
returns trigger
language plpgsql
set search_path = pg_catalog, public, pg_temp
as $$
begin
  if current_user in ('authenticated', 'anon') and exists (
    select 1
    from public.rfq_response resp
    join public.rfq_recipient rec
      on rec.tenant_id = resp.tenant_id and rec.id = resp.rfq_recipient_id
    where rec.tenant_id = old.tenant_id and rec.rfq_id = old.id
  ) then
    raise exception 'an RFQ with a reply can''t be deleted' using errcode = '42501';
  end if;
  return old;
end;
$$;

comment on function rfq_guard_client_delete() is
  'BEFORE DELETE guard on rfq for client roles (authenticated, anon): an RFQ with a reply is never
   deleted, since the delete would cascade to its replies. 20261203100000.';

create trigger rfq_guard_client_delete
  before delete on rfq
  for each row
  execute function rfq_guard_client_delete();
