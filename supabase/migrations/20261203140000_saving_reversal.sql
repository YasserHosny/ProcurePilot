-- 20261203140000_saving_reversal.sql
--
-- PPS-247 / ADR-029: a purchase order records its savings when it is submitted, and a cancelled or
-- withdrawn order reverses them. Outcome history is append-only (Constitution II), so a reversal is
-- a new row, never an update or delete of the saving it reverses.
--
--   1. purchase_record.recording_source: 'manual' («Record outcome») or 'order_submitted'.
--   2. saving_reversal: one append-only row per reversed saving_record, written by a trigger on the
--      purchase order's status change (cancel, or withdraw back to draft).
--   3. current_saving_record / current_purchase_record: the savings and purchases with no reversal.
--      Every reader of "the ledger", spend or bill matching uses them.
--   4. One CURRENT purchase_record per order line (was: one per line, ever), so a withdrawn and
--      re-submitted order can record again.
--   5. A reversed saving can't be verified.
--   6. The order lifecycle guard ignores automatic pending savings as evidence against a withdraw.
--   7. purchase_record writes: owner and buyer only, only for an order line whose order has been
--      submitted, never updated or deleted by a client; a deleted draft line clears its link.
--   8. The reporting readers count only current savings, attributed to one branch.

-- 1. How a purchase record was made.
alter table purchase_record
  add column if not exists recording_source text not null default 'manual';

alter table purchase_record
  drop constraint if exists purchase_record_recording_source_check;
alter table purchase_record
  add constraint purchase_record_recording_source_check
  check (recording_source in ('manual', 'order_submitted'));

comment on column purchase_record.recording_source is
  'manual: recorded through «Record outcome». order_submitted: recorded automatically when its
   purchase order was submitted (ADR-029).';

-- 2. Reversals.
create table if not exists saving_reversal (
  id                uuid primary key default gen_random_uuid(),
  tenant_id         uuid not null references tenant(id) on delete cascade,
  saving_record_id  uuid not null,
  purchase_order_id uuid not null,
  reason            text not null,
  reversed_by       uuid not null,
  reversed_at       timestamptz not null default now(),
  constraint saving_reversal_reason_check
    check (reason in ('order_cancelled', 'order_withdrawn')),
  constraint saving_reversal_one_per_saving unique (tenant_id, saving_record_id),
  constraint saving_reversal_tenant_id_key unique (tenant_id, id),
  constraint saving_reversal_saving_record_fkey
    foreign key (tenant_id, saving_record_id)
    references saving_record (tenant_id, id) on delete cascade,
  constraint saving_reversal_purchase_order_fkey
    foreign key (tenant_id, purchase_order_id) references purchase_order (tenant_id, id),
  constraint saving_reversal_reversed_by_fkey
    foreign key (tenant_id, reversed_by) references membership (tenant_id, id)
);

comment on table saving_reversal is
  'Append-only: a saving_record that no longer counts, and why (ADR-029). No role may update or
   delete a row. The reversed saving_record itself is never changed. purchase_order_id keeps the
   trace to the order even after a withdrawn draft''s lines are replaced.';

alter table saving_reversal enable row level security;
alter table saving_reversal force row level security;

drop policy if exists saving_reversal_select on saving_reversal;
create policy saving_reversal_select on saving_reversal
  for select to authenticated
  using (tenant_id = current_tenant_id());

drop policy if exists saving_reversal_insert on saving_reversal;
create policy saving_reversal_insert on saving_reversal
  for insert to authenticated
  with check (
    tenant_id = current_tenant_id()
    and current_membership_role() in ('owner', 'buyer')
    and reversed_by = current_membership_id()
    -- Only the order transition that reverses it: the saving was recorded from this order's lines,
    -- and the order is already cancelled, or back in draft with this saving automatic and pending.
    and exists (
      select 1
      from saving_record sr
      join purchase_record pr
        on pr.tenant_id = sr.tenant_id and pr.id = sr.purchase_record_id
      join purchase_order_line pol
        on pol.tenant_id = pr.tenant_id and pol.id = pr.purchase_order_line_id
      join purchase_order po
        on po.tenant_id = pol.tenant_id and po.id = pol.purchase_order_id
      where sr.tenant_id = saving_reversal.tenant_id
        and sr.id = saving_reversal.saving_record_id
        and po.id = saving_reversal.purchase_order_id
        and (
          (po.status = 'cancelled' and saving_reversal.reason = 'order_cancelled')
          or (po.status = 'draft' and saving_reversal.reason = 'order_withdrawn'
              and pr.recording_source = 'order_submitted' and sr.status = 'pending')
        )
    )
  );

revoke all on saving_reversal from public, anon, authenticated, service_role;
grant select, insert on saving_reversal to authenticated, service_role;

create or replace function refuse_saving_reversal_mutation()
returns trigger
language plpgsql
as $$
begin
  raise exception 'saving reversals are append-only'
    using errcode = 'restrict_violation',
          hint = 'A saving_reversal cannot be changed or removed by any role.';
end;
$$;

drop trigger if exists saving_reversal_append_only on saving_reversal;
create trigger saving_reversal_append_only
  before update or delete on saving_reversal
  for each row
  execute function refuse_saving_reversal_mutation();

-- TRUNCATE skips row triggers; refuse it too, or the reversed savings would count again.
drop trigger if exists saving_reversal_no_truncate on saving_reversal;
create trigger saving_reversal_no_truncate
  before truncate on saving_reversal
  for each statement
  execute function refuse_saving_reversal_mutation();

-- The reversal is part of the order's status change, whichever path makes it (the API or a direct
-- write through the database API): cancelling reverses every current saving recorded from the
-- order's lines; withdrawing (submitted -> draft) reverses the automatic pending ones. A manual or
-- verified saving blocks the withdraw in purchase_order_lifecycle_guard.
create or replace function reverse_savings_on_order_transition()
returns trigger
language plpgsql
as $$
declare
  reverser uuid := current_membership_id();
begin
  if new.status = 'cancelled' or (old.status = 'submitted' and new.status = 'draft') then
    if reverser is null and exists (
      select 1
      from current_saving_record sr
      join purchase_record pr
        on pr.tenant_id = sr.tenant_id and pr.id = sr.purchase_record_id
      join purchase_order_line pol
        on pol.tenant_id = pr.tenant_id and pol.id = pr.purchase_order_line_id
      where pol.tenant_id = new.tenant_id and pol.purchase_order_id = new.id
    ) then
      raise exception 'an order with savings is cancelled or withdrawn by a workspace member'
        using errcode = 'insufficient_privilege',
              hint = 'The reversal records who made the change (ADR-029).';
    end if;
    insert into saving_reversal
      (tenant_id, saving_record_id, purchase_order_id, reason, reversed_by)
    select sr.tenant_id, sr.id, new.id,
           case when new.status = 'cancelled' then 'order_cancelled' else 'order_withdrawn' end,
           reverser
    from current_saving_record sr
    join purchase_record pr
      on pr.tenant_id = sr.tenant_id and pr.id = sr.purchase_record_id
    join purchase_order_line pol
      on pol.tenant_id = pr.tenant_id and pol.id = pr.purchase_order_line_id
    where pol.tenant_id = new.tenant_id and pol.purchase_order_id = new.id
      and (
        new.status = 'cancelled'
        or (pr.recording_source = 'order_submitted' and sr.status = 'pending')
      );
  end if;
  return null;
end;
$$;

drop trigger if exists purchase_order_reverses_savings on purchase_order;
create trigger purchase_order_reverses_savings
  after update of status on purchase_order
  for each row
  when (old.status is distinct from new.status)
  execute function reverse_savings_on_order_transition();

-- 3. The savings that count.
create or replace view current_saving_record
  with (security_invoker = true)
as
select sr.*
from saving_record sr
where not exists (
  select 1 from saving_reversal rv
  where rv.tenant_id = sr.tenant_id and rv.saving_record_id = sr.id
);

comment on view current_saving_record is
  'saving_record rows without a saving_reversal (ADR-029). security_invoker, so the caller''s RLS on
   saving_record and saving_reversal applies.';

revoke all on current_saving_record from public, anon, authenticated;
grant select on current_saving_record to authenticated, service_role;

create or replace view current_purchase_record
  with (security_invoker = true)
as
select pr.*
from purchase_record pr
where not exists (
  select 1
  from saving_record sr
  join saving_reversal rv
    on rv.tenant_id = sr.tenant_id and rv.saving_record_id = sr.id
  where sr.tenant_id = pr.tenant_id and sr.purchase_record_id = pr.id
);

comment on view current_purchase_record is
  'purchase_record rows whose saving has not been reversed (ADR-029): what was really bought.
   Spend, supplier scorecards, alerts and bill matching read this, not the table.';

revoke all on current_purchase_record from public, anon, authenticated;
grant select on current_purchase_record to authenticated, service_role;

-- 4. One current purchase record per order line.
drop index if exists purchase_record_purchase_order_line_key;

create or replace function enforce_one_current_purchase_record_per_order_line()
returns trigger
language plpgsql
as $$
begin
  if new.purchase_order_line_id is null then
    return new;
  end if;
  -- Serialise concurrent recordings of the same line; released at commit.
  perform pg_advisory_xact_lock(hashtextextended(new.purchase_order_line_id::text, 247));
  if exists (
    select 1
    from purchase_record pr
    where pr.tenant_id = new.tenant_id
      and pr.purchase_order_line_id = new.purchase_order_line_id
      and not exists (
        select 1
        from saving_record sr
        join saving_reversal rv
          on rv.tenant_id = sr.tenant_id and rv.saving_record_id = sr.id
        where sr.tenant_id = pr.tenant_id and sr.purchase_record_id = pr.id
      )
  ) then
    raise exception 'this purchase order line already has a current purchase record'
      using errcode = 'unique_violation',
            constraint = 'purchase_record_purchase_order_line_key';
  end if;
  return new;
end;
$$;

drop trigger if exists purchase_record_one_current_per_order_line on purchase_record;
create trigger purchase_record_one_current_per_order_line
  before insert on purchase_record
  for each row
  execute function enforce_one_current_purchase_record_per_order_line();

-- 5. A reversed saving can't be verified.
create or replace function refuse_reversed_saving_record_update()
returns trigger
language plpgsql
as $$
begin
  if exists (
    select 1 from saving_reversal rv
    where rv.tenant_id = old.tenant_id and rv.saving_record_id = old.id
  ) then
    raise exception 'a reversed saving record cannot be changed'
      using errcode = 'restrict_violation';
  end if;
  return new;
end;
$$;

drop trigger if exists saving_record_reversed_is_final on saving_record;
create trigger saving_record_reversed_is_final
  before update on saving_record
  for each row
  execute function refuse_reversed_saving_record_update();

-- 6. A current purchase record is evidence against a withdraw unless it was recorded automatically
-- and its saving is still pending: the withdraw reverses that one, after this status change.
-- Otherwise unchanged from 20261104000900_purchase_order_withdraw.sql.
create or replace function purchase_order_lifecycle_guard() returns trigger
language plpgsql
as $$
begin
  if new.status is distinct from old.status and not (
    (old.status = 'draft' and new.status in ('submitted', 'cancelled'))
    or (old.status = 'submitted'
        and new.status in ('draft', 'confirmed', 'partially_received', 'received', 'cancelled'))
    or (old.status = 'confirmed'
        and new.status in ('partially_received', 'received', 'cancelled'))
    or (old.status = 'partially_received' and new.status in ('received', 'cancelled'))
    or (old.status = 'received' and new.status = 'closed')
  ) then
    raise exception 'purchase order status cannot move from % to %', old.status, new.status
      using errcode = 'restrict_violation';
  end if;
  if old.status = 'submitted' and new.status = 'draft' and (
    exists (
      select 1 from supplier_confirmation sc
      where sc.tenant_id = old.tenant_id and sc.purchase_order_id = old.id
    )
    or exists (
      select 1 from delivery_receipt dr
      where dr.tenant_id = old.tenant_id and dr.purchase_order_id = old.id
    )
    or exists (
      select 1
      from purchase_record pr
      join purchase_order_line pol
        on pol.tenant_id = pr.tenant_id and pol.id = pr.purchase_order_line_id
      where pol.tenant_id = old.tenant_id and pol.purchase_order_id = old.id
        and not exists (
          select 1
          from saving_record sr
          join saving_reversal rv
            on rv.tenant_id = sr.tenant_id and rv.saving_record_id = sr.id
          where sr.tenant_id = pr.tenant_id and sr.purchase_record_id = pr.id
        )
        and not (
          pr.recording_source = 'order_submitted'
          and exists (
            select 1 from saving_record sr
            where sr.tenant_id = pr.tenant_id and sr.purchase_record_id = pr.id
              and sr.status = 'pending'
          )
        )
    )
  ) then
    raise exception 'a purchase order with recorded evidence cannot go back to a draft'
      using errcode = 'restrict_violation';
  end if;
  if old.status <> 'draft' and (
    new.order_number is distinct from old.order_number
    or new.supplier_id is distinct from old.supplier_id
    or new.order_date is distinct from old.order_date
    or new.expected_delivery_date is distinct from old.expected_delivery_date
    or new.total_amount is distinct from old.total_amount
    or new.total_currency is distinct from old.total_currency
    or new.tax_amount is distinct from old.tax_amount
    or new.tax_currency is distinct from old.tax_currency
    or new.source_kind is distinct from old.source_kind
    or new.source_reference is distinct from old.source_reference
    or new.source_hash is distinct from old.source_hash
    or new.source_request_id is distinct from old.source_request_id
    or new.created_by is distinct from old.created_by
  ) then
    raise exception 'only a draft purchase order header can be edited'
      using errcode = 'restrict_violation';
  end if;
  return new;
end;
$$;

-- 7. Purchase record writes. The table had one tenant_isolation policy for every command, so any
-- member could write, change or delete one (and a delete cascades to its saving). The API writes
-- them only as owner or buyer and never updates or deletes them.
drop policy if exists tenant_isolation on purchase_record;
drop policy if exists purchase_record_select on purchase_record;
create policy purchase_record_select on purchase_record
  for select to authenticated
  using (tenant_id = current_tenant_id());

drop policy if exists purchase_record_insert on purchase_record;
create policy purchase_record_insert on purchase_record
  for insert to authenticated
  with check (
    tenant_id = current_tenant_id()
    and current_membership_role() in ('owner', 'buyer')
    and recorded_by = current_membership_id()
    -- A record from an order line needs an order that has been submitted, so nothing can sit on a
    -- draft's line and block its submission.
    and (
      purchase_order_line_id is null
      or exists (
        select 1
        from purchase_order_line pol
        join purchase_order po
          on po.tenant_id = pol.tenant_id and po.id = pol.purchase_order_id
        where pol.tenant_id = purchase_record.tenant_id
          and pol.id = purchase_record.purchase_order_line_id
          and po.status in ('submitted', 'confirmed', 'partially_received', 'received', 'closed')
      )
    )
  );

revoke update, delete on purchase_record from authenticated;

-- A withdrawn draft's lines are replaced when it is edited. The reversed record behind such a line
-- lets go of it; its saving_reversal still names the order.
alter table purchase_record drop constraint if exists purchase_record_purchase_order_line_fkey;
alter table purchase_record
  add constraint purchase_record_purchase_order_line_fkey
  foreign key (tenant_id, purchase_order_line_id)
  references purchase_order_line (tenant_id, id)
  on delete set null (purchase_order_line_id);

-- 8. The reporting readers (exports, digests) count only current savings, and leave out a purchase
-- whose saving was reversed. A row is attributed to the branch of the request its own order line
-- came from (else the newest request priced from its compared offer), and the branch filter uses
-- that one branch. Bodies as in pg_get_functiondef, changed only there.
CREATE OR REPLACE FUNCTION public.reporting_savings_for_period_unguarded(p_tenant_id uuid, p_period_start date, p_period_end date, p_supplier_id uuid DEFAULT NULL::uuid, p_branch_id uuid DEFAULT NULL::uuid)
 RETURNS TABLE(saving_id uuid, purchase_record_id uuid, purchase_request_id uuid, recorded_at timestamp with time zone, supplier_id uuid, supplier_name text, product_id uuid, product_name text, canonical_brand text, canonical_name text, canonical_gtin text, base_unit text, quantity numeric, attributed_branch_id uuid, attributed_branch_name text, baseline_unit_price_amount numeric, baseline_unit_price_currency text, baseline_value_amount numeric, baseline_value_currency text, actual_unit_price_amount numeric, actual_unit_price_currency text, actual_total_paid_amount numeric, actual_total_paid_currency text, verified_saving_amount numeric, verified_saving_currency text)
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
  select
    sr.id,
    pc.id,
    attr.purchase_request_id,
    sr.recorded_at,
    sr.supplier_id,
    s.name,
    wp.id,
    wp.tenant_name,
    cp.brand,
    cp.name,
    cp.gtin,
    pc.base_unit,
    pc.quantity,
    attr.branch_id,
    attr.branch_name,
    sr.baseline_unit_price_amount,
    sr.baseline_unit_price_currency,
    sr.baseline_value_amount,
    sr.baseline_value_currency,
    pc.unit_price_amount,
    pc.unit_price_currency,
    pc.total_paid_amount,
    pc.total_paid_currency,
    sr.delta_amount,
    sr.delta_currency
  from current_saving_record sr
  join purchase_record pc
    on pc.id = sr.purchase_record_id
   and pc.tenant_id = p_tenant_id
  join workspace_product wp
    on wp.id = sr.workspace_product_id
   and wp.tenant_id = p_tenant_id
  join canonical_product cp on cp.id = wp.canonical_product_id
  left join supplier s
    on s.id = sr.supplier_id
   and s.tenant_id = p_tenant_id
  left join lateral (
    -- The request the purchase's own order line came from; else the newest request priced from
    -- the same compared offer (a purchase recorded without an order).
    select candidate.purchase_request_id, candidate.branch_id, candidate.branch_name
    from (
      select 0 as provenance, pr.id as purchase_request_id, pr.branch_id,
             b.name as branch_name, pr.created_at
      from purchase_order_line pol
      join purchase_request_line prl
        on prl.id = pol.source_request_line_id
       and prl.tenant_id = pol.tenant_id
      join purchase_request pr
        on pr.id = prl.purchase_request_id
       and pr.tenant_id = prl.tenant_id
      join branch b
        on b.id = pr.branch_id
       and b.tenant_id = pr.tenant_id
      where pol.tenant_id = p_tenant_id
        and pol.id = pc.purchase_order_line_id
      union all
      select 1, pr.id, pr.branch_id, b.name, pr.created_at
      from purchase_request_line prl
      join purchase_request pr
        on pr.id = prl.purchase_request_id
       and pr.tenant_id = prl.tenant_id
      join branch b
        on b.id = pr.branch_id
       and b.tenant_id = pr.tenant_id
      where prl.tenant_id = p_tenant_id
        and prl.estimated_unit_price_source_landed_cost_id = pc.landed_cost_id
    ) candidate
    order by candidate.provenance, candidate.created_at desc, candidate.purchase_request_id desc
    limit 1
  ) attr on true
  where sr.tenant_id = p_tenant_id
    and sr.status = 'verified'
    and sr.recorded_at::date >= p_period_start
    and sr.recorded_at::date <= p_period_end
    and (p_supplier_id is null or sr.supplier_id = p_supplier_id)
    and (
      -- Filter on the branch the row is attributed to, so a purchase appears in one branch only.
      p_branch_id is null
      or attr.branch_id = p_branch_id
    )
  order by sr.recorded_at desc, sr.id desc
$function$;

CREATE OR REPLACE FUNCTION public.reporting_purchases_for_period_unguarded(p_tenant_id uuid, p_period_start date, p_period_end date, p_supplier_id uuid DEFAULT NULL::uuid, p_branch_id uuid DEFAULT NULL::uuid)
 RETURNS TABLE(purchase_record_id uuid, purchase_request_id uuid, recorded_at timestamp with time zone, ordered_at timestamp with time zone, delivered_at timestamp with time zone, supplier_id uuid, supplier_name text, product_id uuid, product_name text, base_unit text, quantity numeric, attributed_branch_id uuid, attributed_branch_name text, unit_price_amount numeric, unit_price_currency text, total_paid_amount numeric, total_paid_currency text, saving_id uuid, saving_status text, saving_delta_amount numeric, saving_delta_currency text)
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
  select
    pc.id,
    attr.purchase_request_id,
    pc.recorded_at,
    pc.ordered_at,
    pc.delivered_at,
    pc.supplier_id,
    s.name,
    wp.id,
    wp.tenant_name,
    pc.base_unit,
    pc.quantity,
    attr.branch_id,
    attr.branch_name,
    pc.unit_price_amount,
    pc.unit_price_currency,
    pc.total_paid_amount,
    pc.total_paid_currency,
    sr.id,
    sr.status::text,
    sr.delta_amount,
    sr.delta_currency
  from purchase_record pc
  join workspace_product wp
    on wp.id = pc.workspace_product_id
   and wp.tenant_id = p_tenant_id
  left join supplier s
    on s.id = pc.supplier_id
   and s.tenant_id = p_tenant_id
  left join current_saving_record sr
    on sr.purchase_record_id = pc.id
   and sr.tenant_id = p_tenant_id
  left join lateral (
    -- The request the purchase's own order line came from; else the newest request priced from
    -- the same compared offer (a purchase recorded without an order).
    select candidate.purchase_request_id, candidate.branch_id, candidate.branch_name
    from (
      select 0 as provenance, pr.id as purchase_request_id, pr.branch_id,
             b.name as branch_name, pr.created_at
      from purchase_order_line pol
      join purchase_request_line prl
        on prl.id = pol.source_request_line_id
       and prl.tenant_id = pol.tenant_id
      join purchase_request pr
        on pr.id = prl.purchase_request_id
       and pr.tenant_id = prl.tenant_id
      join branch b
        on b.id = pr.branch_id
       and b.tenant_id = pr.tenant_id
      where pol.tenant_id = p_tenant_id
        and pol.id = pc.purchase_order_line_id
      union all
      select 1, pr.id, pr.branch_id, b.name, pr.created_at
      from purchase_request_line prl
      join purchase_request pr
        on pr.id = prl.purchase_request_id
       and pr.tenant_id = prl.tenant_id
      join branch b
        on b.id = pr.branch_id
       and b.tenant_id = pr.tenant_id
      where prl.tenant_id = p_tenant_id
        and prl.estimated_unit_price_source_landed_cost_id = pc.landed_cost_id
    ) candidate
    order by candidate.provenance, candidate.created_at desc, candidate.purchase_request_id desc
    limit 1
  ) attr on true
  where pc.tenant_id = p_tenant_id
    and not exists (
      select 1
      from saving_record reversed
      join saving_reversal rv
        on rv.tenant_id = reversed.tenant_id and rv.saving_record_id = reversed.id
      where reversed.tenant_id = p_tenant_id and reversed.purchase_record_id = pc.id
    )
    and pc.recorded_at::date >= p_period_start
    and pc.recorded_at::date <= p_period_end
    and (p_supplier_id is null or pc.supplier_id = p_supplier_id)
    and (
      -- Filter on the branch the row is attributed to, so a purchase appears in one branch only.
      p_branch_id is null
      or attr.branch_id = p_branch_id
    )
  order by pc.recorded_at desc, pc.id desc
$function$;
