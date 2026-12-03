# Implementation Plan: Link an Uploaded Quotation to the RFQ It Answers

**Branch**: `026-link-uploaded-quote-to-rfq` | **Date**: 2026-12-03 | **Spec**: [spec.md](spec.md)
**Tracking**: Jira PPS-246 (P-219) · `docs/gtm/gtm-execution-plan.md`

## Summary

A buyer links a quotation that isn't an RFQ reply (uploaded, or emailed outside the RFQ thread) to the RFQ it
answers. The link creates the same `rfq_response` row the email path creates, so every downstream reader
(Responses, RFQ-aware matching, the guardrail, split and prepare, reply state, reminders) picks it up with no
change (research R4, R8).

**Write path (in-house: tenancy).** Two SECURITY DEFINER functions, `link_quotation_to_rfq` and
`unlink_quotation_from_rfq`, do the link, the recipient and the RFQ status in one statement under the RFQ's
existing preparation lock (R1–R3). A supplier the RFQ wasn't sent to becomes a recipient with the new status
`manual`: never emailed, never reminded (R5). `rfq_response` records how a reply arrived (`email_thread` or
`member_link`) and who linked it; only member links can move or be removed, and only until confirm (R4, R6). A
quotation answers at most one RFQ (R7).

**API.** `PUT`/`DELETE /quotations/{id}/rfq-link` and `GET /rfq/linkable?supplier_id=` (R9). Each write
records an audit event in the same transaction (R10). Removing or moving a link re-queues the guardrail for
the RFQ it left (R8).

**Web.** Upload gains a supplier picker and an RFQ picker (preselected when exactly one RFQ fits). Review shows
the link, editable until authorize. Responses marks how each reply arrived. RFQ Details shows «Added
manually» recipients with no reminder action.

## Technical Context

**Language/Version**: Python 3.12 (`apps/api`), TypeScript 6 / Angular 22 (`apps/web`)
**Primary Dependencies**: existing only
**Storage**: Supabase Postgres 17. One migration (data-model.md):
- `rfq_response.source`, `rfq_response.linked_by_membership_id`, unique `(tenant_id, quotation_id)`;
- `rfq_recipient.status` adds `manual`, with a check and recreated client policies that keep `manual`
  function-only;
- the two definer functions.

**Testing**:
- pytest on a throwaway DB: new `test_rfq_link.py` (every rule, refusal and side effect; the lock against a
  concurrent prepare); additions to `test_rfq_isolation.py` (cross-tenant not found, roles, direct writes
  still refused), `test_rfq_reminders.py` (`manual` never remindable), `test_rfq_aware_matching.py` (a linked
  upload matches against the RFQ), `test_quotation_review.py` (supplier change unlinks / is refused);
- unit tests for the picker's `suggested` rule and the API error mapping;
- Karma for the upload, review, compare and RFQ detail components;
- Playwright `tests/e2e/rfq-link-upload.spec.ts` (upload a JPEG, link, authorize, see it in Responses);
- `pnpm test:isolation`, `pnpm test:a11y` for the changed screens.

**Target Platform**: hosted web + API + email-ingestion worker (guardrail jobs)
**Project Type**: web service + SPA + worker
**Performance Goals**: link or unlink completes in < 1 s on hosted (one function call + one audit insert in one
transaction); the picker loads in < 1 s for a supplier with up to 50 open RFQs.
**Constraints**:
- no client write grant on `rfq_response`;
- tenancy from the JWT claim; not found, never forbidden, across tenants and for RFQs the caller can't act on;
- `Idempotency-Key` on both writes; relinking to the same RFQ is a no-op;
- en + ar strings, RTL.

**Scale/Scope**: 1 migration (2 functions), 3 endpoints, 3 changed read models, 1 worker payload variant,
4 web screens. No mobile change (the app doesn't read RFQ recipients).

## Constitution Check

| Principle | Check | Status |
|---|---|---|
| I. Evidence over assertion | A linked reply records who linked it and when; Responses shows the source; three audit actions. A saving from a linked reply traces to its uploaded document, as for email. | Pass |
| II. Deterministic normalisation | No change to landed cost, VAT or packs; RFQ-aware matching runs unchanged (`rfq-fit-v1`). | Pass |
| III. Human authority | Nothing links without the buyer's confirmation; the suggestion only preselects. No email is sent to a manual recipient. | Pass |
| IV. Every insight ends in an action | The upload's failure state links to review to retry; Responses keeps its Split / Prepare actions. | Pass |
| V. Tenant isolation | Writes only through definer functions that check tenant, live role and RFQ ownership; RLS unchanged for reads; `manual` can't be set by direct writes; isolation tests added. **In-house, not delegated.** | Pass |
| VI. Modular monolith | Quotations calls RFQ through `RfqService` (link/unlink), not RFQ tables; no new service. | Pass |
| VII. Money, tax, language | No money change; every new string in `packages/i18n` en + ar; RTL checked on the pickers and chips. | Pass |

Re-checked after Phase 1 design: no change. One owner-visible behaviour change is noted in Complexity Tracking.

## Project Structure

### Documentation (this feature)

```text
specs/026-link-uploaded-quote-to-rfq/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/rfq-link.openapi.yaml
├── checklists/requirements.md
└── tasks.md              # /speckit.tasks
```

### Source Code

```text
supabase/migrations/<ts>_rfq_response_member_link.sql     # in-house
apps/api/src/procurepilot_api/
├── modules/rfq/
│   ├── link_service.py        # new: link / unlink / linkable, error mapping, audit
│   ├── router.py              # GET /rfq/linkable
│   ├── schemas.py             # LinkableRfq, RfqLink, RfqRecipientStatus += manual, response source
│   └── service.py             # list_responses: source + linked_by_name; get_detail: manual recipients
├── modules/quotations/
│   ├── router.py              # PUT/DELETE /quotations/{id}/rfq-link
│   ├── schemas.py             # QuotationDetail.rfq_link
│   └── review_service.py      # supplier change: unlink member link / refuse for email thread
├── modules/ingestion/guardrail_jobs.py      # enqueue by rfq_id
└── workers/email_ingestion_worker.py        # guardrail_eval accepts rfq_id (tenant-checked)
apps/api/tests/integration/{test_rfq_link.py, test_rfq_isolation.py, test_rfq_reminders.py,
                            test_rfq_aware_matching.py, test_quotation_review.py}
apps/web/src/app/features/
├── quotations/upload/quotation-upload.component.*         # supplier + RFQ pickers
├── quotations/quotation-review/quotation-review.component.* # RFQ link field
├── quotations/shared/rfq-link-picker.component.*          # new, used by both
├── rfq/compare/compare.component.*                        # source chip
├── rfq/detail/detail.component.*                          # manual recipient, no reminder
└── rfq/rfq-api.ts
apps/web/tests/e2e/rfq-link-upload.spec.ts
packages/i18n/{en,ar}.json
docs/architecture/{adrs.md (ADR-028), data-dictionary.md (RfqResponse, RfqRecipient)}
```

**Structure Decision**: the existing modular monolith and SPA. The link logic lives in the RFQ module
(`link_service.py`) because it owns `rfq_response` and `rfq_recipient`; the quotations router delegates to it.

## Delegation

- **In-house (orchestrator)**: the migration, both functions, the recreated recipient policies,
  `test_rfq_isolation.py` additions, `link_service.py` (it calls the definer and writes audit), the worker
  payload change.
- **Can be delegated after the in-house part is merged**: the web pickers, compare chip and detail changes
  (UI lane), i18n strings, the Playwright spec, docs. Briefs forbid migrations and credential files.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
|---|---|---|
| New recipient status `manual` | A supplier added by a link was never emailed; `sent` would make reminders and «delivered» counts wrong (R5) | A boolean beside `sent`: every reader of `sent` would need a second check |
| Supplier change refused on an email-thread reply | The thread fixes the supplier; today the change is silently allowed and leaves quote and recipient disagreeing (R6) | Allowing it: the RFQ would list the reply under the wrong supplier. **Owner to confirm** (behaviour change for emailed replies) |
| Guardrail job by `rfq_id` | After an unlink, no `rfq_response` remains to resolve the RFQ from (R8) | Skipping re-evaluation: an RFQ held back by the removed reply would never fire until the next match decision |
