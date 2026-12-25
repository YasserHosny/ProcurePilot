// LinkedIn post images for the new website (2026-12-15). Drafts for Yasser's approval; nothing is posted.
//   A: framed screenshot of the live hero on Iron Dark.   B: typographic card in the cover style.
// Each in 1080x1350 (feed) and 1200x627 (link-style landscape).
// Run from marketing/: node campaigns/2026-12-company-gulf-foundation/source/render-website-post-2026-12-15.cjs
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const M = path.join(__dirname, '..', '..', '..');
const DIR = path.join(__dirname, '..', 'assets', 'drafts', 'website-launch-post');
const b64 = (p) => fs.readFileSync(p).toString('base64');
const HERO = 'data:image/png;base64,' + b64(path.join(DIR, 'captures', 'hero-1440x900@2x.png'));
const BG = 'data:image/jpeg;base64,' + b64(path.join(M, 'brand', 'iron-systems', 'hero-bg.jpg'));
const FONTS = '<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@125,500;125,800&family=Inter:wght@400;500&display=block" rel="stylesheet">';

const page = (w, h, inner) => `<html><head>${FONTS}</head><body style="margin:0;width:${w}px;height:${h}px;background:#07090E;overflow:hidden;position:relative;color:#F1F5F9;font-family:Inter">${inner}</body></html>`;
const label = (t, size) => `<div style="font-family:Inter;font-weight:500;font-size:${size}px;letter-spacing:.32em;color:#94A3B8">${t}</div>`;

function optionA(w, h) {
  const portrait = h > w;
  const shotW = portrait ? 920 : 740;
  return page(w, h, `
<div style="position:absolute;inset:0;background:radial-gradient(70% 55% at 50% 48%,#111827,#07090E 75%)"></div>
<div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:${portrait ? 56 : 28}px">
  ${label('THE NEW IRON-SYS.COM', portrait ? 20 : 15)}
  <img src="${HERO}" style="width:${shotW}px;height:auto;display:block;border:1px solid rgba(148,163,184,.35);box-shadow:0 30px 80px rgba(0,0,0,.6)">
  ${label('IRON-SYS.COM', portrait ? 18 : 13)}
</div>`);
}

function optionB(w, h) {
  const portrait = h > w;
  const s = portrait ? 1 : .82;
  return page(w, h, `
<div style="position:absolute;inset:0;background:url(${BG}) 55% 50%/cover no-repeat;filter:saturate(.85) brightness(.55)"></div>
<div style="position:absolute;inset:0;background:radial-gradient(${portrait ? '55% 30%' : '45% 55%'} at 50% 48%,rgba(7,9,14,.82),transparent 80%)"></div>
<div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:${30 * s}px;text-shadow:0 2px 18px rgba(0,0,0,.6)">
  ${label('THE NEW WEBSITE', 20 * s)}
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:${74 * s}px;letter-spacing:.12em;padding-left:.12em;white-space:nowrap">IRON-SYS.COM</div>
  <div style="font-size:${27 * s}px;letter-spacing:.05em;color:#CBD5E1;white-space:nowrap">Powering Businesses with <span style="color:#F97316">Intelligent Technologies.</span></div>
</div>`);
}

(async () => {
  const browser = await chromium.launch();
  const shot = async (html, w, h, file) => {
    const p = await browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
    await p.setContent(html); await p.evaluate(() => document.fonts.ready); await p.waitForTimeout(500);
    await p.screenshot({ path: path.join(DIR, file) }); await p.close();
  };
  for (const [name, fn] of [['A-screenshot', optionA], ['B-typographic', optionB]]) {
    await shot(fn(1080, 1350), 1080, 1350, `website-post-option-${name}-1080x1350.png`);
    await shot(fn(1200, 627), 1200, 627, `website-post-option-${name}-1200x627.png`);
  }
  await browser.close();
  console.log('done');
})();
