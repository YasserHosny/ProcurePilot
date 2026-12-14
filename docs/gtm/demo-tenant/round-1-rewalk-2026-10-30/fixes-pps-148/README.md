# Re-walk W2: the guardrail holds when a split is cheaper, checked live (PPS-148)

In the 2026-10-30 re-walk, the «مطاعم رواق» guardrail converted the RFQ to a single request as soon as the
replies were matched. A converted RFQ can't be split, so the SAR 74 split saving was unreachable (W2).
[#723](https://github.com/YasserHosny/ProcurePilot/pull/723) changes this: the guardrail now holds instead of firing
when the split saves more than its threshold (ADR-019, amended 2026-12-07).

**Setup:**
- Checked on hosted on 2026-12-07, after the deploy of 1c2f6c23 and migration `20261207170000`.
- Workspace «مطاعم رواق», as the owner, through Claude in Chrome.
- The guardrail is unchanged except for the new column, which it took at its 1% default. It allows up to
  SAR 10,000, `min_response_count` 1, variance 20%, and its allowlist has الذهبي and الوفرة.
- Neither supplier has commercial terms.
- The screenshots show amounts and outcomes only, no addresses.

## The run

1. **RFQ-000033:** the re-walk's four lines, sent to «الذهبي للتموين» and «الوفرة للمواد الغذائية», needed by
   14 December 2026:
   - basmati rice 10 kg ×25
   - sunflower oil 18 L ×6
   - white sugar 10 kg ×12
   - flour 45 kg ×8
2. **First reply:** الذهبي's quote (DH-26-1252, SAR 4,147).
   - Uploaded and linked to the RFQ, extracted («Arithmetic Verified»).
   - Three flagged fields confirmed as extracted, then authorized.
   - All 4 lines matched. The guardrail waited for الوفرة (PPS-244).
3. **Second reply:** الوفرة's quote (WF/2026/0781, SAR 4,137), handled the same way. Once its 4 lines matched, the
   guardrail evaluation ran.
   - Before this change it would have fired on الوفرة, the lowest single total.
   - It **held** instead: the RFQ stayed «responded» and no request was prepared.
   - Responses shows a note above «Split between suppliers»:

   ![Note: a guardrail is holding this RFQ; splitting saves SAR 74 (1.8%)](01-held-note-above-split.jpg)

   On الوفرة's card, the guardrail outcome gives the reason:

   ![Guardrail outcome on الوفرة: Held: splitting between suppliers saves SAR 74 (1.8%) over this reply](02-held-reason-on-reply.jpg)

4. **The split:** «Split between suppliers» ran the optimiser.
   - SAR 4,063, saving SAR 74 against the best single supplier.
   - الوفرة gets oil and sugar (SAR 1,290); الذهبي gets rice and flour (SAR 2,773).
   - This is the same saving the hold reported.
   - «Prepare 2 requests» created two draft requests in one group and converted the RFQ.

   ![Split result: SAR 4,063, saving SAR 74 against a single supplier](03-split-saves-74.jpg)

The account was switched back to the workspace it started in afterwards.

## First attempt: expired quotes

The first run, RFQ-000032, reused the 2026-10-30 quote PDFs, and the guardrail **fired** there.

**Why it fired:**
- Those quotes expired on 9 and 10 November, so every landed cost was past its `valid_to`.
- Neither the split nor the hold prices an invalid offer. With no landed cost for the winning reply, the hold is
  skipped and the guardrail fires as before.
- Replaying the hold read-only on hosted, with only the validity clause removed, gave exactly 4,137 → 4,063 (saving
  74). The code was right; the data was stale.

**Fixture:** the quotes were regenerated dated 2026-12-07 (valid to 17 and 18 December) into
[`gcc/setup/quotes/rewalk-2026-12-07/`](../../../gcc/setup/quotes/rewalk-2026-12-07/), with the same prices and totals.

**Separate question, raised with the owner:** the guardrail prepared a request from quotes that had expired a month
earlier. It doesn't check quote expiry, while Compare flags expired quotes. That behaviour predates PPS-148 (RFQ-000031
in the PPS-244 check went the same way).

## Not checked live

These cases are covered by `test_rfq_guardrail_split_hold.py`:
- the threshold turned off
- supplier terms skipping the hold
- a single supplier
- mixed currencies
- two guardrails both matching

## Result

Passed. On a workspace with an enabled guardrail, a split that saves more than the threshold is no longer lost to an
automatic single request. The guardrail holds, Responses says why, and the split can be prepared. PPS-148 Done.

**Test data left on hosted in «مطاعم رواق»:**
- RFQ-000032: converted, from the expired-quote run.
  - Quotations `0ec7f656` and `8517f67d`.
  - Auto-prepared draft `ff923a7a`.
- RFQ-000033: converted by the split.
  - Quotations `7122d603` and `1ff21357`.
  - Split job `58554f4c`.
  - Draft requests `71428142` and `6f3de64c`.
