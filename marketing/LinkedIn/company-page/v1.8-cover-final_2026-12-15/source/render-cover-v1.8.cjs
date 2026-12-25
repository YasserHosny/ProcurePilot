// Cover v1.8 (2026-12-15): option C from v1.7, approved by Yasser with two changes:
// "c is approved but remove the head line 'AI SOLUTIONS', and center it with the background".
// So: IRON SYSTEMS and the tagline only, centred on the full width over a centred photo, on LinkedIn and Facebook.
//
// Run from marketing/: node LinkedIn/company-page/v1.8-cover-final_2026-12-15/source/render-cover-v1.8.cjs
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const M = path.join(__dirname, '..', '..', '..', '..');
const LI_OUT = path.join(__dirname, '..', 'images');
const FB_OUT = path.join(M, 'Social', 'facebook-cover', 'v1.3-final_2026-12-15', 'images');
const CHECK_OUT = path.join(__dirname, '..', 'checks');
const b64 = (p) => fs.readFileSync(p).toString('base64');
const BG = 'data:image/jpeg;base64,' + b64(path.join(M, 'brand', 'iron-systems', 'hero-bg.jpg'));
const FONTS = '<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@125,800&family=Inter:wght@400&display=block" rel="stylesheet">';

function cover(w, h, s) {
  const rule = (dir) => `<span style="display:inline-block;width:${56 * s}px;height:${Math.max(1, s)}px;background:linear-gradient(90deg,${dir === 'l' ? 'transparent,#94A3B8' : '#94A3B8,transparent'});opacity:.7"></span>`;
  return `<html><head>${FONTS}</head><body style="margin:0;width:${w}px;height:${h}px;background:#0B0F17;overflow:hidden;position:relative">
<div style="position:absolute;inset:0;background:url(${BG}) 50% 50%/cover no-repeat;filter:saturate(.85) brightness(.62)"></div>
<div style="position:absolute;inset:0;background:linear-gradient(180deg,rgba(11,15,23,.35),rgba(11,15,23,.15) 45%,rgba(11,15,23,.55))"></div>
<div style="position:absolute;inset:0;background:radial-gradient(38% 60% at 50% 50%,rgba(11,15,23,.78),transparent 78%)"></div>
<div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:${14 * s}px;text-shadow:0 ${s}px ${12 * s}px rgba(0,0,0,.6)">
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:${34 * s}px;line-height:1;letter-spacing:.16em;color:#F1F5F9;padding-left:.16em;white-space:nowrap">IRON SYSTEMS</div>
  <div style="display:flex;align-items:center;gap:${14 * s}px">${rule('l')}<div style="font-family:Inter;font-weight:400;font-size:${12.5 * s}px;letter-spacing:.06em;color:#CBD5E1;white-space:nowrap">Powering Businesses with <span style="color:#F97316">Intelligent Technologies.</span></div>${rule('r')}</div>
</div>
</body></html>`;
}

async function shot(browser, html, w, h, sc, file, clip) {
  const p = await browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: sc });
  await p.setContent(html);
  await p.evaluate(() => document.fonts.ready);
  await p.waitForTimeout(600);
  await p.screenshot({ path: file, ...(clip ? { clip } : {}) });
  await p.close();
}

function overlay(imgFile, w, h, a) {
  const img = 'data:image/png;base64,' + b64(imgFile);
  return `<html><body style="margin:0;width:${w}px;height:${h}px;position:relative;background:#18191A">
<img src="${img}" style="position:absolute;left:0;top:0;width:${w}px;height:${a.coverH}px">
<div style="position:absolute;left:${a.x}px;top:${a.y}px;width:${a.size}px;height:${a.size}px;border-radius:${a.round ? '50%' : '8px'};background:#0B0F17;border:${a.border}px solid #fff;box-sizing:border-box;display:flex;align-items:center;justify-content:center;color:#94A3B8;font:600 ${Math.round(a.size / 7)}px Arial">logo</div>
</body></html>`;
}

(async () => {
  for (const d of [LI_OUT, FB_OUT, CHECK_OUT]) fs.mkdirSync(d, { recursive: true });
  const browser = await chromium.launch();
  const li1 = path.join(LI_OUT, 'iron-systems-linkedin-cover-1128x191.png');
  await shot(browser, cover(1128, 191, 1), 1128, 191, 1, li1);
  await shot(browser, cover(1128, 191, 1), 1128, 191, 2, path.join(LI_OUT, 'iron-systems-linkedin-cover-2256x382.png'));
  const fb = path.join(FB_OUT, 'iron-systems-facebook-cover-1702x630.png');
  await shot(browser, cover(1702, 630, 2.3), 1702, 630, 1, fb);
  await shot(browser, cover(1702, 630, 2.3), 1702, 630, 1, path.join(CHECK_OUT, 'facebook-mobile-crop-1120x630.png'), { x: 291, y: 0, width: 1120, height: 630 });
  await shot(browser, overlay(fb, 1702, 760, { coverH: 630, x: 60, y: 500, size: 336, round: true, border: 8 }), 1702, 760, 1, path.join(CHECK_OUT, 'facebook-with-profile-picture.png'));
  await shot(browser, overlay(li1, 1128, 260, { coverH: 191, x: 24, y: 130, size: 120, round: false, border: 4 }), 1128, 260, 1, path.join(CHECK_OUT, 'linkedin-with-page-logo.png'));
  await browser.close();
  console.log('done');
})();
