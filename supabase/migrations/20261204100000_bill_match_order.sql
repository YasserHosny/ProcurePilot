-- 20261204100000_bill_match_order.sql — PPS-253
--
-- A supplier bill is the supplier's gross total for a whole order (QuickBooks `TotalAmt`, Xero
-- `Total`). Since ADR-029 an order's purchase records are one per line and net of tax, so a bill
-- could only match a single-line, untaxed order. Bills now match the order itself.
--
--   1. purchase_bill_match links a bill to a purchase order (purchase_order_id) or, as before, to
--      one purchase record: exactly one of the two, and at most one match per order.
--   2. reconciliation_discrepancy accepts unmatched_purchase and amount_mismatch for an order.
--   3. Cancelling an order, or withdrawing it to draft, ends its bill matches and those of its
--      purchase records: the match row is deleted (the table is superseded by insert-then-delete,
--      20260918000005) and `accounting.bill_match_ended` is audited with what it linked. The bill
--      is then unmatched and can match again on the next sync.
--   4. A match is refused when its bill is void or its order is not open for billing, and it
--      waits for an order status change in flight, so a cancel can't miss a match made meanwhile.
--   5. A bill the provider voids ends its automatic match, audited as in 3 (`bill_voided`).
--   6. Automatic matches are created and deleted only by the accounting sync worker's session
--      (no member_role claim). A member's own token could create one, which hides the order
--      from reconciliation, or delete one with no audit.
--
-- Not changed: existing matches (they stay on their purchase record) and the grants.

-- ---------------------------------------------------------------------------
-- 1. A match to a whole order
-- ---------------------------------------------------------------------------
alter table purchase_bill_match add column if not exists purchase_order_id uuid;

alter table purchase_bill_match
  drop constraint if exists purchase_bill_match_purchase_order_fkey;
alter table purchase_bill_match
  add constraint purchase_bill_match_purchase_order_fkey
  foreign key (tenant_id, purchase_order_id) references purchase_order (tenant_id, id);

alter table purchase_bill_match alter column purchase_record_id drop not null;

alter table purchase_bill_match
  drop constraint if exists purchase_bill_match_one_target;
alter table purchase_bill_match
  add constraint purchase_bill_match_one_target
  check ((purchase_record_id is null) <> (purchase_order_id is null));

alter table purchase_bill_match
  drop constraint if exists purchase_bill_match_purchase_order_unique;
alter table purchase_bill_match
  add constraint purchase_bill_match_purchase_order_unique unique (tenant_id, purchase_order_id);

comment on column purchase_bill_match.purchase_order_id is
  'The purchase order the bill pays, matched on the order''s total_amount, which includes tax
   (the sum of its lines'' gross totals). Set instead of purchase_record_id, which now links only
   a purchase recorded without an order (20261204100000, PPS-253).';

comment on table purchase_bill_match is
  'A link between a synced_bill and either a purchase_order (its total, tax included) or a purchase_record
   recorded without an order. One match per bill, per order and per purchase record. Superseded by
   insert-then-delete, never updated in place; an order''s cancellation or withdrawal deletes its
   matches and audits accounting.bill_match_ended. See specs/014-accounting-integration and
   20261204100000.';

-- ---------------------------------------------------------------------------
-- 2. Discrepancies about a whole order
-- ---------------------------------------------------------------------------
alter table reconciliation_discrepancy drop constraint reconciliation_discrepancy_shape;
alter table reconciliation_discrepancy
  add constraint reconciliation_discrepancy_shape check (
    (discrepancy_type = 'unmatched_bill'
      and synced_bill_id is not null and purchase_record_id is null)
    or (discrepancy_type = 'unmatched_purchase' and synced_bill_id is null
      and (purchase_record_id is null) <> (purchase_order_id is null))
    or (discrepancy_type = 'amount_mismatch' and synced_bill_id is not null
      and (purchase_record_id is null) <> (purchase_order_id is null))
    or (discrepancy_type::text in (
      'missing_confirmation', 'missing_receipt', 'quantity_variance', 'price_variance',
      'currency_mismatch', 'invoice_without_order', 'ambiguous_order',
      'over_billed_quantity', 'over_billed_price'
    ) and three_way_match_id is not null)
  );

-- ---------------------------------------------------------------------------
-- 3. A match ends with its order
-- ---------------------------------------------------------------------------
-- Runs as the caller: the API, as ledger_app with the member's claims, whom the delete policies
-- (owner or buyer) and record_audit_event's tenant check accept.
create or replace function end_bill_matches_on_order_transition()
returns trigger
language plpgsql
as $$
declare
  ended record;
begin
  if not (new.status = 'cancelled' or (old.status = 'submitted' and new.status = 'draft')) then
    return null;
  end if;
  for ended in
    delete from purchase_bill_match m
    where m.tenant_id = new.tenant_id
      and (
        m.purchase_order_id = new.id
        or m.purchase_record_id in (
          select pr.id
          from purchase_record pr
          join purchase_order_line pol
            on pol.tenant_id = pr.tenant_id and pol.id = pr.purchase_order_line_id
          where pol.tenant_id = new.tenant_id and pol.purchase_order_id = new.id
        )
      )
    returning m.synced_bill_id, m.purchase_order_id, m.purchase_record_id, m.match_method,
              m.matched_at
  loop
    perform record_audit_event(
      'accounting.bill_match_ended',
      'success'::audit_outcome,
      new.tenant_id,
      current_membership_id(),
      null,
      jsonb_build_object(
        'id', ended.synced_bill_id,
        'synced_bill_id', ended.synced_bill_id,
        'purchase_order_id', coalesce(ended.purchase_order_id, new.id),
        'purchase_record_id', ended.purchase_record_id,
        'match_method', ended.match_method,
        'matched_at', ended.matched_at,
        'reason', case when new.status = 'cancelled' then 'order_cancelled'
                       else 'order_withdrawn' end
      ),
      null
    );
  end loop;
  return null;
end;
$$;

drop trigger if exists purchase_order_ends_bill_matches on purchase_order;
create trigger purchase_order_ends_bill_matches
  after update of status on purchase_order
  for each row
  when (old.status is distinct from new.status)
  execute function end_bill_matches_on_order_transition();

-- ---------------------------------------------------------------------------
-- 4. A match only to an open order, from a bill that isn't void
-- ---------------------------------------------------------------------------
-- Security definer so the worker's session, which may not update purchase_order, can take the
-- share lock; scoped to the match's own tenant. The lock waits for an order status change in
-- flight: after a cancel or withdraw commits, the check sees it; and a status change that starts
-- after this match waits for it, so its trigger (3) sees the match and ends it.
create or replace function guard_bill_match_target()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
declare
  v_bill_status text;
  v_order_status text;
begin
  select b.provider_status::text into v_bill_status
  from public.synced_bill b
  where b.tenant_id = new.tenant_id and b.id = new.synced_bill_id;
  if v_bill_status = 'void' then
    raise exception 'a void bill is not matched'
      using errcode = 'check_violation', constraint = 'purchase_bill_match_target_open';
  end if;

  if new.purchase_order_id is not null then
    select po.status::text into v_order_status
    from public.purchase_order po
    where po.tenant_id = new.tenant_id and po.id = new.purchase_order_id
    for share;
    if v_order_status is null or v_order_status not in (
      'submitted', 'confirmed', 'partially_received', 'received', 'closed'
    ) then
      raise exception 'a bill matches only an order sent to the supplier and not cancelled'
        using errcode = 'check_violation', constraint = 'purchase_bill_match_target_open';
    end if;
  end if;
  return new;
end;
$$;

revoke all on function guard_bill_match_target() from public, anon, authenticated;

drop trigger if exists purchase_bill_match_guard_target on purchase_bill_match;
create trigger purchase_bill_match_guard_target
  before insert on purchase_bill_match
  for each row
  execute function guard_bill_match_target();

-- ---------------------------------------------------------------------------
-- 5. A voided bill ends its automatic match
-- ---------------------------------------------------------------------------
-- Runs as the caller, the sync worker's session, which the automatic delete policy accepts. A
-- manual match is a member's decision and stays.
create or replace function end_bill_matches_on_bill_void()
returns trigger
language plpgsql
as $$
declare
  ended record;
begin
  for ended in
    delete from purchase_bill_match m
    where m.tenant_id = new.tenant_id
      and m.synced_bill_id = new.id
      and m.match_method = 'automatic'
    returning m.purchase_order_id, m.purchase_record_id, m.match_method, m.matched_at
  loop
    perform record_audit_event(
      'accounting.bill_match_ended',
      'success'::audit_outcome,
      new.tenant_id,
      null,
      null,
      jsonb_build_object(
        'id', new.id,
        'synced_bill_id', new.id,
        'purchase_order_id', ended.purchase_order_id,
        'purchase_record_id', ended.purchase_record_id,
        'match_method', ended.match_method,
        'matched_at', ended.matched_at,
        'reason', 'bill_voided'
      ),
      null
    );
  end loop;
  return null;
end;
$$;

drop trigger if exists synced_bill_ends_matches_when_void on synced_bill;
create trigger synced_bill_ends_matches_when_void
  after update of provider_status on synced_bill
  for each row
  when (new.provider_status = 'void' and old.provider_status is distinct from new.provider_status)
  execute function end_bill_matches_on_bill_void();

-- ---------------------------------------------------------------------------
-- 6. Automatic matches are the sync worker's alone
-- ---------------------------------------------------------------------------
-- The worker's session carries no member_role claim (sync_service._act_as_tenant_sync); a
-- member's token always does. Owners and buyers keep purchase_bill_match_owner_buyer_delete,
-- which the order trigger (3) relies on when the orders service cancels or withdraws.
alter policy purchase_bill_match_automatic_insert on purchase_bill_match
  with check (
    tenant_id = current_tenant_id()
    and match_method = 'automatic'
    and matched_by is null
    and current_member_role() is null
  );

alter policy purchase_bill_match_automatic_delete on purchase_bill_match
  using (
    tenant_id = current_tenant_id()
    and match_method = 'automatic'
    and current_member_role() is null
  );
