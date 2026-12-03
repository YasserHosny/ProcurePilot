# Data Model: Link an Uploaded Quotation to the RFQ It Answers

One migration, `supabase/migrations/<ts>_rfq_response_member_link.sql` (in-house: tenancy).

## `rfq_response` (changed)

| Column | Type | Rule |
|---|---|---|
| `source` | text, not null, default `'email_thread'` | check `in ('email_thread','member_link')`. Existing rows read `email_thread`. |
| `linked_by_membership_id` | uuid, null | composite FK `(tenant_id, linked_by_membership_id)` → membership. Check `rfq_response_member_link_actor`: `(source = 'member_link') = (linked_by_membership_id is not null)`. |
| — | unique `(tenant_id, quotation_id)` | `rfq_response_quotation_key`. Pre-check for duplicates; the migration raises if any (R7). |

RLS unchanged: select as today; still no client insert/update/delete. Writes only through the two functions
below and the ingestion worker (service_role, which keeps writing `email_thread`).

## `rfq_recipient` (changed)

| Column | Change |
|---|---|
| `status` | `rfq_recipient_status_check` becomes `in ('draft','sent','failed','manual')`. `manual`: added by linking a quote; never emailed (`outbound_message_id`, `sent_at` stay null), never reminded. |

Add check `rfq_recipient_manual_unsent`: `status <> 'manual' or (outbound_message_id is null and sent_at is null
and reminder_count = 0)`.

Clients (the creating buyer, or an owner for update) can still insert, update and delete recipients
directly (`20261018000009`, `20261104000200`). So `manual` stays function-only: recreate the insert and
update policies with `status <> 'manual'` added to `WITH CHECK`, and the update and delete policies with
`status <> 'manual'` added to `USING`. Only the definer functions create, keep or remove a `manual` row.

## Functions (SECURITY DEFINER, `search_path = pg_catalog, public, pg_temp`, execute to `authenticated` only)

### `link_quotation_to_rfq(p_quotation_id uuid, p_rfq_id uuid) returns jsonb`

Returns `{rfq_response_id, rfq_recipient_id, recipient_added, moved_from_rfq_id}`. Raises with a stable
`MESSAGE` the API maps to its error codes:

1. tenant from `current_tenant_id()`; live role owner/buyer, else `42501`.
2. RFQ in the tenant and (role owner or created by the caller), else `P0002` `rfq_not_found` (not "forbidden").
3. Quotation in the tenant, not deleted, else `quotation_not_found`; status in
   (`pending`,`extracting`,`extracted`,`in_review`), else `quotation_not_editable`; `supplier_id` set, else
   `supplier_required`.
4. Existing response for the quotation: `email_thread` → `link_from_email_thread`; `member_link` to the same
   RFQ → return it unchanged (idempotent); to another RFQ → a move (step 7 on the old one, after the new link).
5. Advisory lock(s) `rfq-prepare:<tenant>:<rfq>` (both RFQs in uuid order on a move); RFQ stored status in
   (`sent`,`responded`), else `rfq_not_linkable` with the status.
6. Recipient for `(tenant, rfq, quotation.supplier_id)`: reuse, or insert `status='manual'`. Insert the
   response `source='member_link'`, `linked_by_membership_id = current_membership_id()`. Update
   `rfq.status = 'responded'` where `status = 'sent' and needed_by_date >= current_date`.
7. Move only: run the unlink cleanup for the old RFQ (below).

### `unlink_quotation_from_rfq(p_quotation_id uuid) returns jsonb`

Returns `{rfq_id, rfq_recipient_id, recipient_removed}` or null when there was no link. Same tenant, role,
visibility and quotation-status checks. Refuses `link_from_email_thread`, and `link_in_use` when a
`purchase_request` or `auto_preparation_event` references the response. Under the RFQ's lock: delete the
response; delete the recipient if it is `manual` and has no responses left; set `rfq.status = 'sent'` where it
is `responded` and no responses remain.

## State

```text
quotation (pending … in_review)          quotation reviewed / refused
  no link ──link──▶ member_link ──┐        link fixed (read-only)
     ▲                 │ move      │
     └────unlink───────┘◀──────────┘
email_thread link: fixed from capture; supplier change refused (R6)
```

## API read models

- `QuotationDetail.rfq_link`: `{rfq_id, rfq_label, sent_at, source, editable}` or null.
- `RfqResponseComparison`: `source` (`email_thread` | `member_link`), `linked_by_name` (member name, else the
  email's local part, as the Approval Queue shows requesters).
- `RfqRecipient.status`: adds `manual`.
- `LinkableRfq` (picker): `rfq_id`, `rfq_label`, `sent_at`, `needed_by_date`, `effective_status`,
  `item_summary` (first item names + count), `supplier_is_recipient`, `supplier_has_reply`, `suggested`.
