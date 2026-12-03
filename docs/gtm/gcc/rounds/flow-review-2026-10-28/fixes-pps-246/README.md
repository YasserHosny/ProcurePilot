# Spec 026 live run — a WhatsApp quote linked to its RFQ (PPS-246), 2026-12-03

The round-1 question was whether a quote that arrives outside email (a WhatsApp photo, a forwarded PDF) can
count as an RFQ reply. Spec 026 answers it; this is its quickstart run (T038) on the hosted Saudi workspace
«مطاعم رواق», signed in as the owner, after US1–US4 were deployed (#638, #639, #641, #642).

RFQ-000028: rice 60, oil 30, sugar 30, flour 45 (packs) to الذهبي للتموين and الوفرة للمواد الغذائية, needed by
10/12/2026. الوفرة replied by email from the owner's Gmail send-as alias, threaded on the RFQ message, with
`WF-2026-0765-L` (SAR 14,565). الذهبي's `DH-26-1241-L` (SAR 14,490) came as a WhatsApp photo
`IMG-20261203-WA0031.jpg` and was uploaded. A third quote, from خضار القصيم الطازجة (`QV-2026-0318-L`, sugar and
flour, SAR 5,085), was uploaded and linked to show a supplier the RFQ was not sent to. Quotes are generated
like the earlier rounds' ([`../../../setup/quotes/gen_quotes_review.py`](../../../setup/quotes/gen_quotes_review.py),
scale 3, suffix «-L»; خضار القصيم's is the same template with two lines). Contact emails are masked in the screenshots.

## Steps

1. **RFQ sent** to الذهبي and الوفرة, four lines in packs.

   ![Create RFQ: four lines in packs, two suppliers](01-rfq-create-lines.jpg)

2. **الوفرة replies by email** with the PDF. It arrives as a reply «By email» within a minute.

3. **الذهبي's photo uploaded.** Choosing الذهبي opens the RFQ picker. Each RFQ is listed with its dates and
   first items so two can be told apart. Nothing was preselected here, correctly: الذهبي also has RFQ-000027 (sent
   the same morning) without a reply, and the suggestion only applies when exactly one RFQ is waiting (SC-002;
   covered by `rfq-link-picker.component.spec.ts` and `rfq-link-upload.spec.ts`). RFQ-000028 was chosen by hand.
   After the upload the page reads «Linked to RFQ-000028».

   ![Upload: the RFQ picker lists the supplier's open RFQs with their items](02-upload-picker-open.jpg)
   ![Upload: RFQ-000028 chosen](03-upload-rfq-chosen.jpg)
   ![Upload done: «Linked to RFQ-000028»](04-upload-linked.jpg)

4. **Review and authorize.** The photo read SAR 14,490, lines matching the stated total; four flagged fields
   (expiry, VAT-inclusive, 15%, total) confirmed as extracted.

   ![Review: arithmetic verified at SAR 14,490](05-review-dhahabi-verified.jpg)

5. **Responses.** Both replies on RFQ-000028, which reads Responded. الوفرة «By email», الذهبي «Uploaded by
   المالك» (the member who linked it). الذهبي's lines came back matched to the RFQ's catalogue products straight
   after authorize, with no separate matching step: RFQ-aware matching (spec 023) used the linked RFQ. Recipients:
   both «Replied», no reminder offered. The guardrail («Up to SAR 10,000») evaluated both replies.

   ![Responses: «Uploaded by المالك» on الذهبي's reply, lines matched](06-responses-uploaded-by.jpg)
   ![Recipients: both replied](07-recipients-both-replied.jpg)

6. **Split between suppliers.** Priced from both replies: **SAR 14,310** against الوفرة 14,565 and الذهبي 14,490,
   **saving SAR 180**. الوفرة gets oil and sugar (SAR 5,460), الذهبي rice and flour (SAR 8,850). These are the
   same figures as the all-email run of 2026-10-30
   ([`../fixes-pps-126-127/`](../fixes-pps-126-127/README.md)), so a linked upload prices exactly like an emailed
   reply. Stopped before «Prepare 2 requests».

   ![Responses: the split could save SAR 180](07b-responses-split-banner.jpg)
   ![Basket Split: SAR 14,310, saving SAR 180](08-split-result.jpg)

7. **A supplier the RFQ wasn't sent to.** Uploading خضار القصيم's quote against RFQ-000028, the picker says «This
   RFQ wasn't sent to this supplier. They'll be added to it.» After the upload they are a recipient «Added
   manually», «Replied», with no send time and no reminder.

   ![Upload: «They'll be added to it»](09-upload-will-be-added.jpg)
   ![Recipients: خضار القصيم «Added manually»](10-recipients-added-manually.jpg)

   **Unlinked in review.** On خضار القصيم's quote, still in review, the RFQ section reads «Linked to RFQ-000028»
   with «Link to RFQ» and «Remove link». «Remove link» empties the section (nothing is preselected again), and
   خضار القصيم drops off the recipients; RFQ-000028 stays Responded with its two emailed and uploaded replies.

   ![Review: the RFQ section on a linked quote](11-review-linked-qassim.jpg)
   ![Review: after «Remove link»](12-review-unlinked.jpg)
   ![Recipients after the unlink: two](13-recipients-after-unlink.jpg)


8. **Audit.** `audit_event` for RFQ-000028, in order: `rfq.sent` (member), `rfq.response_received` (system, the
   email), `rfq.response_linked` (member, الذهبي), `rfq.recipient_added_manually` and `rfq.response_linked`
   (member, خضار القصيم), then `rfq.response_unlinked` (member). The quote's own Audit Trail listed these three as
   «Action performed» (F3, fixed).

## Findings

| # | Finding | Status |
|---|---|---|
| F1 | The closed RFQ picker showed the selected RFQ's item list run into its dates («…Dec 10, 2026أرز بسمتي…»), also in its accessible name. The items are already listed under the field. The upload page's supplier field also stretched to the RFQ column's height (screens 03, 11). | **Fixed** in [#644](https://github.com/YasserHosny/ProcurePilot/pull/644): the closed field shows the reference and dates only |
| F2 | On a linked quote's own review, the picker warned «This supplier has already replied to this RFQ.» The reply it counted is this same quote (screen 11). | **Fixed** in this PR: no warning for the RFQ the quote is already linked to |
| F3 | The quotation's Audit Trail named the link events «Action performed». The member showed, the action didn't (SC-005). | **Fixed** in this PR: «Linked to an RFQ», «RFQ link removed», «Supplier added to the RFQ» (en + ar) |
| — | SC-002 (one waiting RFQ is preselected) could not be shown: الذهبي had a second unanswered RFQ, RFQ-000027. | Behaves as specified; covered by unit and E2E tests |
| — | The first Responses view after the upload read «By email» on الذهبي's reply; a reload after the US3 web deploy finished read «Uploaded by المالك», and the row was `member_link` throughout. Most likely the older web bundle. | Not reproduced |

