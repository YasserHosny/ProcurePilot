# Research: Link an Uploaded Quotation to the RFQ It Answers

Grounded in the code at `d71500f6` (branch `026-link-uploaded-quote-to-rfq`). Paths are under
`apps/api/src/procurepilot_api/` unless stated.

## R1 — The write path is two SECURITY DEFINER functions, not a policy

- **Decision**: `link_quotation_to_rfq(p_quotation_id, p_rfq_id)` and `unlink_quotation_from_rfq(p_quotation_id)`,
  SECURITY DEFINER with `search_path = pg_catalog, public, pg_temp`, `revoke all from public, anon`,
  `grant execute to authenticated`. They are the only new write path. No insert/update/delete grant or policy on
  `rfq_response` is added back.
- **Rationale**: client writes on `rfq_response` were revoked on purpose (`20261018000009:169-172`), and
  `rfq_recipient` insert/delete is creator-only, so an owner couldn't add a supplier to a buyer's RFQ through
  RLS. The definer pattern already exists for the same reason (`cancel_rfq`, `mark_rfq_converted` in
  `20261104000300`). A function also keeps link + recipient + RFQ status in one statement, so they can't drift.
- **Alternatives**: an insert policy with `WITH CHECK` on `rfq_response` (rejected: a client could insert a
  response for any quotation it can see, and the recipient and status side effects would be up to the API);
  service_role writes from the API (rejected: the constitution keeps tenancy in the database, and service_role
  from a request bypasses RLS).

## R2 — Who may link: owner, or the buyer who created the RFQ

- **Decision**: the function checks live `current_membership_role() in ('owner','buyer')` and
  `v_role = 'owner' or rfq.created_by_membership_id = current_membership_id()`, the same rule as `cancel_rfq`
  and ADR-026 ("a buyer acts on RFQs they created"). The quotation must be in the caller's tenant and visible to
  them.
- **Rationale**: matches every other RFQ write. The spec's assumption ("follows who may already work with an
  RFQ") resolves to this.
- **Alternative**: any owner/buyer on any RFQ in the workspace (rejected: wider than send, cancel or remind).

## R3 — Linkable states and the lock

- **Decision**: stored status `sent` or `responded` (this includes RFQs whose needed-by date has passed, which
  read as `expired` per ADR-026). Refused: `draft`, `converted`, `cancelled`. The function takes the existing
  preparation lock, `pg_advisory_xact_lock(hashtextextended('rfq-prepare:' || tenant || ':' || rfq, 0))`, the
  same key as `lock_rfq_for_preparation` (`rfq/service.py:121-141`), so it serialises with prepare, split and
  cancel. Moving a link locks both RFQs in uuid order.
- **Consequence (stated in the plan)**: a late linked reply appears in Responses and the comparison, but
  prepare, split and the guardrail refuse an expired RFQ, exactly as for a late emailed reply.
- **Status flip**: linking sets `sent → responded` only when `needed_by_date >= current_date`, as the
  orchestrator does (`ingestion/orchestrator.py:174-181`).

## R4 — The quotation side

- **Decision**: link/unlink only while the quotation is `pending`, `extracting`, `extracted` or `in_review`, not
  deleted, and (for link) has a `supplier_id`. After confirm (`status = 'reviewed'`) the link is fixed.
- **Rationale**: matching reads the RFQ through `rfq_response` when it prepares matches, which first happens on
  confirm (`confirmation_service.py:142` → `matching/service.py:560-608`). A link made before confirm needs no
  new matching trigger; one after would need supersession (ADR-022), which the owner put out of scope.

## R5 — Recipients: reuse, or add as `manual`

- **Decision**: the function looks up the recipient by the unique `(tenant_id, rfq_id, supplier_id)`
  (`20261104000000:39-40`). If one exists (any status), the response attaches to it. If none, it inserts one
  with the new status **`manual`** (no `outbound_message_id`, no `sent_at`).
- `manual` is excluded from send and retry automatically (send selects `status in ('draft','failed')`,
  `rfq/service.py:529-534`) and from reminders (`_reminder_block_reason` returns `not_delivered` for any status
  other than `sent`). The web hides the reminder action for `manual` rather than showing «not delivered».
- **Unlink cleanup**: a `manual` recipient with no responses left is deleted (the function, as definer). A
  stored `responded` RFQ with no responses left goes back to `sent`.
- **Alternative**: a boolean `added_manually` beside `status = 'sent'` (rejected: `sent` would then lie, and
  every reader of `sent` — reminders, «delivered» counts in `detail.component.ts:423-440` — would need a
  second check).

## R6 — How a reply arrived, and which links are editable

- **Decision**: `rfq_response.source` (`email_thread` default, or `member_link`) and
  `rfq_response.linked_by_membership_id` (set exactly when `member_link`). Only `member_link` rows can be
  moved or removed. Existing rows backfill to `email_thread`.
- **Supplier change in review** (FR-013): for a `member_link`, `apply_review_patch` calls
  `unlink_quotation_from_rfq` in the same request when `supplier_id` changes. For an `email_thread` link the
  supplier comes from the thread, so a supplier change is **refused** with `supplier_fixed_by_rfq_reply`.
  Today that change is silently allowed and leaves the quote's supplier different from the recipient's; this
  is a small behaviour change for emailed replies, flagged for the owner.

## R7 — One RFQ per quotation

- **Decision**: add `unique (tenant_id, quotation_id)` on `rfq_response`. The migration first checks for
  existing duplicates and fails with a clear message if any exist (forward-only; run the check on hosted
  before applying).
- **Rationale**: the spec says a quote answers one RFQ, and `read_api.rfq_lines_for_quotation` already returns
  `None` when a quotation maps to two RFQs (`rfq/read_api.py:92-95`), so a duplicate silently turns off
  RFQ-aware matching.

## R8 — Guardrail after unlink or move

- **Decision**: nothing to do on link (the linked quote is still in review, so it counts as pending and holds
  the guardrail back, as an emailed reply in review does). On unlink or move, enqueue a guardrail evaluation
  for the RFQ the link **left**, since removing a pending reply may let it fire. `enqueue_guardrail_evaluation`
  resolves the RFQ from the quotation's `rfq_response` (`ingestion/guardrail_jobs.py:13-41`), which no longer
  exists after unlink, so add an `rfq_id` payload variant, and let the worker accept `rfq_id` directly
  (`workers/email_ingestion_worker.py:147-181`), with the same untrusted-payload check that the RFQ is in the
  job's tenant.

## R9 — API shape

- **Decision**:
  - `PUT /quotations/{id}/rfq-link` `{rfq_id}` (link or move) and `DELETE /quotations/{id}/rfq-link`, roles
    owner/buyer, `Idempotency-Key`. Each calls the function and writes the audit event in the same
    transaction through `procurepilot_api.db.connect` with the member's claims.
  - `GET /rfq/linkable?supplier_id=` for the pickers (works before a quotation exists, so the upload page can
    use it): each candidate has `sent_at`, `needed_by_date`, effective status, the first item names and count,
    `supplier_is_recipient`, `supplier_has_reply`, and one `suggested` flag (exactly one candidate where the
    supplier is a recipient with no reply).
  - `QuotationDetail.rfq_link` `{rfq_id, rfq_label, source, editable}` and `RfqResponseComparison.source` +
    `linked_by_name`; recipient status gains `manual`.
- **Upload**: the page gains a supplier picker (it sends only `document_id` today,
  `quotation-upload.component.ts:280-282`) and the RFQ picker. It creates the quotation, then links. If the link
  fails, the quote exists unlinked and the page says so with a link to review, where the buyer can retry.
- **Alternative**: an `rfq_id` field on `POST /quotations` (rejected: `create_quotation` writes through
  PostgREST, the link goes through psycopg and the definer, so it couldn't be one transaction anyway, and the
  two-call flow keeps the existing create contract untouched).

## R10 — Audit

- **Decision**: new actions `rfq.response_linked`, `rfq.response_unlinked` and `rfq.recipient_added_manually`,
  written by the API with `record_audit_event` in the same transaction as the function call, target
  `{rfq_id, rfq_recipient_id, quotation_id, supplier_id}` (and `from_rfq_id` on a move). The functions don't
  audit, like `cancel_rfq`.
