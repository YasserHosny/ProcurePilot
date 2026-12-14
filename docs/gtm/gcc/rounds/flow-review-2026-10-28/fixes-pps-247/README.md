# Flow review 2026-10-28 — savings recorded on submit, checked live (PPS-247)

Round-1 audit finding R1-M12: a purchase order's saving reached the ledger only when someone used «Record outcome»
on it, so every order nobody recorded was missing. The owner decided on 2026-12-03 (PPS-103 item 2) that submitting
an order records it. [#637](https://github.com/YasserHosny/ProcurePilot/pull/637) (ADR-029) records one pending
saving per order line on submit; cancelling or withdrawing the order appends a reversal, and the saving is kept in
history. Migration `20261203140000_saving_reversal.sql` was applied to hosted before the merge.

Checked on hosted on 2026-12-03, after the deploy of 8e95d26e, on «مطاعم رواق» as the owner, through Claude in
Chrome. English UI. No email addresses are visible in these screenshots.

## The run

1. **Before:** the Savings Ledger showed **14** verified outcomes (SAR 410) and **9** pending.
2. **Create and submit** PO-000018: الذهبي للتموين, one line, أرز بسمتي (كيس 10 كجم) × 1 pack at SAR 70.
   Nothing else was done on the order: no «Record outcome».

   ![PO-000018 submitted, SAR 70, one line of basmati rice](01-po-000018-submitted.jpg)

3. **The ledger after submit:** **10** pending. The new row is the order's line: baseline **SAR 72.17**
   («Last PO Price», the previous order's price for this pack), actual paid **SAR 70**, saving **+SAR 2.17**,
   «Calculated, not yet verified», recorded Dec 3, 2026. The verified totals don't change; a person still
   verifies the saving.

   ![Savings Ledger after submit: 10 pending, the new +SAR 2.17 row on top](02-ledger-after-submit.jpg)

4. **Cancel** PO-000018 («Yes, Cancel Order»): «Order cancelled.»
5. **The ledger after cancel:** back to **9** pending, verified unchanged at 14 (SAR 410); the +SAR 2.17 row is
   gone from the ledger.

   ![Savings Ledger after cancel: 9 pending again, verified totals unchanged](03-ledger-after-cancel.jpg)

6. **The database** (read-only query on hosted):
   - The saving is kept: pending, 2.1739 SAR, `purchase_record.recording_source = 'order_submitted'`.
   - One `saving_reversal` row: reason `order_cancelled`, `purchase_order_id` = PO-000018, `reversed_by` set.
   - The saving is absent from `current_saving_record`, the view every ledger, report and scorecard reads.
   - The order's audit trail: `orders.purchase_order_created` → `savings.order_savings_recorded` →
     `orders.purchase_order_submitted` → `savings.order_savings_reversed` → `orders.purchase_order_cancelled`.

PO-000018 stays in «مطاعم رواق»'s order history as a cancelled test order.

## Not checked here

- Withdrawing a submitted order (back to draft) and submitting it again. Covered by
  `test_saving_on_submit.py` (withdraw → edit → resubmit records a fresh saving).
- «Record outcome» on an auto-recorded line: it shows «Outcome already recorded». Correcting the figures is
  PPS-250.
