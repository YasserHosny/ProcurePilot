-- 20261207100000_rfq_recipient_delivery_events.sql — RFQ recipients show «Delivered» or «Bounced»
-- (PPS-242, P-216).
--
-- The mail provider (Mailgun) reports what happened to each RFQ email through a signed webhook. Each
-- RFQ email carries its recipient's id as a Mailgun variable, which the event echoes; the event is
-- kept against that recipient with its message id. The message id alone never picks the recipient:
-- members can write their own recipient's outbound_message_id, so matching on it would let a copied
-- id pull another workspace's event in. A recipient's status reads the events for its *current*
-- message id, so a resent email starts again with no status, and an event that arrives before the
-- send has committed the message id counts once it has (Mailgun never retries a delivery
-- notification, so it can't be refused and asked for again). A bounce outranks a delivery whatever
-- their order.
--
-- Open tracking is deliberately not recorded (owner decision 2026-12-07): tracking pixels are
-- blocked by some mail clients and fetched automatically by others, so «Opened» would mislead.
--
-- Rows are written only by record_rfq_delivery_event, which only service_role (the API's own
-- webhook connection) may execute: members read their workspace's events and write none.

create table rfq_recipient_delivery_event (
  id                 uuid primary key default gen_random_uuid(),
  tenant_id          uuid not null references tenant(id) on delete cascade,
  rfq_recipient_id   uuid not null,
  -- The message id without its angle brackets, as the provider reports it.
  message_id         text not null check (message_id <> ''),
  event              text not null check (event in ('delivered', 'bounced')),
  occurred_at        timestamptz not null,
  -- The provider's own event id: a webhook delivered twice records once.
  provider_event_id  text not null check (provider_event_id <> ''),
  reason             text check (char_length(reason) <= 500),
  created_at         timestamptz not null default now(),

  constraint rfq_recipient_delivery_event_recipient_fkey
    foreign key (tenant_id, rfq_recipient_id) references rfq_recipient (tenant_id, id)
    on delete cascade,
  constraint rfq_recipient_delivery_event_provider_event_key
    unique (provider_event_id, rfq_recipient_id)
);

create index rfq_recipient_delivery_event_recipient_idx
  on rfq_recipient_delivery_event (tenant_id, rfq_recipient_id, message_id);

alter table rfq_recipient_delivery_event enable row level security;
alter table rfq_recipient_delivery_event force row level security;

-- Visible exactly where the recipient is: rfq_recipient's own policy filters the subquery.
create policy rfq_recipient_delivery_event_select on rfq_recipient_delivery_event
  for select to authenticated
  using (
    tenant_id = (select current_tenant_id())
    and exists (
      select 1 from rfq_recipient r
      where r.tenant_id = rfq_recipient_delivery_event.tenant_id
        and r.id = rfq_recipient_delivery_event.rfq_recipient_id
    )
  );

-- No write policy: inserts come only through the definer function below. The explicit revoke
-- matters on hosted, whose default privileges grant ALL on new tables to the client roles.
revoke all on rfq_recipient_delivery_event from public, anon, authenticated, service_role;
grant select on rfq_recipient_delivery_event to authenticated;

-- Returns 'recorded' (also for a repeated event) or 'ignored' (no such recipient).
create or replace function record_rfq_delivery_event(
  p_rfq_recipient_id  uuid,
  p_message_id        text,
  p_event             text,
  p_occurred_at       timestamptz,
  p_provider_event_id text,
  p_reason            text default null
)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
declare
  v_message_id text := nullif(btrim(p_message_id, '<> '), '');
  v_event_id   text := nullif(btrim(p_provider_event_id), '');
  v_tenant     uuid;
begin
  if p_event is null or p_event not in ('delivered', 'bounced') then
    raise exception 'unknown delivery event %', p_event using errcode = '22023';
  end if;
  if p_rfq_recipient_id is null or v_message_id is null or v_event_id is null
     or p_occurred_at is null then
    raise exception 'a delivery event needs a recipient, a message id, an event id and a time'
      using errcode = '22023';
  end if;

  select r.tenant_id into v_tenant
  from public.rfq_recipient r
  where r.id = p_rfq_recipient_id;

  if not found then
    return 'ignored';
  end if;

  insert into public.rfq_recipient_delivery_event
    (tenant_id, rfq_recipient_id, message_id, event, occurred_at, provider_event_id, reason)
  values
    (v_tenant, p_rfq_recipient_id, v_message_id, p_event, p_occurred_at, v_event_id,
     left(p_reason, 500))
  on conflict on constraint rfq_recipient_delivery_event_provider_event_key do nothing;
  return 'recorded';
end;
$$;

revoke all on function record_rfq_delivery_event(uuid, text, text, timestamptz, text, text)
  from public, anon, authenticated;
grant execute on function record_rfq_delivery_event(uuid, text, text, timestamptz, text, text)
  to service_role;
