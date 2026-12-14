# Flow review 2026-10-28 — recording a confirmation and a receipt after PPS-265, checked live

Since [#676](https://github.com/YasserHosny/ProcurePilot/pull/676) (PPS-265, ADR-029 amendment), supplier
confirmations, delivery receipts and their lines are inserted only through the API, as `ledger_app`. A member's own
token against the database API reads them but can no longer insert them. Migration
`20261205100000_order_evidence_api_writes.sql` was applied to hosted before the merge. This check confirms that the
app's own path still works end to end.

Checked on hosted on 2026-12-05, after the deploy of 1551932e, on «مطاعم رواق» as the owner, through Claude in
Chrome. The account's UI was in Arabic. No email addresses are visible in these screenshots.

## The run

1. **A new test order**, so no existing order changed: a request for one pack of أرز بسمتي (كيس 10 كجم), SAR 88,
   noted «PPS-265 live check», submitted and approved, then converted to **PO-000021** (الذهبي للتموين) and submitted
   («مرسل»). Submitting recorded the order's automatic saving.
2. **Supplier confirmation** SO-PPS265, dated 05/12/2026, quantity 1, saved through «تسجيل التأكيد». The order moved
   to «مؤكد» and the supplier-confirmation card reads «متوفر».

   ![PO-000021 confirmed: supplier confirmation available, receipt pending](01-po-000021-confirmed.jpg)

3. **Delivery receipt** GRN-PPS265, dated 05/12/2026, the full quantity («استلام كل المتبقي»), saved through
   «تسجيل التسليم»: «تم حفظ إيصال التسليم.». The order moved to «مستلم», 100% received.

   ![PO-000021 received: both evidence cards available, 100% received](02-po-000021-received.jpg)

4. **The evidence timeline** lists the order's creation, the supplier confirmation and receipt GRN-PPS265.

   ![Evidence timeline: order created, confirmation recorded, receipt GRN-PPS265 recorded](03-evidence-timeline.jpg)

5. **On hosted** (read-only queries): PO-000021 is `received`, with confirmation SO-PPS265 and receipt GRN-PPS265,
   one line each. The audit trail has the order's creation, its saving, the submit and both status changes.
   `authenticated` has SELECT but no INSERT on the four evidence tables; `ledger_app` has INSERT.

## Result

Passed. Confirmations and receipts recorded in the app are written and move the order on as before. A member's own
token can no longer insert them directly. Not run: confirming delivery on the phone. It writes only the request and
its lines, never these tables.

PO-000021 stays in «مطاعم رواق» as test data, received and not closed.
