# Image brief for agents: Iron Systems, Gulf foundation, week 1

For any image maker: Claude, Codex, Antigravity or a designer. Self-contained: you need nothing else.
15 December 2026. Paths are relative to `marketing/` in the ProcurePilot repo.

**Status rule (decision MD-30):** everything you make is a draft. Nothing is posted or scheduled before Yasser
approves the image and the whole post. Scheduling is done together with him.

## 1. The look: luxury, minimal, the company identity

Match the approved cover: `LinkedIn/company-page/v1.8-cover-final_2026-12-15/images/iron-systems-linkedin-cover-2256x382.png`
(Facebook size: `Social/facebook-cover/v1.3-final_2026-12-15/images/iron-systems-facebook-cover-1702x630.png`).
A finished example of this brief: `campaigns/2026-12-company-gulf-foundation/assets/drafts/images/claude/`.

- **Colours:** Iron Dark `#0B0F17` and Iron 2 `#111827` fill about 75% of the image. Text `#E2E8F0` / `#F1F5F9`.
  Steel grey `#94A3B8` for thin rules and small labels. **Power Orange `#F97316` on one element only** per image.
- **Type:** Archivo Expanded (Google Fonts "Archivo", width 125), weight 800, capitals, wide letter spacing, for the
  one display line. Inter 400 to 500 for everything else.
- **Texture:** the brand photo `brand/iron-systems/hero-bg.jpg` (dark forged-steel shards), darkened and calm; or
  plain Iron Dark.
- **Space:** one idea per image, generous empty space, thin steel lines.
- **Footer:** small `IRON-SYS.COM` (or `IRON SYSTEMS`) in steel grey, wide tracking. No logo on the image: the
  page's profile picture already shows it.

## 2. Hard don'ts

- No glow, neon, lens flare, or blue-purple "AI" gradients.
- No robots, brains, holograms, circuit boards, stock photos of people, emoji or decorative icons.
- No white text on orange. Orange is never a large background.
- Never redraw, trace or restyle the Iron Systems logo. Use only the supplied files, and only if a post asks for it.
- No numbers, claims, clients or results beyond the exact text in section 4. No invented statistics.
- **Text must be typeset exactly.** AI image models often misspell words: generate the background only, then
  typeset the text in code (HTML/CSS rendered to PNG, SVG, or a design tool). Check every character.

## 3. Sizes and safe margins

| Use | Size (px) | Safe margin |
|---|---|---|
| Feed post (LinkedIn, Instagram, Facebook) | 1080 x 1350 | 80 px each side |
| Square (Facebook, fallback) | 1080 x 1080 | 80 px each side |
| Story / reel cover | 1080 x 1920 | 80 px sides, 250 px top and bottom |
| Carousel slide | 1080 x 1350, plus one PDF of all slides | 96 px each side |

## 4. What to make, with the exact text (English only)

### GF-01 / GF-04: who we are (company post; one image for LinkedIn, Instagram and Facebook)

- Text: `IRON SYSTEMS` (display line) · `Powering Businesses with Intelligent Technologies.` (orange only on
  `Intelligent Technologies.`) · footer `IRON-SYS.COM`.
- Mood: the cover in portrait; name and tagline centred, the shards around them.
- Files: `iron-systems-gf01-1080x1350.png`, `iron-systems-gf01-1080x1080.png`, `iron-systems-gf01-story-1080x1920.png`.

### GF-02: the cheapest quote (product post, LinkedIn carousel; runs in week 1, MD-31)

Every slide: label `EXAMPLE WITH MADE-UP NUMBERS`, slide number `1/5` to `5/5`, dark or very dark texture.

| Slide | Display line | Body | The orange element |
|---|---|---|---|
| 1 | THE CHEAPEST QUOTE ISN'T ALWAYS THE CHEAPEST ORDER. | An example with two detergent quotes. | short rule |
| 2 | TWO QUOTES, TWO PACK SIZES | Supplier A: 25 kg drum, SAR 85. Supplier B: 10 kg pail, SAR 36. | none |
| 3 | PER KILO, A LOOKS CHEAPER | Supplier A: SAR 3.40 per kg. Supplier B: SAR 3.60 per kg. | none |
| 4 | ADD DELIVERY FOR A 50 KG ORDER | Supplier A: 2 drums SAR 170 + delivery SAR 45 = SAR 215. Supplier B: 5 pails SAR 180 + delivery SAR 0 = SAR 180. | **SAR 180** |
| 5 | COMPARE PACK FOR PACK, WITH DELIVERY INCLUDED. | ProcurePilot does this for every quote and shows the scoring. `procurepilot.iron-sys.com` | short rule |

Files: `iron-systems-gf02-slide-1-1080x1350.png` to `-5-`, and `iron-systems-gf02-carousel.pdf`.

### GF-03: quotes in every format (product post; runs in week 1, MD-31)

Needs a real ProcurePilot quotation-review screen from the general demo workspace, labelled
`Real screens with synthetic data`. Do not draw or invent a screen.

## 5. Where to put your attempt

`campaigns/2026-12-company-gulf-foundation/assets/drafts/images/<agent-name>/` (for example `codex/`,
`antigravity/`), with the file names above. Add a short `NOTES.md` there: tool or model used, what was generated vs
typeset, any font substitutions. Do not touch other folders, and do not commit `approved/`.

## 6. Acceptance checklist (Claude checks every attempt before Yasser sees it)

- [ ] Exact size per file; text inside the safe margins.
- [ ] Every word matches section 4 character for character; English only.
- [ ] Archivo Expanded for the display line, Inter for the rest (or noted substitution).
- [ ] Dark leads; orange on exactly one element; no glow, neon or AI gradients.
- [ ] None of the banned imagery; no logo redraw; no extra numbers or claims.
- [ ] "Made-up numbers" or "Real screens with synthetic data" label where required.
- [ ] Readable on a phone at 375 px wide.
- [ ] Looks like the v1.8 cover's family: calm, premium, lots of space.

The best attempt per post goes to Yasser with the full post text. He picks and approves; only then is anything scheduled.
