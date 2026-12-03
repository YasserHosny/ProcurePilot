# Quickstart: Link an Uploaded Quotation to the RFQ It Answers

How to prove spec 026 works, locally and on hosted.

## Before you start

- Migrations: apply the 026 migration to a **throwaway DB** first (unmerged migration; see the
  throwaway-DB recipe in the team notes), then to hosted with `pnpm db:migrate` once merged. Before applying
  to hosted, run the duplicate check in the migration header against hosted
  (`select tenant_id, quotation_id, count(*) from rfq_response group by 1,2 having count(*) > 1`); it must
  return no rows.
- Export `TEST_DATABASE_URL` (session-mode port) for the DB tests.

## Automated checks

```bash
pnpm test:isolation   # runs test_tenant_isolation.py only; the RFQ RLS cases live in test_rfq_isolation.py below
uv run --project apps/api pytest apps/api/tests/integration/test_rfq_link.py apps/api/tests/integration/test_rfq_isolation.py apps/api/tests/integration/test_rfq_reminders.py apps/api/tests/integration/test_rfq_aware_matching.py -q
pnpm --filter web exec ng test --include='**/quotation-upload*' --include='**/quotation-review*' --include='**/rfq/compare/**' --include='**/rfq/detail/**' --watch=false
pnpm --filter web exec playwright test tests/e2e/rfq-link-upload.spec.ts
```

`test_rfq_link.py` covers, against a real DB: link, idempotent relink, move, unlink, every refusal
(draft/converted/cancelled RFQ, reviewed quote, email-thread link, supplier missing, in use), `manual`
recipient added and removed, `sent ↔ responded`, the advisory lock against a concurrent prepare, and that
send and reminders skip `manual`. `test_rfq_isolation.py` gains: another tenant's RFQ or quotation answers
not found; a viewer/approver can't link; a buyer can't link to an RFQ they didn't create; members still can't
write `rfq_response`, and a direct `rfq_recipient` insert or update can't set or change a `manual` row.

## Live check on hosted (SC-001 to SC-005)

On «مطاعم رواق» (never «مطاعم سند»), as `pp-sa-owner`, through the browser:

1. Send an RFQ for the round-1 lines to الذهبي and الوفرة, quantities over the guardrail limit (so the split is
   reachable until PPS-148 ships).
2. الوفرة replies by email (send-as alias, threaded).
3. Upload الذهبي's quote as a JPEG: choose الذهبي, check that the RFQ is preselected (SC-002), upload.
4. In review: the RFQ link is shown and editable. Authorize. Lines match against the RFQ with no manual
   matching (SC-001).
5. RFQ Details: الذهبي shows replied, no reminder action (SC-003); Responses shows «Uploaded by …» on
   الذهبي and «By email» on الوفرة.
6. **Split between suppliers**: priced from both replies; compare with the round-1 figures.
7. Upload a third quote from خضار القصيم and link it: the supplier appears «Added manually»; unlink it in
   review: the recipient disappears.
8. Audit trail shows link, unlink and recipient-added events with the member (SC-005).

Save full-size screenshots and a walkthrough under `docs/gtm/demo-tenant/<round>/` (no email addresses on
screen).
