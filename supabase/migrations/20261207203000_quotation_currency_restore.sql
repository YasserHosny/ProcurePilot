-- 20261207203000_quotation_currency_restore.sql — PPS-298 (P-266).
--
-- A quote that prints its amounts with no currency anywhere is extracted with every price kept
-- only as evidence: FR-011 (spec 022) stores no guessed currency, and a money value needs one.
-- When a reviewer then sets the quote's currency, its prices should come back, not be retyped.
--
-- 1. quotation.printed_without_currency: positive evidence, set by the extraction worker only
--    when the document showed no currency at all (no marker, no "Currency:" label, no currency
--    code from Azure). Older quotes, mixed-currency documents and Bedrock output keep false and
--    are never restored.
-- 2. set_quotation_currency(): sets a quote's currency and, for a quote printed bare, gives each
--    amount whose evidence is still uncorrected its extracted value in that currency. In one
--    transaction, with the quotation row locked; each write is conditional on the amount still
--    being empty, or still the value restored in the previous currency (compared at the
--    column's numeric(18,4)), so a correction is never overwritten. Clearing the currency clears
--    the restored amounts. A change that would leave a corrected amount in another currency is
--    refused (currency_mismatch), as is a quote no longer in review (quotation_not_editable).
--    Security invoker: RLS decides which quotations the caller can touch.

alter table quotation
  add column printed_without_currency boolean not null default false;

comment on column quotation.printed_without_currency is
  'True when the extraction worker found no currency anywhere in the document (PPS-298). Only
   such a quote has its extracted amounts restored when a reviewer sets its currency.';

create or replace function public.set_quotation_currency(p_quotation_id uuid, p_currency text)
returns void
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_previous text;
  v_bare boolean;
  v_status text;
  v_money text;
begin
  select q.currency, q.printed_without_currency, q.status::text
    into v_previous, v_bare, v_status
    from quotation q
   where q.id = p_quotation_id
     for update;
  if not found then
    raise exception 'quotation not found' using errcode = 'P0002';
  end if;
  -- Checked under the lock: a reviewer may have confirmed the quote since this save began.
  if v_status not in ('extracted', 'in_review') then
    raise exception 'quotation_not_editable' using errcode = 'P0001';
  end if;

  update quotation set currency = p_currency where id = p_quotation_id;

  if not v_bare or p_currency is not distinct from v_previous then
    return;
  end if;

  -- Line amounts: the newest uncorrected, currency-less evidence per line and field.
  foreach v_money in array array['unit_price', 'delivery_fee', 'discount'] loop
    execute format(
      $sql$
      with evidence as (
        select distinct on (e.entity_id)
               e.entity_id as line_id,
               round((e.extracted_value ->> 'amount')::numeric, 4) as amount
          from field_extraction e
         where e.quotation_id = $1
           and e.entity_type = 'quotation_line'
           and e.field_name = %L
           and e.corrected_by is null
           and e.extracted_value ->> 'currency' is null
           and e.extracted_value ->> 'amount' ~ '^-?\d+(\.\d+)?$'
           and abs(round((e.extracted_value ->> 'amount')::numeric, 4)) < 1e14
         order by e.entity_id, e.created_at desc
      )
      update quotation_line l
         set %I = case when $2 is null then null else ev.amount end,
             %I = $2
        from evidence ev
       where l.id = ev.line_id
         and l.quotation_id = $1
         and (
           (l.%I is null and $2 is not null)
           or ($3 is not null and l.%I = ev.amount and l.%I = $3)
         )
      $sql$,
      v_money,
      v_money || '_amount', v_money || '_currency',
      v_money || '_amount', v_money || '_amount', v_money || '_currency'
    ) using p_quotation_id, p_currency, v_previous;
  end loop;

  -- Stated total.
  with evidence as (
    select round((e.extracted_value ->> 'amount')::numeric, 4) as amount
      from field_extraction e
     where e.quotation_id = p_quotation_id
       and e.entity_type = 'quotation'
       and e.field_name = 'stated_total'
       and e.corrected_by is null
       and e.extracted_value ->> 'currency' is null
       and e.extracted_value ->> 'amount' ~ '^-?\d+(\.\d+)?$'
       and abs(round((e.extracted_value ->> 'amount')::numeric, 4)) < 1e14
     order by e.created_at desc
     limit 1
  )
  update quotation q
     set stated_total_amount = case when p_currency is null then null else ev.amount end,
         stated_total_currency = p_currency
    from evidence ev
   where q.id = p_quotation_id
     and (
       (q.stated_total_amount is null and p_currency is not null)
       or (v_previous is not null and q.stated_total_amount = ev.amount
           and q.stated_total_currency = v_previous)
     );

  -- A bare quote's amounts share its currency: a corrected amount keeps its own currency, so a
  -- change that would leave it behind is refused (and everything above rolls back).
  if p_currency is not null and (
    exists (
      select 1 from quotation_line l
       where l.quotation_id = p_quotation_id
         and (l.unit_price_currency <> p_currency
              or l.delivery_fee_currency <> p_currency
              or l.discount_currency <> p_currency)
    )
    or exists (
      select 1 from quotation q
       where q.id = p_quotation_id and q.stated_total_currency <> p_currency
    )
  ) then
    raise exception 'currency_mismatch' using errcode = 'P0001';
  end if;
end;
$$;

revoke execute on function public.set_quotation_currency(uuid, text) from public, anon;
grant execute on function public.set_quotation_currency(uuid, text) to authenticated, service_role;

comment on function public.set_quotation_currency(uuid, text) is
  'Sets a quotation''s currency and, for a quote printed without any currency (PPS-298),
   restores its extracted amounts in that currency without overwriting corrections.';
