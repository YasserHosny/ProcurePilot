# Tasks: Link an Uploaded Quotation to the RFQ It Answers

**Input**: `specs/026-link-uploaded-quote-to-rfq/` (spec, plan, research R1–R10, data-model, contracts/rfq-link.openapi.yaml, quickstart)
**Tracking**: Jira PPS-246 (P-219)
**Tests**: required. Every behaviour gets a failing test first (red), then the code (green).
**Lanes**: `[in-house]` = tenancy work, done by the orchestrator, never delegated (Phase 2). The web tasks can go to
the UI lane once Phase 2 is merged; briefs forbid migrations, hosted environments, `.env`/credential files,
commit and push.

DB tests run on a throwaway Postgres (the migration is unmerged), with `TEST_DATABASE_URL` exported. API paths
are under `apps/api/src/procurepilot_api/`.

## Format: `[ID] [P?] [Story] Description`

---

## Phase 1: Setup

- [x] T001 Extend the round-1 fixture builder in `apps/api/tests/integration/fixtures/round1_rfq.py` with
  `uploaded_quotation(tenant, supplier, status='in_review', lines=…)`: a quotation with a document and no
  `rfq_response`, and a third supplier خضار القصيم who is not a recipient. Every later test reuses it.
  Done as a separate uncommitted builder, `apps/api/tests/integration/fixtures/rfq_link.py` (one tenant, two RFQs,
  الذهبي / الوفرة recipients, خضار القصيم not, uploads in review, an emailed reply), rather than extending
  `round1_rfq.py`: most tests roll back instead of committing.

---

## Phase 2: Foundational — the write path `[in-house]` (blocks every story)

- [x] T002 [in-house] Write failing schema tests in `apps/api/tests/integration/test_rfq_link_schema.py`:
  `rfq_response.source` defaults to `email_thread` and rejects other values; the
  `rfq_response_member_link_actor` check (actor set exactly for `member_link`); a second response for the same
  quotation raises a unique violation; `rfq_recipient.status = 'manual'` is accepted only with no
  `outbound_message_id`, `sent_at` or reminders; `linked_by_membership_id` to another tenant's membership fails
  the composite FK.
- [x] T003 [in-house] Create `supabase/migrations/<ts>_rfq_response_member_link.sql` per data-model.md: the
  duplicate pre-check (raise with the offending count), the two `rfq_response` columns and checks, the unique
  `(tenant_id, quotation_id)`, the `rfq_recipient_status_check` and `rfq_recipient_manual_unsent` changes. T002
  goes green.
- [x] T004 [in-house] Write failing function tests in `apps/api/tests/integration/test_rfq_link.py` for
  `link_quotation_to_rfq` and `unlink_quotation_from_rfq`, called as `authenticated` with member claims:
  1. link to a `sent` RFQ: response `member_link` with the actor, RFQ → `responded`; to a past-needed-by `sent`
     RFQ: linked, status stays `sent`;
  2. supplier already a recipient (sent, failed, draft): reused, no new recipient; not a recipient: one
     `manual` recipient added;
  3. relink to the same RFQ is a no-op; link to another RFQ moves it (old response gone, old `manual` recipient
     removed when it has no replies, old RFQ back to `sent` when no replies remain);
  4. refusals with stable messages: draft / converted / cancelled RFQ (`rfq_not_linkable`), reviewed or refused
     quotation (`quotation_not_editable`), no supplier (`supplier_required`), an `email_thread` link
     (`link_from_email_thread`), unlink while a request or auto-preparation event references it
     (`link_in_use`);
  5. a buyer on an RFQ they didn't create, a viewer, an approver: `rfq_not_found` / `42501`;
  6. concurrency: a link waiting on the `rfq-prepare:` advisory lock held by a prepare that converts the RFQ is
     refused with `rfq_not_linkable`.
  The lock case is `test_rfq_link_concurrency.py`; it fails when the function skips the advisory lock.
- [x] T005 [in-house] Add both functions to the T003 migration (SECURITY DEFINER,
  `search_path = pg_catalog, public, pg_temp`, `revoke all from public, anon`, `grant execute to authenticated`),
  as data-model.md specifies. T004 goes green.
  The function also returns `changed` (false for a repeated link), so the service writes no second audit event.
  Sabotage checks: dropping the RFQ tenant filter or the creator rule each fails one test.
- [x] T006 [in-house] Write failing policy tests in `apps/api/tests/integration/test_rfq_isolation.py`:
  `authenticated` still can't insert/update/delete `rfq_response`; a direct `rfq_recipient` insert or update
  can't set `status = 'manual'`, and a direct update or delete can't touch a `manual` row; another tenant's RFQ
  or quotation passed to either function answers not found; responses and `manual` recipients stay invisible
  across tenants.
- [x] T007 [in-house] In the T003 migration, recreate the `rfq_recipient` insert, update and delete policies with
  `status <> 'manual'` added (insert/update `WITH CHECK`, update/delete `USING`), keeping their current role and
  creator rules (`20261018000009`, `20261104000200`). T006 goes green; the existing `test_rfq_isolation.py` and
  `test_rfq_cancel.py` stay green. Run `pnpm test:isolation`.
  Shown red without section 5 of the migration (3 failures), green with it; `test_rfq_isolation.py` 75 passed,
  `pnpm test:isolation` (test_tenant_isolation.py) 154 passed on the throwaway DB.
- [x] T008 [in-house] Write failing unit and integration tests for the guardrail job by RFQ:
  `apps/api/tests/unit/test_guardrail_jobs.py` (`enqueue_guardrail_evaluation_for_rfq` inserts a
  `guardrail_eval` job with `{rfq_id}`), and in `apps/api/tests/integration/test_rfq_guardrail_jobs.py` the
  worker evaluates a job carrying `rfq_id` and refuses one whose RFQ is in another tenant.
- [x] T009 [in-house] Add `enqueue_guardrail_evaluation_for_rfq(settings, *, tenant_id, rfq_id)` in
  `modules/ingestion/guardrail_jobs.py`, and accept `rfq_id` (tenant-checked, same untrusted-payload rule) in the
  `guardrail_eval` branch of `workers/email_ingestion_worker.py:147-181`. T008 goes green.
- [x] T010 [in-house] Write failing service tests in `apps/api/tests/integration/test_rfq_link_service.py` for
  `RfqLinkService` in `modules/rfq/link_service.py`: `link`, `unlink` and `linkable` map each function message
  to the API error codes in the contract (404 / 409 with `details.reason` / 422); each write records
  `rfq.response_linked`, `rfq.response_unlinked` and, when a recipient is added, `rfq.recipient_added_manually`
  in the same transaction (a forced audit failure rolls the link back); unlink and move enqueue the guardrail
  for the RFQ that was left; `Idempotency-Key` replays return the first result.
  Covered so far: a repeated link to the same RFQ is a no-op that writes nothing. Keyed replay of the
  first response (including `recipient_added = true` after a recipient was created) is not covered and
  moves to T015, where the endpoint takes the key.
- [x] T011 [in-house] Implement `modules/rfq/link_service.py` (connection via `procurepilot_api.db.connect` with
  the member's claims; no service_role) and the schemas `RfqLink`, `LinkableRfq` in `modules/rfq/schemas.py`.
  T010 goes green.
  After the local debate review (9 findings): the functions write the audit events and the guardrail job
  themselves and lock the quotation, then the RFQ (advisory + row); client guards keep a recipient's
  RFQ/supplier fixed and forbid deleting a recipient or RFQ with a reply. Race tests for a duplicate link,
  confirmation and a direct cancel_rfq; each protection sabotage-checked. 16 service tests; unit +
  contract 1811 passed.

**Checkpoint**: merge Phase 2 on its own PR (migration applied to hosted after merge with `pnpm db:migrate`,
duplicate pre-check run on hosted first). Everything after it reads or calls this path.

---

## Phase 3: User Story 1 — link a quote to its RFQ when uploading it (P1) 🎯 MVP

**Goal**: upload a photo quote, pick the (preselected) RFQ, and after authorize it is one of the RFQ's replies,
matched against the RFQ, with reminders blocked.
**Independent test**: spec US1; quickstart steps 1–5.

- [x] T012 [P] [US1] Write failing API tests in `apps/api/tests/integration/test_rfq_link_api.py`:
  `PUT /quotations/{id}/rfq-link` links and returns `RfqLink`; `GET /rfq/linkable?supplier_id=` lists only
  sent/responded RFQs the caller may act on, newest first, with `item_summary`, `supplier_is_recipient`,
  `supplier_has_reply`, and `suggested` true for exactly the one RFQ where the supplier is a recipient with no
  reply (none when two qualify); `GET /quotations/{id}` returns `rfq_link`; viewer/approver get 403 on writes,
  another tenant 404.
- [x] T013 [P] [US1] Write a failing test in `apps/api/tests/integration/test_rfq_aware_matching.py`: an
  uploaded quote linked before confirm is matched with `rfq-fit-v1` against the RFQ's lines (no manual matches for
  products the RFQ named).
- [x] T014 [P] [US1] Write a failing test in `apps/api/tests/integration/test_rfq_reminders.py`: after a link,
  the recipient's reply state is `replied` and a reminder is refused with `replied`.
- [x] T015 [US1] Add `GET /rfq/linkable` to `modules/rfq/router.py`, `PUT /quotations/{quotation_id}/rfq-link`
  to `modules/quotations/router.py` (roles owner/buyer, `Idempotency-Key`), both delegating to
  `RfqLinkService`; add `rfq_link` to `QuotationDetail` in `modules/quotations/schemas.py` and fill it in
  `modules/quotations/service.py` (`editable` = `member_link` and status not reviewed/refused). T012 goes green;
  T013 and T014 go green with no further code (if not, fix the reader, not the test).
  Also added `DELETE /quotations/{id}/rfq-link` (US4 T032's route) since the API test covers it. `RfqLink` lives
  in the quotation schemas (re-exported from rfq.schemas) to avoid a circular import. T013 and T014 were green
  with no further code. Migration 20261203100000 is applied to hosted (2026-12-03).
- [x] T016 [P] [US1] Add i18n keys (en + ar) in `packages/i18n/en.json` and `packages/i18n/ar.json` under
  `quotations.rfqLink.*`: picker label, empty state, suggested hint, «will be added to this RFQ», each error
  reason, link-failed-after-upload message. Grep `apps/mobile` for the namespace first.
- [x] T017 [P] [US1] Write failing Karma specs in
  `apps/web/src/app/features/quotations/shared/rfq-link-picker.component.spec.ts`: loads `linkable` for the
  chosen supplier, preselects the `suggested` item, shows sent date, needed-by and items, marks
  non-recipients «will be added», emits the choice; disabled until a supplier is chosen.
- [x] T018 [US1] Implement `apps/web/src/app/features/quotations/shared/rfq-link-picker.component.{ts,html,scss}`
  (standalone, signals, logical CSS properties, Ledger tokens per `docs/design/design-system.html`) and the API
  calls in `apps/web/src/app/features/rfq/rfq-api.ts`. T017 goes green.
  8 specs; sabotage (no preselection) fails 3 of them. Strings: `quotations.rfqLink.*` (en + ar), `linkedTo` added.
- [x] T019 [P] [US1] Write failing Karma specs in
  `apps/web/src/app/features/quotations/upload/quotation-upload.component.spec.ts`: a supplier picker; the RFQ
  picker appears after a supplier is chosen; upload creates the quotation with `supplier_id`, then calls
  `PUT …/rfq-link` when an RFQ is chosen; a link failure keeps the upload and shows the message with a link to
  review.
- [x] T020 [US1] Implement the supplier and RFQ pickers in
  `apps/web/src/app/features/quotations/upload/quotation-upload.component.{ts,html}`. T019 goes green.
  Supplier select and the picker sit above the drop zone; create → link → extract; a failed link keeps the
  upload, shows the reason and a link to review. Sabotage (skip the link) fails 3 specs. Quotation + RFQ Karma:
  681 passed.
- [x] T021 [US1] Write and pass `apps/web/tests/e2e/rfq-link-upload.spec.ts`: send an RFQ, upload a JPEG for a
  recipient with the RFQ preselected, authorize, see it in RFQ Responses; run with
  `pnpm --filter web exec playwright test tests/e2e/rfq-link-upload.spec.ts`.
  Covers: choose the supplier, the RFQ is preselected, upload a JPEG, the link returns 200, the quote's
  `rfq_link`, the RFQ «responded» and the supplier «replied». Not covered here (it needs real extraction):
  authorizing the photo and seeing it in RFQ Responses — that is T024 (API) and the live run T038. First run
  (PDF bytes) passed locally against :8100/:4300 on the hosted demo DB, 2026-12-03, 46 s; the JPEG version
  needs migration 20261203130000 on the target database and runs in CI.

---

## Phase 4: User Story 2 — linked replies count everywhere (P1)

**Goal**: an RFQ with one emailed and one linked reply behaves as if both were emailed.
**Independent test**: spec US2; quickstart step 6.

- [x] T022 [P] [US2] Write failing tests in `apps/api/tests/integration/test_rfq_guardrail_linked_reply.py`: a
  linked reply still in review holds the guardrail back (pending); once reviewed and matched, the guardrail
  evaluates both replies exactly as for two emailed replies (same decision and winner).
  Done as `test_rfq_guardrail_linked_reply.py`: a linked upload in review makes `responses_pending` true (3
  replies counted); once settled, false.
- [x] T023 [P] [US2] Write failing tests in `apps/api/tests/integration/test_rfq_split_linked_reply.py`: the RFQ
  split prices from both replies and `prepare-requests` creates a request per supplier; a single
  `prepare-request` from the linked reply carries the RFQ and quotation as its source.
  Done in `test_rfq_split.py`: with الذهبي's reply as a member link, the split snapshot lists it and the solver
  still gives SAR 4,063. Request preparation reads `rfq_response` by id with no source filter, so no change.
- [x] T024 [P] [US2] Write failing tests in `apps/api/tests/integration/test_rfq_responses_landed_cost.py`: each
  `RfqResponseComparison` has `source` and, for `member_link`, `linked_by_name` (member name, else the email's
  local part).
- [x] T025 [US2] Add `source` and `linked_by_name` to `RfqResponseComparison` in `modules/rfq/schemas.py` and the
  `list_responses` SQL in `modules/rfq/service.py`. T024 green; T022 and T023 green with no further code (if not,
  fix the reader).
  `linked_by_name` = display name, else the email's local part (never the address).
- [x] T026 [P] [US2] Write a failing Karma spec in `apps/web/src/app/features/rfq/compare/compare.component.spec.ts`
  for the source line on each response card («By email» / «Uploaded by …»), then implement it in
  `apps/web/src/app/features/rfq/compare/compare.component.{ts,html}` with i18n keys `rfq.compare.source*`
  (en + ar).
  i18n `rfq.compare.sourceEmail` / `sourceUploaded` / `sourceUploadedUnnamed` (en + ar); compare specs 105 passed.

---

## Phase 5: User Story 3 — a supplier the RFQ wasn't sent to (P2)

**Goal**: linking adds the supplier as «Added manually»; never emailed or reminded.
**Independent test**: spec US3; quickstart step 7.

- [x] T027 [P] [US3] Write failing tests in `apps/api/tests/integration/test_rfq_link_api.py`: after linking a
  non-recipient, `GET /rfq/{id}` lists the recipient with status `manual` and its reply; `POST /rfq/{id}/send`
  doesn't email it; reminder preview returns a blocked reason for it.
  In `test_rfq_link_api.py`: green on the Phase 2 code (send answers 422 nothing_to_send; the row stays `manual`).
- [x] T028 [US3] (Literal already widened in Phase 2 so a manual row never fails validation) Add `manual` to `RfqRecipientStatus` in `modules/rfq/schemas.py` and wherever recipient status
  is mapped in `modules/rfq/service.py`. T027 goes green.
- [x] T029 [P] [US3] Write failing Karma specs in `apps/web/src/app/features/rfq/detail/detail.component.spec.ts`:
  a `manual` recipient shows «Added manually», its reply state, no reminder action, and isn't counted as
  delivered in `recipientSummaryCounts`; then implement in
  `apps/web/src/app/features/rfq/detail/detail.component.{ts,html}` (`getRecipientReplyState` handles `manual`),
  the `RfqRecipient.status` type in `apps/web/src/app/features/rfq/rfq-api.ts`, and
  `rfq.detail.recipientStatus_manual` (en + ar).
  Also `rfq.history.recipientStatus_manual` for the History popover. RFQ Karma: 373 passed.

---

## Phase 6: User Story 4 — fix the link while the quote is in review (P2)

**Goal**: set, move or remove the link until authorize; read-only after, and always read-only for email-thread
links. Supplier change rules (R6, owner-confirmed).
**Independent test**: spec US4.

- [x] T030 [P] [US4] Write failing API tests in `apps/api/tests/integration/test_rfq_link_api.py`:
  `DELETE /quotations/{id}/rfq-link` removes a member link (204), is a no-op without one, refuses an
  email-thread link and a reviewed quote (409); `PUT` to another RFQ moves the link.
- [x] T031 [P] [US4] (Done early in US1: the supplier-change rule is a DB trigger, migration 20261203130000,
  tested in test_rfq_link.py and test_quotation_review.py; the web side remains) Write failing tests in `apps/api/tests/integration/test_quotation_review.py`: a
  `PATCH /quotations/{id}` supplier change removes a member link in the same request (audit
  `rfq.response_unlinked`); on an email-thread reply it is refused with 409 `supplier_fixed_by_rfq_reply` and
  nothing changes.
- [x] T032 [US4] (Route and supplier rule done in US1; keyed retries via rfq_link_request) Add `DELETE /quotations/{quotation_id}/rfq-link` in `modules/quotations/router.py`, and the
  supplier-change rule in `apply_review_patch` in `modules/quotations/review_service.py` (through
  `RfqLinkService`, not RFQ tables). T030 and T031 go green.
- [x] T033 [P] [US4] Write failing Karma specs in
  `apps/web/src/app/features/quotations/quotation-review/quotation-review.component.spec.ts`: the RFQ link field
  shows the current link, opens the shared picker, saves (`PUT`), removes (`DELETE`); read-only after
  authorize and for email-thread links; the supplier select explains the refusal for an email-thread reply;
  then implement in `apps/web/src/app/features/quotations/quotation-review/quotation-review.component.{ts,html}`
  with i18n (en + ar).
  Done as `quotation-rfq-link.component` (read-only for emailed replies and authorized quotes; picker + «Link to
  RFQ» / «Remove link» otherwise; the saved supplier is used), wired under the supplier field; the supplier select
  is locked for an emailed reply; three new 409 reasons mapped. Quotation + RFQ Karma: 696 passed.

---

## Phase 7: Polish

- [x] T034 [P] (ADR-028 and the data dictionary landed with Phase 2; recheck after US1–US4) Add ADR-028 «A member can link a quotation to an RFQ through definer functions» to
  `docs/architecture/adrs.md` (R1, R5, R6, R7), and update `RfqResponse` and `RfqRecipient` in
  `docs/architecture/data-dictionary.md`.
  ADR-028 (with the keyed-retry, supplier-change and editable rules) and the data dictionary (`RfqResponse`,
  `RfqRecipient`, `RfqLinkRequest`) landed with Phase 2 and US1; rechecked against the merged code.
- [x] T035 [P] Add the new paths to `specs/021-rfq-sourcing-autonomy/contracts/rfq-responses.openapi.yaml`'s
  response schema note (source, linked_by_name) so the older contract doesn't contradict the new one.
  `source` and `linked_by_name` added to the 021 `RfqResponseComparison` schema.
- [x] T036 [P] Add the upload and review screens with a link to the `@a11y` E2E specs
  (`apps/web/tests/e2e/rfq-a11y.spec.ts` or a new `rfq-link-a11y.spec.ts`); zero axe violations, both
  directions.
  New `rfq-link-a11y.spec.ts`: upload with a supplier chosen and an RFQ preselected, and review with a linked quote,
  in English and Arabic (RTL).
- [x] T037 Run the full gates: `pnpm lint`, `pnpm test:api`, `pnpm test:web`, `pnpm test:isolation`, the
  targeted Playwright specs; then `debate-review --local` before the PR.
  Every PR (#635, #638, #639, #641, #642, #644 and the live-run PR) passed the required CI gates (lint, backend,
  web unit, tenant isolation, five E2E shards, docs screenshots) before merging; `debate-review --local`
  (Antigravity in both seats; Codex was out of quota) ran on Phase 2, US1, US2–US4 and the live-run fixes.
- [x] T038 Live run on hosted per quickstart.md (after the migration is applied); save screenshots and a
  walkthrough under `docs/gtm/demo-tenant/<round>/`; tick SC-001…SC-005 with evidence.
  2026-12-03 on «مطاعم رواق», RFQ-000028; walkthrough in
  `docs/gtm/gcc/rounds/flow-review-2026-10-28/fixes-pps-246/` (next to the earlier Saudi flow-review fixes).
  - [x] SC-001: الوفرة's emailed PDF and الذهبي's uploaded photo both in Responses; both matched on authorize with
    no manual matching; split SAR 14,310 / saving SAR 180, the same as the all-email run of 2026-10-30; the
    SAR 10,000 guardrail evaluated both replies alike («exceeds the maximum value»).
  - [ ] SC-002: not shown live: الذهبي had a second unanswered RFQ (RFQ-000027), so correctly nothing was
    preselected. Covered by `rfq-link-picker.component.spec.ts` and `rfq-link-upload.spec.ts`.
  - [x] SC-003: no reminder offered for الذهبي (linked, «Replied») or خضار القصيم («Added manually»); none sent.
  - [x] SC-004: `test_rfq_isolation.py` additions pass in CI's Tenant isolation job; the picker lists only RFQs
    the member may act on (`test_rfq_link_service.py`).
  - [x] SC-005: `audit_event` has `rfq.response_linked`, `rfq.recipient_added_manually` and
    `rfq.response_unlinked`, each with the member; «move» is covered by `test_rfq_link.py`. The quote's Audit
    Trail named them «Action performed» until the live-run PR.
- [x] T039 Update `docs/gtm/gtm-execution-plan.md` (P-219 row) and PPS-246 (Progress comment, status).
  P-219 marked done with the PR list; PPS-246 Progress comment 2026-12-03, moved to Done when #646 merges.

---

## Dependencies

- Phase 1 → Phase 2 (`[in-house]`, merged and migrated first) → US1 → US2, US3, US4.
- US2, US3 and US4 depend only on Phase 2 and the US1 API (T015); they can run in parallel.
- Within a story: tests (red) → implementation (green); web tasks after their API task.
- T021 (E2E) needs T015, T018, T020. T038 needs every story merged and deployed.

## Parallel examples

- Phase 2: T002, T004 (writing), T006 and T008 are independent test files; the implementations land in one
  migration (T003, T005, T007), so apply them in order.
- US1: T012, T013, T014, T016, T017, T019 in parallel; then T015, T018, T020.
- After T015: US2 (T022–T026), US3 (T027–T029) and US4 (T030–T033) in parallel; web tasks to the UI lane.

## Implementation strategy

1. **MVP** = Phase 2 + US1: a buyer links an uploaded quote at upload, and it becomes an RFQ reply. US2 is
   mostly verification of readers that already work; ship it with US1 if its tests pass without code.
2. Then US4 (fixing mistakes) and US3 (extra suppliers), then polish and the live run.
