# Archive

Set aside on 2026-12-14 at Yasser's request ("don't delete just arrange"). **Nothing here was deleted.** Each item
keeps its original path under `_archive/`, so `_archive/X` came from `X`. To restore one, move it back to that path
(`git mv _archive/<path> <path>` for tracked files) and undo the reference updates listed below.

Don't build new work from this folder. Current material is in the main folders; the reasons are below.

| Archived item (its path here; the original path is the same without `_archive/`) | Why it was set aside | References updated |
|---|---|---|
| `_archive/strategy/website/website-enhancement-prompt-2026-11.md` | Status "not used": Yasser kept the website as it is (2026-11-03) | `strategy/b2b-focus-2026-11.md` (B-2), `CHANGELOG.md` (2.1.0) |
| `_archive/campaigns/linkedin-text-v2-humanized-2026-10-29.md` | Texts v2 approved as MD-15; the post files in `assets/approved/` carry the text now | `ProcurePilot/planning/decisions.md` (MD-15) |
| `_archive/LinkedIn/company-page/v1.1_2026-10-22/` | Cover redesign replaced by the v1.2 and v1.3 covers (v1.3 is live) | Its own `CHANGES.md` (pointer to the v1.0 logos) |
| `_archive/ProcurePilot/demo-video/v2.3-editorial-gulf-pp_2026-10-21/` | Never approved; v2.5 (approved 2026-10-27, in `../docs/gtm/video/cuts/`) is what the posts use | `ProcurePilot/demo-video/VERSIONS.md`, `knowledge/products/README.md`, `strategy/channel-strategy.md`, `campaigns/README.md` |
| `_archive/campaigns/2026-11-company-ai-in-production/assets/drafts/images/` CP-01 to CP-04 (4 PNGs) | First (v1) renders; replaced by `assets/approved/images/v2/` | The campaign's `visual-plan.md` |
| `_archive/ProcurePilot/campaigns/2026-11-procurepilot-founder-linkedin/assets/drafts/images/` A-01 carousel (PDF + p1 to p5), A-02, A-03, A-04 thumbnail (9 files) | First (v1) renders; replaced by `assets/approved/images/v2/` | The campaign's `visual-plan.md` |
| `_archive/research/_sources/light-videos/` (2 MP4s, local only, gitignored) | Byte-identical copies of `whatsapp/videos/demo-ar-wide.mp4` and `demo-ar-vertical.mp4` | `.gitignore` (`_archive/research/_sources/` stays local) |

Notes:

- `scripts/render-linkedin-launch.cjs` still writes v1 renders to the campaigns' `assets/drafts/images/`. Running it
  again recreates them there; that doesn't affect this archive.
- The v1.1 cover script (`source/render-cover-v1.1.js`) is CommonJS and was runnable under `LinkedIn/package.json`.
  It also hard-codes a Linux Playwright path, so it didn't run on this machine before the move either.
