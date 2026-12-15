// Cover options v1.7 (2026-12-15): "modern and luxury, simple, keep the identity, no product, about the company"
// (Yasser). Two options, each in LinkedIn and Facebook sizes, for his approval. Nothing is uploaded.
//
//   Option C (centred):    wide-spaced IRON SYSTEMS wordmark, thin steel rules, tagline. No symbol (the page's
//                          profile picture already is the logo).
//   Option D (signature):  the metal symbol as the single hero object beside the wordmark and tagline.
//   Option E (tagline):    the tagline only, as two display lines; orange on INTELLIGENT TECHNOLOGIES.
//
// Brand v3.5: dark leads (photo darkened), orange only on "Intelligent Technologies.", Archivo Expanded wordmark,
// metal symbol once with no glow. Text: the name, the brand descriptor AI SOLUTIONS and the tagline only.
//
// Run from marketing/: node LinkedIn/company-page/v1.7-cover-luxury_2026-12-15/source/render-covers-v1.7.cjs
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const M = path.join(__dirname, '..', '..', '..', '..');
const LI_OUT = path.join(__dirname, '..', 'images');
const FB_OUT = path.join(M, 'Social', 'facebook-cover', 'v1.2-luxury_2026-12-15', 'images');
const CHECK_OUT = path.join(__dirname, '..', 'checks');
const b64 = (p) => fs.readFileSync(p).toString('base64');
const BG = 'data:image/jpeg;base64,' + b64(path.join(M, 'brand', 'iron-systems', 'hero-bg.jpg'));
const SYMBOL = 'data:image/png;base64,' + b64(path.join(M, 'brand', 'iron-systems', 'iron-system-symbol-metal-1024.png'));
const FONTS = '<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@125,500;125,700;125,800&family=Inter:wght@400;500&display=block" rel="stylesheet">';

const tagline = (size) => `<div style="font-family:Inter;font-weight:400;font-size:${size}px;letter-spacing:.06em;color:#CBD5E1;white-space:nowrap">Powering Businesses with <span style="color:#F97316">Intelligent Technologies.</span></div>`;
const rule = (w, h) => `<span style="display:inline-block;width:${w}px;height:${h}px;background:linear-gradient(90deg,transparent,#94A3B8);opacity:.7"></span>`;
const ruleR = (w, h) => `<span style="display:inline-block;width:${w}px;height:${h}px;background:linear-gradient(90deg,#94A3B8,transparent);opacity:.7"></span>`;

function frame(w, h, photoPos, darken, inner) {
  return `<html><head>${FONTS}</head><body style="margin:0;width:${w}px;height:${h}px;background:#0B0F17;overflow:hidden;position:relative">
<div style="position:absolute;inset:0;background:url(${BG}) ${photoPos}/cover no-repeat;filter:saturate(.85) brightness(${darken})"></div>
<div style="position:absolute;inset:0;background:linear-gradient(180deg,rgba(11,15,23,.35),rgba(11,15,23,.15) 45%,rgba(11,15,23,.55))"></div>
${inner}
</body></html>`;
}

function optionC(w, h, s, li) {
  // s scales type. LinkedIn keeps the left 370 px clear for the page logo, so the group is centred in the rest.
  const area = li ? 'left:370px;right:0' : 'left:0;right:0';
  return frame(w, h, li ? '50% 60%' : '50% 50%', .62, `
<div style="position:absolute;inset:0;background:radial-gradient(${li ? '38% 140% at 63% 50%' : '38% 60% at 50% 47%'},rgba(11,15,23,.78),transparent 78%)"></div>
<div style="position:absolute;${area};top:0;bottom:${li ? 0 : Math.round(h * 0.06)}px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:${12 * s}px;text-shadow:0 ${s}px ${12 * s}px rgba(0,0,0,.6)">
  <div style="font-family:Archivo;font-stretch:125%;font-weight:500;font-size:${9.5 * s}px;letter-spacing:.5em;color:#94A3B8;padding-left:.5em">AI SOLUTIONS</div>
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:${34 * s}px;line-height:1;letter-spacing:.16em;color:#F1F5F9;padding-left:.16em;white-space:nowrap">IRON SYSTEMS</div>
  <div style="display:flex;align-items:center;gap:${14 * s}px">${rule(56 * s, Math.max(1, s))}${tagline(12.5 * s)}${ruleR(56 * s, Math.max(1, s))}</div>
</div>`);
}

function optionD(w, h, s, li) {
  // Symbol as the single hero object beside the text. LinkedIn: text after the logo zone, symbol on the right.
  // Facebook: text and symbol side by side, centred inside the 1120 px mobile area.
  const text = `<div style="display:flex;flex-direction:column;gap:${11 * s}px;text-shadow:0 ${s}px ${12 * s}px rgba(0,0,0,.6)">
  <div style="display:flex;align-items:center;gap:${12 * s}px"><span style="display:inline-block;width:${28 * s}px;height:${Math.max(1, s)}px;background:#94A3B8;opacity:.8"></span><span style="font-family:Archivo;font-stretch:125%;font-weight:500;font-size:${9.5 * s}px;letter-spacing:.5em;color:#94A3B8">AI SOLUTIONS</span></div>
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:${34 * s}px;line-height:1;letter-spacing:.14em;color:#F1F5F9;white-space:nowrap">IRON SYSTEMS</div>
  ${tagline(12.5 * s)}
</div>`;
  if (li) {
    return frame(w, h, '30% 60%', .55, `
<div style="position:absolute;inset:0;background:linear-gradient(90deg,rgba(11,15,23,.2),rgba(11,15,23,.75) 55%,rgba(11,15,23,.9))"></div>
<img src="${SYMBOL}" style="position:absolute;height:150px;width:auto;right:90px;top:${Math.round((h - 150) / 2)}px">
<div style="position:absolute;left:400px;top:0;bottom:0;display:flex;align-items:center">${text}</div>`);
  }
  return frame(w, h, '20% 50%', .55, `
<div style="position:absolute;inset:0;background:radial-gradient(45% 70% at 50% 46%,rgba(11,15,23,.75),rgba(11,15,23,.35) 80%)"></div>
<div style="position:absolute;left:0;right:0;top:0;bottom:${Math.round(h * 0.06)}px;display:flex;align-items:center;justify-content:center;gap:${40 * s}px">${text}<img src="${SYMBOL}" style="height:${120 * s}px;width:auto;flex:none"></div>`);
}

function optionE(w, h, s, li) {
  // Tagline only, as the display line: two lines in Archivo Expanded, orange on "INTELLIGENT TECHNOLOGIES."
  const area = li ? 'left:370px;right:0' : 'left:0;right:0';
  return frame(w, h, li ? '50% 60%' : '50% 50%', .5, `
<div style="position:absolute;inset:0;background:radial-gradient(${li ? '40% 140% at 63% 50%' : '42% 62% at 50% 47%'},rgba(11,15,23,.8),transparent 80%)"></div>
<div style="position:absolute;${area};top:0;bottom:${li ? 0 : Math.round(h * 0.06)}px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:${10 * s}px;text-shadow:0 ${s}px ${12 * s}px rgba(0,0,0,.6)">
  <div style="font-family:Archivo;font-stretch:125%;font-weight:500;font-size:${14.5 * s}px;letter-spacing:.22em;color:#E2E8F0;padding-left:.22em;white-space:nowrap">POWERING BUSINESSES WITH</div>
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:${22 * s}px;letter-spacing:.08em;color:#F97316;padding-left:.08em;white-space:nowrap">INTELLIGENT TECHNOLOGIES.</div>
  <span style="display:block;width:${40 * s}px;height:${Math.max(1, s)}px;background:#94A3B8;opacity:.7;margin-top:${6 * s}px"></span>
</div>`);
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
  const opts = { C: optionC, D: optionD, E: optionE };
  for (const [k, fn] of Object.entries(opts)) {
    const li1 = path.join(LI_OUT, `iron-systems-linkedin-cover-option-${k}-1128x191.png`);
    await shot(browser, fn(1128, 191, 1, true), 1128, 191, 1, li1);
    await shot(browser, fn(1128, 191, 1, true), 1128, 191, 2, path.join(LI_OUT, `iron-systems-linkedin-cover-option-${k}-2256x382.png`));
    const fb = path.join(FB_OUT, `iron-systems-facebook-cover-option-${k}-1702x630.png`);
    await shot(browser, fn(1702, 630, ({ D: 1.9, E: 2.1 }[k] || 2.3), false), 1702, 630, 1, fb);
    await shot(browser, fn(1702, 630, ({ D: 1.9, E: 2.1 }[k] || 2.3), false), 1702, 630, 1, path.join(CHECK_OUT, `facebook-option-${k}-mobile-crop-1120x630.png`), { x: 291, y: 0, width: 1120, height: 630 });
    await shot(browser, overlay(fb, 1702, 760, { coverH: 630, x: 60, y: 500, size: 336, round: true, border: 8 }), 1702, 760, 1, path.join(CHECK_OUT, `facebook-option-${k}-with-profile-picture.png`));
    await shot(browser, overlay(li1, 1128, 260, { coverH: 191, x: 24, y: 130, size: 120, round: false, border: 4 }), 1128, 260, 1, path.join(CHECK_OUT, `linkedin-option-${k}-with-page-logo.png`));
  }
  const row = (label, li, fb) => `<div style="margin:0 0 26px"><div style="font:600 20px Inter,Arial;color:#E2E8F0;margin:0 0 10px">${label}</div>
<div style="display:flex;gap:24px;align-items:flex-start">
<div><div style="font:500 13px Inter,Arial;color:#94A3B8;margin-bottom:6px">LinkedIn 1128 x 191</div><img src="data:image/png;base64,${b64(li)}" style="width:752px;display:block"></div>
<div><div style="font:500 13px Inter,Arial;color:#94A3B8;margin-bottom:6px">Facebook 1702 x 630 (shown at 851 x 315)</div><img src="data:image/png;base64,${b64(fb)}" style="width:851px;height:315px;display:block"></div>
</div></div>`;
  const sheet = `<html><head>${FONTS}</head><body style="margin:0;padding:28px;background:#111827;width:1680px">
${row('Option C: centred, wordmark only', path.join(LI_OUT, 'iron-systems-linkedin-cover-option-C-1128x191.png'), path.join(FB_OUT, 'iron-systems-facebook-cover-option-C-1702x630.png'))}
${row('Option D: signature, metal symbol beside the name', path.join(LI_OUT, 'iron-systems-linkedin-cover-option-D-1128x191.png'), path.join(FB_OUT, 'iron-systems-facebook-cover-option-D-1702x630.png'))}
${row('Option E: tagline only', path.join(LI_OUT, 'iron-systems-linkedin-cover-option-E-1128x191.png'), path.join(FB_OUT, 'iron-systems-facebook-cover-option-E-1702x630.png'))}
</body></html>`;
  const p = await browser.newPage({ viewport: { width: 1736, height: 400 } });
  await p.setContent(sheet);
  await p.waitForTimeout(500);
  await p.screenshot({ path: path.join(CHECK_OUT, 'comparison-options-C-D-E.png'), fullPage: true });
  await p.close();
  await browser.close();
  console.log('done');
})();
