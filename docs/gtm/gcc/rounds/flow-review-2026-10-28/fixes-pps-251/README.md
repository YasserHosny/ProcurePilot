# Flow review 2026-10-28 — delivery scored from receipts, checked live (PPS-251)

Since PPS-247, submitting a purchase order records its purchases as «ordered», so new orders no longer moved a
supplier's fulfilment rate. [#683](https://github.com/YasserHosny/ProcurePilot/pull/683) (ADR-029, amended)
scores delivery from what arrived instead:
- An order earns the share of each line's quantity received by its expected date, averaged over its lines.
- It is scored once it is due, or once all of it has arrived.
- Scorecard rule `supplier-scorecard-v1.1`.

No migration.

Checked on hosted on 2026-12-05, after the deploy of 199e3e77, on «مطاعم رواق» as the owner, through Claude in
Chrome. Arabic UI. No email addresses are visible in these screenshots. The supplier is الذهبي للتموين, on its
scorecard's 6-month window.

## The run

1. **Before:** Fulfilment Rate (معدل الوفاء) is **50.0%** over **5** records, and the risk score is 24.9%.

   ![Scorecard before: Fulfilment Rate 50.0% over 5 records](01-scorecard-before.jpg)

2. **PO-000022, received in full.** One line: أرز بسمتي (كيس 10 كجم) × 2 packs at SAR 70.
   - Placed 2026-12-02, expected 2026-12-03, then submitted.
   - Delivery recorded (GRN-PPS251-A) dated 2026-12-03, its due date: 2 of 2 packs, so it shows 100% received.

   ![PO-000022: received, 100%](02-po-000022-received-in-full.jpg)

3. **The scorecard rises** to **58.3%** over **6** records, with no «Record outcome» step: (2.5 + 1) / 6. The risk
   score falls to 22.8%.

   ![Scorecard after the full receipt: 58.3% over 6 records](03-scorecard-after-full-receipt.jpg)

4. **PO-000023, a short receipt.** The same order, but the delivery (GRN-PPS251-B, dated 2026-12-03) has **1 of
   2** packs, so it is partially received (50%).

   ![PO-000023: partially received, 50%](04-po-000023-short-receipt.jpg)

5. **The scorecard falls** to **57.1%** over **7** records: (3.5 + 0.5) / 7.

   ![Scorecard after the short receipt: 57.1% over 7 records](05-scorecard-after-short-receipt.jpg)

6. **Read-only checks on hosted:**
   - **The merged scorer** (`offers/delivery_scoring.py` at `origin/main`) returns seven deliveries with a mean
     of **0.5714**, matching the screen:

     | Order | Score | Why |
     |---|---|---|
     | PO-000022 | 1 | its receipt line |
     | PO-000023 | 0.5 | its receipt line |
     | PO-000016, PO-000021 | 1 | from their receipts |
     | PO-000020 | 0.5 | its «Partially Delivered» outcome (PPS-250); no receipt |
     | PO-000005, PO-000009 | 0 | overdue, nothing received |
   - **The snapshot:** today's snapshot carries rule `supplier-scorecard-v1.1`, and its `source_counts` include
     `purchase_order` and `delivery_receipt_line`.
   - **The gap from PPS-276:** only the first view of the day (50.0%) was saved. The 58.3% and 57.1% scorecards
     were computed and shown but not saved, because snapshots are unique per supplier, window and rule. That is
     the pre-existing gap PPS-276 tracks: offer comparison keeps the first risk of the day.

## What this shows

A full receipt raises the supplier's fulfilment rate and a short one lowers it, with no «Record outcome» step:
PPS-251's done-when.
