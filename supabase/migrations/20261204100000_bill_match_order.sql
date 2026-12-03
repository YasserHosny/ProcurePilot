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
--
-- Not changed: existing matches (they stay on their purchase record), the policies and grants.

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
