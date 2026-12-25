# Campaigns

One folder per campaign, created from `campaign-template/`:

```bash
npm run new:campaign -- 2026-11-procurepilot-<slug>
```

Id format: `YYYY-MM-<product-or-company>-<slug>`. When the product part is a product id from `config/marketing-config.yaml`, the folder is created in that product's folder (e.g. `ProcurePilot/campaigns/`); this folder holds company campaigns. The status board below lists both. The template folder itself is never edited for a real campaign.

## Status board

| Campaign | Product | Objective | Stage | Next gate | Owner |
|---|---|---|---|---|---|
| `ProcurePilot/campaigns/2026-11-procurepilot-founder-linkedin/` | ProcurePilot | Credibility for founder-led sales: LinkedIn posts A-01 to A-06 (EN, Egyptian and Gulf Arabic), then A-07 to A-10 (EN) | approved and scheduled on the Iron Systems page: A-01 to A-06 from 2026-11-03 to 2026-11-22, A-07 to A-10 from 2026-12-01 to 2026-12-12 (all dates passed as of 2026-12-14) | Record published URLs in `content-calendar.md`; plan the next batch | Yasser |
| `campaigns/2026-11-company-ai-in-production/` | company | Introduce Iron Systems on LinkedIn, X, Facebook, Instagram: CP-01 to CP-04 (EN + MSA Arabic), then CP-05 to CP-08 (EN); DM-01 page-invite message | approved and scheduled on the Iron Systems page: CP-01 to CP-04 from 2026-11-01 to 2026-11-15, CP-05 to CP-08 from 2026-11-29 to 2026-12-16 (CP-08 still to come) | Record published URLs in `content-calendar.md`; DM-01 v4 draft waits for review | Yasser |
| `campaigns/2026-12-company-gulf-foundation/` | company (ProcurePilot as lead offer) | Gulf first: start conversations with procurement, finance and operations people (MD-24 to MD-26); four weeks from 2026-12-20 | week 1 text (GF-01 to GF-04) approved 2026-12-15; images open | Images for week 1; Instagram and Facebook accounts; G-publish per post | Yasser |

Stages: `brief` → `strategy` → `production` → `review` → `approved` → `published` → `reporting` → `closed`.

## Asset states

`assets/drafts/` (work in progress) → `assets/in-review/` (waiting for `campaign-review` or the owner) →
`assets/approved/` (approved, still **not** published). Publishing is a separate, explicit step (`workflows/publishing.md`).

## Existing channel assets (before the Marketing OS)

Kept in place with their own versioning:
- `LinkedIn/company-page/` (company page kit: v1.0 logos and setup, v1.2 page copy, v1.3 cover (live until 2026-12-15), v1.6 and v1.7 cover options (not chosen), v1.8 cover (live on LinkedIn and Facebook since 2026-12-15), v1.4 About without the product paragraph, v1.5 the record of the live About (rewrite not used; em dashes removed 2026-11-12)). v1.1 (cover replaced by v1.3) was moved to `_archive/LinkedIn/company-page/` on 2026-12-14
- `ProcurePilot/demo-video/` (`VERSIONS.md`: v2.2 approved; v2.5 cuts approved 2026-10-27 and used in the posts, kept in `../docs/gtm/video/cuts/`; v2.3 never approved, archived 2026-12-14)
- `ProcurePilot/design-system/` (product brand reference)

Superseded and unused material is kept, not deleted, in `_archive/` under its original path (see `_archive/README.md`).
