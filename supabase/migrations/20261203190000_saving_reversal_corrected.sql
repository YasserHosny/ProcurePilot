-- PPS-250: «Record outcome» corrects a saving recorded automatically on submit (ADR-029).
--
-- The automatic saving is reversed (reason `corrected`) and the corrected figures are recorded as a
-- new manual saving in the same API transaction. Only an automatic saving that is still pending can
-- be corrected, on an order that is submitted or later and not cancelled. A verified saving stays
-- as it is.

alter table saving_reversal drop constraint if exists saving_reversal_reason_check;
alter table saving_reversal
  add constraint saving_reversal_reason_check
  check (reason in ('order_cancelled', 'order_withdrawn', 'corrected'));

comment on column saving_reversal.reason is
  'order_cancelled / order_withdrawn: written by the order''s status change. corrected: «Record
   outcome» replaced an automatic pending saving with the figures entered (PPS-250).';

-- Unchanged from 20261203140000_saving_reversal.sql except for the `corrected` branch.
drop policy if exists saving_reversal_insert on saving_reversal;
create policy saving_reversal_insert on saving_reversal
  for insert to authenticated
  with check (
    tenant_id = current_tenant_id()
    and current_membership_role() in ('owner', 'buyer')
    and reversed_by = current_membership_id()
    -- The saving was recorded from this order's lines, and either the order transition that
    -- reverses it has happened (cancelled; back in draft with this saving automatic and pending),
    -- or a correction replaces an automatic pending saving on an order still in progress.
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
          or (po.status in ('submitted', 'confirmed', 'partially_received', 'received', 'closed')
              and saving_reversal.reason = 'corrected'
              and pr.recording_source = 'order_submitted' and sr.status = 'pending')
        )
    )
  );
