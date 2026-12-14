# Flow review 2026-10-28 — a same-day scorecard change is saved, checked live (PPS-276)

**The problem:** a Supplier IQ scorecard is computed on every view, but v1 snapshots were unique per supplier, window
and rule, so only the day's first one was saved. Offer comparison weighs the latest snapshot's risk, so it kept the
first one until the next day. The [PPS-251 live check](../fixes-pps-251/README.md) showed it: the scorecard went 50.0%
→ 58.3% → 57.1%, and only 50.0% was kept.

**The fix:** [#691](https://github.com/YasserHosny/ProcurePilot/pull/691) (migration `20261206130000`):
- A snapshot carries a fingerprint of the computed scorecard.
- A new snapshot is appended whenever the fingerprint differs from the latest one for the same supplier and window.
- Refreshes of one supplier are serialized, read their evidence in one statement, and are timed by the database
  clock.

Checked on hosted on 2026-12-05 between 23:08 and 23:10 UTC, after the deploy of c7d8a902, on «مطاعم رواق» as the
owner, through Claude in Chrome. Arabic UI. No email addresses are visible in these screenshots. The supplier is
الذهبي للتموين, on its scorecard's 6-month window ending 2026-12-05.

## The run

1. **Before the deploy:** today's only snapshot was the 20:53 one: 50.0% over 5 records, risk 0.2490, no fingerprint.
2. **First view after the deploy (23:08:56):** 57.1% over 7 records, risk 23.1%. It is saved as a new, fingerprinted
   snapshot, and offer comparison now reads its risk (0.2314), not the 20:53 one.
3. **The same view again, nothing changed (23:09):** the same scorecard, and **no new snapshot**.

   ![The scorecard, unchanged: 57.1% fulfilment, risk 23.1%](01-scorecard-unchanged-view.jpg)

4. **A receipt the same day:** PO-000023's missing pack is received (GRN-PPS276-C, 1 pack, dated 2026-12-03, its due
   date), so the order is fully received.

   ![PO-000023: received, 100%](02-po-000023-received-in-full.jpg)

5. **The scorecard reopened (23:10:14):** fulfilment **64.3%**, risk **21.3%**. It is saved as a **new snapshot**.

   ![The scorecard after the receipt: 64.3% fulfilment, risk 21.3%](03-scorecard-after-receipt.jpg)

6. **Read-only on hosted**, the snapshots for this window and the risk offer comparison reads
   (`latest_supplier_risks`):

   | Computed (UTC) | Fingerprint | Fulfilment | Risk |
   |---|---|---|---|
   | 20:53:11 | none (saved before the deploy) | 0.5000 (5) | 0.2490 |
   | 23:08:56 | `56779e0a64…` | 0.5714 (7) | 0.2314 |
   | 23:10:14 | `3bdf75082b…` | 0.6429 (7) | 0.2135 |

   Offer comparison reads **0.2135**, the current score. Hosted's two partial indexes match the migration.

## What this shows

After a receipt, reopening the supplier's scorecard the same day updates the risk offer comparison uses: PPS-276's
done-when. An unchanged view writes nothing.
