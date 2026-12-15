// Facebook cover v1.0 (2026-12-15): the LinkedIn cover v1.3 design (shards photo, AI SOLUTIONS, tagline,
// four services) laid out for Facebook. Draft for Yasser's approval: nothing is uploaded by this script.
//
// Size 1702 x 630 (2x of Facebook's 851 x 315 desktop display). Mobile shows only the centre ~1120 px of the width,
// so all text sits in the centre. Changes from v1.3: centred layout, bigger type, no glow on the orange mark (brand
// v3.5 "no glow").
//
// Run from marketing/:  node Social/facebook-cover/v1.0_2026-12-15/source/render-facebook-cover.cjs [outdir] [Y]
//   Y = top of the visible band in the source photo, in source pixels (default 70).
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const out = process.argv[2] || path.join(__dirname, '..', 'images');
const Y = +(process.argv[3] || 70);
const W = 1702, H = 630;
const bgFile = path.join(__dirname, '..', '..', '..', '..', 'LinkedIn', 'company-page', 'v1.3-shards_2026-10-23', 'source', 'shards-bg.png');
const bg = 'data:image/png;base64,' + fs.readFileSync(bgFile).toString('base64');
const fonts = '<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@125,800&family=Inter:wght@500&display=block" rel="stylesheet">';

function cover() {
  const svc = ['AI Assistants', 'Document AI', 'AI Automation', 'Predictive Analytics']
    .map((s) => `<span>${s}</span>`)
    .join('<i style="display:inline-block;width:8px;height:8px;background:#F97316;transform:rotate(45deg);margin:0 20px 3px"></i>');
  const scale = W / 1881; // source photo is 1881 x 836
  return `<html><head>${fonts}</head><body style="margin:0;width:${W}px;height:${H}px;background:#05070B;overflow:hidden;position:relative">
<div style="position:absolute;left:0;top:${-Y * scale}px;width:${W}px;height:${836 * scale}px;background:url(${bg}) 0 0/100% 100% no-repeat"></div>
<div style="position:absolute;inset:0;background:radial-gradient(42% 60% at 50% 46%,rgba(5,7,11,.72),transparent 75%)"></div>
<div style="position:absolute;left:0;right:0;top:0;height:${H}px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:18px;color:#E2E8F0;text-shadow:0 2px 18px rgba(0,0,0,.7);padding-bottom:40px;box-sizing:border-box">
 <div style="display:flex;align-items:center;gap:22px"><span style="width:44px;height:6px;background:#F97316;flex:none"></span><span style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:72px;line-height:1;letter-spacing:-.005em;white-space:nowrap">AI SOLUTIONS</span></div>
 <div style="font-family:Inter;font-weight:500;font-size:30px;letter-spacing:-.005em;white-space:nowrap">Powering Businesses with Intelligent Technologies.</div>
 <div style="font-family:Inter;font-weight:500;font-size:21px;letter-spacing:.02em;color:#A8B3C4;white-space:nowrap;margin-top:6px">${svc}</div>
</div>
</body></html>`;
}

(async () => {
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 });
  await page.setContent(cover());
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(500);
  const file = path.join(out, `iron-systems-facebook-cover-${W}x${H}.png`);
  await page.screenshot({ path: file });
  // Preview of the mobile crop (centre 1120 x 630), to check nothing important is cut.
  await page.screenshot({ path: path.join(out, `preview-mobile-crop-1120x${H}.png`), clip: { x: (W - 1120) / 2, y: 0, width: 1120, height: H } });
  await browser.close();
  console.log(`wrote ${file}`);
})();
