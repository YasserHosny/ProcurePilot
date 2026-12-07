# Electronics demo workspace — Qamar Circuits (2026-12-07, PPS-286 / P-259)

A fictional Egyptian electronics manufacturer (industrial controller boards), built from a 161-part BOM export
(`DEMO_BOM2`). Egypt / EGP / Egypt VAT 14 %, English. Slug `qamar-circuits`, tenant `f1ba108a-…`. All company,
supplier, address and tax-number data is fictional; part numbers and manufacturers are real catalogue parts.

Data: [`gen_qamar.py`](gen_qamar.py) (reads the BOM `.xlsx`, writes `seed.json` and the quote PDFs; the `.xlsx` and
its USD prices stay out of the repo). Loader: [`seed_qamar.cjs`](seed_qamar.cjs) (Playwright over CDP, in-page calls
with the signed-in owner's session, fixed idempotency keys). The 2026-12-07 build ran the same calls from the browser
console in the owner's tab (step 2 below); the script itself has not been run end to end.

The generator now writes quotes in the shape Egyptian suppliers send them: the currency stated once in the header
with bare amounts, a Pack column ("piece", "reel of 5,000") and "All prices include 14% VAT". The PDFs on hosted
are still the 2026-12-07 build's workaround versions, with EGP beside every amount and no Pack column (findings
E2–E4); they were not re-uploaded.

Walkthrough for giving the demo: [below](#walkthrough).

## What is in it

| Item | Content |
|---|---|
| Branches | Factory — 10th of Ramadan · R&D Centre — Smart Village |
| Cost centres (monthly budget, Dec 2026 and Jan 2027) | SMT Production PRD-SMT 1,500,000 · Maintenance & Spares MNT-FAC 150,000 · R&D Prototyping RND-SV 350,000 |
| Suppliers (contact = `<owner>+pp-qc-<key>@gmail.com`) | Ramses Components (broadline) · Delta Semiconductor Trading (ICs) · Orbit Passives & Interconnect (passives, connectors) · Saqr Electronics Supply (broker) |
| Products | 161, named `MPN — description`, brand = manufacturer, base unit `each`; parts under US$0.10 are sold by reel/bag/ammo box (81), the rest per piece |
| Plan | `growth` (the free `starter` plan caps the catalogue at 100 products) |
| Inbound email | `qamar-circuits@mail.procurepilot.iron-sys.com` |

## RFQs and quotes (all sent and uploaded 2026-12-07)

| RFQ | Lines | Sent to | Quotes (uploaded PDF, linked to the RFQ) |
|---|---|---|---|
| RFQ 1 — SMT restock, needed 14 Dec | 6 ICs | Ramses | Ramses RC-Q-26-1184, EGP 188,382 — the price history |
| RFQ 2 — CB-200 pilot lot of 250, needed 21 Dec | 15 (8 ICs, 5 passives, 2 connectors) | Ramses, Delta, Orbit, Saqr | Ramses RC-Q-26-1209 all 15 lines, EGP 431,766.21 · Delta DST-2612-047 8 ICs, EGP 237,835.00 · Orbit OPI/Q/26/388 7 passives/connectors, EGP 173,522.76 · Saqr silent |
| RFQ 3 — CB-300 memory and last-time-buy parts, needed 15 Jan | 5 | Ramses, Delta, Saqr | Saqr SQR-0912, 3 of 5 lines, EGP 645,783.00, valid 3 days — left in review for a live demo |

RFQ 2 comparison: cheapest per line is Delta for 7 ICs, Orbit for all 7 passives/connectors and Ramses for MAX485 —
split total **EGP 411,000.26** against **EGP 431,766.21** from the only full quote (Ramses): saves **EGP 20,765.95**.
RFQ 2 prices are 7–15 % below RFQ 1's Ramses prices on the shared ICs, so once RFQ 1 reaches a PO the savings report
has a baseline.

All five quotes extract exactly on hosted (Azure DI): every quantity and price, EGP, VAT-inclusive, totals reconciled,
3–4 flagged fields each (expiry date, VAT basis and rate, sometimes supplier name).

## State at hand-over

| Step | Result |
|---|---|
| Quotes authorised | RFQ 1 Ramses; RFQ 2 Ramses, Delta, Orbit (flagged values confirmed as read, VAT-inclusive 14 %) |
| Matching | 36 of 36 lines on the authorised quotes matched to the right part (22 automatically, 14 confirmed: top candidate at 100 %, held because a sibling part scored 0.44–0.48) |
| RFQ 1 | request (Factory, SMT Production, 14 Dec) → submitted → approved → **PO-000001** EGP 188,382 (tax 23,134.62), submitted to Ramses; request `ordered` |
| RFQ 2 | Compare responses shows the three quotes; split, requests and approval left for the live demo |
| RFQ 3 | open; Saqr's partial quote in review for a live review |
| Owner | the «مطاعم رواق» owner (`+pp-sa-owner`, display name Omar Fathy) is Qamar's owner; an owner invite for `+pp-qc-owner` is pending (link was shown once, in the scratchpad of the build session) |

## How it was built

1. Platform invitation inserted on hosted (hash only). The workspace was attached to the existing «مطاعم رواق» owner
   with the sign-up service's own `create_workspace` (no new password), then that owner switched into it.
2. Seed run in-page (branches, cost centres, budgets, suppliers, products, inbound email, RFQs + send, quote
   presign → upload → create → RFQ link → extract). Data reached the tab by `postMessage` from a localhost helper page,
   because the app's CSP blocks fetching from localhost.
3. Quote PDFs were replaced three times (`replace-document`) until extraction was clean — see findings E2–E4.
4. Because one account cannot sit in two workspaces at once (E5), a dedicated owner `<owner>+pp-qc-owner` was
   invited with `apps/api/scripts/invite_member.py`; Yasser sets its password.

## Findings

| # | What | Impact |
|---|---|---|
| E1 (PPS-291) | The free starter plan caps the catalogue at 100 active products; product 101 gets a 409 `plan_limit_reached` | a real BOM (161 parts) cannot be loaded; moved this workspace to `growth` in the database |
| E2 (PPS-287) | Extraction stores a quote's prices only when a currency marker sits next to an amount; a quote that says "Currency: Egyptian Pound (EGP)" once and prints bare numbers gets every line with quantity but **no price**, total with no currency, still `in_review` | silent loss of every price on a common quote layout |
| E3 (PPS-290) | Count packs ("piece", "reel of 5,000", "bag of 1,000") are not parsed (only kg/g/L/ml), so every line of an electronics quote is flagged | 15 flags on a 15-line quote |
| E4 (PPS-289) | The VAT statement is recognised as "Prices include VAT 14%" but not "include 14% VAT" or "Total including VAT 14%" | VAT-inclusive quotes read as VAT-exclusive (Nuvara's quotes too) |
| E5 (PPS-292) | The active workspace is per user, not per session: switching in one tab flips every other tab/device of the same user, which then shows "signed in again" | an owner of two workspaces cannot work in both at once |
| E6 (PPS-288) | The PO form's product picker loads only the first 100 products; a PO prepared from a request drops the product on lines whose product is past that (ISO1540DR #107, MIC5319 #153) | savings baseline loses those lines; PO-000001 was created through the API with all six products linked |

**Status, 2026-12-07:** all six are fixed and merged.

- E1: #725, operator CLI; pilots go on Growth.
- E2: #718.
- E3: #724.
- E4: #722.
- E5: #726. The workspace stays per user, and the switcher now says so.
- E6: #721.

E2, E3 and E4 were checked live together on the regenerated Ramses RC-Q-26-1209 (quote `3b2d0e37`, archived
afterwards):
- all 15 prices and quantities match the generator;
- EGP was read from the header label;
- pack sizes from "piece" to "reel of 15,000" were parsed;
- VAT-inclusive at 14 %;
- the total EGP 431,766.21 reconciled. Qamar Circuits is back on `growth`, moved with `pnpm db:set-workspace-plan` (audited). Follow-ups are P-271 to P-277 in the GTM plan.

## Walkthrough

Captured on hosted on 2026-12-07, owner signed in, English. Every Gmail address is masked as `owner@example.com`.

| Step | Screen | Talking point |
|---|---|---|
| 1 | [Overview](walkthrough/01-overview.jpg) | Qamar Circuits, Egypt, EGP, Egypt VAT; its own isolated workspace |
| 2 | [Catalogue](walkthrough/02-catalogue.jpg) | 161 parts from the BOM, named by MPN; parts under US$0.10 bought by the reel or bag (`1 × 10,000 each`) |
| 3 | [Suppliers](walkthrough/03-suppliers.jpg) | four suppliers with their payment terms and lead times |
| 4 | [RFQs](walkthrough/04-rfqs.jpg) | RFQ-000001 became a PO, RFQ-000002 has three responses from four suppliers, and RFQ-000003 has two responses from three |
| 5 | [RFQ-000002 responses](walkthrough/05-rfq-responses.jpg) | each supplier's lines side by side, from the uploaded PDFs |
| 6 | [Basket split](walkthrough/06-basket-split.jpg) | splitting across Ramses, Delta and Orbit costs EGP 411,000.26 against EGP 431,766.21 from Ramses alone: EGP 20,765.95 saved |
| 7 | [Quote review](walkthrough/07-quote-review.jpg) | a 15-line supplier PDF read without typing: arithmetic verified against the stated total, 3 fields to confirm |
| 8 | [Quote fields](walkthrough/08-quote-fields.jpg) | currency from the header, VAT-inclusive 14 %, pack and price per line, with the confidence for each |
| 9 | [Purchase order](walkthrough/09-purchase-order.jpg) | PO-000001 to Ramses, EGP 188,382, linked to its RFQ and quotation; receipt tracked per line |

For a live demo, RFQ-000003's Saqr quote is still in review, and RFQ-000002's split can be turned into requests
(«Prepare 3 requests») and approved on screen.
