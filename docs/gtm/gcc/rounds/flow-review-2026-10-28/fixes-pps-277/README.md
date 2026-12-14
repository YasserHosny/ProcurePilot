# Flow review 2026-10-28 — a delivery incident counts against the supplier that delivered, checked live (PPS-277)

**The problem:** an incident is reported on a purchase request. Supplier IQ's quality metric and the supplier quality
alert counted it against the supplier whose quote priced the request, even when another supplier filled the order.

**The fix:** [#694](https://github.com/YasserHosny/ProcurePilot/pull/694) counts it against the supplier of the
order placed from the request:
- any order not draft or cancelled counts;
- a request split across suppliers counts against none, and so does a request with no order.

One query serves both the scorecard and the alert: `offers/quality_attribution.py`. No migration.

Checked on hosted on 2026-12-05 around 23:45 UTC, after the deploy of #694, on «مطاعم رواق» as the owner, through
Claude in Chrome. Arabic UI. No email addresses are visible in these screenshots.

## The case

Request `d4c061f1` was priced by **الوفرة للمواد الغذائية**'s quote, but its order went to **الذهبي للتموين**, which
delivered it (the order is received).

## The run

1. **Before**, on the 6-month window:

   | Supplier | Quality Score |
   |---|---|
   | الذهبي للتموين | **100.0%** (7 records) |
   | الوفرة للمواد الغذائية | **100.0%** (3 records) |

   ![الذهبي للتموين before: Quality 100.0%](01-dhahabi-before.jpg)
   ![الوفرة للمواد الغذائية before: Quality 100.0%](02-wafra-before.jpg)

2. **A quality issue on the request**, recorded through the API, as the mobile app does (the web app has no form for
   it):
   1. Delivery confirmed: 1 of 1 pack. The request moves from «ordered» to «delivered», which a quality issue
      requires (the API answered `409 not_delivered` before).
   2. Then the issue itself, «the delivered pack arrived damaged» (`201`).

3. **After:**

   | Supplier | Quality Score | Risk |
   |---|---|---|
   | الذهبي للتموين, which delivered | **85.7%** (1 − 1/7) | 21.3% → 24.9% |
   | الوفرة للمواد الغذائية, which quoted | **100.0%** (unchanged) | 22.7% (unchanged) |

   ![الذهبي للتموين after: Quality 85.7%](03-dhahabi-after.jpg)
   ![الوفرة للمواد الغذائية after: Quality 100.0%](04-wafra-after.jpg)

4. **Read-only on hosted:** the attribution query that the scorecard and the quality alert both use
   (`QUALITY_ISSUES_SQL` at `origin/main`) gives الذهبي للتموين **1** incident (the new one) and
   الوفرة للمواد الغذائية **0**.

## What this shows

An incident on a request quoted by one supplier and fulfilled by another counts against the supplier that delivered
it, not the one that quoted it: PPS-277's done-when. Under the old rule, الوفرة للمواد الغذائية's Quality Score would
have dropped instead.

Demo data this run left behind:
- request `d4c061f1` is now «delivered»;
- it carries one quality issue, `15e414b6`.
