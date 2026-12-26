# ProcurePilot — API Specification

> OpenAPI 3.1-style contract for the API surface, Phase 1 (spec `001`) through linking a quotation to an RFQ (spec `026`).

---

## Conventions

- Base path: `/api/v1`
- Auth: `Authorization: Bearer <supabase_jwt>`
- Tenant scoping from token; no `tenant_id` in path or query.
- Pagination: `?cursor=<cursor>&limit=<int>`; max limit 100.
- Idempotency: `Idempotency-Key: <uuid>` on mutating endpoints.
- Async ops return a `Job` resource.
- Error envelope: `{ "code", "message", "details", "trace_id" }`.

---

## Delivered Platform Foundation API

The following endpoints are delivered for chunk 4.1 and mirror
`specs/001-platform-foundation/contracts/auth-tenant.openapi.yaml`.

### `POST /auth/signup`

- Public.
- Creates a workspace and first owner from a valid platform invitation token.
- Request fields: `invitation_token`, `email`, `password`, `business_name`, `region`,
  `currency`, `tax_model`, optional `default_locale`, optional `display_name` (the owner's name
  shown to colleagues).
- Returns `201` with a `Session`.
- Returns `403` when the platform invitation is missing, expired, spent, or revoked.

### `POST /auth/login`

- Public.
- Request fields: `email`, `password`.
- Returns `200` with a `Session`.
- Invalid credentials return `401` without distinguishing an unknown account from a wrong
  password.
- Rate limited.

### `POST /auth/refresh`

- Public: the access token has usually expired when this is called.
- Request field: `refresh_token`.
- Returns `200` with a new `Session`. The workspace is not chosen here: the access-token hook
  re-reads the caller's persisted active workspace, so the new token carries the same `tenant_id`
  claim as before (or none, if that membership has since been removed).
- Returns `401` with `details.reason = "session_refresh_failed"` when Supabase rejects the refresh
  token, and `503` when Supabase Auth is unreachable.
- Rate limited.

### `POST /auth/logout`

- Requires bearer auth.
- Optional request field: `refresh_token`.
- Returns `204`.
- If a client holds a refresh token it should send it, because Supabase can only revoke a refresh
  token it receives.

### `POST /auth/password-reset`

- Public.
- Request field: `email`.
- Always returns `202` to avoid account enumeration.
- Rate limited.

### `POST /auth/password-update`

- Public: the recovery session's tokens arrive in the body, taken from the emailed recovery link.
- Request fields: `access_token`, `refresh_token`, `password` (at least 12 characters).
- Sets the new password and records `auth.password_reset_completed`. Returns `204`.
- Returns `401` with `details.reason = "recovery_link_invalid"` when the link is invalid or expired,
  `422` with Supabase's reason (default `password_refused`) when the password is refused, and `503`
  when Supabase Auth is unreachable.
- Rate limited.

### `GET /me`

- Requires bearer auth.
- Returns the caller's `id`, `membership_id`, `email`, `display_name`, `role`, MFA status,
  preferred locale, and active `Tenant`.

### `PATCH /me`

- Requires bearer auth.
- Updates caller profile preferences.
- Request fields: optional `preferred_locale` (`en` or `ar`), optional `display_name`.
- Returns the updated `Me` resource.

### `GET /me/workspaces`

- Requires bearer auth.
- Returns every active workspace membership for the caller as `WorkspaceSummary` items.

### `PUT /me/active-workspace`

- Requires bearer auth.
- Request fields: `tenant_id`, `refresh_token`.
- Sets the caller's active membership and returns a re-issued `Session`.
- `refresh_token` is required because the tenant claim is injected when an access token is issued;
  switching workspace must mint a new access token carrying the new `tenant_id`.
- Returns `404` when the caller has no active membership in the requested workspace.
- The move and its audit event, `member.active_workspace_switched` recorded in the workspace
  joined, commit together in `set_active_workspace`: if the event can't be written, nothing moves
  (PPS-271). The session is re-issued after that commit; if re-issuing fails, the switch stands and
  the caller's next refresh carries the workspace they asked for.

### `GET /tenant`

- Requires bearer auth.
- Returns the active workspace.

### `PATCH /tenant`

- Requires bearer auth and owner role.
- Updates workspace settings.
- Request fields: optional `name`, optional `default_locale`, optional `reporting_timezone`, optional
  `currency` (the workspace home currency; ISO 4217 code).
- `currency` must be an enabled `supported_currency`, otherwise `422` with
  `details.currency = "unsupported"`. The change and its `tenant.currency_changed` audit event are
  written in one transaction (`set_tenant_currency`), and are skipped when the value is unchanged.
  The home currency is only a default for new forms; it never rewrites existing records.
- `default_locale` is changed the same way (`set_tenant_default_locale`, which writes
  `tenant.default_locale_changed`): an unsupported value returns `422` with
  `details.default_locale = "unsupported"`; a caller the function does not find to be an owner gets
  `403` with `details.role = "owner_required"`.
- `region` and `tax_model` are immutable after creation.

### `GET /members`

- Requires bearer auth and owner role.
- Lists members of the active workspace.
- Query parameters: optional `cursor`, optional `limit` capped at 100 and defaulting to 50.

### `PATCH /members/{member_id}`

- Requires bearer auth and owner role.
- Request fields: optional `role`, optional `display_name`; at least one is required (`422`
  otherwise).
- Changes a member's role, name, or both.
- Returns `409` with `details.reason = "last_owner"` when the change would leave the workspace
  without an active owner.

### `DELETE /members/{member_id}`

- Requires bearer auth and owner role.
- Removes a member by setting their status to `removed`; the membership row is retained.
- Returns `409` when removal would leave the workspace without an active owner.

### `GET /invitations`

- Requires bearer auth and owner role.
- Lists pending member invitations for the active workspace.

### `POST /invitations`

- Requires bearer auth and owner role.
- Request fields: `email`, `role`, optional `display_name`.
- Creates a member invitation that expires after `MEMBER_INVITATION_TTL_DAYS` days and emails the
  invitation link.
- Returns `201` with the invitation, the plaintext invitation token, and `email_delivery` (`sent`,
  `not_configured`, or `failed`).
- The plaintext token is returned once so the owner can share the link when email is not delivered;
  after creation it is stored only as a hash and is not retrievable from listings.
- Returns `409` with `details.reason = "pending_invitation_exists"` when an invitation is already
  pending for that address.

### `POST /invitations/preview`

- Public, like `/invitations/accept`: whoever holds the token may see the address it was sent to,
  so an existing account knows which password to enter.
- Request field: `token`.
- Returns `200` with `email`.
- Returns `403` for a token that `/invitations/accept` would refuse (not found, revoked, or
  expired).

### `POST /invitations/{invitation_id}/resend`

- Requires bearer auth and owner role.
- Rotates the token on the same invitation (the old link stops working at once), resets the expiry
  to `MEMBER_INVITATION_TTL_DAYS` from now, records `member.invitation_resent`, and emails the new
  link.
- Returns `200` with the invitation, the new plaintext token, and `email_delivery`.
- Returns `409` with `details.reason = "resent_recently"` and `details.retry_after_seconds` within
  the cooldown (`MEMBER_INVITATION_RESEND_COOLDOWN_SECONDS`, default 60) after the invite or a
  previous resend.
- Returns `404` when no pending invitation has that id.

### `DELETE /invitations/{invitation_id}`

- Requires bearer auth and owner role.
- Revokes a pending invitation.

### `POST /invitations/accept`

- Public.
- Request fields: `token`, `password`. `password` is always required: it creates the account for
  a new invitee and signs in an existing one. Without it the endpoint returns `422` with
  `details.password = "required_to_issue_session"`.
- Idempotent: accepting the same invitation again returns the existing membership rather than
  creating a duplicate.
- Returns `200` with a `Session`.

### `GET /reference/config-options`

- Public.
- Returns enabled regions, currencies, and tax models for sign-up.

---

## Delivered Catalogue and Suppliers API

The following endpoints are delivered for chunk 4.2 and mirror
`specs/002-catalogue-suppliers/contracts/catalogue.openapi.yaml`. All routes require bearer auth.
Tenant scope is resolved from the token. Owner and buyer may mutate; branch manager, approver, and
viewer are read-only.

### `GET /products`

- Requires bearer auth.
- Lists products in the active workspace.
- Query parameters: optional `cursor`, optional `limit` capped at 100 and defaulting to 50,
  optional `status` (`active`, `archived`, or `all`) defaulting to `active`, optional `q`
  free-text filter on the workspace's own product name.
- Returns `200` with `items` containing `Product` resources and nullable `next_cursor`.

### `POST /products`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Creates a product in the active workspace.
- Request fields: `tenant_name`, `base_unit`, `pack`; optional `brand`, `canonical_name`,
  `variant`, `gtin`, `preferred_supplier_id`.
- `pack` fields: `pack_count`, `unit_size`; `base_quantity` is database-derived and returned
  read-only.
- Returns `201` (or `200` on an idempotent replay) with a `Product`.
- Returns `403` when the caller's role may not create products.
- Returns `422` when validation fails.

### `GET /products/{product_id}`

- Requires bearer auth.
- Returns a product in the active workspace.
- Returns `200` with a `Product`.
- Returns `404` when the product is not in the caller's workspace; this is deliberately
  indistinguishable from a product that exists in another workspace.

### `PATCH /products/{product_id}`

- Requires bearer auth and owner or buyer role.
- Updates a product in the active workspace.
- Request fields: optional `tenant_name`, optional `gtin`, optional `pack`, optional
  `preferred_supplier_id`.
- Pack changes recompute the normalised quantity.
- Returns `200` with the updated `Product`.
- Returns `403` when the caller's role may not update products.

### `DELETE /products/{product_id}`

- Requires bearer auth and owner or buyer role.
- Archives a product; it never deletes the row.
- Returns `204`.
- Returns `403` when the caller's role may not archive products.

### `POST /products/{product_id}/substitutes`

- Requires bearer auth and owner or buyer role.
- Approves another workspace product as a substitute.
- Request field: `substitute_product_id`.
- Returns `201` when the substitute is recorded.
- Returns `403` when the caller's role may not record substitutes.
- Returns `422` when a product is submitted as its own substitute.

### `GET /suppliers`

- Requires bearer auth.
- Lists suppliers in the active workspace.
- Query parameters: optional `cursor`, optional `limit` capped at 100 and defaulting to 50,
  optional `status` (`active`, `preferred`, `blocked`, `archived`, or `all`) defaulting to
  `active`.
- Returns `200` with `items` containing `Supplier` resources and nullable `next_cursor`.

### `POST /suppliers`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Creates a supplier in the active workspace.
- Request fields: `name`; optional `payment_terms`, `lead_time_days`, `minimum_order_value`,
  `delivery_fee`, `contact_email`, `preferred_locale` (`en` or `ar`).
- Monetary fields are objects with `amount` as a decimal string and explicit `currency`; the API
  has no bare money numbers.
- Returns `201` (or `200` on an idempotent replay) with a `Supplier`.
- Returns `403` when the caller's role may not create suppliers.
- Returns `422` when validation fails.

### `GET /suppliers/{supplier_id}`

- Requires bearer auth.
- Returns a supplier in the active workspace.
- Returns `200` with a `Supplier`.
- Returns `404` when the supplier is not in the caller's workspace; this is deliberately
  indistinguishable from a supplier that exists in another workspace.

### `PATCH /suppliers/{supplier_id}`

- Requires bearer auth and owner or buyer role.
- Updates a supplier, including its status.
- Request fields: optional `name`, optional `payment_terms`, optional `lead_time_days`, optional
  `minimum_order_value`, optional `delivery_fee`, optional `contact_email`, optional
  `preferred_locale` (`en` or `ar`), optional `status` (`active`, `preferred`, `blocked`, or
  `archived`).
- Returns `200` with the updated `Supplier`.
- Returns `403` when the caller's role may not update suppliers.

### `DELETE /suppliers/{supplier_id}`

- Requires bearer auth and owner or buyer role.
- Archives a supplier.
- Returns `204` when archived.
- Returns `409` when the supplier is referenced by other records and cannot be deleted; archiving
  is offered instead.

### `GET /aliases`

- Requires bearer auth.
- Lists the active workspace's supplier-wording aliases.
- Returns `200` with `items` containing `Alias` resources.

### `POST /aliases`

- Requires bearer auth and owner or buyer role.
- Records that supplier wording refers to a workspace product.
- Request fields: `workspace_product_id`, `alias_text`, optional `supplier_id`.
- Returns `201` with an `Alias`.
- Returns `409` when the wording already resolves to a product in this workspace.

### `DELETE /aliases/{alias_id}`

- Requires bearer auth and owner or buyer role.
- Removes an alias from the active workspace.
- Returns `204`.

### `POST /imports`

- Requires bearer auth and owner or buyer role.
- Uploads a file and validates it without saving catalogue or supplier rows.
- Request: `multipart/form-data` with `kind` (`products` or `suppliers`) and `file`.
- Returns `200` with `ImportPreview`. A `200` means the file was read, not that the file was valid.
- `ImportPreview` includes `import_id`, `kind`, `row_count`, `valid`, `missing_columns`,
  `unrecognised_columns`, `duplicates`, `errors`, and `preview`.
- Import errors include the source file `line`, optional `column`, and `reason`.
- Returns `403` when the caller's role may not import.
- Returns `415` when the file type is refused before parsing.

### `POST /imports/{import_id}/commit`

- Requires bearer auth and owner or buyer role.
- Commits a previously validated import in one transaction.
- Request field: optional `on_duplicate` (`skip` or `update`), default `skip`.
- New products are added only up to the plan's remaining `active_catalogue_products` capacity
  (PPS-299); the rest are not added and their source lines come back in `refused_plan_limit`.
  Updates and skipped duplicates use no capacity, and a workspace with no billing account has no
  cap.
- Returns `200` with `ImportResult` fields `import_id`, `created`, `skipped`, `updated`, and
  `refused_plan_limit` (list of file line numbers; empty when nothing was refused).
- Returns `409` when the import had errors or was already committed (`details.reason`
  `import_has_errors`, `import_already_committed`, `import_not_committable`, or
  `import_payload_unavailable`).

### `GET /reference/base-units`

- Requires bearer auth.
- Returns enabled base units a product may be measured in.
- Returns `200` with `items` containing `BaseUnit` resources.

---

## Delivered Quotation Inbox and Extraction API

The following endpoints are delivered for chunk 4.3 and mirror
`specs/003-quotation-inbox-extraction/contracts/quotation-inbox.openapi.yaml`. All routes require
bearer auth. Tenant scope is resolved from the token. Owner and buyer may upload, extract, correct,
and confirm; branch manager, approver, and viewer are read-only. Cross-tenant records return `404`,
deliberately indistinguishable from records that do not exist.

Every monetary value is a `Money` object with `amount` as a decimal string and explicit
`currency`; the API has no bare money numbers.

### `POST /documents/presign`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key` but does not use it.
- Creates a tenant-scoped document row and returns a short-lived Supabase Storage upload target.
- File bytes go directly from the client to Storage.
- Request fields: `filename`, `mime_type`, `size_bytes`, optional `content_hash`.
- Accepted MIME types: `application/pdf`, `image/png`, `image/jpeg`, `image/tiff`, `text/csv`,
  `application/vnd.ms-excel`, and
  `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`.
- Returns `201` with `document_id`, `storage_bucket`, `storage_path`, `upload_url`, optional
  `upload_fields`, `expires_at`, and `potential_duplicates` (up to five non-refused quotations whose
  document has the same `content_hash`: `quotation_id`, `document_id`, `created_at`, optional
  `supplier_name`, optional stated total amount and currency; empty without `content_hash`).
- Returns `403` when the caller's role may not request an upload target.
- Returns `422` when validation fails, including a `mime_type` outside the accepted list.

### `GET /documents/{document_id}`

- Requires bearer auth.
- Reads document metadata and processing status in the active workspace.
- Returns `200` with `id`, `storage_bucket`, `storage_path`, `mime_type`, optional
  `content_hash`, `source_channel`, `status`, `created_at`, `created_by`, and optional
  `original_filename`.
- `source_channel` is `upload`, `email`, `capture`, or `catalogue_import`; `status` is `uploaded`
  or `failed_to_read`.
- Returns `404` when the document is not in the caller's workspace; this is deliberately
  indistinguishable from a document that exists in another workspace.

### `GET /documents/{document_id}/download`

- Requires bearer auth.
- Query parameter: optional `disposition` (`inline` or `attachment`), default `inline`.
- Returns `200` with `download_url`, a signed Storage URL valid for 300 seconds. With
  `attachment` the URL asks the browser to save the file under its original filename.
- Returns `404` when the document is not in the caller's workspace, and `503` when Storage cannot
  sign the URL.

### `POST /quotations`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Creates a quotation lifecycle record for an uploaded document after direct upload completes.
- Request fields: `document_id`, optional `supplier_id`.
- `supplier_id` is optional because the reviewer may confirm it later.
- Returns `201` (or `200` on an idempotent replay) with a `Quotation`.
- Returns `403` when the caller's role may not create quotations.
- Returns `404` when the document is not in the caller's workspace.
- Returns `409` when the document already has an active quotation or cannot be used.
- Returns `422` when validation fails.

### `GET /quotations/{quotation_id}`

- Requires bearer auth.
- Reads a quotation in the active workspace.
- Returns `200` with `QuotationDetail`: quotation header, `document`, `lines`,
  `field_extractions`, and optional `review_task`.
- Header fields include `id`, `document_id`, optional `supplier_id`, optional `currency`,
  optional `issue_date`, optional `expiry_date`, `status`, optional `previous_quotation_id`,
  optional `stated_total`, optional `arithmetic_status`, `prices_include_vat` (boolean; true when
  the document's printed prices include VAT, ADR-021), `created_at`, optional `reviewed_by`, and
  optional `reviewed_at`.
- `rfq_link` (spec 026) names the RFQ the quotation answers, or is null: `rfq_id`,
  `reference_number`, optional `sent_at`, `source` (`email_thread` or `member_link`), and `editable`
  (a member link on a quotation not yet authorized).
- Line fields include `id`, `line_number`, `original_text`, optional decimal-string `quantity`,
  optional `pack`, optional `unit_price`, optional decimal-string `vat_rate`, optional
  `delivery_fee`, and optional `discount`.
- Field extraction records include the per-field `extracted_value`, decimal-string `confidence`,
  optional `source_page`, optional `source_region`, `extraction_method`, `model_version`, and
  optional correction metadata.
- Returns `404` when the quotation is not in the caller's workspace; this is deliberately
  indistinguishable from a quotation that exists in another workspace.

### `PATCH /quotations/{quotation_id}`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key` but does not use it.
- Corrects extracted fields and confirms supplier.
- Request fields: optional `supplier_id`, optional `currency`, optional `reviewer_notes`, optional
  `corrections`, optional `add_lines`, optional `remove_line_ids` (at most 50), optional
  `prices_include_vat` (default `false`; the reviewer confirms or changes the basis extraction
  found, ADR-021) and optional `vat_rate` (decimal, at least 0 and below 1).
- Each correction has `field_extraction_id` and `corrected_value`. Each added line has
  `original_text` and optional `quantity`, `unit_price_amount`, `unit_price_currency`.
- Changing `supplier_id` on a quotation with a member RFQ link removes that link (spec 026). It is
  refused with `409` (`supplier_fixed_by_rfq_reply`, `link_in_use`, `link_not_yours`, or
  `quotation_not_editable`) when the reply came in the RFQ's email thread, a request was prepared
  from the link, or the caller may not act on the RFQ.
- Corrections are recorded as human decisions on field provenance records; original extracted
  values are retained.
- Setting `currency` goes through the database function `set_quotation_currency` (PPS-298). On a
  quote the extraction worker found printed with no currency anywhere (internal column
  `quotation.printed_without_currency`, not returned by the API), it also restores each line's
  uncorrected extracted `unit_price`, `delivery_fee`, and `discount`, and the quotation's
  `stated_total`, in that currency; clearing the
  currency clears them. A correction is never overwritten. On such a quote, a save that would
  leave a line amount or the stated total in another currency returns `409` (`currency_mismatch`).
  An unsupported currency returns `409` (`invalid_currency`).
- Returns `200` with the updated `QuotationDetail`.
- Returns `403` when the caller's role may not correct quotations.
- Returns `404` when the quotation is not in the caller's workspace.
- Returns `409` when the quotation is not editable in its current state.
- Returns `422` when validation fails.

### `PUT /quotations/{quotation_id}/rfq-link`

- Spec 026, ADR-028. Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Request field: `rfq_id`.
- Links the quotation to the RFQ it answers, or moves its member link to another RFQ, until the
  quotation is authorized. A supplier the RFQ did not email is added as a `manual` recipient. The
  database function `link_quotation_to_rfq` writes the reply, recipient, RFQ status, audit events,
  and guardrail re-evaluation in one transaction. Linking to the RFQ already linked changes nothing.
- Only an owner, or the buyer who created the RFQ, may link; the RFQ must be `sent` or `responded`.
- Returns `200` with `RfqLink` (`rfq_id`, `reference_number`, optional `sent_at`, `source`,
  `editable`, `recipient_added`). A replayed key returns the first call's link and changes nothing.
- Returns `403` (`not_authorized`) for a role that may not link, `404` for an unknown quotation or
  RFQ (including an RFQ the buyer did not create), `409` with `details.reason` `rfq_not_linkable`
  (with `details.status`), `quotation_not_editable`, `link_from_email_thread`, `link_in_use` (a
  request was prepared from the current link), or `idempotency_key_reused`, and `422`
  `supplier_required` when the quotation has no supplier.

### `DELETE /quotations/{quotation_id}/rfq-link`

- Spec 026. Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Removes a member link before authorize, with any `manual` recipient it added. A quotation with no
  link is left as it is. Returns `204`; a replayed key changes nothing.
- Errors as for `PUT`, except `supplier_required` and `rfq_not_linkable`.

### `GET /quotations/{quotation_id}/audit-trail`

- Requires bearer auth.
- Returns `200` with `items`: up to 100 audit events whose target names the quotation, newest first.
  Each has `id`, `action`, optional `actor_email`, `outcome`, optional `target` (with line and
  product display names added), optional `trace_id`, and `occurred_at`.

### `POST /quotations/{quotation_id}/retry-extraction`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Queues a new extraction job for the same document, sets the quotation to `extracting`, and records
  `quotation.extraction_retried`. Returns `200` with the `Quotation`; a replayed key returns the
  quotation without a new job.
- Returns `409` with `quotation_extraction_already_active` (quotation `pending` or `extracting`) or
  `extraction_already_running`.

### `POST /quotations/{quotation_id}/replace-document`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Request field: `document_id` (an uploaded document in the workspace).
- Points the quotation at the new document, queues extraction, and records
  `quotation.document_replaced`. Returns `200` with the `Quotation`. A replayed key returns the
  quotation unchanged, unless that key's job failed, in which case it is re-queued.
- Returns `404` for an unknown document, and `409` as for retry-extraction.

### `GET /quotations/{quotation_id}/export`

- Requires bearer auth.
- Query parameter: optional `format`, only `csv`.
- Returns `200` with a CSV attachment (`quotation-{id}.csv`): header rows (supplier name, issue date,
  status, stated total, currency) then one row per line. Records `quotation.exported`.

### `POST /quotations/{quotation_id}/refuse`

- Requires bearer auth and owner or buyer role.
- Optional request field: `reason`.
- Sets the quotation to `refused`, resolves its open review tasks, and records `quotation.refused`.
  Returns `200` with the `Quotation`.
- Returns `409` with `details.reason = "quotation_not_refusable"` unless the quotation is
  `extracted` or `in_review`.

### `POST /quotations/{quotation_id}/archive`

- Owner or buyer only; tenant scope comes from the verified JWT. Other tenants' quotations return `404`.
- Sets `deleted_at`, and `archive_idempotency_key` when the header is sent, and resolves
  open/in-progress review tasks with `resolved_at` equal to the archive timestamp. Returns the
  quotation (`200`).
- Archiving an already archived quotation without a key returns it unchanged (`200`); with the key
  that archived it, also `200`; with a different key, `409` with
  `details.reason = "quotation_already_archived"`.
- The quotation review page's archive confirmation offers Undo for eight seconds through the restore endpoint (archiving from the queue offers none).

### `POST /quotations/{quotation_id}/restore`

- Same authenticated client and write-role requirement as archive. Other tenants' quotations return `404`.
- Clears `deleted_at` and `archive_idempotency_key`. Reopens only resolved review tasks whose
  `resolved_at` equals the quotation's previous `deleted_at`. Formerly in-progress tasks return
  as open; tasks resolved by review at a different timestamp remain resolved.
- Records `quotation.restored` and enqueues guardrail evaluation only when the guarded update
  restores the quotation. Restoring a non-archived quotation, including a concurrent restore
  that loses the update race, returns the current quotation unchanged (`200`) without side effects.
- Response model remains `Quotation`. No migration is required.

### `POST /quotations/{quotation_id}/extract`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Enqueues asynchronous extraction for a quotation.
- Returns `202` (or `200` on an idempotent replay) with the pollable `Job` resource.
- `Job` fields include `id`, `quotation_id`, `status`, optional `attempted_provider`, optional
  `error`, optional `result_url`, `created_at`, optional `started_at`, and optional
  `completed_at`.
- Returns `403` when the caller's role may not extract quotations.
- Returns `404` when the quotation is not in the caller's workspace.
- Returns `409` when extraction is already running or the quotation cannot be extracted.

### `POST /quotations/{quotation_id}/confirm`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key` but does not use it.
- Confirms a reviewed quotation as the human authorization step.
- Optional request fields: `previous_quotation_id` to link this quotation to an earlier supplier
  re-quote; `acknowledge_mismatch` (default `false`) to confirm despite an arithmetic mismatch.
- Returns `200` with a `Quotation`.
- A quotation is not trusted commercial data until this endpoint succeeds.
- Returns `403` when the caller's role may not confirm quotations.
- Returns `404` when the quotation is not in the caller's workspace.
- Returns `409` with `details.reason`: `quotation_not_confirmable` (not `extracted` or
  `in_review`), `supplier_not_confirmed`, `arithmetic_mismatch_unresolved` (mismatch without
  `acknowledge_mismatch`), `currency_unresolved`, `low_confidence_unresolved` (with
  `details.fields`), or `previous_quotation_self_reference`.

### `GET /review-tasks`

- Requires bearer auth.
- Lists outstanding quotation review work in the active workspace.
- Query parameters: optional `cursor`, optional `limit` capped at 100 and defaulting to 50,
  optional `status` (`open`, `in_progress`, `resolved`, or `all`) defaulting to `open`, optional
  `priority` (`low`, `normal`, or `high`).
- Optional `supplier_id` (UUID), `reason` (`ready_to_authorise`, `low_confidence`,
  `arithmetic_mismatch`, `read_failure`, `review_required`, `no_supplier_match`,
  `currency_unresolved`, `date_unparsed`, `merged_line_items`, `line_count_mismatch`,
  `total_unverified`), and `quotation_status` (`pending`, `extracting`, `extracted`,
  `in_review`, `reviewed`, `refused`) narrow the queue before pagination. Lifecycle status
  belongs to the quotation; `status` belongs to the review task.
- Existing optional `search` (supplier name or quotation ID prefix, at most 200 characters),
  `date_from` and `date_to` (inclusive calendar day or timestamp), `sort_by` (`created_at`,
  `stated_total`, `priority`, `status`; default `created_at`), and `sort_order` (`asc`, `desc`;
  default `desc`) combine with all filters using AND. Ordering retains the ID tie-breaker.
- Supplier filtering intersects supplier-name search. A supplier outside the JWT tenant
  returns an empty list. Unknown reason/lifecycle values or malformed supplier UUIDs return `422`.
- Returns `200` with `items` containing `ReviewTask` resources and nullable `next_cursor`.
- Review task fields include `id`, `quotation_id`, `status`, `priority`, `reason`, `created_at`,
  and optional `resolved_at`.

### `PATCH /review-tasks/{task_id}/priority`

- Requires bearer auth and owner or buyer role.
- Request field: `priority` (`low`, `normal`, or `high`).
- Returns `200` with the updated `ReviewTask` and records `review_task.priority_changed`.
- Returns `404` when the task is not in the caller's workspace.

### `GET /jobs/{job_id}`

- Requires bearer auth.
- Polls asynchronous extraction job status in the active workspace.
- Returns `200` with a `Job`.
- Job statuses are `queued`, `running`, `succeeded`, and `failed`.
- `attempted_provider` is optional and may be `structured_parse`, `bedrock`, or `azure_di`.
- `result_url` is present on success and usually points to `/api/v1/quotations/{quotation_id}`.
- Returns `404` when the job is not in the caller's workspace; this is deliberately
  indistinguishable from a job that exists in another workspace.

---

## Delivered Matching and Normalisation API

The following endpoints are delivered for chunk 4.4 and mirror
`specs/004-matching-normalisation/contracts/matching.openapi.yaml`. All routes require bearer
auth. Tenant scope is resolved from the token. Owner and buyer may resolve matches and create
products from a no-match decision; branch manager, approver, and viewer are read-only.
Cross-tenant records return `404`, deliberately indistinguishable from records that do not exist.

Every monetary value is a `Money` object with `amount` as a decimal string and explicit
`currency`; the API has no bare money numbers.

### `GET /quotations/{quotation_id}/matches`

- Requires bearer auth.
- Reads match state for every line of a reviewed quotation.
- Returns `200` with `QuotationMatches`: `quotation_id` and `lines`.
- Each line state includes `line`, ranked `candidates`, optional open or resolved `task`,
  optional final `decision`, and optional `landed_cost` once computed.
- Line summaries include `id`, `line_number`, `original_text`, optional decimal-string
  `quantity`, optional `pack`, optional `unit_price`, optional decimal-string `vat_rate`,
  optional `delivery_fee`, and optional `discount`.
- Candidate fields include `id`, `quotation_line_id`, `candidate_product`, decimal-string
  `confidence`, structured `reasons`, `rank`, `scoring_version`, optional `embedding_model`, and
  `created_at`.
- `reasons` includes `alias_hit`, `gtin_match`, `supplier_code_match`, decimal-string
  `lexical_similarity`, decimal-string `semantic_similarity`, and `feature_score` components for
  brand, variant, pack unit, pack size, and price plausibility.
- Deterministic matching checks exact GTIN, supplier product code, and learned supplier wording
  before similarity search. Supplier-code matching uses line-level extracted fields and
  tenant/supplier-scoped aliases.
- Returns `404` when the quotation is not in the caller's workspace; this is deliberately
  indistinguishable from a quotation that exists in another workspace.
- Returns `409` when the quotation is not in the reviewed state yet.
- RFQ-aware matching (spec 023): when the quotation answers an RFQ, its lines are first matched
  against that RFQ's own lines (product, pack, quantity, position). A line that fits exactly one RFQ
  line is accepted automatically (`is_automatic`, owner decision Q1); a line that could answer two
  goes to Match Resolution with both RFQ lines offered. Candidate `reasons` may carry `rfq`
  (`rule_version`, `rfq_id`, `rfq_line_id`, `position`, `wording_score`, `pack_check` of
  `equal`, `conflict` or `unknown`, quoted and RFQ pack quantities and units, `fitting_rfq_line_ids`)
  and `measured` (only the signals that were actually measured; unmeasured signals are absent, not
  shown at a flat value). A quotation with no RFQ is matched as before.
- `decision` carries `supersedes_decision_id` and `learned_from_decision_id` (nullable uuid). The
  decision returned is the current one (head of the chain, ADR-022).

### `GET /quotation-lines/{line_id}/match/history`

- Requires bearer auth; any member of the workspace.
- Returns every decision on the line, oldest first: the correction chain ADR-022 keeps. Each item is a
  decision with `supersedes_decision_id` and, for a human decision, `decided_by_email`. The last item
  is the current decision. A line of another tenant returns `404`.
- The decision on a match task also carries `decided_by_email` for a human decision.

### `POST /quotation-lines/{line_id}/match-candidates/manual`

- Requires bearer auth and owner or buyer role. Body: `{ "product_id": uuid }`.
- Records an active catalogue product the buyer picked as a candidate for the line, so a decision can
  point at it. The row has scoring version `manual-v1`, confidence `0.0000`, no signal and
  `reasons.manual = true`. Picking the same product again returns the existing candidate.
- A product that is archived returns `409`; a product or line of another tenant returns `404`.

### `POST /quotation-lines/{line_id}/match/corrections`

- Requires bearer auth and owner or buyer role; requires an `Idempotency-Key` (uuid) header.
- Corrects a line's match without updating any row: inserts a human decision that supersedes the
  line's current decision (ADR-022).
- Request fields: `expected_current_decision_id` (required; the head the caller saw), `outcome`
  (`same_product` or `no_match_new_product`), optional `selected_match_candidate_id`, optional
  `new_product` (same shape as the resolve endpoint's `create_product`), optional `learn_alias`
  (default `true`).
- Returns `200` with `decision` (the new current decision), `superseded_decision_id`,
  `lines_matched_through_old_wording` (lines that had been matched through the superseded
  decision's wording), optional `lines_matched_by_same_wording`, and optional
  `alias_conflict_product_id` (the product the line's wording is already an alias of, when the
  correction could not learn the alias because of it). The correction also computes
  landed cost for the new decision, enqueues guardrail evaluation (ADR-019) and audits
  `matching.decision_corrected`.
- Returns `404` when the line is not in the caller's workspace.
- Returns `409` with `details.reason` of `line_on_purchase_request` (with
  `details.purchase_request_id`: a live purchase request is priced from the decision, so it must be
  withdrawn first), `decision_changed` (`expected_current_decision_id` is not the head),
  `no_decision`, `same_product_as_current`, or `idempotency_key_reused`.

`POST /quotation-lines/{line_id}/match` and `POST /match-tasks/confirm-exact` also return
`lines_matched_by_same_wording` (open lines that one confirmation of a wording cleared; spec 023
FR-011) next to their existing result.

### `GET /match-tasks`

- Requires bearer auth.
- Lists outstanding match-resolution work in the active workspace.
- Query parameters: optional `cursor`, optional `limit` capped at 100 and defaulting to 50,
  optional `status` (`open`, `in_progress`, `resolved`, `auto_accepted`, or `all`) defaulting to
  `open`, optional `priority` (`low`, `normal`, or `high`), optional `reason` (`low_confidence`,
  `close_candidates`, `fuzzy_match_review`, `no_candidate`, `alias_conflict`, `auto_accepted`,
  `corrected`, or `human_decided`), optional `quotation_id`, optional `search` (at most 200
  characters), optional `date_from` and `date_to`, optional `sort_by` (`created_at`, `priority`,
  or `status`; default `created_at`), and optional `sort_order` (`asc` or `desc`; default `desc`).
- Returns `200` with lightweight `MatchQueueItem` resources, nullable `next_cursor`, optional
  `total`, and optional `rfq_id` (the RFQ the filtered quotation answers).
- Queue items preserve the fields rendered by the queue: quotation header, line number and text,
  quoted exposure, reason, status, priority, top candidate name and score, timestamps, and grouping
  counts. The list response does not include the full candidate list, extraction overlay, product
  metadata, or decision/audit detail.
- The full `MatchTask` shape remains available from `GET /quotation-lines/{line_id}/match-task` and
  is loaded by the Resolve Match/View Details flow.

### `GET /match-tasks/next`

- Requires bearer auth.
- Query parameters: optional `exclude_task_id`, optional `quotation_id`.
- Returns `200` with `next_task_id` and `next_quotation_line_id` (both nullable): the newest open
  task among the first 100, skipping `exclude_task_id`. Used to move to the next line after a
  decision.

### `GET /quotation-lines/{line_id}/match-task`

- Requires bearer auth.
- Returns `200` with the full `MatchTask` for the line: quotation and line summaries, `status`,
  `priority`, `reason`, `candidates`, optional `decision`, optional `matched_product`, timestamps,
  and optional `supplier_name`.
- Returns `404` when the line has no match task in the caller's workspace.

### `GET /match-tasks/exact-matches`

- Requires bearer auth and owner or buyer role.
- Returns `200` with `count`: open or in-progress tasks whose rank-1 candidate is an exact
  normalised-name match (at most 100 per batch, from the oldest 1,000 open tasks).

### `POST /match-tasks/confirm-exact`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Confirms that batch of exact matches; each line gets an ordinary human decision and alias.
- With a key, the first call stores its batch, and a retry replays the same batch: lines already
  decided count as confirmed, the rest are completed, and the queue is not selected again.
- Returns `200` with `confirmed`, `skipped`, and optional `lines_matched_by_same_wording`.

### `POST /quotation-lines/{line_id}/match`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Resolves one quotation line's match.
- Request fields: `outcome`, optional `selected_match_candidate_id`, optional `create_product`.
- `outcome` is one of `same_product`, `different_pack`, `different_variant`,
  `compatible_alternative`, or `no_match_new_product`.
- `selected_match_candidate_id` is required unless `outcome` is `no_match_new_product`; without it
  the request returns `409` with `details.reason = "candidate_required"`.
- `create_product` is required when `outcome` is `no_match_new_product` (`409`
  `create_product_required` otherwise) and uses the same shape as
  chunk 4.2 product creation: `tenant_name`, `base_unit`, `pack`; optional `brand`,
  `canonical_name`, `variant`, `gtin`, and `preferred_supplier_id`.
- `pack` fields are `pack_count` and decimal-string `unit_size`; `base_quantity` is returned
  read-only and supplying it is an error.
- The exact quotation line wording is inserted or reused as a `ProductAlias`. If that lowercased
  wording already belongs to the same product, the alias is reused. If it belongs to a different
  product, the request returns `409` and the existing alias is not overwritten.
- When `Idempotency-Key` is supplied, retrying the same line and request body returns the original
  decision. Reusing that key for another line or request body returns `409`.
- Returns `200` with a `MatchDecision`.
- Match decision fields include `id`, `quotation_line_id`, `matched_product`,
  optional `selected_match_candidate_id`, `outcome`, `is_automatic`, optional `decided_by`,
  `decided_at`, decimal-string `confidence`, and optional `alias_id`.
- Returns `403` when the caller's role may not resolve matches.
- Returns `404` when the line is not in the caller's workspace; this is deliberately
  indistinguishable from a line that exists in another workspace.
- Returns `409` when the line is not matchable, already has a decision, the selected candidate is
  not valid for the line, or the exact alias wording already belongs to another product.
- Returns `422` when validation fails.

### `GET /quotation-lines/{line_id}/landed-cost`

- Requires bearer auth.
- Reads landed cost, rule version, and replay inputs for one matched quotation line.
- Returns `200` with `LandedCost`.
- Landed cost fields include `id`, `quotation_line_id`, `match_decision_id`, decimal-string
  `quantity`, decimal-string `normalised_base_quantity`, `base_unit`, `unit_price`, `vat_amount`,
  `delivery_fee`, `discount`, `other_charges`, `total`, `raw_inputs`, `rule_version`,
  `valid_from`, optional `valid_to`, `recorded_at`, and `created_at`.
- `unit_price`, `vat_amount`, `delivery_fee`, `discount`, `other_charges`, and `total` are all
  `Money { amount, currency }`; `amount` is a decimal string.
- `vat_amount` is derived from `unit_price_amount * quantity * vat_rate` and added to `total`.
  Under `landed-cost-v2` with `prices_include_vat` (ADR-021) the printed price already contains VAT:
  `vat_amount = unit_price_amount * quantity * vat_rate / (1 + vat_rate)` and is not added to
  `total`. `other_charges` is always zero because quotation lines do not model other charges yet.
- `raw_inputs` is the complete replay snapshot used by the pinned `rule_version`; recomputation
  uses these stored inputs rather than live quotation, supplier, or catalogue state.
- Returns `404` when the line is not in the caller's workspace; this is deliberately
  indistinguishable from a line that exists in another workspace.
- Returns `409` when the line has not been matched yet, so landed cost is not available.

---

## Delivered Smart Compare and Intelligence API

The following endpoints are delivered for chunk 4.5 and mirror
`specs/005-smart-compare-intelligence/contracts/offers-and-baskets.openapi.yaml`. All routes
require bearer auth. Tenant scope is resolved from the token. Owner and buyer may submit basket
splits and dismiss alerts; branch manager, approver, and viewer are read-only. Cross-tenant
records return `404`, deliberately indistinguishable from records that do not exist.

Every monetary value is a `Money` object with `amount` as a decimal string and explicit
`currency`; the API has no bare money numbers. Offers, recommendations, price history, and alert
conditions are computed at request time from existing catalogue, supplier, match, and landed-cost
data. They are not new persisted sources of price or match truth.

### `GET /offers`

- Requires bearer auth.
- Lists current supplier offers for one workspace product and requested quantity.
- Query parameters: required `product_id`, required decimal-string `quantity`, optional
  `include_expired` defaulting to `false`, optional `cursor`, optional `limit` capped at 100 and
  defaulting to 50.
- `quantity` is expressed in the product's normalised base unit (the same unit returned as
  `base_unit` on every offer) — e.g. kilograms for a product whose catalogue pack is defined in
  kg — never a count of the supplier's original pack/case. A quantity of `10` for a product packed
  6×5L means "10 litres", not "10 cases". This was previously ambiguous and silently misread as a
  pack count, corrupting landed cost and downstream purchase/saving totals by the pack-size
  factor; the API and every client must treat `quantity` as base-unit-denominated.
- Returns `200` with `items` containing `Offer` resources and nullable `next_cursor`.
- Offer fields include `id`, `workspace_product_id`, `supplier_id`, `supplier_name`,
  `quotation_line_id`, `match_decision_id`, `landed_cost`, `normalised_unit_price`,
  decimal-string `requested_quantity`, `base_unit`, optional `lead_time_days`, optional
  decimal-string `reliability_score`, nullable `stock_signal`, decimal-string
  `match_confidence`, `match_verified` (true for a human `same_product`, `different_pack`, or
  `different_variant` decision, whose `match_confidence` is then `1.0`), `valid_from`, optional
  `valid_to`, `is_expired`, `rule_version`, and
  `recorded_at`, plus additive `freshness_score`, `freshness_age_days`, `freshness_status`, and
  nullable `freshness_due_at` fields. Freshness is measured against the configured 14-day target
  by default; it is advisory metadata and does not remove or rewrite an offer.
- `landed_cost` and `normalised_unit_price` are `Money { amount, currency }`; `amount` is a
  decimal string.
- `stock_signal` is nullable and always null in chunk 4.5 because no stock, availability, or
  inventory source field exists yet.
- Returns `404` when the product is not in the caller's workspace.
- Returns `422` when validation fails.

Example:

```json
{
  "items": [
    {
      "id": "00000000-0000-4000-8000-000000000001",
      "workspace_product_id": "00000000-0000-4000-8000-000000000010",
      "supplier_id": "00000000-0000-4000-8000-000000000020",
      "supplier_name": "Acme Supplies",
      "quotation_line_id": "00000000-0000-4000-8000-000000000030",
      "match_decision_id": "00000000-0000-4000-8000-000000000040",
      "landed_cost": { "amount": "145.0000", "currency": "GBP" },
      "normalised_unit_price": { "amount": "2.4167", "currency": "GBP" },
      "requested_quantity": "10.000000",
      "base_unit": "each",
      "lead_time_days": 3,
      "reliability_score": "0.920",
      "stock_signal": null,
      "match_confidence": "0.9600",
      "valid_from": "2026-08-21T00:00:00Z",
      "valid_to": "2026-08-28T00:00:00Z",
      "is_expired": false,
      "rule_version": "landed-cost-v1",
      "recorded_at": "2026-08-21T09:00:00Z",
      "freshness_score": "1.0000",
      "freshness_age_days": 0,
      "freshness_status": "fresh",
      "freshness_due_at": "2026-09-04T09:00:00Z"
    }
  ],
  "next_cursor": null
}
```

### `GET /offers/compare`

- Requires bearer auth.
- Compares offers for one workspace product and requested quantity, then returns one current
  recommendation when at least one eligible non-expired offer exists.
- Query parameters: required `product_id`, required decimal-string `quantity`, denominated in the
  product's normalised base unit — see the equivalent note on `GET /offers` above.
- Returns `200` with `product`, decimal-string `requested_quantity`, `offers`, `offers_truncated`
  (true when more offers exist than the comparison shows), and nullable `recommendation`.
- `product` includes `id` and `tenant_name`.
- `recommendation` fields include `recommended_offer_id`, decimal-string `score`, `confidence`
  (`high`, `medium`, or `low`), `valid_from`, optional `valid_to`, `risk_notes`, and structured
  `evidence`.
- Recommendation evidence includes score weights, score components, winning margin, and tie-break
  evidence. The deterministic tie-break is disclosed when applied.
- When any supplier has a scorecard, supplier risk is one score component. Each supplier's risk is the total of
  its latest v1 Supplier IQ scorecard snapshot (`supplier-scorecard-v1*`), the risk the scorecard
  page shows. Supplier IQ v2 recomputes don't replace it (PPS-282). A supplier without one is
  weighed at a neutral 0.5.
- Returns `404` when the product is not in the caller's workspace.
- Returns `422` when validation fails.

### `GET /products/{product_id}/price-history`

- Requires bearer auth.
- Reads product price-history intelligence derived from historical landed-cost rows.
- Path parameter: `product_id`.
- Query parameters: optional `supplier_id`, optional `window_months` from 1 to 24 defaulting to 6,
  optional `cursor`, optional `limit` capped at 100 and defaulting to 100.
- Returns `200` with `product`, `window_months`, `points`, `summary`, and nullable `next_cursor`.
- Each `PriceHistoryPoint` includes `landed_cost_id`, `workspace_product_id`, `supplier_id`,
  `supplier_name`, `recorded_at`, `valid_from`, optional `valid_to`, `normalised_unit_price`,
  `landed_cost_total`, decimal-string `quantity`, and `base_unit`.
- `summary` includes nullable `last_paid`, `average_paid_rolling_window`, and `best_price`
  metrics. Each metric has `value: Money` and `source_landed_cost_ids`.
- Returns `404` when the product is not in the caller's workspace.
- Returns `422` when validation fails.

### `POST /baskets/optimise`

> Chunk 4.5's original contract, kept as history. The current body (2–10 suppliers, urgency, weights)
> is in the R2.4 section below; the two-supplier body shown here is still accepted as a legacy form.

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Submits an asynchronous two-supplier basket split. This chunk accepts exactly two named
  suppliers and optimises only for minimum total landed cost.
- The request does not accept MOV, delivery-tier, branch, budget, urgency, preference-weight, or
  risk-tolerance constraints in chunk 4.5.
- Request fields: `supplier_ids` with exactly two unique supplier ids, and `items`.
- Each item has `workspace_product_id` and decimal-string `quantity`, denominated in the product's
  normalised base unit — same convention as `quantity` on `GET /offers` and `GET /offers/compare`,
  never a count of the supplier's original pack/case.
- Returns `202` (or `200` on an idempotent replay) with a `BasketSplitJob` resource.
- Returns `403` when the caller's role may not submit basket splits.
- Returns `404` when a product, supplier, or job reference is not in the caller's workspace.
- Returns `409` when an equivalent basket split is already queued or running.
- Returns `422` when validation fails.

Request:

```json
{
  "supplier_ids": [
    "00000000-0000-4000-8000-000000000020",
    "00000000-0000-4000-8000-000000000021"
  ],
  "items": [
    {
      "workspace_product_id": "00000000-0000-4000-8000-000000000010",
      "quantity": "10.000000"
    }
  ]
}
```

Response:

```json
{
  "id": "00000000-0000-4000-8000-000000000100",
  "supplier_ids": [
    "00000000-0000-4000-8000-000000000020",
    "00000000-0000-4000-8000-000000000021"
  ],
  "items": [
    {
      "workspace_product_id": "00000000-0000-4000-8000-000000000010",
      "quantity": "10.000000"
    }
  ],
  "status": "queued",
  "result": null,
  "error": null,
  "result_url": "/api/v1/baskets/00000000-0000-4000-8000-000000000100",
  "created_at": "2026-08-21T09:00:00Z",
  "started_at": null,
  "completed_at": null
}
```

### `GET /baskets/{id}`

- Requires bearer auth.
- Polls basket split job status and result in the active workspace.
- Returns `200` with `BasketSplitJob`.
- Job statuses are `queued`, `running`, `completed`, and `failed`.
- `result` is null until a solve completes. Completed result fields include `feasible`,
  `allocation`, nullable `total_landed_cost`, optional `single_supplier_baselines`,
  `infeasible_items`, optional `solver_version`, and `computed_at`.
- Allocation lines include `workspace_product_id`, decimal-string `quantity`, `offer_id`, and
  `landed_cost: Money`.
- An infeasible solve is still `status = "completed"` with `result.feasible = false` and
  structured `infeasible_items`; `status = "failed"` is reserved for worker, database, queue, or
  unexpected solver failures and carries `error`.
- Returns `404` when the job is not in the caller's workspace.

### `GET /baskets`

- Requires bearer auth.
- Lists earlier basket splits, newest first.
- Query parameters: optional `limit` from 1 to 50 defaulting to 20, optional `cursor`.
- Returns `200` with `items`, nullable `next_cursor`, and optional `total`. Each item has `id`,
  `status`, `created_at`, `supplier_ids`, `supplier_names`, `item_count`, optional `rfq_id`, and
  optional `total_landed_cost`.

### `GET /refresh-schedules`

- Requires bearer auth.
- Query parameters: optional `cursor`, optional `limit` from 1 to 100 defaulting to 50.
- Returns `200` with `items` of `RefreshSchedule` (`id`, `workspace_product_id`, `supplier_id`,
  `cadence_days`, `status` of `active`, `paused`, or `due`, `next_refresh_at`, optional
  `last_observed_at`, `last_requested_at`, `last_error`, `source_import_id`, `created_at`,
  `updated_at`) and nullable `next_cursor`.

### `POST /refresh-schedules`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`; rate limited.
- Request fields: `workspace_product_id`, `supplier_id`, optional `cadence_days` (1 to 365, default
  14).
- Schedules a periodic offer refresh for one product and supplier and records
  `offers.refresh_schedule_created`.
- Returns `201` (or `200` on an idempotent replay) with the `RefreshSchedule`.
- Returns `404` for an unknown product or supplier, and `409` with
  `details.reason = "refresh_schedule_exists"` when the pair already has a schedule.

### `PATCH /refresh-schedules/{schedule_id}`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key` but does not use it; rate
  limited.
- Request fields: optional `cadence_days`, optional `status`, optional `source_import_id`; an
  empty body returns `422` with `details.reason = "refresh_schedule_update_empty"`.
- Returns `200` with the updated `RefreshSchedule` and records `offers.refresh_schedule_updated`.
- Returns `404` for an unknown schedule or catalogue import.

Completed feasible result:

```json
{
  "id": "00000000-0000-4000-8000-000000000100",
  "supplier_ids": [
    "00000000-0000-4000-8000-000000000020",
    "00000000-0000-4000-8000-000000000021"
  ],
  "items": [
    {
      "workspace_product_id": "00000000-0000-4000-8000-000000000010",
      "quantity": "10.000000"
    }
  ],
  "status": "completed",
  "result": {
    "feasible": true,
    "allocation": [
      {
        "supplier_id": "00000000-0000-4000-8000-000000000020",
        "lines": [
          {
            "workspace_product_id": "00000000-0000-4000-8000-000000000010",
            "quantity": "10.000000",
            "offer_id": "00000000-0000-4000-8000-000000000001",
            "landed_cost": { "amount": "145.0000", "currency": "GBP" }
          }
        ],
        "total_landed_cost": { "amount": "145.0000", "currency": "GBP" }
      }
    ],
    "total_landed_cost": { "amount": "145.0000", "currency": "GBP" },
    "single_supplier_baselines": [
      {
        "supplier_id": "00000000-0000-4000-8000-000000000020",
        "feasible": true,
        "total_landed_cost": { "amount": "145.0000", "currency": "GBP" }
      }
    ],
    "infeasible_items": [],
    "solver_version": "basket-split-v1",
    "computed_at": "2026-08-21T09:01:00Z"
  },
  "error": null,
  "result_url": "/api/v1/baskets/00000000-0000-4000-8000-000000000100",
  "created_at": "2026-08-21T09:00:00Z",
  "started_at": "2026-08-21T09:00:05Z",
  "completed_at": "2026-08-21T09:01:00Z"
}
```

### `GET /alerts`

- Requires bearer auth.
- Lists currently true actionable alerts in the active workspace, excluding dismissed
  fingerprints.
- Query parameters: optional `kind` (`recommended_price_expiring`,
  `preferred_supplier_offer_disappeared`, or `price_swing`), optional `cursor`, optional `limit`
  capped at 100 and defaulting to 50.
- Returns `200` with `items` containing `Alert` resources and nullable `next_cursor`.
- Alert fields include deterministic fingerprint `id`, `kind`, `workspace_product_id`, optional
  `supplier_id`, `severity`, structured `evidence`, `action`, `created_from_current_data_at`, and
  `dismissed`.
- Alert conditions are recomputed from current data on every request; only dismissals are stored.

### `POST /alerts/{id}/dismiss`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Dismisses one currently true alert fingerprint.
- Stores the fingerprint in `alert_dismissal`, not the alert condition itself.
- Returns `200` with `AlertDismissal` fields `alert_id` and `dismissed_at`.
- Returns `403` when the caller's role may not dismiss alerts.
- Returns `404` when the alert fingerprint is not currently visible in the caller's workspace.

---

## Delivered Value Proof and Launch Readiness API

The following endpoints are delivered for chunk 4.6 and mirror
`specs/006-value-proof-launch/contracts/savings-and-billing.openapi.yaml`. All routes require
bearer auth. Tenant scope is resolved from the token. Owner and buyer may record purchase outcomes,
verify savings, and request exports; branch manager, approver, and viewer are read-only.
Cross-tenant records return `404`, deliberately indistinguishable from records that do not exist.

Every monetary value is a `Money` object with `amount` as a decimal string and explicit
`currency`; the API has no bare money numbers. Purchase outcome capture creates one
`PurchaseRecord` and one paired pending `SavingRecord` in a single transaction. Baseline, actual,
delta, and calculation inputs are captured at record time from chunk 4.5 price history; verification
later changes only `status`, `verified_at`, and `verified_by`.

### `POST /purchases`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`.
- Records an actual purchase outcome and creates its paired pending saving record.
- Request fields: `workspace_product_id`, decimal-string `quantity`, `base_unit`, `unit_price`,
  `total_paid`, and `delivery_result`; optional `supplier_id`, `quotation_line_id`,
  `match_decision_id`, `landed_cost_id`, `purchase_order_line_id`, `corrects_saving_id`,
  `ordered_at`, `delivered_at`, and `notes`.
- With `purchase_order_line_id` the outcome is recorded from a purchase order line (submitted or
  later), the supplier defaults to the order's, the baseline excludes that purchase order, and
  `ordered_at` is the order date (midnight UTC, as an automatic record), whatever the request sends,
  or `delivered_at` when that is earlier (a delivery in the first hours of the order date ahead of
  UTC).
  The product may have been archived since the order was placed; without an order line it must be
  active.
- With `corrects_saving_id` (the prefill's `recorded_saving_id` on a `correction` line; requires
  `purchase_order_line_id`) the outcome replaces that saving while it is still the line's automatic
  pending saving: it gets a `saving_reversal` (reason `corrected`) in the same transaction, and
  `savings.saving_corrected` is audited against the order (PPS-250, ADR-029). Without it, a line
  with any current saving is already recorded.
- `unit_price` and `total_paid` are `Money { amount, currency }`; both currencies must match.
- `delivery_result` is `ordered`, `partially_delivered`, `delivered`, `cancelled`, or `disputed`.
- A retry with the same `Idempotency-Key` returns the recorded outcome before any other check, even
  after the order is cancelled; a key already used for another outcome (another order line or
  corrected saving) returns `409` `idempotency_key_reused`.
- Returns `201` (or `200` on an idempotent replay) with `purchase_record` (including
  `recording_source`, `manual` or `order_submitted`), `saving_record`, `reversed_saving_id`, the
  automatic saving it corrected, or `null`, and `saving_current`: `false` when a replayed outcome's
  saving has since been reversed (its order was cancelled), so a client doesn't report it as counting.
- Returns `403` when the caller's role may not record outcomes.
- Returns `404` when any referenced product, supplier, quotation line, match decision, landed
  cost, or purchase order line is not in the caller's workspace.
- Returns `409` with `details.reason` `purchase_order_line_already_recorded` (the line has a current
  saving and the outcome doesn't correct it), `saving_changed` (the named saving was verified,
  reversed or replaced since the form was filled), `idempotency_key_reused`, or
  `purchase_order_not_recordable` (the order is not submitted or later).
- Returns `422` when validation fails, including `details.currency =
  "unit_price_total_paid_mismatch"`, `details.purchase_order_line_id` of `product_mismatch`,
  `base_unit_mismatch`, or `supplier_mismatch`, and `details.corrects_saving_id =
  "requires_purchase_order_line_id"`.

### `GET /purchases/prefill`

- Requires bearer auth and owner or buyer role.
- Query parameter: required `purchase_order_id`.
- Converts each line of a purchase order (status `submitted`, `confirmed`, `partially_received`,
  `received`, or `closed`) into an outcome line in base units with a per-base-unit price
  (ADR-020), so the client can record outcomes from the order.
- Returns `200` with `purchase_order_id`, `order_number`, `status`, `supplier_id`, `order_date`,
  `delivery_result` (derived from the order status), and `lines`. Each line has
  `purchase_order_line_id`, `line_number`, `description`, optional `workspace_product_id`,
  `ordered_packs`, optional `pack_base_quantity`, `quantity`, `base_unit`, `unit_price`,
  `total_paid`, `tax`, `recordable`, optional `reason` (`no_product`, `zero_quantity`,
  `quantity_out_of_range`, or `already_recorded`), optional `recorded_saving_id`, and `correction`:
  true when the line's saving was recorded automatically and is still pending, so recording the line
  replaces it (the line is then `recordable`).
- Returns `404` for an unknown order and `409` with `details.reason = "purchase_order_not_recordable"`
  for an order in another status.

Request:

```json
{
  "workspace_product_id": "00000000-0000-4000-8000-000000000010",
  "supplier_id": "00000000-0000-4000-8000-000000000020",
  "quotation_line_id": "00000000-0000-4000-8000-000000000030",
  "match_decision_id": "00000000-0000-4000-8000-000000000040",
  "landed_cost_id": "00000000-0000-4000-8000-000000000050",
  "quantity": "10.000000",
  "base_unit": "each",
  "unit_price": { "amount": "8.8000", "currency": "GBP" },
  "total_paid": { "amount": "88.0000", "currency": "GBP" },
  "delivery_result": "delivered",
  "ordered_at": "2026-08-21T09:00:00Z",
  "delivered_at": "2026-08-22T09:00:00Z",
  "notes": "Delivered in full."
}
```

Response:

```json
{
  "purchase_record": {
    "id": "00000000-0000-4000-8000-000000000060",
    "workspace_product_id": "00000000-0000-4000-8000-000000000010",
    "supplier_id": "00000000-0000-4000-8000-000000000020",
    "quotation_line_id": "00000000-0000-4000-8000-000000000030",
    "match_decision_id": "00000000-0000-4000-8000-000000000040",
    "landed_cost_id": "00000000-0000-4000-8000-000000000050",
    "quantity": "10.000000",
    "base_unit": "each",
    "unit_price": { "amount": "8.8000", "currency": "GBP" },
    "total_paid": { "amount": "88.0000", "currency": "GBP" },
    "delivery_result": "delivered",
    "ordered_at": "2026-08-21T09:00:00Z",
    "delivered_at": "2026-08-22T09:00:00Z",
    "recorded_by": "00000000-0000-4000-8000-000000000070",
    "recorded_at": "2026-08-21T09:05:00Z",
    "notes": "Delivered in full."
  },
  "saving_record": {
    "id": "00000000-0000-4000-8000-000000000080",
    "purchase_record_id": "00000000-0000-4000-8000-000000000060",
    "workspace_product_id": "00000000-0000-4000-8000-000000000010",
    "supplier_id": "00000000-0000-4000-8000-000000000020",
    "status": "pending",
    "baseline_policy": "last_paid",
    "baseline_source_landed_cost_ids": ["00000000-0000-4000-8000-000000000090"],
    "baseline_unit_price": { "amount": "10.0000", "currency": "GBP" },
    "baseline_value": { "amount": "100.0000", "currency": "GBP" },
    "actual_value": { "amount": "88.0000", "currency": "GBP" },
    "delta": { "amount": "12.0000", "currency": "GBP" },
    "calculation_version": "saving-baseline-v3",
    "calculation_inputs": {
      "quantity": "10.000000",
      "actual_value": { "amount": "88.0000", "currency": "GBP" },
      "selected_metric": "last_paid",
      "source_landed_cost_ids": ["00000000-0000-4000-8000-000000000090"],
      "price_history_point_count": 1,
      "landed_total": { "amount": "100.0000", "currency": "GBP" },
      "landed_quantity": "10.000000",
      "landed_base_quantity": "10.000000"
    },
    "recorded_by": "00000000-0000-4000-8000-000000000070",
    "recorded_at": "2026-08-21T09:05:00Z",
    "verified_by": null,
    "verified_at": null
  }
}
```

### `GET /savings`

- Requires bearer auth.
- Lists pending and verified savings for the active workspace.
- Query parameters: optional `status` (`pending` or `verified`), optional `period_start`, optional
  `period_end`, optional `supplier_id`, optional `branch_id`, optional `cursor`, optional `limit`
  capped at 100 and defaulting to 50.
- `branch_id` is reserved for future filtering. `Branch` now exists as a real entity
  (chunk R2.0, `007-organisation-model`), but `SavingRecord` itself carries no `branch_id` column
  yet, so any non-null `branch_id` returns `422` with `details.branch_id = "unsupported_in_phase_1"`.
- Returns `200` with `items` containing `SavingRecord` resources and nullable `next_cursor`.
  Savings reversed by a cancelled or withdrawn order (ADR-029) are left out.
- Returns `422` when validation fails.

### `GET /savings/{id}`

- Requires bearer auth.
- Returns one saving record in the active workspace.
- `SavingRecord` fields include `id`, `purchase_record_id`, `workspace_product_id`, optional
  `supplier_id`, `status`, `baseline_policy`, `baseline_source_landed_cost_ids`, optional
  `baseline_source_po_line_ids` (for a `last_po_price` baseline), nullable `baseline_unit_price`, nullable `baseline_value`, `actual_value`, nullable `delta`,
  `calculation_version`, `calculation_inputs`, `recorded_by`, `recorded_at`, nullable
  `verified_by`, and nullable `verified_at`.
- `baseline_policy` is `last_po_price`, `last_paid`, `rolling_average_6m`, or `none_available`, tried
  in that order. When no baseline
  exists, `baseline_unit_price`, `baseline_value`, and `delta` are null.
- Returns `404` when the saving record is not in the caller's workspace.

### `GET /savings/{id}/evidence`

- Requires bearer auth.
- Returns the evidence view for one saving record in the active workspace.
- Response fields: `saving_record`, `purchase_record`, nullable `quotation`, nullable
  `match_decision`, `competing_offers`, and `calculation`.
- `calculation` includes `baseline_policy`, nullable `baseline_value`, `actual_value`, nullable
  `delta`, `source_landed_cost_ids`, and `calculation_inputs`.
- Nullable `reversal` (PPS-254): set when the saving no longer counts (ADR-029), with `reason`
  (`order_cancelled`, `order_withdrawn` or `corrected`), `purchase_order_id`, `order_number`,
  `reversed_by` (membership id), `reversed_at`, and for `corrected` the nullable
  `replaced_by_saving_id`, the saving the correction recorded for the same order line.
- Returns `404` when the saving record is not in the caller's workspace.

Response:

```json
{
  "saving_record": {
    "id": "00000000-0000-4000-8000-000000000080",
    "purchase_record_id": "00000000-0000-4000-8000-000000000060",
    "workspace_product_id": "00000000-0000-4000-8000-000000000010",
    "supplier_id": "00000000-0000-4000-8000-000000000020",
    "status": "verified",
    "baseline_policy": "last_paid",
    "baseline_source_landed_cost_ids": ["00000000-0000-4000-8000-000000000090"],
    "baseline_unit_price": { "amount": "10.0000", "currency": "GBP" },
    "baseline_value": { "amount": "100.0000", "currency": "GBP" },
    "actual_value": { "amount": "88.0000", "currency": "GBP" },
    "delta": { "amount": "12.0000", "currency": "GBP" },
    "calculation_version": "saving-baseline-v3",
    "calculation_inputs": { "selected_metric": "last_paid", "quantity": "10.000000" },
    "recorded_by": "00000000-0000-4000-8000-000000000070",
    "recorded_at": "2026-08-21T09:05:00Z",
    "verified_by": "00000000-0000-4000-8000-000000000070",
    "verified_at": "2026-08-21T09:10:00Z"
  },
  "purchase_record": {
    "id": "00000000-0000-4000-8000-000000000060",
    "workspace_product_id": "00000000-0000-4000-8000-000000000010",
    "supplier_id": "00000000-0000-4000-8000-000000000020",
    "quotation_line_id": "00000000-0000-4000-8000-000000000030",
    "match_decision_id": "00000000-0000-4000-8000-000000000040",
    "landed_cost_id": "00000000-0000-4000-8000-000000000050",
    "quantity": "10.000000",
    "base_unit": "each",
    "unit_price": { "amount": "8.8000", "currency": "GBP" },
    "total_paid": { "amount": "88.0000", "currency": "GBP" },
    "delivery_result": "delivered",
    "ordered_at": "2026-08-21T09:00:00Z",
    "delivered_at": "2026-08-22T09:00:00Z",
    "recorded_by": "00000000-0000-4000-8000-000000000070",
    "recorded_at": "2026-08-21T09:05:00Z",
    "notes": "Delivered in full."
  },
  "quotation": {
    "id": "00000000-0000-4000-8000-000000000031",
    "quotation_line_id": "00000000-0000-4000-8000-000000000030"
  },
  "match_decision": {
    "id": "00000000-0000-4000-8000-000000000040",
    "status": "accepted"
  },
  "competing_offers": [],
  "calculation": {
    "baseline_policy": "last_paid",
    "baseline_value": { "amount": "100.0000", "currency": "GBP" },
    "actual_value": { "amount": "88.0000", "currency": "GBP" },
    "delta": { "amount": "12.0000", "currency": "GBP" },
    "source_landed_cost_ids": ["00000000-0000-4000-8000-000000000090"],
    "calculation_inputs": { "selected_metric": "last_paid", "quantity": "10.000000" }
  }
}
```

### `POST /savings/{id}/verify`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key` but does not use it.
- Explicitly verifies a pending saving. The recording buyer may self-verify.
- Verification changes only `status`, `verified_at`, and `verified_by`; it never recomputes
  baseline, actual, delta, or evidence.
- Returns `200` with the verified `SavingRecord`.
- Returns `403` when the caller's role may not verify savings.
- Returns `404` when the saving record is not in the caller's workspace.
- Returns `409` with `details.reason`: `saving_already_verified`, `saving_reversed` (the saving's
  order was cancelled or withdrawn, ADR-029), or `saving_not_verifiable`.

### `POST /exports`

- Requires bearer auth and owner or buyer role; accepts `Idempotency-Key`; rate-limited (429,
  `rate_limit.exceeded`, keyed by tenant + membership — chunk R2.5, FR-020).
- Requests an asynchronous export. Extended for R2.5 (FR-002, FR-012, FR-013, FR-029): `kind` is
  `savings_ledger`, `spend_by_supplier`, or `alerts_summary`; `format` is `csv`, `xlsx`, or `pdf`
  (PDF is not offered for `spend_by_supplier` — its value is the currency-grouped table, not a
  printable layout — refused `422`).
- `filters` fields: required `period_start`, optional `period_end` (defaults to today in the
  workspace reporting timezone), optional `supplier_id`, optional `branch_id`. Branch filtering
  is now fully supported with branch-visibility validation — the R1/R2.4-era restriction
  (`unsupported_in_phase_1`, refusing any non-null `branch_id`) is gone as of R2.5.
- Row counts are capped (`EXPORT_ROW_CAP`, default 10,000). An over-cap request is refused with
  `422`, `code: export_row_cap_exceeded`, `details: {cap, actual}` — evaluated before the job row
  is created, so nothing is ever queued for a refused request (SC-004).
- Only verified rows are included for `savings_ledger`. `alerts_summary` reflects live alert
  conditions at generation time, not the requested period (consistent with R2.4's dismissal-only
  alert model — the period/branch filters are accepted but do not narrow this one kind; see
  `docs/quality/r2.5-security-review-record.md` §3).
- Returns `202` (or `200` on an idempotent replay) with an `ExportJob`.
- Returns `403` when the caller's role may not request exports.
- Returns `422` when validation fails, including an unknown kind/format combination, a branch or
  supplier the caller cannot see, an invalid period, or the row cap exceeded.
- Concurrent equivalent on-demand requests are not de-duplicated; each returns its own job
  (scheduled runs ARE de-duplicated per period — see `POST /reports/schedules` below).

Request:

```json
{
  "kind": "spend_by_supplier",
  "format": "csv",
  "filters": {
    "period_start": "2026-08-01",
    "period_end": "2026-08-31",
    "supplier_id": "00000000-0000-4000-8000-000000000020",
    "branch_id": "00000000-0000-4000-8000-000000000030"
  },
  "locale": "en"
}
```

### `GET /exports/{id}`

- Requires bearer auth.
- Polls export job status and result in the active workspace.
- Returns `200` with `ExportJob`.
- Job statuses are `queued`, `running`, `completed`, `failed`, and `expired` (chunk R2.5 —
  retention-purged artifacts).
- `row_count`, `download_url`, and storage-backed result metadata are null until completion, and
  are nulled again once the artifact expires and is purged. A completed empty export has
  `row_count = 0`.
- Failed jobs carry structured `error`.
- Returns `404` when the export job is not in the caller's workspace.

Response:

```json
{
  "id": "00000000-0000-4000-8000-000000000100",
  "kind": "spend_by_supplier",
  "format": "csv",
  "filters": {
    "period_start": "2026-08-01",
    "period_end": "2026-08-31",
    "supplier_id": "00000000-0000-4000-8000-000000000020",
    "branch_id": "00000000-0000-4000-8000-000000000030"
  },
  "status": "completed",
  "row_count": 1,
  "locale": "en",
  "download_url": "/api/v1/exports/00000000-0000-4000-8000-000000000100/download",
  "error": null,
  "created_at": "2026-08-21T09:00:00Z",
  "started_at": "2026-08-21T09:00:05Z",
  "completed_at": "2026-08-21T09:01:00Z"
}
```

The `ExportJob` response has no `schedule_id` or `expires_at`; the `export_job` row stores both
(scheduled runs and retention), but the API does not return them.

### `GET /exports/{id}/download`

- Requires bearer auth.
- Mints a short-lived signed Supabase Storage URL for a completed export artifact in the active
  workspace, from the private `exports` Storage bucket (chunk R2.5:
  `docs/quality/r2.5-security-review-record.md` §4). The URL lifetime is bounded by
  `EXPORT_DOWNLOAD_URL_TTL_SECONDS` (default 300 seconds; must be 60–3600, or the API does not
  start).
- Appends a `reports.artifact_downloaded` audit event with the job id, kind, format, and row
  count.
- Returns `200` with `{ "download_url": "<signed storage url>" }`.
- Returns `404` when the export job does not exist, is not in the caller's workspace, has no
  completed artifact yet (`queued`, `running`, or `failed` jobs), or has been retention-purged
  (`expired`) — a link issued before purge stops resolving once the underlying storage object is
  deleted and the row's storage metadata is nulled.
- The `download_url` field on an `ExportJob` names this endpoint; it is not itself a storage URL.

Response:

```json
{
  "download_url": "https://<project>.supabase.co/storage/v1/object/sign/exports/<tenant>/<path>?token=..."
}
```

### `GET /billing/account`

- Requires bearer auth.
- Returns the active workspace's billing account and assigned plan.
- Billing uses the stub provider in chunk 4.6. No real payment provider credentials, Stripe SDK, or
  financial transaction exists.
- `BillingAccount` fields include `id`, `plan`, `provider`, `provider_customer_id`, nullable
  `provider_subscription_id`, `status`, nullable `current_period_start`, nullable
  `current_period_end`, and `assigned_at`.
- `plan` fields include `code`, `name`, `status`, `monthly_price`, `limits`, and `features`.
- Returns `404` when no billing account is configured for the workspace.

Response:

```json
{
  "id": "00000000-0000-4000-8000-000000000110",
  "plan": {
    "code": "starter",
    "name": "Starter",
    "status": "active",
    "monthly_price": { "amount": "0.0000", "currency": "GBP" },
    "limits": { "active_catalogue_products": 100 },
    "features": {}
  },
  "provider": "stub",
  "provider_customer_id": "stub_customer:00000000-0000-4000-8000-000000000001",
  "provider_subscription_id": "stub_subscription:00000000-0000-4000-8000-000000000001:starter",
  "status": "active",
  "current_period_start": null,
  "current_period_end": null,
  "assigned_at": "2026-08-21T09:00:00Z"
}
```

### `GET /billing/limits/active-catalogue-products`

- Requires bearer auth.
- Checks the active catalogue product limit for the current plan.
- The check reads the caller's tenant-scoped active `workspace_product` count and the assigned
  plan. The seeded `starter` plan allows 100 active catalogue products; `growth` allows 1000.
- Returns `200` with `resource`, `plan_code`, nullable `limit`, `used`, `allowed`, and nullable
  `remaining`.
- Returns `404` when no billing account is configured for the workspace.

Response:

```json
{
  "resource": "active_catalogue_products",
  "plan_code": "starter",
  "limit": 100,
  "used": 42,
  "allowed": true,
  "remaining": 58
}
```

---

## Delivered Organisation Model API (chunk R2.0, `007-organisation-model`)

Branches, cost centres, and budgets are the organisational structure later Phase 2 releases
(purchase requests and approval routing, R2.1) assign against. A member holding a branch-scoped
role (`branch_manager`, `approver`) sees only their own assigned branch(es) and organisation-wide
entities; an owner sees everything; a same-tenant, different-branch reference resolves as
`not_found`, never forbidden, extending the existing cross-tenant convention to this new axis
(FR-008). Full contract: `specs/007-organisation-model/contracts/organisation.openapi.yaml`.

### `GET /organisation/branches`

- Requires bearer auth. Owner sees every branch in the tenant; a branch-scoped member sees only
  their assigned branch(es); a member holding an unscoped role (or a branch-scoped role with no
  assignment yet) sees every branch, same as owner (research.md R1).
- Query parameters: optional `is_active`, optional `cursor`, optional `limit` capped at 100 and
  defaulting to 50.
- Returns `200` with `items` containing `Branch` resources and nullable `next_cursor`.

### `POST /organisation/branches`

- Requires bearer auth and owner role; accepts `Idempotency-Key`.
- Request fields: required `name`, optional `address`, optional `region`.
- Returns `201` (or `200` on an idempotent replay) with the created `Branch`.
- Returns `403` when the caller's role is not owner.
- Returns `422` when validation fails.

### `PATCH /organisation/branches/{branch_id}`

- Requires bearer auth and owner role.
- Request fields: all optional — `name`, `address`, `region`, `is_active`, and
  `confirm_dependents` (boolean).
- Deactivating (`is_active: false`) a branch that still has dependents (linked cost centres or
  branch role assignments) requires `confirm_dependents: true`; without it, returns `422` with
  `details.reason = "dependents_confirmation_required"` and `cost_centre_count`/
  `branch_role_assignment_count` naming what is still attached (FR-009 — deactivation is always
  permitted, this is a confirmation step, never a hard block). No hard-delete route exists.
- Returns `200` with the updated `Branch`.
- Returns `403` when the caller's role is not owner.
- Returns `404` when the branch is not in the caller's workspace or branch-scoped visibility.
- Returns `422` on the dependents-confirmation case above or other validation failures.

Request (deactivating with dependents already confirmed):

```json
{ "is_active": false, "confirm_dependents": true }
```

### `GET /organisation/cost-centres`

- Requires bearer auth. Same branch-scoped visibility as branches, evaluated against the cost
  centre's own `branch_id` (a `null` branch_id — organisation-wide — is always visible).
- Query parameters: optional `branch_id`, optional `is_archived`, optional `cursor`, optional
  `limit` capped at 100 and defaulting to 50.
- Returns `200` with `items` containing `CostCentre` resources and nullable `next_cursor`.

### `POST /organisation/cost-centres`

- Requires bearer auth and owner role; accepts `Idempotency-Key`.
- Request fields: required `name`, required `code`, optional `budget_owner_membership_id`,
  optional `branch_id` (omit for an organisation-wide cost centre).
- Returns `201` (or `200` on an idempotent replay) with the created `CostCentre`.
- Returns `403` when the caller's role is not owner.
- Returns `409` when `code` is already in use elsewhere in the tenant (FR-003).
- Returns `422` when validation fails.

### `PATCH /organisation/cost-centres/{cost_centre_id}`

- Requires bearer auth and owner role.
- Request fields: all optional — `name`, `code`, `budget_owner_membership_id`, `branch_id`,
  `is_archived`.
- Returns `200` with the updated `CostCentre`, including a computed `orphan_reason`
  (`branch_deactivated` | `owner_removed` | `null`) alongside the stored `is_orphaned` flag —
  derived live from the linked branch's `is_active` / the budget owner's membership status, never
  stored itself.
- Returns `403` when the caller's role is not owner.
- Returns `404` when the cost centre is not in the caller's workspace or branch-scoped visibility.
- Returns `409` when `code` collides with another cost centre in the tenant.
- Returns `422` when validation fails.

### `GET /organisation/budgets`

- Requires bearer auth. Same branch-scoped visibility, evaluated against `scope`/`branch_id`/
  `cost_centre_id`; `organisation`-scoped budgets are always visible once tenant matches.
- Query parameters: optional `scope`, optional `branch_id`, optional `cost_centre_id`, optional
  `cursor`, optional `limit` capped at 100 and defaulting to 50.
- Returns `200` with `items` containing `Budget` resources (`amount` as nested `Money`) and
  nullable `next_cursor`.

### `POST /organisation/budgets`

- Requires bearer auth and owner role; accepts `Idempotency-Key`.
- Request fields: required decimal-string `amount` (non-negative only, unlike `Money`'s own
  pattern), required `currency`, required `period` (`monthly` | `quarterly` | `annual`), required
  `period_start`, required `scope` (`organisation` | `branch` | `cost_centre`), and `branch_id`/
  `cost_centre_id` required if and only if the matching scope is chosen.
- `currency` is never inferred from `tenant.currency` (research.md R3) — always explicit.
- Multiple budgets may coexist for the same scope with overlapping periods (spec.md User Story 3,
  Acceptance Scenario 3); an overlap with any existing budget for the same scope/target is
  reported via `overlap_warning`, never rejected.
- Returns `201` (or `200` on an idempotent replay) with the created `Budget` plus
  `overlap_warning: boolean`.
- Returns `403` when the caller's role is not owner.
- Returns `404` when the referenced branch or cost centre is not in the caller's workspace.
- Returns `422` when validation fails (including the `budget_scope_target` database constraint on
  a mismatched scope/reference pairing).

Request:

```json
{
  "amount": "5000.0000",
  "currency": "GBP",
  "period": "annual",
  "period_start": "2026-01-01",
  "scope": "organisation"
}
```

Response:

```json
{
  "id": "00000000-0000-4000-8000-000000000100",
  "amount": { "amount": "5000.0000", "currency": "GBP" },
  "period": "annual",
  "period_start": "2026-01-01",
  "scope": "organisation",
  "branch_id": null,
  "cost_centre_id": null,
  "created_by": "00000000-0000-4000-8000-000000000070",
  "created_at": "2026-08-22T09:05:00Z",
  "overlap_warning": false
}
```

No `PATCH`/`DELETE` route exists for budgets in this chunk — list and create only.

### `POST /organisation/branch-role-assignments`

- Served by the members module (`members/router.py`), under the `/organisation` path.
- Requires bearer auth and owner role.
- Assigns a member's branch-scoped role (`branch_manager` or `approver`) to a specific branch —
  this endpoint adds branch scope on top of an existing role, it does not itself change what role
  the member holds.
- Request fields: required `membership_id`, required `branch_id`.
- Returns `201` with the created `BranchRoleAssignment`.
- Returns `403` when the caller's role is not owner.
- Returns `404` when the referenced membership or branch is not in the caller's workspace.
- Returns `409` when this member is already assigned to this branch.
- Returns `422` with `details.reason = "branch_scopable_role_required"` when `membership_id` does
  not currently hold `branch_manager` or `approver` — the caller must change the member's role
  first; the two are always two separate, sequential API calls (a role change must succeed before
  an assignment referencing that role can be created), never a single combined operation.

### `DELETE /organisation/branch-role-assignments/{assignment_id}`

- Served by the members module, like `POST`.
- Requires bearer auth and owner role.
- Removing the last assignment for a member returns them to unscoped (tenant-wide) visibility,
  per research.md R1 — there is no separate "unassign" state, only the presence or absence of
  assignment rows.
- Returns `204` on success.
- Returns `403` when the caller's role is not owner.
- Returns `404` when the assignment is not in the caller's workspace.

---

## Delivered Requests and Approvals API (chunk R2.1, `008-requests-approvals`)

Purchase request creation, threshold-based approval routing with delegation and owner fallback,
an informational budget check, an approval queue, and a full audit-log entry on every request
lifecycle event. Requests carry R2.0's branch-scoped visibility: an owner sees every request; a
branch-scoped member sees only their assigned branch(es); the requester always sees their own
request; a same-tenant, different-branch reference resolves `404`, never `403`. A request's
estimated value is the sum of its lines' unit estimates, each drawn from the product's own price
history — recomputed live while `draft`, frozen on submit; a line whose product has no known
price contributes zero and sets `has_incomplete_estimate`. All money is `{amount, currency}`
with decimal-string amounts; every threshold rule and budget carries an explicit currency and is
compared only against a same-currency request total. Full contract:
`specs/008-requests-approvals/contracts/requests-approvals.openapi.yaml`.

### `POST /requests`

- Requires bearer auth; accepts `Idempotency-Key`. Creates the request in `draft`.
- Request fields: required `branch_id`, optional `cost_centre_id`, required `required_by_date`,
  required `lines` (at least one; each `workspace_product_id`, `quantity` decimal string,
  optional `note`).
- Returns `201` (or `200` on an idempotent replay) with the `PurchaseRequest` — `lines[]` with a
  live `estimated_unit_price`
  (nullable `Money`) each, `estimated_total` (nullable `Money`, null when lines span more than
  one currency), `has_incomplete_estimate`, `status: "draft"`.
- Returns `422` when `lines` is empty or a field fails validation.

Request:
```json
{
  "branch_id": "00000000-0000-4000-8000-000000000010",
  "cost_centre_id": "00000000-0000-4000-8000-000000000020",
  "required_by_date": "2026-10-01",
  "lines": [
    { "workspace_product_id": "00000000-0000-4000-8000-000000000030", "quantity": "10.000000", "note": "Q4 restock" }
  ]
}
```

### `GET /requests`

- Requires bearer auth. Branch-scoped visibility as above.
- Query parameters: optional `status`, optional `branch_id`, optional `cursor`, optional `limit`
  capped at 100 and defaulting to 50, optional `sort` (`created_desc` default, `created_asc`,
  `required_by_asc`, `required_by_desc`, `total_desc`, `total_asc`), optional `q` (1 to 100
  characters; matches the source supplier's name, a line's product name, or a line note), optional
  `mine` (only the caller's own requests), optional `eligible_for_order` (approved or ordered
  requests with quantity left to order).
- `has_quantity_to_order`: nullable boolean; for visible requests with an approved approval
  step and status `approved` or `ordered`, indicates whether any line has quantity remaining
  to order. Non-cancelled orders allocate ordered quantity; cancelled orders allocate only
  received quantity. Other rows, or calls without member context, return `null`.
- Returns `200` with `items` of `PurchaseRequest`, nullable `next_cursor`, and optional `total`
  (the matching count across pages, when the query can compute it). Each request
  carries `request_group` (spec 024): a `RequestGroupSummary` (`id`, `rfq_id`, `rfq_reference_number`, `position`,
  `size`, `combined_total`, `best_single_total`, `saving`, `sibling_request_ids`) when the
  request belongs to an RFQ split, `null` for an ordinary request.

### `GET /requests/{request_id}`

- Requires bearer auth. Returns `200` with the `PurchaseRequest`, including `approval_step`
  (once submitted), `budget_status` (when an applicable budget exists — see below), and
  `request_group` (spec 024) — a `RequestGroupSummary` for a request that belongs to an RFQ
  split, `null` for an ordinary request.
- Returns `404` when the request is outside the caller's workspace or branch-scoped visibility.

### `PATCH /requests/{request_id}`

- Requires bearer auth; the caller must be the requester.
- Request fields: all optional — `branch_id`, `cost_centre_id`, `required_by_date`, `lines`
  (if given, at least one). Replacing `lines` re-runs live estimation.
- Returns `200` with the updated `PurchaseRequest`.
- Returns `403` (`not_requester`) when the caller did not create the request.
- Returns `409` (`not_draft`) once the request has left `draft` — no edits after submission
  (FR-004).

### `POST /requests/{request_id}/submit`

- Requires bearer auth (the requester); accepts `Idempotency-Key`.
- Freezes every line estimate (`estimated_at` stamped, never updated again), moves the request
  `draft -> submitted`, and creates the single `approval_step` via `resolve_approver()`:
  most-specific threshold rule wins (branch-scoped beats tenant-wide, then narrowest range),
  an active delegation over the resolved approver redirects to the delegate, and the owner is
  the fallback when nothing resolves. `requests.approval_step_escalated` is audited when the
  source is `owner_fallback`.
- Returns `200` with the `PurchaseRequest` (`status: "submitted"`, `approval_step` populated).
- A retry with the `Idempotency-Key` of a submit that succeeded returns the request and its routed
  step as stored, without submitting again.
- Returns `409` (`not_draft`) if the request is not in `draft`.
- Returns `409` (`part_of_split`, `details.request_group_id`) when the request belongs to a
  split group — grouped requests are submitted together via
  `POST /request-groups/{group_id}/submit` (spec 024).
- Returns `422` (`no_lines`) if the request has no lines (FR-003).

### `POST /requests/{request_id}/withdraw`

- The requester or a workspace owner may withdraw a `draft`, `submitted`, `approved`, or `ordered` request.
- An `approved` or `ordered` request may be withdrawn only when no purchase order references it with a status
  other than `cancelled`. Even a draft PO blocks withdrawal (`409`, `purchase_order_exists`).
- Sets `status = withdrawn`, stamps `withdrawn_at`, and records
  `requests.purchase_request_withdrawn` with `previous_status` in the audit target.
- Withdrawn requests no longer count toward committed budget spend. The PO absence check and
  withdrawal share the PO allocation transaction lock; PO creation/editing rechecks request status
  after acquiring that lock.
- Returns `200` with the updated request; `403` (`not_requester`) for another member;
  `404` for an invisible request; `409` (`already_decided_or_withdrawn`) for other states.
- Returns `409` (`part_of_split`, `details.request_group_id`) when the request belongs to a
  split group — grouped requests are withdrawn together via
  `POST /request-groups/{group_id}/withdraw` (spec 024).

### `GET /approvals/pending`

- Requires bearer auth. Lists requests awaiting the caller's decision — the assigned approver
  sees their own pending steps; an owner sees every pending step (FR-007 standing override).
  Requests submitted by the caller are excluded unless the caller is the workspace's only
  active owner (ADR-024).
- Query parameters: optional `cursor`, optional `limit` capped at 100 and defaulting to 50.
- Optional `sort`: `submitted_desc` (default, approval-step creation time descending),
  `submitted_asc`, `required_by_asc`, `total_desc`, or `total_asc`. Required-by and total
  sorts use request columns; null values sort last. Every sort ends with step ID ascending.
  Totals sort by the stored amount without currency conversion.
- Optional `branch_id` (UUID) filters requests under the same RLS visibility. Invisible,
  nonexistent and empty branches return an empty list. Invalid sort or UUID returns `422`.
- Returns `PendingApprovalList` with `items`, `next_cursor`, and integer `total`: the matching
  pending-decision count for this caller, independent of cursor and limit. Assignment,
  terminal-status and own-request exclusions apply equally to items and total. Total is
  recalculated on each call, so decisions and submissions can change it between pages.
- Cursors encode sort, branch, last sort value and step ID. Reusing a cursor with a different
  sort or branch returns `422` with `details: {"cursor": "invalid"}`. Legacy unfiltered
  default-sort cursors remain accepted. Keyset traversal preserves existing rows through
  decisions and insertions; newly inserted rows before the cursor appear on refresh.
- Returns `200` with `items` of `PurchaseRequest`, each embedding the full decision context
  (requester, branch, cost centre, lines, required-by date, `approval_step`, and `budget_status`
  when applicable) so the approver never has to navigate elsewhere (FR-005). Each request also
  carries `request_group` (spec 024) — a `RequestGroupSummary` for a request that belongs to an
  RFQ split, `null` for an ordinary request. A decided request no longer appears here.

### `POST /requests/{request_id}/approve` · `POST /requests/{request_id}/reject`

ADR-024 applies to approve and reject, keyed and unkeyed, and to the group approve/reject
endpoints. After existing authorization, a requester who is not the workspace's only active
owner receives `403` with `details.reason: self_decision_not_allowed`. Existing pending steps
keep their assignee. Submission routes away from the requester to another active owner
(`owner_fallback`); delegation to the requester is skipped.

`ApprovalStep.self_approval` is a derived boolean (default `false`) in request detail, list,
queue and decision responses: for pending steps the assignee is the requester; for decided
steps the recorded decider is the requester. A requester decision's audit target includes
`self_approved: true` for single and group decisions; other decisions omit that key.

- Accepts an optional `Idempotency-Key` UUID header. Within the decision transaction, an
  authorized retry with the same tenant, actor, action, request and key returns the current
  request and approval step without another decision, audit event, notification or push enqueue.
  Replay ignores changed comment input. A different key, actor or action follows the usual
  conflict checks. Without the header, repeated decisions continue to return `409`.

- Requires bearer auth. The caller must be the step's `assigned_membership_id` or an owner
  (FR-007).
- A JSON body is required (send `{}` for an approval without a comment). Request field: optional
  `comment`, at most 2000 characters (`422` `comment_too_long`). A rejection needs a non-blank
  comment (`422` `comment_required`).
- Records a human decision — sets `status`, `decided_by_membership_id`, and `decided_at`
  together on the step (FR-006, enforced by the `approval_step` check constraint), and audits
  `requests.approval_step_approved` / `requests.approval_step_rejected` recording that human
  decision unchanged. The request row moves to **`approved`** on approval (ADR-025), or to
  `rejected` on rejection. It becomes `ordered` when a live purchase order first takes quantity
  from it, and returns to `approved` when its last live order is cancelled or detached.
  These order-side writes share the order transaction and existing request advisory locks.
  Legacy `ordered` requests without an order remain unchanged and orderable.
  The request row is updated before the step so a
  concurrent withdrawal cannot strand a decided step on a non-submitted request.
- Returns `200` with the `PurchaseRequest`.
- Returns `403` (`not_assigned_approver`) when the caller is neither the assignee nor an owner.
- Returns `409` (`not_submitted` or `no_pending_approval`) when the request has already left
  `submitted` or the step is no longer pending.
- Returns `409` (`part_of_split`, `details.request_group_id`) when the request belongs to a
  split group — grouped requests are approved or rejected together via
  `POST /request-groups/{group_id}/approve|reject` (spec 024).

Request:
```json
{ "comment": "Approved — within the branch quarterly budget" }
```

### `GET /approvals/threshold-rules`

- Requires bearer auth; readable by any member (routing configuration is not a per-branch
  secret, research.md R1).
- Query parameters: optional `cursor`, optional `limit` capped at 100 and defaulting to 50.
- Returns `200` with `items` of `ThresholdRule` and nullable `next_cursor`.

### `POST /approvals/threshold-rules`

- Requires bearer auth and owner role; accepts `Idempotency-Key` but does not use it.
- Request fields: optional `branch_id` (null = tenant-wide default), required decimal-string
  `min_amount`, optional decimal-string `max_amount` (null = top tier), required `currency`,
  required `approver_membership_id`.
- Returns `201` with the created `ThresholdRule`.
- Returns `403` when the caller is not an owner.
- Returns `422` when validation fails (including the `max_amount > min_amount` constraint).

### `PATCH /approvals/threshold-rules/{rule_id}` · `DELETE /approvals/threshold-rules/{rule_id}`

- Requires bearer auth and owner role.
- `PATCH` fields: all optional — `branch_id`, `min_amount`, `max_amount`, `currency`,
  `approver_membership_id`. Returns `200` with the updated `ThresholdRule`.
- `DELETE` returns `204`.
- Both return `403` when the caller is not an owner and `404` when the rule is not in the
  caller's tenant.

### `GET /approvals/delegations`

- Requires bearer auth.
- Query parameter: optional `membership_id` to filter to one delegator; defaults to the caller.
- Returns `200` with `items` of `ApprovalDelegation`.
- Returns `403` (`not_delegator_or_owner`) when a non-owner names another member.

### `POST /approvals/delegations`

- Requires bearer auth; accepts `Idempotency-Key` but does not use it. The caller may create a
  delegation for themselves; an owner may create one for anyone.
- Request fields: optional `delegator_membership_id` (defaults to the caller), required
  `delegate_membership_id`, required `starts_on`, required `ends_on`.
- Returns `201` with the created `ApprovalDelegation`.
- Returns `403` (`not_delegator_or_owner`) when a non-owner names someone else as delegator.
- Returns `422` when `delegator == delegate` or `ends_on < starts_on`.

### `DELETE /approvals/delegations/{delegation_id}`

- Requires bearer auth; the delegator or an owner.
- Returns `204` on success, `403` (`not_delegator_or_owner`) otherwise, `404` when the
  delegation is not in the caller's tenant.

### Budget status (`budget_status` on `PurchaseRequest`)

- Computed, not stored: `compute_budget_status()` resolves the single most applicable R2.0
  budget for the request's scope — cost centre beats branch beats organisation, and within a
  tier the tightest period wins (shortest period, then latest start) — then compares the
  request's estimated total against that budget's remaining amount for its own period window.
- Shape: `{ "remaining_amount": { "amount": "...", "currency": "..." }, "exceeds": true,
  "status": "over", "reason_code": null }`. `status` is `within`, `near` (committed spend plus this
  request reaches 80% of the budget), `over`, or `no_budget`.
- When no applicable same-currency budget exists (FR-012) the field is
  `{ "status": "no_budget", "reason_code": "no_budget_for_branch" }` (or
  `"no_budget_at_cost_centre_level"` when the cost centre has budgets, none applicable), with no
  `remaining_amount`, rather than a misleading zero. It is omitted only when the request has no
  single-currency estimated total.
- It is informational only — an `exceeds: true` request still submits and can still be approved
  (FR-011); nothing about the budget blocks a decision.

---

## Delivered Mobile MVP API (chunk R2.2, `009-mobile-app-mvp`)

Device push-token registration and a fast, unlinked low-stock signal, both consumed by the
Flutter mobile app. `low_stock_report` reuses `purchase_request`'s own branch-scoped visibility
shape (see the R2.1 section above): an owner sees everything; a member always sees a report they
raised themselves regardless of branch scope; a branch-scoped member sees only their own
branch's reports; a same-tenant, different-branch reference resolves `404`, never `403`. Full
contract: `specs/009-mobile-app-mvp/contracts/mobile.openapi.yaml`.

### `POST /devices`

- Requires bearer auth; accepts (but does not need) `Idempotency-Key` — the operation is already
  a plain upsert on `(tenant_id, member_id, push_token)`, so a replayed registration is naturally
  idempotent regardless of the header.
- Request fields: required `platform` (`ios` \| `android`), required `push_token`.
- Returns `200` with the `DeviceRegistration` (`id`, `member_id`, `platform`, `push_token`,
  `last_seen_at`).

Request:
```json
{ "platform": "android", "push_token": "fcm-token-abc123" }
```

### `DELETE /devices/{device_id}`

- Requires bearer auth; a member may only delete their own device registration
  (`device_registration_own_rows_only` is RESTRICTIVE for every operation, not just `SELECT` —
  there is no owner-delete-any-member's-device path).
- Called on sign-out, not on a passive timer — this is what makes sign-out stop push delivery to
  that device immediately rather than waiting on `last_seen_at` staleness.
- Returns `204` on success.

### `POST /low-stock-reports`

- Requires bearer auth; accepts and **enforces** `Idempotency-Key` — a real, database-level
  guarantee (`insert ... on conflict (tenant_id, idempotency_key) do nothing returning *`,
  falling back to a plain read on a zero-row insert), not merely an accepted-but-ignored header.
  A client retry after a dropped response returns the original report, `200` instead of `201`,
  and creates no second row.
- Request fields: required `branch_id`, required `workspace_product_id`, optional
  `count_remaining` (unsigned decimal string).
- Returns `201` (or `200` on an idempotent replay) with the `LowStockReport`.
- Insert-only (FR-006) — there is no `PATCH`/`DELETE` surface for a low-stock report this
  release.

Request:
```json
{
  "branch_id": "00000000-0000-4000-8000-000000000010",
  "workspace_product_id": "00000000-0000-4000-8000-000000000030",
  "count_remaining": "2.000000"
}
```

### `GET /low-stock-reports`

- Requires bearer auth. Branch-scoped visibility as above.
- Query parameters: optional `branch_id`, optional `workspace_product_id`, optional `cursor`,
  optional `limit` capped at 100 and defaulting to 50.
- Returns `200` with `items` of `LowStockReport` and nullable `next_cursor`.

### Durable push notifications on decision (no dedicated endpoint)

- Not a client-facing surface — `push_notification` has no `authenticated` grant at all and no
  router of its own. Documented here because it is the direct behavioural consequence of
  `POST /requests/{request_id}/approve` and `POST /requests/{request_id}/reject` (R2.1 section
  above): each decision writes a `push_notification` row **in the same transaction** as the
  decision itself, then enqueues a send job. A decision's own HTTP response is unaffected by
  whether that job ever actually sends — there is no real FCM/APNs provider configured in this
  codebase, so a real device registration's send attempt is an honest, deliberate stub that
  currently always reports failure rather than a fabricated success (FR-008 is still satisfied:
  zero registrations correctly reports `sent`, since there was nothing to attempt).

**Note on `Idempotency-Key` enforcement across this API**: `POST /requests` and
`POST /low-stock-reports` enforce the key in the database. `POST /requests/{request_id}/submit`
now enforces it too: a retry with the key of a submit that succeeded returns the stored result
(the request and its routed step) instead of `409 not_draft`. Without the key, a retried submit
still gets `409 not_draft`, which the mobile offline-queue client treats as success once the
request has moved past `draft`. Do not assume every endpoint that accepts the header enforces
it — check the specific endpoint's own section.

---

## Delivered Mobile Approvals and Delivery Receipt API (chunk R2.3, `010-mobile-approvals-receipt`)

Delivery confirmation and delivery-quality reporting, extending `PurchaseRequest`'s own lifecycle
rather than the pre-existing, unrelated `PurchaseRecord` entity (research.md R1). The approval
decision endpoints themselves (`POST /requests/{request_id}/approve` · `/reject`, R2.1 section
above) are reused completely unchanged by the mobile client — this chunk adds no new decision
surface, only what happens after a decision (research.md R2). Full contract:
`specs/010-mobile-approvals-receipt/contracts/mobile-approvals-receipt.openapi.yaml`.

### `POST /requests/{request_id}/confirm-delivery`

- Requires bearer auth. Visibility and write access both follow the request's own branch-scoped
  RLS policy (`purchase_request_scoped_visibility`): the caller must be able to see the request at
  all — its own requester, an owner, an unscoped member, or a member assigned to the request's
  branch. There is no separate branch-write authorization check on top of that (unlike
  `low_stock_report`, which still enforces one explicitly); a branch mismatch simply makes the row
  invisible.
- Requires the request's `status` to be `ordered`.
- Request fields: required `lines`, an array of `{purchase_request_line_id, quantity_received}`
  (decimal string, `>= 0`) — at least one line required.
- Records each line's `quantity_received`, derives `has_delivery_discrepancy` (`true` if any
  line's received quantity was short of ordered — over-delivery is not a discrepancy this
  release), stamps `delivered_at`/`delivery_confirmed_by_membership_id`, moves the request to
  `delivered`, and audits `requests.delivery_confirmed`.
- Returns `200` with the `PurchaseRequest` (now including `delivered_at`,
  `delivery_confirmed_by_membership_id`, `has_delivery_discrepancy`, and each line's
  `quantity_received`).
- Returns `404` when the request is outside the caller's workspace or branch-scoped visibility
  (the standard not-found-vs-forbidden convention, CLAUDE.md non-negotiable #3) — this includes a
  branch-scoped member assigned to a different branch than the request.
- Returns `409` (`not_ordered`) when the request is not currently `ordered`.
- Returns `422` (`duplicate_line`) when a line appears twice, or (`line_not_in_request`) when a
  line belongs to another request.

Request:
```json
{
  "lines": [
    { "purchase_request_line_id": "00000000-0000-4000-8000-000000000040", "quantity_received": "3.000000" }
  ]
}
```

### `POST /requests/{request_id}/quality-issues` · `GET /requests/{request_id}/quality-issues`

- Requires bearer auth. Visibility/write access follows the parent request's own scoped-
  visibility policy — no separate branch-authorization check on top of it (unlike
  `confirm-delivery` above), since reporting a quality issue does not mutate the request itself.
- `POST` requires the request's `status` to be `delivered`. Request fields: required
  non-empty `description`. Photos are attached afterward via the endpoint below, not in this call
  — FR-007 requires a report with zero photos to succeed.
- `POST` returns `201` with the created `QualityIssue` (`photos: []`); audits
  `requests.quality_issue_reported`.
- `POST` returns `409` (`not_delivered`) when the request is not currently `delivered`.
- `GET` returns `200` with `items` of `QualityIssue`, each embedding its own `photos` (each with a
  freshly-generated signed `url`, never a raw storage path).

Request:
```json
{ "description": "Outer carton crushed, two bottles broken on arrival" }
```

### `POST /quality-issues/{issue_id}/photos`

- Requires bearer auth. `multipart/form-data` with a single `file` field — the server receives
  the bytes directly (a simpler, single-request shape than `POST /documents/presign`'s two-step
  presigned-upload dance elsewhere in this API, appropriate for a small single photo capped at
  10MB by the `quality-issue-photos` bucket's own `file_size_limit`).
- Allocates the Storage path server-side under
  `tenants/{tenant_id}/quality-issues/{issue_id}/{filename}` (the client never supplies a path;
  the filename itself is sanitized against path traversal) and uploads via the tenant-scoped
  client — `quality-issue-photos`' own RLS already permits this, no service-role bypass needed.
  Multiple calls attach multiple photos (`delivery_quality_issue_photo` is a one-to-many child,
  not a single column).
- Returns `201` with the `QualityIssuePhoto` (`id`, `delivery_quality_issue_id`, a signed
  time-limited `url`, `created_at`) — audits `requests.quality_issue_photo_attached`.
- Returns `404` when the referenced quality issue is not in the caller's tenant.

---

## Delivered Optimisation and Supplier IQ API (chunk R2.4, `011-optimisation-supplier-iq`)

The following endpoints deliver advanced multi-supplier basket optimisation with hard commercial
constraints, deterministic supplier risk scorecards, and live anomaly alert detection.
Contract: `specs/011-optimisation-supplier-iq/contracts/optimisation-supplier-iq.openapi.yaml`.

### `POST /baskets/optimise`

- Requires bearer auth and owner or buyer role; every other role returns `403`.
- Accepts `Idempotency-Key`.
- Submits an advisory multi-supplier basket optimisation job across 2 to 10 suppliers.
- Request fields (strict; unknown fields return `422`):
  - `supplier_ids`: array of 2 to 10 unique supplier UUIDs.
  - `items`: array of 1 to 50 basket items (`{workspace_product_id, quantity}`).
  - `risk_tolerance`: `low`, `medium`, or `high`.
  - `urgency`: `normal` or `urgent`.
  - `weights`: `{price, preferred_supplier, risk, lead_time, quality}`, each from 0 to 1.
  - `excluded_supplier_ids`: optional, unique, a subset of `supplier_ids`; at least one supplier
    must remain.
- Commercial terms (MOV, delivery fees, quantity tiers) are read from the suppliers' stored
  commercial terms, not sent in the request.
- The chunk 4.5 body (`supplier_ids` with exactly two unique suppliers, and `items`) is still
  accepted.
- Returns `202` (or `200` on an idempotent replay) with a `BasketSplitJob` resource (`queued`
  status).
- Returns `422` when fewer than 2 or more than 10 suppliers are provided, items exceed 50, or mixed currencies cannot be reconciled.
- Advisory only: strictly creates no purchase orders, payments, or supplier communications.

### `GET /baskets/{id}`

- Requires bearer auth.
- Polls the status and result of a basket optimisation job.
- Returns `200` with `BasketSplitJob`. When `completed`, includes `result`:
  - `allocation`: product lines mapped to assigned supplier.
  - `total_landed_cost`: minimum landed cost total amount and currency.
  - `single_supplier_baselines`: cost comparisons versus allocating entirely to one supplier.
  - `applied_constraints` and `violated_constraints`: evaluation of hard commercial rules.
  - `confidence`: calibrated solver confidence (`high`, `medium`, `low`).
  - `risk_notes`: advisory risk notices.
- Returns `404` when the job does not exist in the caller's tenant.

### `GET /suppliers/{supplier_id}/commercial-terms`

- Requires bearer auth (all active tenant members).
- Returns `200` with `items` of `SupplierCommercialTerm` ordered by `effective_from desc`.
- Returns `404` if the supplier does not exist in the caller's tenant.

### `POST /suppliers/{supplier_id}/commercial-terms`

- Requires bearer auth (owner or buyer role; other roles return `403`).
- Accepts `Idempotency-Key`.
- Creates a new versioned commercial term for a supplier.
- Request fields:
  - `effective_from`: RFC 3339 timestamp.
  - `effective_to`: optional RFC 3339 timestamp.
  - `minimum_order_value`: optional `{amount, currency}`.
  - `delivery_fee`: optional `{amount, currency}`.
  - `free_delivery_threshold`: optional `{amount, currency}`.
  - `quantity_tiers`: optional array of `{workspace_product_id (optional), min_quantity, unit_price: {amount, currency}}`.
- Returns `201` (or `200` on an idempotent replay) with created `SupplierCommercialTerm`.
- Returns `422` on invalid money pairings or invalid date bounds.

### `GET /suppliers/{supplier_id}/scorecard`

- Requires bearer auth (all active tenant members).
- Query parameter: optional `window_months` (integer, 1-24, default 6).
- Returns `200` with `SupplierScorecard`:
  - `supplier_id`: the supplier evaluated.
  - `window_start` & `window_end`: date range evaluated.
  - `metrics`: performance metrics (`fulfilment_rate`, `quality_score`, `price_competitiveness`, `spend_exposure`, `freshness_score`, `savings_contribution`). Fulfilment is scored from delivery receipts: each order that is due, or fully received by receipts dated on or before the window end, earns the average, over its lines, of each line's share received by its expected date (a late receipt counts as not received, a receipt dated after the window end not yet); an order with no receipts falls back to outcomes recorded on its lines, and a purchase recorded without an order keeps its recorded outcome (ADR-029, amended by PPS-251). Quality uses the same scored set as its sample, and counts a quality issue against the supplier of the order placed from its request (none when orders from several suppliers were, or none was; PPS-277); `savings_contribution` counts verified savings only.
  - `risk_score`: deterministic risk evaluation (`total`, `rule_version`, sub-score breakdown).
  - `source_counts`: counts of the sources analysed, including `purchase_order` (orders considered for delivery scoring) and `delivery_receipt_line`.
  - `confidence`: confidence rating (`high`, `medium`, `low`).
  - `insufficient_evidence`: boolean flag indicating whether transaction history was sparse.
  - `computed_at` and `rule_version`.
- Audits `supplier_iq.scorecard.viewed`.
- Returns `404` if supplier is not found in caller's tenant.

### `GET /alerts` (Extended with Anomaly v1)

- Requires bearer auth.
- Query parameter: optional `kind` filter.
- Returns `200` with live-computed commercial signals and anomalies:
  - Extended anomaly kinds: `price_spike`, `likely_duplicate_quotation_line`, `decimal_or_quantity_anomaly`, `delivery_cost_anomaly`, and `supplier_quality_trend_change`.
  - Additional fields: `confidence` (`high`, `medium`, `low`), `valid_until`, `evidence`, and action routing (`inspect_scorecard`, `review_quotation`, `view_delivery_issues`).
- Dismissal persists via deterministic fingerprints without storing ephemeral alert condition rows.

---

## Delivered Reporting and Hardening API (chunk R2.5, `012-reporting-hardening`)

Contract: `specs/012-reporting-hardening/contracts/reporting-hardening.openapi.yaml`. Adds
scheduled reports, the Reports center artifact list, per-member weekly digest subscriptions, and
extends `POST /exports`/`GET /exports/{id}`/`GET /exports/{id}/download` (documented above) and
`PATCH /tenant` (reporting timezone). Every mutation endpoint in this section is rate-limited
(429, `rate_limit.exceeded`, keyed by tenant + membership claims — FR-020); schedule and digest
mutation endpoints additionally enforce an independent per-member cap on *active* rows
(422, `report_schedule_cap_exceeded` / `digest_subscription_cap_exceeded`, `details: {cap,
actual}`) so the count of standing recurring jobs cannot grow unbounded regardless of creation
rate. Cross-tenant and unauthorised-branch references resolve `404`, never `403` (FR-019).

### `GET /reports/schedules` · `POST /reports/schedules`

- Requires bearer auth. List: any tenant member (team visibility by design — see
  `docs/quality/r2.5-security-review-record.md` §1); cursor-paginated, newest first.
- Create: owner or buyer role; accepts `Idempotency-Key` but does not use it. One schedule per
  member per kind/format/filters combination — a duplicate create is refused `409` with the
  filters digest named in the response, not silently accepted as a second schedule. A named `branch_id` the
  caller cannot see resolves `404`.
- Request fields: `kind`, `format`, `filters` (`{supplier_id?, branch_id?}` — the period is
  **not** stored; scheduled windows derive at run time from `weekday` and the workspace's
  `reporting_timezone`), `weekday` (0 = Monday), optional `locale` (defaults to the requester's
  preferred locale, then the workspace default).
- Returns `201` with a `ReportSchedule`; `next_run_at` is derivable immediately from `weekday`.

Request:

```json
{
  "kind": "savings_ledger",
  "format": "xlsx",
  "filters": { "branch_id": null, "supplier_id": null },
  "weekday": 0,
  "locale": "en"
}
```

Response (`ReportSchedule`):

```json
{
  "id": "00000000-0000-4000-8000-000000000200",
  "kind": "savings_ledger",
  "format": "xlsx",
  "filters": { "supplier_id": null, "branch_id": null },
  "weekday": 0,
  "status": "active",
  "next_run_at": "2026-08-24T00:00:00Z",
  "last_run_at": null,
  "rule_version": "",
  "locale": "en",
  "created_at": "2026-08-21T09:00:00Z",
  "updated_at": "2026-08-21T09:00:00Z"
}
```

### `GET /reports/schedules/{schedule_id}`

- Requires bearer auth; any tenant member.
- Returns `200` with the `ReportSchedule`; `404` for a cross-tenant or nonexistent id.

### `PATCH /reports/schedules/{schedule_id}` · `DELETE /reports/schedules/{schedule_id}`

- Owner or buyer role — any owner/buyer in the tenant, not only the schedule's own creator (team
  visibility/control by design). Accepts `Idempotency-Key` but does not use it.
- `PATCH`: `format`, `filters`, `weekday`, `locale`, and `status` (`active`/`paused`) are
  editable. Pausing keeps the schedule's position but the scheduler skips it; resuming
  recomputes `next_run_at` from `weekday`. The schedule survives its creator's own deactivation —
  deactivating a member never deletes or pauses their schedules.
- `DELETE`: hard delete of the configuration only. Generated artifacts survive via their
  immutable `schedule_snapshot` on `export_job` — deleting a schedule never deletes its history.
- Returns `200` (`PATCH`, `ReportSchedule`) or `204` (`DELETE`); `404` for a cross-tenant or
  nonexistent id.

### `GET /reports/artifacts`

- Requires bearer auth. Cursor list over `export_job` rows for the workspace, newest first —
  this is the Reports center's single "Artifacts" surface, covering both on-demand exports and
  scheduled runs in one feed. Optional `kind` and `status` (`queued`/`running`/`completed`/
  `failed`/`expired`) query filters narrow the list.
- Each item carries the immutable filters snapshot, period, locale, status, row count, rule
  version, source `schedule_id` where applicable, timestamps, `expires_at`, and `download_url`
  while the artifact is still downloadable (null once purged).
- Branch-scoped roles see only artifacts whose branch filter includes a branch they can see;
  artifacts with no branch filter are visible to every member.

### `GET /digests/subscriptions` · `POST /digests/subscriptions`

- Requires bearer auth. List: per-member — a non-owner sees only their own subscriptions; owners
  additionally see every subscription in the tenant for visibility only, never to modify them
  (matches the RLS shape in `docs/quality/r2.5-security-review-record.md` §1).
- Create: the caller always subscribes themselves — there is no "create on behalf of another
  member" path. One active weekly digest per filters combination (duplicate create refused
  `409`). New memberships are auto-provisioned with one active in-app subscription
  (`digests.subscription_provisioned`) on accept; this endpoint exists for re-subscribing after
  deletion or for an additional branch-filtered subscription.
- Request fields: `filters` (`{branch_id?}`), `locale`, `channel` (`in_app` or `email`).
- Returns `201` (or `200` on an idempotent replay) with a `DigestSubscription`.

Response (`DigestSubscription`):

```json
{
  "id": "00000000-0000-4000-8000-000000000300",
  "kind": "weekly_digest",
  "filters": { "branch_id": null },
  "channel": "in_app",
  "status": "active",
  "locale": "en",
  "next_run_at": "2026-08-24T00:00:00Z",
  "last_delivery_at": null,
  "last_delivery_status": null,
  "email_configured": false,
  "created_at": "2026-08-21T09:00:00Z",
  "updated_at": "2026-08-21T09:00:00Z"
}
```

`email_configured` is workspace-level (from `SMTP_HOST`/`SMTP_USER`/`SMTP_PASSWORD` settings),
not per-subscription — it explains why a `channel: email` subscription's delivery status may read
`email_unconfigured` rather than `succeeded`/`failed`.

### `PATCH /digests/subscriptions/{subscription_id}` · `DELETE /digests/subscriptions/{subscription_id}`

- The owning member only — unlike schedules, an owner cannot modify another member's digest
  subscription (visibility is shared; control is not). Another member's subscription, including
  for owners, returns `404` (`details.resource = "digest_subscription"`).
- `PATCH` fields: `filters`, `locale`, `channel`, `status`. Returns `200` with the updated
  `DigestSubscription`.
- `DELETE` returns `204`.

### `GET /digests/latest`

- Requires bearer auth. The caller's latest in-app weekly digest, rendered from their active
  subscription (or the workspace default when none exists) for the last complete week in the
  workspace's reporting timezone.
- Sections are in a fixed order (FR-009) with verified savings first (hero position):
  `verified_savings`, `pending_verifications`, `pending_approvals`, `anomalies`,
  `expiring_validity`. Every item carries a `deep_link` into the acting surface, and a `money`
  object (amount + explicit currency, never a bare number) where a monetary value applies.
- Advisory only (FR-017) — nothing returned here can act on a purchase, approval, order, payment,
  or supplier message; every action still requires the human to follow the deep link and act
  through the real surface.

### `PATCH /tenant` — `reporting_timezone` extension

- Owner only (existing `PATCH /tenant` surface from the foundation contract; region and tax model
  remain immutable, currency is editable — see `PATCH /tenant` above). New field: `reporting_timezone`, an IANA timezone name
  (default `UTC`) — every scheduled-report window, digest window, and next-run computation for
  the workspace derives from it. The change takes effect for future scheduled runs; windows
  already derived are not recomputed retroactively.

---

## Delivered Automated Ingestion API (chunk R3.0, `013-automated-ingestion`)

Contract: `specs/013-automated-ingestion/contracts/automated-ingestion.openapi.yaml`. Delivers automated
quotation ingestion via inbound email forwarding, external mail delivery webhook, mobile and desktop
document capture, and supplier catalogue spreadsheet imports. Mutation endpoints enforce dedicated
rate limits (`rate_limit_ingestion_config_mutation`, `rate_limit_capture_upload`,
`rate_limit_catalogue_import`, and `rate_limit_inbound_email_webhook`).

Role-based access control is evaluated individually per endpoint:
- Tenant email configuration mutations (`PUT /tenants/email-config`, `POST /tenants/email-config/enable`,
  `POST /tenants/email-config/disable`): strictly **owner-only** (`require_role(owner)`).
- Document capture (`POST /capture`) and catalogue import (`POST /suppliers/{supplier_id}/catalogue-import`):
  **owner or buyer** (`require_role(owner, buyer)`).
- Email log inspection (`GET /ingestion/emails`), catalogue import history (`GET /suppliers/{supplier_id}/catalogue-imports`),
  tenant email configuration retrieval (`GET /tenants/email-config`), and dashboard statistics
  (`GET /ingestion/stats`): accessible to **any authenticated tenant member**.
- Inbound email webhook (`POST /webhooks/inbound-email`): public, **no Bearer auth**; authenticated
  exclusively via cryptographic provider signature verification.

### `GET /tenants/email-config` · `PUT /tenants/email-config`

- `GET`: requires bearer auth; accessible to any authenticated member in the tenant. Returns the
  workspace's inbound email forwarding configuration. The configuration is upserted on first write;
  before any write occurs, `GET` returns `404` (`{"resource": "tenant_email_config"}`).
- `PUT`: owner only (`403` for non-owners); rate limited (`rate_limit_ingestion_config_mutation`,
  default 30/minute). Upserts the tenant configuration on first call or updates existing settings.
- Request fields (`TenantEmailConfigUpdate`):
  - `enabled` (optional boolean): toggles inbound email ingestion for the workspace.
  - `domain_allowlist` (optional list of string domain names, e.g. `["supplier.com"]`): restrict
    inbound email processing to messages originating from explicitly approved sender domains.
    Inbound messages from unlisted domains are accepted at the webhook and discarded without queuing
    an ingestion job.
  - `daily_limit` (optional integer between 1 and 10,000, default 100): maximum count of inbound
    emails processed per calendar day to protect against runaway volume or abuse.
  - `spf_dkim_required` (optional boolean, default false): stored and returned only. Nothing in the
    ingestion path reads it today, so inbound emails are **not** checked against SPF or DKIM whatever
    its value.
- Server-derived forwarding address: `forwarding_address` is **never client-supplied**; it is
  deterministically derived server-side from `{tenant.slug}@{INGESTION_EMAIL_DOMAIN}` (e.g.
  `acme-catering@ingest.procurepilot.local`) and is immutable.
- `PUT` records an audit event (`ingestion.email_config_updated`).
- Returns `200` with `TenantEmailConfig`:

```json
{
  "id": "00000000-0000-4000-8000-000000000101",
  "forwarding_address": "acme-catering@ingest.procurepilot.local",
  "enabled": true,
  "domain_allowlist": ["acmefood.com", "beverageco.net"],
  "daily_limit": 100,
  "daily_count": 12,
  "daily_count_date": "2026-09-17",
  "spf_dkim_required": false,
  "created_at": "2026-09-17T08:00:00Z",
  "updated_at": "2026-09-17T09:30:00Z"
}
```

### `POST /tenants/email-config/enable` · `POST /tenants/email-config/disable`

- Owner only (`403` for non-owners); rate limited (`rate_limit_ingestion_config_mutation`, default 30/minute).
- Quick state mutation endpoints that toggle the `enabled` boolean flag without supplying a full body payload.
  If no configuration row exists yet, one is created with default settings.
- Auditing: records `ingestion.email_config_enabled` or `ingestion.email_config_disabled`.
- Returns `200` with the updated `TenantEmailConfig`.

### `POST /webhooks/inbound-email`

- Public endpoint called by external email delivery services (Mailgun, SES, or local stub); **no Bearer auth**.
- Rate limited via provider limiter (`rate_limit_inbound_email_webhook`, default 60/minute).
- Authentication via cryptographic signature verification:
  - Mailgun mode (`INGESTION_EMAIL_PROVIDER="mailgun"`): form submission (URL-encoded, or multipart when the email
    has attachments) containing `timestamp`, `token`, and `signature` verified using HMAC-SHA256 against
    `MAILGUN_SIGNING_KEY`. A standard (parsed) Mailgun route sends no `body-mime`, so the webhook rebuilds the message from the parsed fields: headers from `message-headers`
    (except `Content-Type`, `MIME-Version` and `Content-Transfer-Encoding`, which the rebuilt message sets
    itself), the body from `body-plain` and `body-html`, and attachments from `attachment-1` …
    `attachment-N` (`attachment-count`). The recipient address comes from `recipient`. The Mailgun route must
    therefore forward parsed fields: a destination ending in `mime` or `raw-mime` sends only `body-mime`, which
    this endpoint does not read.
  - Stub and SES modes (`INGESTION_EMAIL_PROVIDER="stub"` or `"ses"`): constant-time verification of the
    `X-Ingestion-Webhook-Secret` request header against `INGESTION_WEBHOOK_SHARED_SECRET`. Expects a JSON
    payload containing `recipient` and `raw_email_base64`. (Note: SES mode uses interim shared-secret
    verification pending a dedicated AWS SNS certificate-chain validation spike).
  - Unauthenticated requests (invalid or missing signature/secret) return `401` (`AuthenticationError`).
  - Malformed payloads (missing recipient/body or invalid base64 encoding) return `422` (`UnprocessableEntityError`).
- Always returns `202 Accepted` for processed deliveries (R10 anti-enumeration guarantee):
  - In accordance with requirement R10, the webhook always returns `202` for **every** delivery outcome once
    signature verification passes, specifically including:
    - Unknown forwarding address (recipient address does not match any tenant).
    - Disabled tenant ingestion (`enabled: false`).
    - Sender domain not present in the tenant's `domain_allowlist`.
    - Tenant daily ingestion quota exceeded (`daily_count >= daily_limit`).
    - Raw email size exceeds maximum allowable payload (`INGESTION_MAX_EMAIL_BYTES`, default 50 MB).
    - Success (valid email accepted, raw email uploaded to Supabase `ingestion-raw` bucket, and pending
      `ingestion_jobs` row inserted with `job_type='email_ingest'`).
  - Rationale: External HTTP response codes must never leak whether a recipient email address exists on
    ProcurePilot or whether a tenant's email ingestion is currently enabled or disabled. Returning `404`,
    `403`, or `429` would allow external attackers to probe and enumerate valid workspace addresses. Furthermore,
    returning a 4xx error to an external mail provider would trigger repeated delivery retries for permanently
    refused messages; returning `202` acknowledges delivery termination from the provider's perspective.
  - The five refusals above are dropped at the webhook: they write no `ingestion_jobs` row, no
    `ingestion_email_log` row and no audit event, so the buyer never sees them in the Email Ingestion Log.
    Only an oversized email and an unknown address leave a line in the server log. The size check runs
    before the recipient is looked up; the others run in the order listed.
  - Rejections that happen later, in the email ingestion worker (an email with no plain-text body and no attachments, which includes an
    HTML-only email,
    an attachment over `INGESTION_MAX_ATTACHMENT_BYTES`, an attachment whose content does not match its
    declared type, or attachments totalling more than `INGESTION_MAX_EMAIL_BYTES`), do write an
    `ingestion_email_log` row with `status = 'rejected'` and an `email_rejected` audit event. An email the
    worker cannot parse (no `Message-ID` or no `From` address) is rejected without a log row or audit event,
    and a repeat delivery of a `Message-ID` already logged for the workspace leaves that row as it is (only
    an `email_duplicate` audit event is written; a `failed` row is retried in place).

### `POST /webhooks/mailgun/events`

- PPS-242. Public endpoint called by a domain-level Mailgun webhook for RFQ emails; **no Bearer auth**.
- Rate limited (`RATE_LIMIT_MAIL_EVENTS_WEBHOOK`, default 300/minute).
- Request: Mailgun's JSON event body, `signature` (`timestamp`, `token`, `signature`) and `event-data`.
  The signature is verified with HMAC-SHA256 against `MAILGUN_SIGNING_KEY`, and the timestamp must be within
  `MAILGUN_MAX_TIMESTAMP_SKEW_SECONDS` (default 900) of now.
- Records two events against an RFQ recipient: `delivered`, and a permanent `failed` (recorded as `bounced`,
  with the provider's description as the reason, at most 500 characters). Each RFQ email carries its recipient's id
  as the Mailgun variable `rfq_recipient_id`; the event is stored with the email's `Message-ID` and counts only
  while it is the recipient's current email. Opens, temporary failures and every other event, and mail that is
  not an RFQ email, are acknowledged and dropped. A repeated event (same Mailgun event id) is stored once.
- A recorded bounce on a `responded` RFQ in a workspace with an enabled guardrail queues a `guardrail_eval`
  job, since the bounce may be what the guardrail was waiting for (PPS-244).
- Returns `200` with `{"status": "recorded"}`, or `{"status": "ignored"}` for an event it does not record or
  one naming no RFQ recipient. Mailgun retries until it gets a `200`, so a valid event that is not ours is acknowledged.
- Returns `401` (`AuthenticationError`) for a missing or invalid signature, a stale timestamp, or no
  `MAILGUN_SIGNING_KEY` configured, and `422` (`invalid_json`) for a body that is not a JSON object.

### `POST /capture`

- Owner or buyer role (`require_role(owner, buyer)`). Rate limited (`rate_limit_capture_upload`, default 30/minute).
- Accepts `multipart/form-data`:
  - `file`: binary file (required, non-empty).
  - `supplier_id`: optional UUID string attributing the quotation to a known supplier.
  - `notes`: optional free-text string (e.g. buyer context or mobile photo notes).
- Server-side MIME type sniffing via `python-magic`: The server inspects file magic bytes directly rather than
  trusting the client's declared `Content-Type` header. Permitted MIME types are `application/pdf`,
  `image/jpeg`, `image/png`, and `image/heic`. Unsupported media types return `415` (`UnsupportedMediaTypeError`,
  `details: {detected_mime}`).
- Size limit: Maximum 10 MB (`CAPTURE_MAX_BYTES`, 10,485,760 bytes). Payloads exceeding this limit return `422`
  (`UnprocessableEntityError`, `reason: file_too_large`).
- Supplier validation: If `supplier_id` is supplied, validates that the supplier exists within the caller's tenant;
  returns `404` (`NotFoundError`) if nonexistent or cross-tenant.
- Synchronous upload pipeline: Unlike inbound email, capture uploads have file bytes immediately available. The
  service uploads the document to Supabase storage (`quotation-documents` bucket), creates a `document`
  (`source_channel: 'capture'`, `status: 'uploaded'`), creates a `quotation` (`source: 'capture'`, `status: 'pending'`),
  creates an `extraction_job` (`status: 'queued'`), and dispatches extraction synchronously within the request.
  Notes are recorded on the `capture_uploaded` audit event (since `quotation` has no dedicated free-text notes column).
- Returns `202 Accepted` (`status.HTTP_202_ACCEPTED`):

```json
{
  "quotation_id": "00000000-0000-4000-8000-000000000200",
  "status": "pending"
}
```

### `POST /suppliers/{supplier_id}/catalogue-import`

- Owner or buyer role (`require_role(owner, buyer)`), matching the `catalogue_imports_owner_buyer_insert` RLS policy.
- Path parameter: `supplier_id` (UUID). Validates supplier existence within caller's tenant; returns `404` (`NotFoundError`)
  for unknown or cross-tenant supplier IDs.
- Accepts `multipart/form-data`:
  - `file`: binary spreadsheet file (required). Only `.csv` and `.xlsx` file extensions are supported.
- Rate limited via mutation limiter (`rate_limit_catalogue_import`, default 10/minute).
- Validation and limits:
  - File size capped at 25 MB (`CATALOGUE_IMPORT_MAX_BYTES`, 26,214,400 bytes). Larger files return `422`
    (`UnprocessableEntityError`, `reason: file_too_large`).
  - Unsupported file extensions return `422` (`unsupported_file_format`).
  - Structural errors (unparseable file, missing required columns such as `product_name` or `unit_price_amount`)
    raise `422` (`UnprocessableEntityError`) and record a failed `catalogue_imports` entry.
- Synchronous execution (no async polling):
  - Catalogue import runs completely synchronously within the HTTP request. There is no async job ID to poll;
    the response body IS the completed import summary.
  - The service stores the spreadsheet in `quotation-documents` storage, synthesizes one `quotation` record with
    `status: 'reviewed'` and `source: 'catalogue_import'` (the importing buyer or owner acts as the human reviewer
    vouching for the bulk price list), inserts a `quotation_line` for every valid row, and immediately invokes the
    matching pipeline (`MatchingService.quotation_matches()`) using the caller's bearer credentials.
  - Persists an audit record to `catalogue_imports` with status `completed` (or `failed` if zero rows could be imported).
- Returns `201 Created` (`status.HTTP_201_CREATED`):

```json
{
  "id": "00000000-0000-4000-8000-000000000300",
  "supplier_id": "00000000-0000-4000-8000-000000000050",
  "status": "completed",
  "total_rows": 120,
  "imported_rows": 118,
  "skipped_rows": 0,
  "error_rows": 2,
  "error_details": [
    { "row": 42, "column": "currency", "error": "unsupported_currency" }
  ]
}
```

### `GET /ingestion/emails`

- Requires bearer auth. Accessible to any authenticated member of the tenant.
- Lists inbound email processing logs for the workspace, ordered newest first (`order by received_at desc, id desc`).
- Query parameters:
  - `cursor`: optional base64-encoded integer offset string.
  - `limit`: optional integer, capped at 100 and defaulting to 50.
  - `status`: optional filter by `IngestionEmailStatus` (`received`, `processing`, `completed`, `failed`, `duplicate`, `rejected`).
  - `from_domain`: optional string for exact matching against sender domain.
  - `date_from`: optional ISO 8601 datetime or `YYYY-MM-DD` date string (bare dates widened to `00:00:00` UTC).
  - `date_to`: optional ISO 8601 datetime or `YYYY-MM-DD` date string (bare dates widened to `23:59:59` UTC).
- Pagination: Follows the workspace cursor-pagination convention (`_encode_cursor`/`_decode_cursor` pattern,
  matching `digests` and `reports/schedules`).
- Returns `200` with `items` containing `IngestionEmailLog` resources and nullable `next_cursor`:

```json
{
  "items": [
    {
      "id": "00000000-0000-4000-8000-000000000401",
      "message_id": "<202609170830.abc123@supplier.com>",
      "from_address": "orders@supplier.com",
      "from_domain": "supplier.com",
      "subject": "Quote #9872 - Fresh Produce",
      "received_at": "2026-09-17T08:30:00Z",
      "processed_at": "2026-09-17T08:30:05Z",
      "status": "completed",
      "error_message": null,
      "attachment_count": 1,
      "quotation_id": "00000000-0000-4000-8000-000000000201",
      "supplier_id": "00000000-0000-4000-8000-000000000050",
      "match_method": "domain",
      "created_at": "2026-09-17T08:30:00Z"
    }
  ],
  "next_cursor": null
}
```

### `GET /suppliers/{supplier_id}/catalogue-imports`

- Requires bearer auth. Accessible to any authenticated member of the tenant.
- Path parameter: `supplier_id` (UUID). Validates supplier existence within caller's tenant; returns `404`
  (`NotFoundError`) if supplier does not belong to the caller's tenant.
- Query parameters: optional `cursor`, optional `limit` capped at 100 and defaulting to 50.
- Ordering: Newest first (`order by created_at desc, id desc`).
- Pagination: Cursor-paginated; returns `200` with `items` containing `CatalogueImportSummary` resources and
  nullable `next_cursor`:

```json
{
  "items": [
    {
      "id": "00000000-0000-4000-8000-000000000300",
      "supplier_id": "00000000-0000-4000-8000-000000000050",
      "file_name": "q3_price_list.xlsx",
      "file_path": "tenants/00000000-0000-4000-8000-000000000001/quotations/00000000-0000-4000-8000-000000000202/q3_price_list.xlsx",
      "file_size_bytes": 1048576,
      "file_format": "xlsx",
      "status": "completed",
      "total_rows": 120,
      "imported_rows": 118,
      "skipped_rows": 0,
      "error_rows": 2,
      "error_details": [
        { "row": 42, "column": "currency", "error": "unsupported_currency" }
      ],
      "column_mapping": {
        "product_name": "Item Description",
        "unit_price_amount": "Price",
        "unit_price_currency": "Curr"
      },
      "created_at": "2026-09-17T09:00:00Z",
      "completed_at": "2026-09-17T09:00:04Z",
      "created_by": "00000000-0000-4000-8000-000000000010"
    }
  ],
  "next_cursor": null
}
```

### `GET /ingestion/stats`

- Requires bearer auth. Accessible to any authenticated member of the tenant.
- Single aggregate metrics object; no pagination.
- Timezone semantics: Calendar windows for `emails_received_today`, `emails_received_week`, and `emails_received_month`
  are derived dynamically in the workspace's configured `reporting_timezone` (from `tenant.reporting_timezone`,
  defaulting to `UTC`; week window begins Monday 00:00).
- Calculated metrics:
  - `emails_received_today`: count of inbound email log rows received since local midnight today.
  - `emails_received_week`: count of inbound email log rows received since Monday 00:00 of the current week.
  - `emails_received_month`: count of inbound email log rows received since the 1st of the current month.
  - `capture_uploads_total`: all-time count of quotations created via mobile/desktop capture (`source = 'capture'`).
  - `catalogue_imports_total`: all-time count of catalogue imports recorded for the tenant.
  - `supplier_match_rate`: float ratio (0.0 to 1.0) of completed email logs with an attributed supplier (`supplier_id is not null`)
    over all completed email logs (`status = 'completed'`). Unprocessed, failed, or rejected emails are excluded from
    the denominator; returns 0.0 when no completed emails exist.
  - `extraction_success_rate`: float ratio (0.0 to 1.0) of succeeded extraction jobs (`status = 'succeeded'`) over all
    terminal extraction jobs (`status not in ('queued', 'running')`) strictly for automated-ingestion quotations
    (`source in ('email', 'capture')`). Excludes non-ingestion manual uploads and in-flight jobs; returns 0.0 when no
    terminal ingestion extraction jobs exist.
  - `active_quotation_count`: quotations not archived.
  - `integration_sourced_quotation_count` and `integration_sourced_share`: of those, the ones whose
    document did not come from a manual upload (`source_channel <> 'upload'`), as a count and a
    share (0.0 to 1.0).
  - `purchase_history_days`: days between the workspace's earliest and latest purchase order date;
    `g3_history_ready` is true at 180 days or more.
  - `active_refresh_schedule_count`, `linked_refresh_schedule_count` (active schedules with a
    source import), and `refresh_pilot_ready` (at least one linked schedule).
- Returns `200` with `IngestionStats`:

```json
{
  "emails_received_today": 12,
  "emails_received_week": 45,
  "emails_received_month": 180,
  "capture_uploads_total": 34,
  "catalogue_imports_total": 8,
  "supplier_match_rate": 0.88,
  "extraction_success_rate": 0.95,
  "active_quotation_count": 60,
  "integration_sourced_quotation_count": 42,
  "integration_sourced_share": 0.7,
  "purchase_history_days": 95,
  "g3_history_ready": false,
  "active_refresh_schedule_count": 3,
  "linked_refresh_schedule_count": 1,
  "refresh_pilot_ready": true
}
```

### `GET /catalogue-refresh-reviews`

- Requires bearer auth; any member.
- Lists supplier catalogue refreshes held for review before they change offers.
- Query parameters: optional `status` (`pending_review` default, `processing`, `approved`,
  `rejected`; another value returns `422`), optional `cursor`, optional `limit` from 1 to 100
  defaulting to 50.
- Returns `200` with `items` of `CatalogueRefreshReview` (`id`, `refresh_schedule_id`,
  `source_import_id`, `supplier_id`, `status`, `normalized_rows`, `errors`, `row_count`,
  `error_count`, `created_at`, optional `reviewed_at`, optional `reviewed_by`,
  `source_file_name`, `source_file_format` of `csv` or `xlsx`) and nullable `next_cursor`.

### `GET /catalogue-refresh-reviews/{review_id}`

- Requires bearer auth; any member.
- Returns `200` with the `CatalogueRefreshReview`; `404` when it is not in the caller's workspace.

### `POST /catalogue-refresh-reviews/{review_id}/approve`

- Requires bearer auth and owner or buyer role; rate limited.
- Imports the reviewed rows as a supplier catalogue import, re-activates the refresh schedule on
  that import, and records `catalogue_refresh_review_approved`.
- Returns `201` with `review_id`, `status: "approved"`, `catalogue_import_id`, `supplier_id`,
  `imported_rows`, and `error_rows`.
- Returns `404` for an unknown review; `409` with `details.reason` of
  `catalogue_refresh_review_not_pending` (with `details.status`) or
  `catalogue_refresh_import_failed` (nothing imported; the review returns to `pending_review`);
  `422` with `catalogue_refresh_has_no_rows` or `invalid_preview_row` (with `details.row`).

### `POST /catalogue-refresh-reviews/{review_id}/reject`

- Requires bearer auth and owner or buyer role; rate limited.
- Marks the review `rejected` without importing anything and records
  `catalogue_refresh_review_rejected`.
- Returns `200` with `review_id` and `status: "rejected"`; `404` for an unknown review; `409`
  `catalogue_refresh_review_not_pending` when it is not pending.

---

## Delivered Accounting Integration API (chunk R3.1, `014-accounting-integration`)

Contract: `specs/014-accounting-integration/contracts/accounting-integration.openapi.yaml`. Delivers external
accounting system integration (QuickBooks Online in R3.1) providing automated supplier bill ingestion,
case-insensitive supplier-to-vendor link persistence, automatic purchase-to-bill matching, and 3-way reconciliation
discrepancy derivation and resolution. The integration is strictly read-only against the connected accounting
provider (FR-013) — no endpoint or background worker in this module ever writes, creates, modifies, or voids any
entity within the external accounting software.

Role-based access control is evaluated individually per endpoint:
- Connection initiation and disconnect mutations (`POST /accounting/connect`, `POST /accounting/disconnect`):
  strictly **owner-only** (`require_role(owner)`).
- Manual sync trigger (`POST /accounting/sync`) and discrepancy resolution (`POST /accounting/discrepancies/{discrepancy_id}/resolve`):
  **owner or buyer** (`require_role(owner, buyer)`).
- Connection status inspection (`GET /accounting/connection`), synced bills list (`GET /accounting/bills`),
  and reconciliation discrepancies inspection (`GET /accounting/discrepancies`): accessible to **any authenticated tenant member**.
- OAuth callback redirect (`GET /accounting/connect/callback`): public redirect endpoint, **no Bearer auth**;
  verifies state signature and freshness, then redirects to the web app. Completion is now done by the signed-in owner from the app.
- Connection completion (`POST /accounting/connect/complete`): authenticated owner-only mutation that completes the connection.

### `POST /accounting/connect`

- Owner only (`require_role(owner)`); non-owners receive `403` (`ForbiddenError`).
- Initiation check: Checks if an active or non-disconnected connection already exists for the caller's workspace.
  If a connection row with `status <> 'disconnected'` exists, refuses with `409 Conflict`
  (`details: {resource: "accounting_connection", reason: "connection_already_exists"}`).
- CSRF state token generation: Constructs an HMAC-SHA256 signed `state` token (`_generate_state()`) containing
  the caller's `tenant_id`, `membership_id`, `user_id`, `email`, `role`, current timestamp `iat`, and a 16-byte
  cryptographic `nonce`.
- Provider authorization URL: Invokes `AccountingConnector.build_authorization_url(state)` to construct the Intuit
  OAuth 2.0 consent URL requesting the `com.intuit.quickbooks.accounting` scope.
- Returns `200 OK` with `StartConnectionResponse`:

```json
{
  "authorization_url": "https://appcenter.intuit.com/connect/oauth2?client_id=...&response_type=code&scope=com.intuit.quickbooks.accounting&redirect_uri=...&state=..."
}
```

### `GET /accounting/connect/callback`

- Public endpoint called by browser redirection from the QuickBooks OAuth consent screen; **no Bearer auth**.
- Query parameters:
  - `state` (optional string): signed CSRF state token generated by `POST /accounting/connect`. A
    missing or invalid state redirects to the failure URL with `error=authorization_failed`.
  - `code` (optional string): OAuth authorization code issued by Intuit.
  - `realmId` (aliased in Python as `realm_id`, optional string): QuickBooks company/realm identifier.
  - `error` (optional string): error code returned if the user declined consent or authorization failed (e.g. `access_denied`).
- State verification: Validates signature using constant-time comparison against the application signing secret
  (`_get_signing_secret()`) and verifies token freshness (`max_age_seconds=600`).
- Redirect behavior: Always returns `302 Found` (`RedirectResponse`) to the web frontend at `/accounting`:
  - On success: `{web_base_url}/accounting?accounting_code={code}&accounting_state={state}[&realm_id={realmId}]`
  - On failure or user decline: `{web_base_url}/accounting?accounting_connected=failed&error={error_code}`
    (the provider's `error`, or `authorization_failed` when `code` or `state` is missing or invalid)
- Completion is now done by the signed-in owner from the app via `POST /accounting/connect/complete`.

### `POST /accounting/connect/complete`

- Owner only (`require_role(owner)`); non-owners receive `403` (`ForbiddenError`). Requires Bearer auth.
- Request body: `{ "code": str, "state": str, "realm_id": str | None }` (`CompleteConnectionRequest`).
- State verification: Validates state signature and freshness (`max_age_seconds=600`). Requires that the state's
  `tenant_id` and `membership_id` match the authenticated caller; on mismatch, raises `404 Not Found`
  (`details: {resource: "oauth_state"}`).
- Active connection check: Verifies no active connection already exists (raises `409 Conflict`,
  `details.reason = "connection_already_exists"`, if present).
- Other refusals return `422` with `details.reason`: `invalid_state` (bad signature or expired),
  `provider_mismatch`, `missing_realm_id`, `authorization_failed` (code exchange failed), or
  `company_info_failed`.
- Token exchange and connection creation: Exchanges authorization code for OAuth access and refresh tokens
  (`connector.exchange_code_for_tokens()`), retrieves company metadata (`connector.company_info()`) to extract `display_name`,
  and inserts an `accounting_connection` row with `status = 'active'`, `provider = 'quickbooks'`, `realm_id`, and initial credentials.
- Auditing: Records `accounting.connection_created` with the caller's bearer token.
- Returns `201 Created` with `AccountingConnection`.

### `GET /accounting/connection`

- Requires bearer auth. Accessible to **any authenticated tenant member**.
- Retrieves the active or most recently recorded accounting connection for the caller's workspace.
- Returns `200 OK` with `AccountingConnection`.
- If no connection has ever been established for the tenant, returns `404 Not Found` (`details: {resource: "accounting_connection"}`).
  When a prior connection has been disconnected, `GET` continues to return `200 OK` with `status: "disconnected"` and populated
  `disconnected_at` rather than 404, allowing users to inspect connection status and audit history.
- Response example:

```json
{
  "id": "00000000-0000-4000-8000-000000000501",
  "provider": "quickbooks",
  "display_name": "Acme Catering Services LLC",
  "status": "active",
  "connected_at": "2026-09-18T09:00:00Z",
  "last_synced_at": "2026-09-18T10:30:00Z",
  "disconnected_at": null
}
```

### `POST /accounting/disconnect`

- Owner only (`require_role(owner)`); non-owners receive `403` (`ForbiddenError`).
- Preserves historical synced data: Selects the active connection using `FOR UPDATE` and updates `status = 'disconnected'`,
  `disconnected_at = now()`, and `updated_at = now()`. The connection row is **never deleted**, preserving synced bills,
  purchase-bill matches, and discrepancy audit records for historical reporting (spec Acceptance Scenario 1.2, SC-005).
- Reconnection semantics: Because the partial unique index on `accounting_connection(tenant_id)` only enforces uniqueness
  `WHERE status <> 'disconnected'`, disconnecting frees the tenant to establish a fresh connection later without merging
  prior account data.
- Returns `404 Not Found` if no active connection exists to disconnect.
- Auditing: Records `accounting.connection_disconnected`.
- Returns `200 OK` with updated `AccountingConnection` (`status: "disconnected"`).

### `POST /accounting/sync`

- Owner or buyer role (`require_role(owner, buyer)`); non-owners/buyers receive `403` (`ForbiddenError`).
- Active connection requirement: Validates that an active connection exists (`status = 'active'`). Returns `404 Not Found`
  (`details: {resource: "accounting_connection", reason: "no_active_connection"}`) if nonexistent, disconnected, or
  requiring reauthorization (`status = 'needs_reauth'`).
- Concurrency control via PostgreSQL advisory lock:
  - Enforces mutual exclusion using a dedicated session-level PostgreSQL advisory lock:
    `SELECT pg_try_advisory_lock(hashtext(%(key)s))` keyed on `str(connection_id)`.
  - If another sync execution holds the lock, immediately raises `409 Conflict`
    (`details: {resource: "accounting_connection", reason: "sync_already_running", connection_id: "..."}`).
  - Concurrency is managed via PostgreSQL advisory locks rather than an in-table `status = 'syncing'` column, providing
    automatic cleanup if the worker or API process aborts.
- Synchronous execution model:
  - There is **no background task queue** (such as Celery, ARQ, or Redis) for manual sync triggers. While returning
    `202 Accepted` with `{"status": "enqueued"}` per the OpenAPI contract, the endpoint runs `SyncService.sync()`
    **synchronously inline** within the HTTP request.
  - The synchronization pipeline executes sequentially:
    1. Reads stored credentials via `_service_role_db`.
    2. Performs OAuth token refresh against QuickBooks; on failure, marks connection `status = 'needs_reauth'`,
       records `accounting.sync_failed`, and raises `TokenRefreshFailedError` (translated to `404 Not Found`).
       Refreshed credentials are saved back via `_service_role_db`.
    3. Fetches external vendors (`connector.list_vendors()`), executes case-insensitive name matching against existing
       `supplier` rows, and upserts `synced_vendor`.
    4. Evaluates sync date window: initial sync fetches bills recorded within the last 90 days (`connected_at - 90 days`);
       subsequent syncs are unbounded (`date(1970, 1, 1)`).
    5. Fetches external bills (`connector.list_bills(since)`), copies denormalized `matched_supplier_id` from the matched vendor,
       and upserts `synced_bill`.
    6. Executes `MatchingService.match_bills()` to automatically link qualifying bills. Since PPS-253 a bill
       matches a whole `purchase_order` (submitted, confirmed, partially received, received, or closed; compared
       on its gross `total_amount`, tax included), or a `purchase_record` recorded without an order. A candidate
       qualifies on the same supplier and currency, an amount within 0.01, and a date within 14 days; a bill
       with no or several qualifying candidates stays unmatched. An order or purchase already matched is not
       matched again.
    7. Updates `last_synced_at = now()` on `accounting_connection`.
    8. Executes `ReconciliationService.recompute_discrepancies()` to derive and persist reconciliation exceptions.
- Auditing: Records `accounting.sync_started` and `accounting.sync_completed` (with payload target containing `vendors_synced`,
  `bills_synced`, `matches_created`).
- Returns `202 Accepted`:

```json
{
  "status": "enqueued"
}
```

### `GET /accounting/bills`

- Requires bearer auth. Accessible to **any authenticated tenant member**.
- Returns cursor-paginated list of synced bills for the workspace, ordered newest first (`order by b.bill_date desc, b.id desc`).
- Query parameters:
  - `cursor`: optional base64-encoded integer offset string.
  - `limit`: optional integer, capped between 1 and 100 (default 50).
  - `match_status`: optional filter enum (`matched` or `unmatched`).
- Query mechanics: Joins `synced_bill` with `synced_vendor` (to provide `vendor_name`) and `LEFT JOIN` against
  `purchase_bill_match` (to compute `matched: boolean`) and `purchase_order`. A bill matched to an order
  carries `purchase_order_id` and `order_number` with `purchase_record_id` null; one matched to a purchase
  recorded without an order carries `purchase_record_id` (PPS-253).
- Also returns nullable `due_date` and `remaining_balance` (`Money`), and `total` (the filtered count) on the list.
- Decimal precision: `amount` is serialized strictly as a string (never float) to maintain exact monetary precision.
- Returns `200 OK` with `SyncedBillList`:

```json
{
  "items": [
    {
      "id": "00000000-0000-4000-8000-000000000601",
      "vendor_name": "Global Office Supplies",
      "matched_supplier_id": "00000000-0000-4000-8000-000000000050",
      "amount": "1250.5000",
      "currency": "EUR",
      "bill_date": "2026-09-15",
      "provider_status": "open",
      "matched": true,
      "purchase_record_id": null,
      "purchase_order_id": "00000000-0000-4000-8000-000000000711",
      "order_number": "PO-000042",
      "due_date": "2026-10-15",
      "remaining_balance": { "amount": "1250.5000", "currency": "EUR" }
    }
  ],
  "next_cursor": null,
  "total": 1
}
```

### `GET /accounting/discrepancies`

- Requires bearer auth. Accessible to **any authenticated tenant member**.
- Returns cursor-paginated list of reconciliation discrepancies, ordered newest first (`order by d.detected_at desc, d.id desc`).
- Query parameters:
  - `cursor`: optional base64-encoded integer offset string.
  - `limit`: optional integer, capped between 1 and 100 (default 50).
  - `status`: optional filter enum (`open` or `resolved`, default `open`).
- Denormalized detail objects: In addition to core foreign keys (`synced_bill_id`, `purchase_record_id`), the response
  enriches each discrepancy with nested read-only projection objects (`synced_bill_detail` and `purchase_record_detail`),
  avoiding extra roundtrips for the UI:
  - `synced_bill_detail` (`SyncedBillDetail | null`): `vendor_name`, `amount` (string), `currency`, `bill_date`.
  - `purchase_record_detail` (`PurchaseRecordDetail | null`): `supplier_name`, `amount` (string), `currency`, `date`
    (derived from `coalesce(ordered_at, recorded_at)`).
  - `purchase_order_detail` (`PurchaseOrderDetail | null`): `order_number`, `status`, `order_date`, and nullable
    `total_amount`/`total_currency` (the order's gross total, which a matched bill is compared with).
- Since PPS-253 a discrepancy about an order carries `purchase_order_id` (with `purchase_record_id` null):
  `unmatched_purchase` for a sent order with no bill after 30 days, and `amount_mismatch` when a bill matched to
  an order differs from the order's `total_amount` by more than 0.01 or is in another currency. Purchases
  recorded without an order keep `purchase_record_id`.
- Returns `200 OK` with `ReconciliationDiscrepancyList`:

```json
{
  "items": [
    {
      "id": "00000000-0000-4000-8000-000000000801",
      "discrepancy_type": "amount_mismatch",
      "synced_bill_id": "00000000-0000-4000-8000-000000000601",
      "purchase_record_id": "00000000-0000-4000-8000-000000000701",
      "purchase_order_id": null,
      "status": "open",
      "detected_at": "2026-09-18T10:30:00Z",
      "resolved_by": null,
      "resolved_at": null,
      "resolution_note": null,
      "synced_bill_detail": {
        "vendor_name": "Global Office Supplies",
        "amount": "1250.5000",
        "currency": "EUR",
        "bill_date": "2026-09-15"
      },
      "purchase_record_detail": {
        "supplier_name": "Global Office Supplies Ltd",
        "amount": "1200.0000",
        "currency": "EUR",
        "date": "2026-09-14"
      }
    }
  ],
  "next_cursor": null
}
```

### `POST /accounting/discrepancies/{discrepancy_id}/resolve`

- Owner or buyer role (`require_role(owner, buyer)`); non-owners/buyers receive `403` (`ForbiddenError`).
- Path parameter: `discrepancy_id` (UUID). Returns `404 Not Found` (`details: {resource: "reconciliation_discrepancy"}`)
  if the discrepancy does not exist in the caller's tenant.
- Request body: Optional JSON payload (`ResolveDiscrepancyRequest`):
  - `note` (optional string, max length 2000): human reviewer's explanation or resolution comment.
- Conflict check: Returns `409 Conflict` (`details: {resource: "reconciliation_discrepancy", reason: "already_resolved"}`)
  if the discrepancy is already marked resolved.
- Mutation mechanics: Column-scoped update setting `status = 'resolved'`, `resolved_by = current_membership_id()`,
  `resolved_at = now()`, and `resolution_note = note`.
- Auditing: Records `accounting.discrepancy_resolved` with target containing `reconciliation_discrepancy_id`,
  `discrepancy_type`, and `note`.
- Returns `200 OK` with the resolved `ReconciliationDiscrepancy` (including populated `synced_bill_detail` and
  `purchase_record_detail`).

---

## Delivered POS & Inventory Integration API (chunk R3.2, `015-pos-inventory-integration`)

Contract: `specs/015-pos-inventory-integration/contracts/pos-integration.openapi.yaml`. Delivers a read-only
Square POS/inventory connection, daily plus manual sync of sales and stock signals, and product matching against
`workspace_product` so existing purchasing screens can display stock-on-hand and sales-velocity context. The
provider abstraction is read-only at the type level: `PosConnector` exposes OAuth, account metadata,
`list_sales_transactions(since)`, and `list_inventory_levels()` only; no create/update/delete provider method exists.

Role-based access control is evaluated individually per endpoint:
- Connection initiation and disconnect mutations (`POST /pos/connect`, `POST /pos/disconnect`):
  strictly **owner-only** (`require_role(owner)`).
- Manual sync and manual product matching (`POST /pos/sync`, `POST /pos/signals/{signal_id}/match`):
  **owner or buyer** (`require_role(owner, buyer)`), with mutation rate limits from `rate_limit_pos_sync` and
  `rate_limit_pos_match`.
- Connection status inspection (`GET /pos/connection`) and synced signal inspection (`GET /pos/signals`):
  accessible to **any authenticated tenant member**.
- OAuth callback redirect (`GET /pos/connect/callback`): public redirect endpoint, **no Bearer auth**;
  verifies state signature and freshness, then redirects to the web app. Completion is now done by the signed-in owner from the app.
- Connection completion (`POST /pos/connect/complete`): authenticated owner-only mutation that completes the connection.

### `POST /pos/connect`

- Owner only (`require_role(owner)`); non-owners receive `403`.
- Refuses if a non-disconnected `pos_connection` already exists for the tenant, returning `409 Conflict`
  (`details: {resource: "pos_connection", reason: "connection_already_exists"}`).
- Generates a signed CSRF `state` token containing `tenant_id`, `membership_id`, `user_id`, `email`, `role`, `iat`,
  and a nonce, then calls `PosConnector.build_authorization_url(state)`.
- Returns `200 OK` with `StartConnectionResponse`:

```json
{
  "authorization_url": "https://connect.squareup.com/oauth2/authorize?client_id=...&state=..."
}
```

### `GET /pos/connect/callback`

- Public endpoint called by browser redirection from the POS provider; **no Bearer auth**.
- Query parameters:
  - `state` (optional string): signed CSRF state token generated by `POST /pos/connect`. A missing
    or invalid state redirects to the failure URL with `error=authorization_failed`.
  - `code` (optional string): OAuth authorization code.
  - `error` (optional string): provider error code when consent is declined or authorization fails.
- State verification: Validates signature and verifies token freshness (`max_age_seconds=600`).
- Redirect behavior: Always returns `302 Found` (`RedirectResponse`) to the web frontend at `/pos`:
  - On success: `{web_base_url}/pos?pos_code={code}&pos_state={state}`
  - On failure or user decline: `{web_base_url}/pos?pos_connected=failed&error={error_code}`
- Completion is now done by the signed-in owner from the app via `POST /pos/connect/complete`.

### `POST /pos/connect/complete`

- Owner only (`require_role(owner)`); non-owners receive `403` (`ForbiddenError`). Requires Bearer auth.
- Request body: `{ "code": str, "state": str }` (`CompleteConnectionRequest`).
- State verification: Validates state signature and freshness (`max_age_seconds=600`). Requires that the state's
  `tenant_id` and `membership_id` match the authenticated caller; on mismatch, raises `404 Not Found`
  (`details: {resource: "oauth_state"}`).
- Active connection check: Verifies no active connection already exists (raises `409 Conflict`,
  `details.reason = "connection_already_exists"`, if present).
- Other refusals return `422` with `details.reason` `invalid_state` or `authorization_failed`.
- Token exchange and connection creation: Exchanges authorization code for OAuth access and refresh tokens,
  retrieves account metadata to extract `display_name`, and inserts a `pos_connection` row with
  `status = 'active'`, `provider = 'square'`, and initial credentials.
- Auditing: Records `pos.connection_created` with the caller's bearer token.
- Returns `201 Created` with `PosConnection`.

### `GET /pos/connection`

- Requires bearer auth. Accessible to **any authenticated tenant member**.
- Retrieves the tenant's most recently created connection row, not only active rows.
- Returns `200 OK` with `PosConnection`: `id`, `provider`, `display_name`, `status`, `connected_at`,
  `last_synced_at`, and `disconnected_at`.
- Returns `404 Not Found` (`details: {resource: "pos_connection"}`) only when no connection row exists for the tenant.
  A disconnected prior connection is returned as `status: "disconnected"`.

### `POST /pos/disconnect`

- Owner only (`require_role(owner)`); non-owners receive `403`.
- Selects the latest non-disconnected connection `FOR UPDATE`, sets `status = 'disconnected'`,
  `disconnected_at = now()`, and `updated_at = now()`. The row is never deleted.
- Returns `404 Not Found` (`details: {resource: "pos_connection"}`) when there is no active or needs-reauth connection
  to disconnect.
- Records `pos.connection_disconnected`.
- Returns `200 OK` with the updated `PosConnection`.

### `POST /pos/sync`

- Owner or buyer role (`require_role(owner, buyer)`); other roles receive `403`.
- Requires the current connection to exist and have `status = 'active'`; otherwise returns `404 Not Found`
  (`details: {resource: "pos_connection", reason: "no_active_connection"}`). If the sync service later observes a
  non-active status, that is also translated to `404` with `reason: "connection_not_active"`.
- Uses `SyncService.sync()` synchronously inside the HTTP request while returning `202 Accepted` with
  `{"status": "enqueued"}` after completion.
- Concurrency is guarded by `pg_try_advisory_lock(hashtext(connection_id))`; an in-flight sync returns `409 Conflict`
  (`details: {resource: "pos_connection", reason: "sync_already_running", connection_id: "..."}`).
- Sync pipeline:
  1. Records `pos.sync_started` immediately after advisory lock acquisition.
  2. Reads OAuth tokens through the service-role token path, refreshes if the connector supports it, and marks
     `pos_connection.status = 'needs_reauth'` on Square auth failure.
  3. Fetches sales transactions since 30 days ago and current inventory levels through the read-only connector.
  4. Upserts `synced_product_signal` by `(tenant_id, external_item_id)` only, always updating `pos_connection_id` to
     the connection used for this sync.
  5. Computes `sales_velocity_per_day` and `velocity_window_days_observed`; stock and velocity remain `null` when the
     connector reports no data rather than being coerced to zero.
  6. Runs `ProductMatchingService.match_signal()` for signals that do not already have a `pos_product_match`.
  7. Updates `pos_connection.last_synced_at` and records `pos.sync_completed` with `signals_synced` and
     `matches_created`; failures record `pos.sync_failed`.
- The persisted provisional-window field `velocity_window_days_observed` supports FR-013: a partial history window can
  be disclosed differently from a full 30-day figure. `SyncedProductSignal` exposes it (nullable).

### `GET /pos/signals`

- Requires bearer auth. Accessible to **any authenticated tenant member**.
- Returns cursor-paginated signals ordered by `synced_product_signal.created_at desc, id desc`.
- Query parameters:
  - `cursor`: optional base64-encoded integer offset string.
  - `limit`: optional integer, capped between 1 and 100 (default 50).
  - `match_status`: optional filter enum (`matched` or `unmatched`).
  - `workspace_product_id`: optional UUID filter, matching through `pos_product_match.workspace_product_id`.
- Response fields are exactly the current `SyncedProductSignal` schema: `id`, `external_item_name`, `matched`,
  `matched_workspace_product_id`, `stock_on_hand` (decimal string or null), `stock_synced_at`,
  `sales_velocity_per_day` (decimal string or null), `velocity_window_days`, nullable
  `velocity_window_days_observed`, and `velocity_computed_at`.

### `POST /pos/signals/{signal_id}/match`

- Owner or buyer role (`require_role(owner, buyer)`); other roles receive `403`.
- Path parameter: `signal_id` (UUID).
- Request body: `ManualMatchRequest` with required `workspace_product_id` (UUID).
- Returns `404 Not Found` if the signal or workspace product does not exist in the caller's tenant.
- Returns `409 Conflict` (`details: {resource: "pos_product_match", reason: "already_matched"}`) if the signal or the
  target product already has a match.
- Inserts a manual `pos_product_match` with `match_method = 'manual'`, `matched_by = current membership`, and
  `matched_at = now()`. Records no separate audit event in the current implementation.
- Returns `200 OK` with `PosProductMatch`: `id`, `synced_product_signal_id`, `workspace_product_id`, `match_method`,
  and `matched_at`.

---

## Internal Order Tracking API (R3.3)

All routes require bearer auth. Tenant scope is always resolved from the verified JWT claim.
Owner and buyer may mutate; other roles are read-only where a read route exists. Cross-tenant
order, request, or request-line references return `404` or a tenant-pinned FK failure, never a
different response that confirms existence.

### `GET /orders/next-number`

- Requires bearer auth.
- Returns `200` with `order_number`: the next `PO-nnnnnn` number after the highest one in the
  workspace. It reserves nothing; `POST /orders` still refuses a number in use.

### `GET /orders/request-prefill?source_request_id={uuid}`

- Requires bearer auth.
- Returns `200` with `source_request_id` and nullable `supplier` (`id`, `name`): the supplier of the
  RFQ reply the request was prepared from, if any.
- Returns `404` for an invisible request and `422` (`request_not_approved`) when the request is not
  approved and orderable.

### `GET /orders`

- Requires bearer auth.
- Query parameters: optional `cursor`, optional `limit` from 1 to 100 defaulting to 50, optional `q`
  (at most 100 characters; matches order number or supplier name), optional `status`
  (comma-separated statuses, or `all`), optional `supplier_id`, optional `date_from` and `date_to`
  (order date), optional `sort` (`created_at` default, `order_date`, `total`, `order_number`), and
  optional `dir` (`asc` or `desc`, default `desc`).
- Returns `200` with `items` of `PurchaseOrder`, nullable `next_cursor`, and optional `total`.
- Returns `422` for an unknown sort, direction, or status.

### `GET /orders/{order_id}`

- Requires bearer auth.
- Returns `200` with `OrderEvidenceProjection`: `order`, nullable `confirmation`, `receipts`,
  `lifecycle` (per-line ordered, confirmed and received evidence with remaining and over-received
  quantities), and nullable `source_split_job_id` (the basket split the order's request came from).
- Returns `404` when the order is not in the caller's workspace.

### `POST /orders`

- Requires owner or buyer role and `Idempotency-Key`.
- Creates or replays a `draft` internal purchase order. It never submits, sends, authorizes, or
  writes to an external provider.
- Request fields: required `order_number`, `supplier_id`, `order_date`, optional
  `expected_delivery_date`, explicit `total` and `tax` money objects, optional `source_kind`
  (`manual` default, `import`, `provider`), `source_reference`, optional `source_hash`, optional
  `source_request_id`, and one or more lines. Every line has `line_number`, `description`,
  `ordered_quantity`, `base_unit`, buyer-entered `unit_price`, `tax`, and `line_total`, and optional
  `workspace_product_id` and `source_request_line_id`.
- Validation (`422`): `total` equals the sum of line totals; each line total equals quantity × unit
  price + tax (within 0.01); the order `tax` equals the sum of line taxes; line numbers are unique;
  line totals use the order currency; `expected_delivery_date` is not before `order_date`.
- When `source_request_id` is present, every line must carry a `source_request_line_id` from that
  same approved request. The request must have a recorded human-approved `approval_step`; legacy
  `purchase_request.status = 'ordered'` alone is rejected.
- The service acquires a request-scoped advisory transaction lock before checking allocations.
  Non-cancelled POs reserve full ordered quantity. Cancelled POs reserve only already received
  quantity. Over-allocation returns `409 quantity_exceeds_allocation`.
- Returns `201` with `PurchaseOrder`; idempotent replay returns `200` with the original order.

### `PUT /orders/{order_id}`

- Requires owner or buyer role and `Idempotency-Key`.
- Replaces an existing `draft` order's editable header and line content. Non-draft orders return
  `409 order_not_draft`.
- Uses the same request approval proof, request-line traceability, one-request-per-PO rule,
  allocation check, and request-scoped advisory lock as create.
- Records `orders.purchase_order_edited`.

### `POST /orders/{order_id}/cancel`

- Requires owner or buyer role and `Idempotency-Key`.
- Performs an internal cancellation only; no provider call exists. `received` and `closed` orders
  are not cancellable.
- Preserves confirmations and receipt evidence. Allocation projections continue to count received
  quantities and release only the unreceived portion.
- Cancelling reverses the order's recorded savings (a database trigger, ADR-029) and records
  `savings.order_savings_reversed` when any were reversed.
- Records `orders.purchase_order_cancelled`. Idempotent replay with the same key returns the
  cancelled order; a different key on an already-cancelled order returns `409`
  `order_already_cancelled`. A `received` or `closed` order returns `409` `order_not_cancellable`.

### `POST /orders/{order_id}/withdraw`

- Requires owner or buyer role and `Idempotency-Key`.
- Takes a `submitted` order back to `draft` while no supplier confirmation, delivery receipt or
  purchase outcome is recorded. Any other status returns `409` with `order_not_submitted`; recorded evidence returns
  `409` with `order_has_evidence`. A database guard enforces the same rule. The pending savings
  recorded automatically at submit are not evidence: withdrawing reverses them and records
  `savings.order_savings_reversed`.
- Records `orders.purchase_order_withdrawn`. A retry with the same key returns the order as it is
  now and does not withdraw it again, even after a re-submit. A retry of the original submit key
  after a withdraw returns the draft and does not submit again.

### `POST /orders/{order_id}/close`

- Requires owner or buyer role and `Idempotency-Key`.
- Moves a `received` order to `closed`; any other status returns `409` with
  `order_not_closable`. Closed is final: no evidence, edits or cancellation follow.
- Records `orders.purchase_order_closed`. Replay with the same key returns the closed order; a
  different key on an already-closed order returns `409` with `order_already_closed`.

### `POST /orders/{order_id}/submit`

- Requires owner or buyer role and `Idempotency-Key`.
- Changes internal status from `draft` to `submitted` and records
  `orders.purchase_order_submitted`. It does not send or write to a provider.
- Records a pending saving for each recordable order line (ADR-029) and, when any were recorded,
  `savings.order_savings_recorded`.
- A retry with the same key returns the order; a non-draft order otherwise returns `409`
  `order_not_draft`.

### `POST /orders/{order_id}/confirmations`

- Requires owner or buyer role and `Idempotency-Key`; rate limited.
- Request fields: `supplier_reference`, `confirmed_at` (with time zone), optional
  `expected_delivery_date`, optional `source_kind`, `source_reference`, optional `source_hash`, and
  one or more `lines` (`purchase_order_line_id`, `confirmed_quantity`, optional
  `confirmed_unit_price`).
- Records the supplier's confirmation and `orders.supplier_confirmation_recorded`; a `submitted`
  order becomes `confirmed`.
- Returns `200` with the `OrderEvidenceProjection`; a retry with the same key returns it without a
  second confirmation.
- Returns `409` `order_not_open_for_evidence` for a `draft`, `cancelled`, or `closed` order, or
  `confirmation_idempotency_conflict`; `422` `invalid_confirmation`.

### `POST /orders/{order_id}/receipts`

- Requires owner or buyer role and `Idempotency-Key`; rate limited.
- Request fields: `receipt_reference`, `receipt_date`, optional `source_kind`, `source_reference`,
  optional `source_hash`, and one or more `lines` (`purchase_order_line_id`, `received_quantity`,
  optional `note`); at least one line must receive a quantity above zero.
- Records the delivery receipt and `orders.delivery_receipt_recorded`. The order becomes
  `received` when every line is received in full, otherwise `partially_received`
  (`orders.purchase_order_status_changed`).
- Returns `200` with the `OrderEvidenceProjection`; a retry with the same key returns it without a
  second receipt.
- Returns `409` `order_not_open_for_evidence` or `receipt_idempotency_conflict`; `422`
  `invalid_receipt`.

### `GET /orders/allocations?source_request_id={uuid}`

- Requires bearer auth.
- Returns `RequestAllocation` with one item per request line: `source_request_line_id`,
  `requested_quantity`, `allocated_quantity`, and `remaining_quantity`.
- `orders` lists the request's non-cancelled purchase orders (`id`, `order_number`, `status`),
  oldest first by `created_at`, then `order_number`.
- Allocation is computed from all PO lines linked to the request line. Non-cancelled orders count
  ordered quantity; cancelled orders count received quantity only.

---

## Partner API Beta (R3.4)

The first R3.4 increment exposes a provider-neutral, read-only surface for external systems. It
uses the same verified Supabase JWT as the core API; tenant scope is never supplied by the caller.
API-key exchange, outbound webhooks, connector writes, and freshness scheduling are separate R3.4
increments.

### `GET /partner/orders`

- Requires bearer auth and an active tenant membership.
- Returns the caller's tenant's cursor-paginated `PurchaseOrderList`.
- Query parameters: optional `cursor`; `limit` between 1 and 100, default 50.
- Uses the same order projection as `GET /orders`, including explicit money currencies.

### `GET /partner/orders/{order_id}`

- Requires bearer auth and an active tenant membership.
- Returns `OrderEvidenceProjection`, including order lines, supplier confirmation, delivery
  receipts, lifecycle status, quantities, and provenance identifiers.
- A cross-tenant order ID returns the standard `404 not_found` envelope.

### `GET /partner/catalogue/products`

- Requires bearer auth and an active tenant membership.
- Returns the tenant's cursor-paginated `ProductList`.
- Query parameters: optional `cursor`, `q`, and `status` (`active`, `archived`, or `all`);
  `limit` is between 1 and 100, default 50.
- No partner mutation route is exposed in the beta.

## Outbound Webhooks (R3.4)

Webhook subscriptions are owner-managed and tenant-scoped. Each subscription receives a signing
secret once at creation; the secret is encrypted at rest and is never returned by list or pause
operations. Audit events create durable delivery rows through a database trigger, and the webhook
worker retries failed deliveries with bounded exponential backoff.

### `GET /webhooks/subscriptions`

- Requires bearer auth; returns subscriptions for the current tenant.
- Response omits signing secrets.

### `POST /webhooks/subscriptions`

- Owner only.
- Request: `endpoint_url` (`https://` or `http://`) and optional `events` list; `*` subscribes to
  all tenant audit events.
- Returns `201` with the subscription and a one-time `secret` value.

### `POST /webhooks/subscriptions/{subscription_id}/pause`

- Owner only.
- Pauses future delivery while preserving existing delivery history.
- Cross-tenant or unknown IDs return the standard `404 not_found` envelope.

### `GET /webhooks/deliveries`

- Requires bearer auth and returns the latest 100 delivery records for the current tenant.
- Includes event type, status, attempt count, next retry time, delivered time, and the last
  error; signing secrets are never included.

Delivery requests contain `X-ProcurePilot-Event-Id`, `X-ProcurePilot-Event-Type`, and
`X-ProcurePilot-Signature: sha256=<hmac>` headers. The signature covers canonical JSON bytes.

---

## Health

### `GET /health`

Public. `app_version` is the `APP_VERSION` build identifier (`dev` locally), the same value stamped
on each feedback submission (spec 025). The endpoint reads one row of `supported_region` with the
anon key; if that database probe fails it returns `503` (`service_unavailable`,
`details.dependency = "database"`).

Response:
```json
{ "status": "ok", "app_version": "dev" }
```

---

## R4.0 Forecasting and Reorder Proposals

These endpoints implement the controlled R4.0 release while the G3 commercial gate remains
unmet. Every returned proposal exposes `release_posture = "g3_unmet"` and its evidence window.

### `POST /forecasting/recompute`

- Owner or buyer only.
- Recomputes deterministic forecasts from tenant-scoped, matched `synced_product_signal` rows.
- Returns `generated_forecasts`, `open_proposals`, and `release_posture`.
- Writes immutable `demand_forecast` snapshots and open `reorder_proposal` rows.

### `GET /forecasting/reorder-proposals`

- Requires bearer auth and returns cursor-paginated proposals for the current tenant.
- Includes stock, expected demand, uncertainty lower/upper bounds, observed history days,
  confidence, state, validity, and the linked product name.
- A proposal with `state = "insufficient_data"` has no suggested quantity and cannot be prepared.

### `POST /forecasting/reorder-proposals/{proposal_id}/prepare-request`

- Owner or buyer only.
- Request requires `branch_id` and `required_by_date`, with an optional `cost_centre_id`.
- Creates or replays a `draft` purchase request using a deterministic idempotency key.
- Marks the proposal prepared and returns the linked request ID.
- Never creates, submits, approves, or sends a purchase order.
- Cross-tenant or unknown proposal IDs return the standard `404 not_found` envelope.

---

## R4.1 Supplier Risk and Negotiation Briefs

R4.1 evolves the existing Supplier IQ scorecard into a normalized, evidence-linked v2 risk
model. It proceeds under the recorded G3 exception: every v2 snapshot and brief returns
`release_posture = "g3_unmet"`, remains advisory, and cannot contact a supplier or mutate a
purchase request or purchase order.

All reads are available to active tenant members. Mutations require an owner or buyer and a UUID
`Idempotency-Key`; a missing key returns the standard validation envelope. Tenant identity comes
only from the verified JWT. Unknown and cross-tenant identifiers both return `404 not_found`.

### `GET /suppliers/{supplier_id}/scorecard` (R4.1 extension)

- Preserves all v1 fields and historical v1 rows.
- When a persisted v2 snapshot exists, also returns `snapshot_id`, `state`, `risk_level`,
  `release_posture`, validity, observed history, v2 score, effective weights, four component
  calculations, exclusion counts, currency buckets, source references, and source fingerprint.
- The read never recomputes or persists risk.

### `POST /supplier-iq/recompute`

- Owner or buyer only; requires `Idempotency-Key`.
- Recomputes every active visible supplier using the fixed 180-day evidence window and persists
  the snapshot header, normalized metrics, and typed evidence links atomically.
- Returns `generated_snapshots` and `release_posture`. Replaying a key returns the original
  result; an unchanged source fingerprint creates no duplicate snapshot.

### `GET /supplier-iq/risks`

- Returns the latest v2 snapshot per supplier, ordered newest first.
- Cursor pagination defaults to 50 and is capped at 100.
- Each item includes supplier name, score and risk level, state, confidence, component values and
  weights, validity, observed history, fingerprint, and G3 posture.

### `POST /suppliers/{supplier_id}/negotiation-briefs`

- Owner or buyer only; requires `Idempotency-Key`.
- Creates or replays one immutable `negotiation-brief-v1` per supplier, latest valid v2 snapshot,
  and brief version. Expired or insufficient snapshots cannot create a brief.
- Returns ranked deterministic items, calculations, explicit money currencies, validity,
  confidence, risk, localized question key, and typed evidence references.

### `GET /negotiation-briefs`

- Returns cursor-paginated briefs for the JWT tenant, newest first; default 50, maximum 100.
- Brief status is derived from the latest append-only action and is `prepared`, `acknowledged`, or
  `dismissed`.

### `GET /negotiation-briefs/{brief_id}`

- Returns the immutable brief header, ranked items, and typed evidence source targets.
- Unknown and cross-tenant IDs return `404 not_found`.

### `POST /negotiation-briefs/{brief_id}/acknowledge`

- Owner or buyer only; requires `Idempotency-Key`.
- Appends an `acknowledged` decision and audit event. Replay is idempotent and never changes the
  brief or a purchasing record.

### `POST /negotiation-briefs/{brief_id}/dismiss`

- Owner or buyer only; requires `Idempotency-Key` and `{ "reason": "..." }` (1-1000 characters).
- Appends a `dismissed` decision and audit event. The brief remains immutable.

Risk uses decimal arithmetic and versioned formulas: concentration 30%, price drift 25%,
reliability 25%, and single-source exposure 20%. Exactly three available components are
renormalized; fewer than three suppress the total. Risk bands are low below 0.35, medium from
0.35 to below 0.65, and high from 0.65. Currency amounts are bucketed and never summed or
converted across currencies.

## R4.2 Grounded Procurement Analyst

R4.2 introduces grounded question answering. Every response returns `release_posture = "g3_unmet"` as it provides read-only analytical insight and cannot mutate records or execute purchases.

### `POST /analyst/conversations`

- Accepts `Idempotency-Key` (required) to prevent duplicate turns on retry.
- Request fields: `question_text` (1-4000 chars), optional `conversation_id`.
- Creates a new conversation and first turn, or continues an existing conversation if `conversation_id` is supplied.
- Any active tenant member may call this endpoint.
- Returns `201` with an `AnalystConversationResponse`.
- Continuing a conversation is gated more strictly than FR-009's read scope: only the
  conversation's original creator may supply its `conversation_id` here. A cross-tenant id, or
  another member's conversation (including an owner or buyer), returns `404 not_found` — the
  owner/buyer oversight exception applies to the two `GET` endpoints below, not to this write.

### `GET /analyst/conversations`

- Lists conversations in the active workspace.
- Query parameters: optional `cursor`, optional `limit` capped at 100 and defaulting to 50.
- Returns `200` with `items` containing `AnalystConversationResponse` resources and a nullable `next_cursor`.
- Scoped by FR-009 read access: a caller sees only conversations they created, unless they are an owner or buyer, who see all workspace conversations.

### `GET /analyst/conversations/{conversation_id}`

- Returns a conversation in the active workspace.
- Returns `200` with an `AnalystConversationResponse`.
- Returns `404` when the conversation is not found or not accessible by the caller (enforced by RLS and application logic according to FR-009).

## R4.3 Automated RFQ Sourcing and Guarded Autonomous Workflows

R4.3 lets a buyer send a structured RFQ to multiple suppliers, automatically captures and
compares their replies, and lets a member turn a chosen response into a draft purchase request —
manually, or automatically under a tenant-configured guardrail. Every path, manual or automatic,
produces an ordinary draft `purchase_request` that enters the existing, unmodified approval
workflow; nothing in this release creates, submits, or transmits a purchase order, per
Constitution Principle III (see `test_rfq_guardrail_boundary.py`'s executable proof of this).

### `POST /rfq`

- Accepts `Idempotency-Key` (required). A retry with the same key returns the original RFQ, never
  a duplicate.
- Request fields: 1 to 200 `lines` (`workspace_product_id`, `quantity`), up to 100
  `recipient_supplier_ids` (no minimum: a draft may have none yet), `needed_by_date`, optional
  `tenant_terms` (at most 4000 characters).
- Any owner or buyer may call this endpoint.
- Returns `422` with `details.reason` `needed_by_in_past` or `duplicate_product` (one product on
  two lines).
- A recipient supplier with no on-file contact email (`reason: missing_contact_email`) or that
  does not exist in the workspace (`reason: not_found`) is excluded from the created RFQ and
  reported back in `rejected_recipients`, rather than failing the whole request.
- Returns `201` with the created `Rfq` (including `reference_number`, assigned by trigger and formatted by clients as `RFQ-000123`), its `RfqLine`s, its `RfqRecipient`s, and
  `rejected_recipients`.

### `GET /rfq/{rfq_id}`

- The RFQ's creator (whatever their current role) or any owner or buyer may read an RFQ in their
  workspace (`rfq_select` RLS policy); another workspace's RFQ returns `404`.
- Returns the `Rfq`, including `reference_number` (formatted as `RFQ-000123`) and nullable `cancelled_at`, with its lines and recipients
  (`RfqDetail`), so a saved draft can be reopened
  for editing.
- Each recipient includes `response_count` (integer, default `0`): the number of `rfq_response`
  rows with that recipient's `rfq_recipient_id` and `tenant_id`. Recipient `status` is `draft`,
  `sent`, `failed`, or `manual` (spec 026: added by linking the supplier's quote; never emailed or
  reminded). Recipient send record fields
  track delivery state: `failure_reason` (`delivery_error`, `missing_contact_email`, or `null`),
  `send_attempts` (integer >= 0), and `last_attempt_at` (nullable timestamptz). Delivery fields
  (PPS-242, from `POST /webhooks/mailgun/events`): nullable `delivery_status` (`delivered` or
  `bounced`; a bounce outranks a delivery) and nullable `delivery_status_at`, for the email last
  sent; null until an event arrives and for a recipient never emailed. Reminder fields:
  `reminder_count`, nullable `last_reminder_at`, `can_remind`, and nullable `remind_blocked_reason`
  (see the reminder endpoints below).
- Also carries `converted_purchase_request_ids` (every purchase request prepared from this RFQ —
  one per supplier in a split) and `request_group_id` (the split's group, once prepared)
  (spec 024; rolling out).

### `PUT /rfq/{rfq_id}`

- Replaces a **draft** RFQ's lines, recipients, `needed_by_date`, and `tenant_terms`. Same request
  body as `POST /rfq`.
- `Idempotency-Key` is required; a repeat of the last applied key returns the stored result without
  re-applying or re-auditing.
- Only the RFQ's creator may edit it (`403`, `reason: not_creator`). A non-draft RFQ returns `409`
  (`reason: not_draft`); a draft that already has supplier responses returns `409`
  (`reason: has_responses`).
- Returns `200` with the same shape as `POST /rfq`, including `rejected_recipients` and `reference_number`.

### `POST /rfq/{rfq_id}/send`

- Accepts `Idempotency-Key` (required).
- The route first requires the owner or buyer role (`403` otherwise). Then an active owner or the
  RFQ's creator may send or retry sending the RFQ (PPS-179); any other buyer receives `403`
  (`details: {"resource": "rfq", "reason": "not_creator"}`).
- Returns `409` (`not_sendable`) unless the RFQ is `draft`, `sent`, or `responded`, and `422` with
  `details.reason` `needed_by_in_past` or `nothing_to_send` (no lines).
- Dispatches the RFQ by email (via Mailgun — ADR-018) to every recipient still in `draft` or `failed` status;
  a recipient already `sent` from a prior call is left untouched, making a retry naturally
  idempotent without needing the idempotency key for this specific case.
- For each attempted recipient delivery, `send_attempts` increments by 1 and `last_attempt_at` is set
  to current time. On mailer success, `status` moves to `sent` and `failure_reason` is set to `null`. On
  mailer failure, `status` moves to `failed` and `failure_reason` is set to `delivery_error` (without provider text).
  Recipients whose supplier lacks a contact email are set to `failed` with `failure_reason: missing_contact_email`
  (attempts unchanged).
- The RFQ's own `status` moves to `sent` as soon as at least one recipient succeeds.
- Returns `200` with the updated `Rfq` (including `reference_number`) and all its `RfqRecipient`s with their send records.

### `GET /rfq/linkable`

- Spec 026. Requires owner or buyer role.
- Query parameter: required `supplier_id`.
- Lists the RFQs a quotation from this supplier can be linked to (the upload and review pickers):
  RFQs in `sent` or `responded` status that the caller may act on (any for an owner, their own for
  a buyer), newest sent first.
- Returns `200` with `items`, each with `rfq_id`, `reference_number`, nullable `sent_at`,
  `needed_by_date`, `effective_status` (`sent`, `responded`, or `expired`), `item_summary`
  (`first_items`, up to three product names, and `item_count`), `supplier_is_recipient`,
  `supplier_has_reply`, and `suggested` (true on the one RFQ where the supplier is a recipient with
  no reply yet, when there is exactly one).
- Returns `404` for a supplier not in the workspace.

### `GET /rfq/{rfq_id}/recipients/{recipient_id}/reminder-preview`

- Requires owner or buyer role.
- Returns `200` with the reminder email as it would be sent (`subject`, `body_text`, `locale`),
  `allowed`, and nullable `blocked_reason`.
- `blocked_reason` is one of `not_permitted` (a buyer who did not create the RFQ), `rfq_not_open`
  (not `sent`/`responded`, or past `needed_by_date`), `not_delivered`, `replied`, `bounced`
  (the provider reported a permanent failure for the email; PPS-285), `too_early` (within 24 hours
  of the send), `cooldown` (within 24 hours of the last reminder), or
  `limit_reached` (two reminders already sent).

### `POST /rfq/{rfq_id}/recipients/{recipient_id}/reminder`

- Requires owner or buyer role and `Idempotency-Key` (`422` without it); rate limited with send.
- Emails the recipient a reminder in the RFQ's email thread, increments `reminder_count`, sets
  `last_reminder_at`, and records `rfq.reminder_sent`.
- Returns `200` with the updated `RfqRecipient`. A retry with the same key returns the recipient
  without sending again; the key used for another recipient returns `409`
  `idempotency_key_reused`.
- Returns `422` with `details.reason` set to the `blocked_reason` above when a reminder is not
  allowed, and `503` (`reminder_delivery_failed`) when the mailer fails.

### `POST /rfq/{rfq_id}/cancel`

- Operation ID: `cancelRfq`. No request body; `Idempotency-Key` is optional.
- An active owner may cancel any RFQ in their workspace. An active buyer may cancel only
  RFQs they created (`403`, `details: {"resource": "rfq", "reason": "not_creator"}`). Other
  roles receive `403`; an unknown or cross-workspace RFQ returns `404` through RLS.
- Cancels stored `draft`, `sent`, or `responded` RFQs, including a stored `sent` RFQ whose
  read-time status is `expired`. Stored `converted` or `expired` RFQs return `409` with
  `details: {"resource": "rfq", "reason": "not_cancellable"}`. A state change that prevents
  cancellation also returns `409 not_cancellable`.
- Returns `200` with an `Rfq` whose status is `cancelled` and `cancelled_at` is set. Repeating
  cancellation returns the same RFQ and timestamp without another audit event.
- Writes `rfq.cancelled` with `{"rfq_id": "..."}`. Sends no supplier notification.
- `cancelled` is terminal. Sending returns `409 not_sendable`; editing returns `409 not_draft`.
  Manual preparation, split creation, and split preparation return `422` with
  `details: {"reason": "rfq_cancelled"}`. Guardrail evaluation reports `rfq_not_open`.
- Late supplier replies remain captured in history and leave the RFQ `cancelled`.

### `GET /rfq/{rfq_id}/responses`

- Display fields are optional and default to `null`: `RfqResponseComparison.supplier_name`
  is the tenant-scoped supplier's `name`; `RfqResponseLineComparison.product_name` is the
  matched workspace product's `tenant_name`, and `product_variant` is its joined canonical
  product's `variant`. Unmatched lines return `null` for both product fields.
  `RfqProductLandedCost.product_name` likewise carries the workspace product's `tenant_name`.
  Names remain available for archived suppliers/products and are independent of catalogue
  list pagination. All tenant-owned name joins include the tenant scope.
- Lists every captured response to one RFQ for comparison, each with its per-line matched product
  (or an explicit `pending_match` flag when a line's extraction/matching hasn't completed yet —
  independent of and possibly lagging RFQ response capture) and quoted quantity/price.
- Each `RfqResponseComparison` includes required `quotation_status` (the linked quotation's
  current status: `pending`, `extracting`, `extracted`, `in_review`, `reviewed`, or `refused`).
- Each also carries `source` (`email_thread` or `member_link`, spec 026), nullable
  `linked_by_name` (who linked a member link), nullable `quote_expiry_date`, `quote_expired` (a
  landed cost on this reply has lapsed, so the comparison and the split leave it out),
  `supplier_terms_apply` (the supplier has a delivery fee, minimum order, or quantity tiers that
  only the split prices), `guardrail_evaluations`, and `rfq_landed_costs`.
- Each `guardrail_evaluations` item has `guardrail_id`, `fired`, `reason`, nullable
  `purchase_request_id`, and nullable fields set only with two reasons: `awaiting_reply_count` and
  `recipient_count` with `awaiting_replies` (PPS-244), and `split_saving_amount`,
  `split_saving_currency`, and `split_saving_pct` (a fraction, 4 decimal places) with
  `split_cheaper` (PPS-148). `reason` is `fired` or one of: `rfq_converted`, `rfq_not_open`,
  `min_response_count_not_met`, `responses_pending`, `awaiting_replies`, `no_eligible_response`,
  `response_archived`, `response_refused`, `captured_before_guardrail`, `partial_line_response`,
  `currency_mismatch`, `supplier_not_allowed`, `category_allowlist_unsupported`,
  `exceeds_max_order_value`, `no_price_history_baseline`, `price_variance_exceeded`,
  `tied_responses`, `not_lowest_price`, `would_fire`, `ambiguous_guardrails`, or
  `split_cheaper`.
  Refused responses remain visible for the audit trail, including replies with no readable lines;
  the compare view labels them refused and offers no Prepare Request action.
- Scoped per FR-016: the RFQ's creator, or any owner/buyer, may read it.
- Returns `200` with an `RfqResponseComparisonList`. The response contract is recorded in
  `specs/021-rfq-sourcing-autonomy/contracts/rfq-responses.openapi.yaml`.

### `POST /rfq/{rfq_id}/prepare-request`

- Accepts `Idempotency-Key` (required); a retry replays the same request rather than duplicating
  it, via `RequestsService.create_request()`'s own existing idempotency handling.
- Request fields: `rfq_response_id` (the chosen response), `branch_id`, optional
  `cost_centre_id`, `required_by_date`.
- Refuses (`422`) a response with any unmatched line, or one with no quotation lines at all — a
  request is only ever prepared from a fully-priced response. `422` reasons: `rfq_cancelled`,
  `rfq_expired`, `quotation_archived`, `quotation_refused`, `no_quotation_lines`,
  `pending_matches`, `no_matched_lines`, `no_pricing_for_rfq_products`, and `mixed_currencies`
  (with `details.currencies`).
- Returns `404` (`rfq_response`) for a response not on this RFQ, and `409`
  (`rfq_already_converted`) when a request was already prepared from the RFQ.
- Creates a real `purchase_request`/`purchase_request_line` via the same
  `RequestsService.create_request()` a manually-typed request uses, then overrides each new
  line's `estimated_unit_price` with the response's actual quoted price (not a landed-cost
  estimate), and sets `purchase_request.source_rfq_response_id` so the draft cites which response
  it came from (FR-008). The RFQ's own `status` moves to `converted`.
- Returns `201` with a `PrepareRequestResponse` (`purchase_request_id`, `status`, always `draft`).

### `GET /rfq`

- Optional `q` is trimmed; empty or whitespace-only text applies no search filter. At most
  100 characters are accepted after trimming; longer text returns `422` with
  `details: {"reason": "invalid_query", "field": "q"}`.
- Search matches any recipient supplier's name or line product's `workspace_product.tenant_name`
  by case-insensitive substring, within the caller's tenant. `%`, `_`, and `\` match literally.
  It also matches an exact reference number: `2`, `0002`, `rfq-2`, and `RFQ-000002` match
  reference 2, never 12 or 20. Names are searched using the original trimmed text.
  `tenant_terms` is not searched. Arabic text is supported without diacritic removal,
  letter normalization, or transliteration; case matching follows PostgreSQL `ILIKE`.
- Optional `sort` accepts `created_desc` (default), `created_asc`, `needed_asc`, `needed_desc`,
  `reference_desc`, or `reference_asc`, ordering by creation time, needed-by date, or numeric
  reference respectively. Every order uses `id` as a tiebreaker in the same direction.
  Unknown values return `422` with `details: {"reason": "invalid_sort", "field": "sort"}`.
- `q`, `sort`, and `status` combine. Cursors remain offsets: clients must reuse the same
  `q`, `sort`, and `status` for subsequent pages. Ordering is stable for unchanged data;
  concurrent changes can shift offsets. No matches returns `{"items": [], "next_cursor": null}`.
- Lists every RFQ visible to the caller, cursor-paginated (`limit` capped at 100), each with its
  `reference_number` (formatted as `RFQ-000123`), recipient count, response count, and — once `status = converted` — the id of the purchase
  request it produced. Each `RfqSummary` also carries `converted_purchase_request_ids` (every
  purchase request prepared from the RFQ — one per supplier in a split) and `request_group_id`
  (the split's group, once prepared) (spec 024).
- Optional `status` accepts `draft`, `sent`, `responded`, `expired`, `converted`, or `cancelled`.
  Each summary includes nullable `cancelled_at`, set for cancelled RFQs.
- Expiry is derived at read time: a stored `sent` RFQ with `needed_by_date < current_date` reads
  as `expired`, including in the optional `status` filter.
- Scoped per FR-016, same creator-plus-owner/buyer pattern as every list endpoint in this release.
- Returns `200` with an `RfqList`.

### `POST /rfq/guardrails`

- Owner-only (FR-010) — enforced by both RLS and an explicit application-layer check.
- Request fields: `max_order_value_amount`, `max_order_value_currency`, optional
  `supplier_allowlist`/`category_allowlist`, `min_response_count` (default `1`),
  `max_price_variance_pct` (required; a fraction from 0 to 1, so `0.1` is 10%), `default_branch_id`
  (required — an automatic firing has no human to pick a branch, so the owner must configure one
  explicitly), optional `default_cost_centre_id`, optional `enabled` (default `true`), optional
  `split_hold_threshold_pct` (PPS-148; a fraction from 0 to 1, default `0.0100` = 1%; `null` turns
  the split hold off).
- Refuses (`422`, FR-013) a `max_order_value_amount` of zero or negative.
- Records an `rfq.guardrail_changed` audit event.
- Returns `201` with the created `AutoPreparationGuardrail`.

### `GET /rfq/guardrails`

- Owner-only. Lists every guardrail configured for the tenant, newest first.
- Returns `200` with a list of `AutoPreparationGuardrail`.

### `PATCH /rfq/guardrails/{guardrail_id}`

- Owner-only. Partial update — only the supplied fields change. An explicit `null`
  `split_hold_threshold_pct` turns the split hold off; an omitted one leaves it unchanged.
- Same FR-013 rejection as creation applies to a supplied `max_order_value_amount`.
- Records an `rfq.guardrail_changed` audit event naming which fields changed.
- Returns `200` with the updated `AutoPreparationGuardrail`, or `404` if the guardrail doesn't
  exist in this tenant.

### Guarded auto-preparation (no endpoint — run by the email-ingestion worker when match decisions settle, ADR-019)

When a captured RFQ response makes every condition of an enabled guardrail true — the RFQ still
open, the tenant's configured minimum number of responses received, the response's every line
matched, its currency matching the guardrail's exactly (FR-018 — never a cross-currency
comparison), its supplier (and, if configured, category — always fails closed, since no
product-category data exists anywhere in this schema) allowed, its total within the configured
maximum, and its price within the configured variance of the tenant's own recent purchase history
for the same product (a product with no purchase history at all is treated as ineligible, never
guessed) — and it is the single lowest-priced such response (a tie between otherwise-eligible
responses never fires; FR-012) — the system automatically calls the exact same
`RfqService.prepare_request()` path described above, acting as the guardrail's own creator, and
records an `auto_preparation_event` (`guardrail_id`, `rfq_response_id`, `purchase_request_id`)
plus a dedicated `rfq.auto_prepared` audit event distinct from the manual path's own event. A
response that fails even one condition is left for the manual `POST /rfq/{rfq_id}/prepare-request`
path with no special treatment. Disabling or tightening a guardrail only affects responses
evaluated after the change (FR-014) — an already-fired event is never retroactively altered.

Evaluation runs as a `guardrail_eval` job on the email-ingestion worker, queued when a reply's
match decisions settle (ADR-019), not at capture. It does not fire while any reply is still in
review (`responses_pending`), and since PPS-244 it waits while any supplier the RFQ was emailed to
(recipient `sent`, email not bounced) has not replied and the needed-by date has not passed
(`awaiting_replies`); a failed send or bounced email is not awaited, and a `manual` recipient has
replied by definition. Nothing else re-evaluates on the needed-by date, so the worker sweeps every
`GUARDRAIL_DUE_SWEEP_INTERVAL_SECONDS` (default 3600) and queues one `guardrail_eval` for each
`responded` RFQ past its date, in a workspace with an enabled guardrail, with a supplier still
unheard from. A recorded bounce also queues one (see `POST /webhooks/mailgun/events`).

Since PPS-148, when exactly one guardrail would fire, it holds instead (reason `split_cheaper`,
nothing prepared) if splitting the RFQ saves more than its `split_hold_threshold_pct` of the
winning reply's landed total. The split is priced from the replies «Split between suppliers» would
use (the latest reviewed, fully matched reply per supplier), each RFQ product at its lowest landed
cost across them (`current_landed_cost`, as the Responses grid shows). There is no hold, and the
guardrail fires as before, when the split would be refused (one supplier, mixed currencies),
supplier terms apply to any of those replies, the winner lacks a landed cost for an RFQ product,
the landed costs are in more than one currency, or the threshold is `null`. A held RFQ stays open
until a person splits or prepares it; nothing re-fires it on its own.

## RFQ split and request groups (spec 024)

A split of an RFQ becomes one group of purchase requests: one draft request per eligible
supplier's reply, all sharing the split's branch, submitted, approved, rejected, and withdrawn
only together, and routed to a single approver by the group's combined total. The group is
immutable evidence (`purchase_request_group` in the data dictionary): which split, which branch,
and the totals and saving as computed when it was prepared. Every mutation requires
`Idempotency-Key`; tenant comes from the JWT, and a cross-tenant id answers `404`. Full
contract: `specs/024-rfq-basket-split/contracts/rfq-split.openapi.yaml`.

### `POST /rfq/{rfq_id}/split` (spec 024; rolling out)

- Owner or buyer. Accepts `Idempotency-Key` (required).
- Starts a basket split for the RFQ from its eligible replies: items (pack → base units) and
  suppliers are built server-side from the RFQ's responses.
- Returns `202` with the queued advanced basket job (the existing `BasketSplitJob` shape plus
  `rfq_id`).
- Returns `409` with `details.reason` one of: `rfq_already_converted`, `not_enough_replies`
  (`details.eligible`, `details.unmatched_quotation_ids`), `mixed_currency`.
- Returns `422` with `details.reason` one of: `rfq_cancelled`, `rfq_expired`,
  `pack_definition_required` (an RFQ product has no pack definition).

### `POST /baskets/{basket_id}/prepare-requests` (spec 024; rolling out)

- Accepts `Idempotency-Key` (required).
- Turns a completed RFQ split into one draft request per supplier, all in one request group.
- Request fields: required `branch_id`, required `required_by_date`; optional `cost_centre_id`;
  optional `confirm_expired_quotation_ids` (replies past their expiry date that the buyer
  confirmed).
- Returns `201` with `request_group_id` and `purchase_request_ids`; a replay with the same key
  returns `200` with the same body.
- Returns `409` with `details.reason` one of: `not_rfq_split`, `split_not_completed`,
  `split_stale`, `rfq_already_converted` (`details.purchase_request_ids`),
  `allocation_not_whole_packs`, `idempotency_key_reused` (the key prepared another split),
  `expired_quotation_unconfirmed` (`details.quotation_ids`, and `details.expired_quotations`: `[{quotation_id, supplier_id}]` so the client can name each supplier).
- Returns `422` with `details.reason` `rfq_cancelled` or `rfq_expired`.

### `POST /request-groups/{group_id}/submit` (spec 024; rolling out)

- Accepts `Idempotency-Key` (required).
- Submits every request of the split at once and routes them to the approver for the group's
  combined total (`approval_step.source = group_threshold_match`).
- Returns `200` with the group's requests (a `PurchaseRequest` list, each with `request_group`).
- Returns `409` (`not_draft` or `invalid_group`).

### `POST /request-groups/{group_id}/approve` (spec 024; rolling out)

- Accepts `Idempotency-Key` (required). Request fields: optional `comment`.
- Approves every request of the split at once.
- Returns `200` with the group's requests, all approved.
- Returns `403` (`not_assigned_approver`) when the caller is not the assigned approver (or owner).
- Returns `409` (`not_submitted` or `invalid_group`).

### `POST /request-groups/{group_id}/reject` (spec 024; rolling out)

- Accepts `Idempotency-Key` (required). Request fields: required `comment`.
- Rejects every request of the split with one reason.
- Returns `200` with the group's requests, all rejected.
- Errors as for approve; a blank comment returns `422` (`comment_required`).

### `POST /request-groups/{group_id}/withdraw` (spec 024; rolling out)

- Accepts `Idempotency-Key` (required).
- Withdraws every request of the split.
- Returns `200` with the group's requests, all withdrawn.
- Returns `409` with `already_decided_or_withdrawn`, `invalid_group`, or `purchase_order_exists`
  (a live purchase order references one of the requests).

Approval steps include nullable `decided_name` and `decided_email`, resolved from the recorded
decider membership in the same contact batch as the requester and assignee. Pending steps
return null for both. Request visibility and cross-tenant not-found behavior are unchanged.


### Bulk single-request approval decisions (P-177 stage 3)

`POST /api/v1/approvals/bulk-decisions` uses the same verified bearer-token and current-member
dependencies as the single approve/reject endpoints. `Idempotency-Key: UUID` is required.
The body is `{decision: "approved" | "rejected", comment?: string | null, request_ids: UUID[]}`.
There must be 1–25 distinct ids. Rejection requires a non-blank comment; any comment is at most
2000 characters and is preserved verbatim. Invalid bodies, duplicate ids or invalid/missing keys
return 422 before processing any item.

Each item calls the existing single-request decision path with `uuid5(batch_key, str(request_id))`.
There is no batch transaction: each decision independently commits its request/step updates,
append-only audit event and push outbox entry, or rolls them back together. Existing assignment,
owner, ADR-024 self-decision and RLS checks remain authoritative. The batch neither purchases
anything nor combines monetary amounts or currencies.

A valid batch returns 200 with `{results: [{request_id, outcome: "decided" | "failed",
error_code: string | null, request: PurchaseRequest | null}], decided_count, failed_count}`.
Results retain input order. Successful items carry the existing enriched request response and
null error_code; failures carry null request. Error codes are `not_found` for invisible/foreign
requests, `group_request_use_group_decision` for split members (use the group decision endpoint),
`self_decision_not_allowed` for ADR-024 refusals, and `unavailable` for infrastructure or unexpected
item failures. Other errors retain the single path's top-level code, including `conflict` and
`auth.permission_denied`; no raw exception text or group identifiers are returned.

Replaying the same key uses the existing actor/tenant/action/request-scoped audit lookup and
returns the current recorded result without another decision audit or push entry. Changing the
batch decision uses the single path's normal conflict behavior. A response-enrichment failure
can produce unavailable after that item's decision committed; replaying the same batch key
recovers the response without repeating the write. Failed items are retried against current
state; no new batch ledger or table is introduced.

---

## Delivered In-App Feedback API (spec `025-user-feedback`)

Contract: `specs/025-user-feedback/contracts/feedback.openapi.yaml`. Member and owner endpoints live
under `/feedback`, platform-operator endpoints under `/platform/feedback` (ADR-027). All require bearer
auth; the workspace, user and role come from the verified token and a live membership lookup, never
from the body, path, query or a header. A resource in another workspace, or one the caller may not see,
is `404`, never `403`.

**`Submission`** (tenant-facing; never carries operator labels): `id`, `text`, `category`
(`bug` | `idea` | `question` | `other` | null), `status` (`new` | `reviewed` | `resolved`),
`submitter_name` (owner views only, otherwise null), `member_role`, `page_path`, `locale` (`en` | `ar`),
`created_at`, `can_withdraw` (true only for the submitter while `new`), `attachments`: a list of
`{id, kind: image | audio, content_type, size_bytes, display_order}`.

**`OperatorSubmission`**: `id`, `tenant_id`, `tenant_name` (from `operator_tenant_names()`), `text`,
`category`, `status`, `submitter_name`, `submitter_email`, `member_role`, `page_path`, `locale`,
`created_at`, `labels`, `app_version`, `is_demo`, `status_changed_at`, `attachments` (same shape).

Pages are `{items, next_cursor}`, keyset on `(created_at desc, id desc)`; `limit` defaults to 25 and is
capped at 100. An undecodable `cursor` is `422`.

### `POST /feedback`

- Any workspace role. `multipart/form-data` with `text` (required, 1–2000 characters after trimming),
  optional `category`, up to 5 `images` parts and at most one `audio` part.
- `Idempotency-Key: <uuid>` required (`422` when missing or not a UUID). A repeat by the same submitter
  with the same key returns `200` with the original submission, uploads nothing and is exempt from the
  cooldown. The same key already used by a colleague in the workspace is `409` (`conflict`,
  `details.reason = idempotency_key_reused`).
- Files are checked before anything is stored, by content (libmagic), not by name: images JPEG, PNG or
  WEBP up to 5 MiB each; audio MP3, M4A, WAV or WebM up to 10 MiB (audio-only WebM and MP4 recorder
  output accepted). Order of refusal: count, then size, then type.
- The server sets workspace, submitter, name, email, role, demo flag (`tenant.is_demo`), time and app
  version. `page_path` is the path and query of a same-origin `Referer` (empty when absent or foreign);
  `locale` is the best supported language in `Accept-Language`, else the workspace default. Neither
  header can fail the request.
- All-or-nothing: objects are uploaded, then the submission and attachment rows are inserted in one
  transaction; any failure removes the uploaded objects. Audits `feedback.submitted` (counts, no text).
- Body limit: Nginx allows 40 MB on exactly this path (`client_max_body_size 40m`: 5 × 5 MB + 10 MB
  plus multipart overhead), above the global 30 MB.
- Returns `201` with a `Submission`.
- Returns `413` `validation.payload_too_large` (`details.kind`, `details.max_bytes`); `415`
  `validation.unsupported_media_type` (`details.kind`, `details.detected_mime`); `422`
  `validation.invalid_value` with `details.reason` `text_required`, `text_too_long`,
  `too_many_images`, `too_many_audio`, `empty_file` or `expected_file`.
- Returns `429` `feedback.cooldown` with `details.retry_after_seconds` when the same member sent
  feedback in this workspace less than 30 s ago (`FEEDBACK_COOLDOWN_SECONDS`), and `429`
  `rate_limit.exceeded` above `RATE_LIMIT_FEEDBACK_SUBMIT` (default `10/minute` per member).

### `GET /feedback`

- The workspace inbox: every submission in the caller's workspace, read-only, with `submitter_name`.
- Owner only; every other role gets `404`.
- Query: `cursor`, `limit`, optional `status`, optional `category`.
- Returns `200` with a `Submission` page.

### `GET /feedback/mine`

- Any role. The caller's own submissions in the active workspace, newest first (`submitter_name` null).
- Query: `cursor`, `limit`.
- Returns `200` with a `Submission` page.

### `GET /feedback/{id}`

- The caller's own submission, or any submission in the workspace for the owner.
- Returns `200` with a `Submission`; `404` otherwise.

### `DELETE /feedback/{id}`

- Withdraws the caller's own submission while its status is `new`: the row and its attachment rows are
  deleted, then the stored objects. Atomic against an operator status change. Audits
  `feedback.withdrawn` (id only).
- Returns `204`.
- Returns `409` `feedback.withdraw_refused` (`details.status`) when the status has moved past `new`.
- Returns `404` for anyone else's submission, the owner included.

### `GET /feedback/{id}/attachments/{attachment_id}/url`

- For an attachment the caller can see (own submission, or the owner for the workspace).
- Returns `200` with `{url, expires_in}`: a signed URL for the private `feedback-attachments` bucket,
  valid for `FEEDBACK_ATTACHMENT_URL_TTL_SECONDS` (default 300). Signed with the service-role client
  only after the row-level check.
- Returns `404` for an unknown id, an attachment of another submission, or one the caller cannot see;
  `503` (`service_unavailable`) when storage cannot sign.

### Platform-operator endpoints

Every `/platform/feedback` route depends on `current_operator`: the JWT plus a live
`platform_operator` lookup on each request. A caller who is not an active operator gets the plain `404`
of an unknown route (no `details`), and a revoke takes effect on the next request. The
`platform_operator` token claim is not read. Reads and writes run as the `authenticated` role with the
operator's claims, so the database policies decide what is reachable.

### `GET /platform/feedback`

- The triage list across every workspace, newest first.
- Query: `cursor`, `limit`, optional `status`, `category`, `tenant_id` (a filter inside the operator's
  scope, not tenancy) and `is_demo`.
- Writes one `feedback.operator_listed` audit event per request (filters and result count).
- Returns `200` with an `OperatorSubmission` page.

### `GET /platform/feedback/me`

- Returns `200` with `{digest_enabled, digest_locale}` for the calling operator. The web app uses it
  to decide whether to show the triage navigation entry.

### `PUT /platform/feedback/digest-preference`

- Body `{enabled: boolean, locale?: "en" | "ar"}`; unknown fields are `422`.
- Turns the caller's own daily digest on or off. Turning it on starts the watermark now, so no backlog
  is sent. Audits `feedback.digest_preference_changed`.
- Returns `200` with `{digest_enabled, digest_locale}`.

### `GET /platform/feedback/{id}`

- One submission with the submitter's name and email, workspace, labels, app version and demo flag.
- Audits `feedback.operator_viewed` under the submission's workspace before returning.
- Returns `200` with an `OperatorSubmission`; `404` for an unknown id.

### `PATCH /platform/feedback/{id}`

- Body: `status` and/or `labels` (at least one; unknown fields are `422`). `labels` replaces the whole
  list: each label is trimmed, 1–40 characters, duplicates dropped, at most 10 (`422` otherwise).
- Status moves forward only: `new -> reviewed`, `new -> resolved`, `reviewed -> resolved`. Repeating the
  current status is a no-op. The database trigger enforces the same rule for every caller.
- Audits `feedback.operator_status_changed` (`from`, `to`) and `feedback.operator_labels_changed` (label
  count, not labels) in the same transaction, only for what actually changed.
- Returns `200` with the updated `OperatorSubmission`.
- Returns `409` `feedback.invalid_transition` (`details.from`, `details.to`) for a backward or other
  invalid move; `404` for an unknown id.

### `GET /platform/feedback/{id}/attachments/{attachment_id}/url`

- Same response as the member route (`{url, expires_in}`, 300 s by default), for any workspace's
  attachment. The operator policy on `feedback_attachment` is the access check; the URL is signed with
  the service-role client afterwards.
- Audits `feedback.operator_attachment_url_issued`.
- Returns `404` for an unknown attachment or one that belongs to another submission.

### Background jobs (no endpoint)

`python -m procurepilot_api.workers.feedback_worker [--once] [--interval N]` (service
`feedback-worker` in `docker-compose.yml`) runs three jobs each pass: the operator daily digest (one
email per opted-in, active operator per UTC day after `FEEDBACK_DIGEST_HOUR_UTC`, default 7, only when
something new arrived; workspace, category and excerpt per item and a triage link, never an email
address or attachment), the 12-month retention purge, and the orphan-object sweep.
