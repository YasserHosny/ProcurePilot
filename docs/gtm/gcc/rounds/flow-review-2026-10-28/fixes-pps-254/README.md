# Flow review 2026-10-28 — a reversed saving's evidence, checked live (PPS-254)

A saving that no longer counts (its order cancelled or withdrawn, or replaced by a correction through «Record
outcome») still opened on its Saving Evidence page as «Pending Verification», with a **Verify Saving** button that
returned 409. [#667](https://github.com/YasserHosny/ProcurePilot/pull/667) shows the reversal instead: why, when, the
order, and for a correction a link to the saving that replaced it. No migration.

Checked on hosted on 2026-12-04, after the deploy of 39746a67, on «مطاعم رواق» as the owner, through Claude in
Chrome. It uses PO-000020 from the [PPS-250 check](../fixes-pps-250/README.md): its automatic saving was corrected to
15 kg for SAR 105. No email addresses are visible in these screenshots.

## The run

1. **The automatic saving** (recorded on submit, SAR 140, +SAR 4.35): «Reversed: corrected», on Dec 3, 2026,
   **PO-000020** (a link to the order), «This saving no longer counts in the ledger, exports or reports.» and «View
   the saving that replaced it». There is no Verify button, and the status reads «Reversed».

   ![The automatic saving's evidence: Reversed: corrected, PO-000020, a link to the replacement, status Reversed](01-reversed-saving-evidence-en.jpg)

2. **«View the saving that replaced it»** opens the correction: 15 kg, SAR 105, +SAR 3.26, «Partially Delivered»,
   still «Pending Verification» with **Verify Saving**. It was not verified here, because verifying is permanent.

   ![The replacement saving: Pending Verification with Verify Saving, SAR 105, +SAR 3.26](02-replacement-saving-pending.jpg)

3. **Back** returns to the automatic saving's page, which still shows the reversal and no Verify button.
4. **Arabic:** the page reads right to left. The banner is «أُلغي التوفير: صُحّح» with the date, PO-000020 and
   «عرض التوفير الذي حلّ محله», and the status reads «مُلغى». The account was switched back to English afterwards.

   ![The same page in Arabic, right to left: أُلغي التوفير: صُحّح](03-reversed-saving-evidence-ar.jpg)

## Result

Passed. A reversed saving shows the reversal in English and Arabic and offers no Verify. A correction links to its
replacement, and Back returns to the saving in the URL. PPS-254 Done.
