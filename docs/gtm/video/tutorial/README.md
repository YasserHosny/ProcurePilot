# Restaurant tutorial video (draft 2, 2026-12-01)

A how-to video for restaurant owners and managers who are not technical: sign in, then one full purchasing round on
the hosted app, chapter by chapter. Plan and Yasser's decisions: [`plan.md`](plan.md). Narration and captions:
[`script.json`](script.json). Not a replacement for the v2.5 marketing demo.

**Status: draft 2 approved by Yasser on 2026-12-01 to share.** Video:
[`draft-2/procurepilot-tutorial-sa-ar-16x9-draft2-captions-only.mp4`](draft-2/procurepilot-tutorial-sa-ar-16x9-draft2-captions-only.mp4),
7:51, 1920×1080, captions and music only (no voiceover).

Draft 1 (2026-11-30) had a generated Saudi voice (Microsoft `ar-SA-HamedNeural`); Yasser found the voice too poor, so
draft 2 drops the voice and holds each caption for its reading time (3 to 11 s). A voiced version with ElevenLabs is
postponed; the free ElevenLabs plan is not licensed for commercial use, so a voiced cut needs a paid plan first.

## What it shows

| | |
|---|---|
| Workspace | «مطاعم رواق» on procurepilot.iron-sys.com (demo workspace, `is_demo`), Arabic interface, owner account |
| Round | RFQ-000025: rice ×20, oil ×10, sugar ×10, flour ×15 to الذهبي and الوفرة, needed by 07/12/2026 |
| Replies | الذهبي: WhatsApp-style photo `DH-26-1318`, SAR 4,685, sent as an email reply; الوفرة: PDF `WF/2026/0862`, SAR 4,710 (both from our own Gmail send-as aliases) |
| Compare | Smart Compare, oil ×10: الوفرة 1,420 recommended against الذهبي 1,470 |
| Split | SAR 4,605, 80 below the best single supplier: الذهبي rice + flour (2,845), الوفرة oil + sugar (1,760) |
| Approval | the split approved as one on the web Approval Queue; the phone app shown as a still from round A (labelled) |
| Orders | PO-000016 (الذهبي) and PO-000017 (الوفرة) submitted, delivery recorded (DN-1318, DN-0862), outcomes recorded |
| Ledger | 4 savings verified against the last PO prices; ledger total SAR 410 (all demo figures) |

Data prepared for the round: a December 2026 budget of SAR 60,000 for «المطبخ — العليا» (monthly budgets do not
roll over), and the workspace guardrail switched off for the round so the split is reachable (W2), then switched
back on. The owner's interface language was set to Arabic for filming and back to English afterwards.

## How it was made

- Footage: real screen recording of hosted at 1920×1080 (Edge, CDP screencast, scripted cursor), the owner's email
  blurred in the page before capture. Raw clips and scripts stay on the recording machine (outside the repo).
- Voice: none in draft 2 (see status above).
- Captions: one Arabic caption per narration line, burned in; chapter chip and «بيانات تجريبية» label on every
  frame; title card per chapter; company outro v2 (WhatsApp +20 10 5087 8238, hello@iron-sys.com).
- Music: «Antalya Beaches» by DayFox (Pixabay licence), throughout.

## Claims

Only approved claims from `marketing/ProcurePilot/knowledge/proof-points.md` (C-01–C-10, C-14, C-16). No accuracy
figure, no savings presented as real, no push notifications (the narration says the manager opens the app), no
direct WhatsApp connection (C-10 wording), and the PO is not sent to the supplier by the app (the screen says so).

## Product findings seen while filming

| What | Where |
|---|---|
| Units and quantities raw in Arabic: «kilogram 10.000000», «1 × 45 kilogram», «18.000000» | products list and form, quote review line, request lines, PO form |
| Flagged fields show raw values «true» and «0.15» | quote review, flagged fields |
| Photo quote: line 4's text merged with the total row («دقيق الإجمالي شامل ضريبة القيمة المضافة 15%»); amount right; original text is read-only so it cannot be corrected | quote review |
| Record outcome shows raw amounts «1443.478» | record-outcome form |
| Approval queue at phone width is a wide table (G11 in the general workspace) | `/approvals` at 390 px |
| Upload page offers sample quotes with non-restaurant English names (Brightwell Electronics, Oakridge Industrial) | `/quotations/upload` |
