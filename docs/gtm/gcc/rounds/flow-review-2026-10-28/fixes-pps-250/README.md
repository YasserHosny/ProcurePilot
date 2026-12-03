# Flow review 2026-10-28 — correcting an automatic saving, checked live (PPS-250)

Since PPS-247, submitting a purchase order records a pending saving for each line, and «Record outcome» showed
such a line as already recorded, so a short delivery or a different price couldn't be entered.
[#658](https://github.com/YasserHosny/ProcurePilot/pull/658) (ADR-029, amended) lets «Record outcome» correct an
automatic saving while it is still pending: the saving gets a reversal with reason `corrected` and the entered
figures are recorded as a new manual saving, in one transaction. Migration
`20261203190000_saving_reversal_corrected.sql` was applied to hosted before the merge.

Checked on hosted on 2026-12-03, after the deploy of c272d736, on «مطاعم رواق» as the owner, through Claude in
Chrome. English UI. No email addresses are visible in these screenshots.

## The run

1. **Before:** the Savings Ledger showed **14** verified outcomes (SAR 410) and **9** pending.
2. **Create and submit** PO-000020: الذهبي للتموين, one line, أرز بسمتي (كيس 10 كجم) × 2 packs at SAR 70,
   SAR 140.

   ![PO-000020 submitted, SAR 140, two packs of basmati rice](01-po-000020-submitted.jpg)

3. **The ledger after submit:** **10** pending. The order's line was recorded automatically: baseline
   **SAR 144.35** («Last PO Price»), actual paid **SAR 140**, saving **+SAR 4.35**.

   ![Savings Ledger after submit: 10 pending, the new +SAR 4.35 row on top](02-ledger-after-submit.jpg)

4. **«Record outcome» on PO-000020:** the line starts **unticked** and reads «Recorded automatically when the
   order was submitted. Tick to replace it with the figures below.», with a link to the saving.

   ![Record outcome: the automatic line unticked, with the correction note](03-record-outcome-automatic-line.jpg)

5. **Correct it** to a short delivery: ticked, **15 kg**, **SAR 105**, delivery outcome «Partially Delivered»,
   then «Save 1 outcome».

   ![Record outcome: 15 kg, SAR 105, Partially Delivered](04-record-outcome-correction-entered.jpg)

6. **The ledger after the correction:** still **10** pending, so the line counts once. The row now shows the
   corrected figures: baseline **SAR 108.26**, actual paid **SAR 105**, saving **+SAR 3.26**. Verified totals are
   unchanged.

   ![Savings Ledger after the correction: 10 pending, the row shows SAR 105 and +SAR 3.26](05-ledger-after-correction.jpg)

7. **«Record outcome» again:** the line now reads «Outcome already recorded»; a manual saving can't be replaced
   this way.

   ![Record outcome: the corrected line is already recorded](06-record-outcome-already-recorded.jpg)

8. **The database** (read-only query on hosted):
   - The automatic saving is kept, unchanged: pending, `recording_source = 'order_submitted'`, 20 kg, SAR 140,
     delta 4.3478 SAR. It has one `saving_reversal`: reason `corrected`, naming PO-000020, `reversed_by` set.
     It is absent from `current_saving_record`.
   - The corrected saving: pending, `recording_source = 'manual'`, 15 kg, SAR 105, `partially_delivered`,
     delta 3.2609 SAR, current. Its `ordered_at` is 2026-12-03 00:00 UTC, the order date, as the automatic
     one's.
   - The order's audit trail: `orders.purchase_order_created` → `savings.order_savings_recorded` →
     `orders.purchase_order_submitted` → `savings.saving_corrected`.

PO-000020 stays in «مطاعم رواق» as a submitted test order with one pending corrected saving.

## Noticed in passing

- The confirmation toast reads «1 purchase outcomes recorded.» (plural for one). It predates PPS-250; P-187 fixed
  the same wording on the save button only.

## Not checked here

- A stale form after a withdraw and resubmit (409 `saving_changed`), a verified saving, key reuse and replays:
  covered by `apps/api/tests/integration/test_saving_on_submit.py`.
- A supplier bill already matched to the corrected purchase keeps its match: PPS-253.
