# Re-walk W2 follow-up: the guardrail waits for every supplier, checked live (PPS-244)

In the 2026-10-30 re-walk the «مطاعم رواق» guardrail (`min_response_count` 1) converted the RFQ as soon as the first
reply was matched, so a cheaper supplier who replied later, or a split, was never considered (W2).
[#719](https://github.com/YasserHosny/ProcurePilot/pull/719) makes it wait until every supplier the RFQ was sent to has
replied, or the needed-by date has passed (ADR-019, amended 2026-12-07).

Checked on hosted on 2026-12-07, after the deploy of 7c5e57d7 and migration `20261207150000`, on «مطاعم رواق» as the
owner, through Claude in Chrome. The guardrail is unchanged: up to SAR 10,000, `min_response_count` 1, variance 20%,
allowlist with الذهبي and الوفرة. The crops show amounts and outcomes only, no addresses.

## The run

1. **RFQ-000031**, the re-walk's four lines (basmati rice 10 kg ×25, sunflower oil 18 L ×6, white sugar 10 kg ×12,
   flour 45 kg ×8), sent to «الذهبي للتموين» and «الوفرة للمواد الغذائية», needed by 14 December 2026.
2. **First reply:** الذهبي's re-walk quote (DH-26-1252) uploaded and linked to RFQ-000031 (duplicate warning
   acknowledged), extracted (SAR 4,147, «Arithmetic Verified»), three flagged fields confirmed as extracted, and
   authorized. All 4 lines matched automatically and the guardrail evaluation ran, **without firing**: the RFQ stayed
   «responded». Before PPS-244 this is where it converted. RFQ Responses explains why:

   ![Guardrail outcome: Waiting for 1 of 2 suppliers to reply (needed by Dec 14, 2026)](01-waiting-for-1-of-2.png)

3. **Second reply:** الوفرة's quote (WF-2026-0781, SAR 4,137) the same way. Once its 4 lines matched, the guardrail
   fired on the lowest total, الوفرة, prepared the draft request and converted the RFQ. الذهبي's card says «Not
   applied: this RFQ was already converted into a request.»

   ![Guardrail outcome: fired and prepared a draft request, on الوفرة's lowest total](02-fired-after-second-reply.png)

The account was switched back to the workspace it started in afterwards.

## Not checked live

The needed-by-date path, where the guardrail fires when a supplier never replies, would need waiting a week or
back-dating the RFQ on hosted. It is covered by `test_rfq_guardrail_awaits_replies.py`: firing past the date with the
draft required by today, the hourly sweep queuing once, and a bounce re-evaluating at once.

## Found

The tab had loaded the previous frontend bundle, so after the deploy a lazily loaded chunk 404ed and the page went
blank until a full reload. Anyone with ProcurePilot open during a deploy would hit it.

## Result

Passed. A two-supplier RFQ with `min_response_count` 1 no longer converts after the first authorized reply, and fires
after the second reply is matched. PPS-244 Done.

Test data left on hosted in «مطاعم رواق»: RFQ-000031 (converted), quotations `7656f321` and `09fc0993`, and the
auto-prepared draft request `00c1d3dd`.
