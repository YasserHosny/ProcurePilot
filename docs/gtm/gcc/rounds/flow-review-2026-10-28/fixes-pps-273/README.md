# Flow review 2026-10-28 — the analyst answers for the supplier or product a question names, checked live (PPS-273)

[#681](https://github.com/YasserHosny/ProcurePilot/pull/681) (PPS-273) matches the supplier or product a question names
against the workspace's own catalogue (`apps/api/src/procurepilot_api/modules/analyst/names.py`): the whole name, a
product alias, the name without its pack, or a word of the name no other name has, with Arabic letter forms and
diacritics forgiven. The answer then covers that one only and starts with its name. No migration.

Checked on hosted on 2026-12-05, after the deploy of 5831d808, on «مطاعم رواق» as the owner, through Claude in
Chrome. The account's UI was in Arabic; the questions were typed in English with Arabic names. Each question was
asked in a fresh conversation. No email addresses are visible in these screenshots.

## The run

1. **«How much have we spent with الذهبي?»**: «الذهبي للتموين · All time: Total spend: SAR 24,668.00 across 9
   record(s).» The database agrees: الذهبي للتموين has 9 orders submitted or later, SAR 24,668. «الذهبي» alone is
   enough because no other supplier's name has it.

   ![Analyst: spend with الذهبي للتموين, SAR 24,668.00 across 9 orders](01-spend-with-supplier-by-part.jpg)

2. **«How much have we spent on أرز بسمتي?»**: «أرز بسمتي (كيس 10 كجم) · All time: Total spend: SAR 11,903.00 across
   8 record(s).» That is the rice lines of 8 orders only (PPS-272's product filter), as in the database.

   ![Analyst: spend on أرز بسمتي (كيس 10 كجم), SAR 11,903.00 across 8 orders](02-spend-on-product.jpg)

3. **«How much have we spent with Almarai?»**: answered for **all suppliers** (SAR 33,923.00 across 14 orders)
   instead of «No supplier named «Almarai» in this workspace.» Hosted never sets `ANALYST_INTENT_PROVIDER_MODE`, so the
   analyst classifies with the offline keyword stub, which never returns the name it saw; the stored turn has
   `supplier_name: null`. That path is covered by an integration test with a model-shaped intent and needs a real
   intent model on hosted: **PPS-275** (P-248).

## Result

Passed for names the question gives (steps 1 and 2). Not passed on hosted for a name the workspace doesn't have
(step 3), a configuration gap tracked as PPS-275. «Which one?» for a name several products share isn't reachable in
«مطاعم رواق» (no two products share a name or stem) and is covered by the integration tests.
