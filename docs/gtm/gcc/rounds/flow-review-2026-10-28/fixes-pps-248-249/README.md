# Flow review 2026-10-28: RFQ History items and «Request withdrawn», checked live (PPS-248, PPS-249)

Two RFQs to the same suppliers looked identical on RFQ History, and a converted RFQ whose request was withdrawn still
said only «Converted». [#709](https://github.com/YasserHosny/ProcurePilot/pull/709) adds an **Items** column (the first
product and how many more), names the RFQ the same way in its breadcrumb, shows **Request withdrawn** next to
«Converted», and opens the RFQ from every History row. No migration.

Checked on hosted on 2026-12-07, after the deploy of 7a0ec3fe, on «مطاعم رواق» as the owner, through Claude in
Chrome. No data was changed: RFQ-000005 was converted and its only request had already been withdrawn. No email
addresses are visible in these screenshots.

## The run

1. **Arabic, RFQ History:** the **الأصناف** column reads «أرز بسمتي (كيس 10 كجم) و٣ أخرى», with the count in
   Arabic-Indic digits. In this workspace almost every RFQ starts with the same rice line, so the count tells rows
   apart. Further down, RFQ-000007 reads «دقيق (كيس 45 كجم) و٣ أخرى» and RFQ-000004 «طماطم (كرتون 6 كجم) و٢ أخرى».

   ![RFQ History in Arabic with the Items column](01-rfq-history-items-ar.jpg)

2. **«Request withdrawn»:** RFQ-000005 reads «محول» with «سُحب الطلب» next to it. The other converted RFQs, whose
   requests are ordered or still drafts, show nothing extra.

   ![RFQ-000005: محول with سُحب الطلب](02-rfq-history-request-withdrawn-ar.jpg)

3. **The row opens the RFQ:** clicking RFQ-000005 opened `/rfq/b81271cd-…` (RFQ Details), not the request. The
   breadcrumb reads «أرز بسمتي (كيس 10 كجم) و٢ أخرى · أُرسل ٢٨/١٠/٢٠٢٦ · ٨:٠٧ ص», the status «محول» with «سُحب
   الطلب», and the page still links to the request it was converted into.

   ![RFQ Details in Arabic: breadcrumb names the items, status محول with سُحب الطلب](03-rfq-details-ar.jpg)

4. **English:** the same page reads «أرز بسمتي (كيس 10 كجم) +2 more · Sent Oct 28, 2026 · 8:07 AM». The Arabic
   product name keeps its own direction inside the English sentence, and the status is «Converted · Request withdrawn».

   ![RFQ Details in English](04-rfq-details-en.jpg)

5. **English, RFQ History:** an **Items** column with «دقيق (كيس 45 كجم) +3 more» and RFQ-000005 «Converted / Request
   withdrawn». The account was switched back to Arabic and to the workspace it started in afterwards.

   ![RFQ History in English](05-rfq-history-en.jpg)

## Found and fixed

- **The reference wrapped** («RFQ-» / «000018») in English beside the new column at this width (screenshot 5). It
  now stays on one line.
- **The Arabic row name used a Latin comma** between the status and the marker: «محول, سُحب الطلب». It now comes from
  the strings («محول، سُحب الطلب»).

Both fixes are in the follow-up PR with this walkthrough.

## Result

Passed, with the two fixes above. Rows name their items in both directions, a converted RFQ whose request was
withdrawn says so next to «Converted», and every row opens the RFQ. PPS-248 and PPS-249 are Done once the
follow-up merges.
