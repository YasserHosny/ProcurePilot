// Cover options v1.6 (2026-12-15): one design per option, in LinkedIn and Facebook sizes, for Yasser's approval.
// Nothing is uploaded by this script.
//
//   Option A (clean):   metal symbol, IRON SYSTEMS, tagline, "AI solutions · Custom software · Automation · System integration"
//   Option B (product): A plus "Makers of ProcurePilot · iron-sys.com"
//
// Brand v3.5 (Website/iron-system-next/branding/Identity-v3): dark leads, the shards photo (imagery/hero-bg.jpg),
// metal symbol once with no glow, Archivo Expanded wordmark, orange only on "Intelligent Technologies.".
// Lines used are approved: tagline (brand), CO-03 (four disciplines), CO-08 (we build ProcurePilot).
//
// Sizes: LinkedIn 1128 x 191 (and 2x 2256 x 382), left ~370 px kept clear for the page logo.
//        Facebook 1702 x 630 (2x of 851 x 315), text inside the centre 1120 px that mobile shows.
// Also writes check images: Facebook mobile crop, Facebook and LinkedIn with a mock profile picture, and a
// comparison sheet with the current covers.
//
// Run from marketing/: node LinkedIn/company-page/v1.6-cover-options_2026-12-15/source/render-covers-v1.6.cjs
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const M = path.join(__dirname, '..', '..', '..', '..'); // marketing/
const LI_OUT = path.join(__dirname, '..', 'images');
const FB_OUT = path.join(M, 'Social', 'facebook-cover', 'v1.1-options_2026-12-15', 'images');
const CHECK_OUT = path.join(__dirname, '..', 'checks');
const b64 = (p) => fs.readFileSync(p).toString('base64');
const BG = 'data:image/jpeg;base64,' + b64(path.join(M, 'brand', 'iron-systems', 'hero-bg.jpg'));
const SYMBOL = 'data:image/png;base64,' + b64(path.join(M, 'brand', 'iron-systems', 'iron-system-symbol-metal-1024.png'));
const FONTS = '<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@125,700;125,800&family=Inter:wght@500;600&display=block" rel="stylesheet">';

const SERVICES = ['AI solutions', 'Custom software', 'Automation', 'System integration'];

function block(opt, s) {
  // s = scale factor for type (1 for LinkedIn 1x, larger for Facebook)
  const dot = `<span style="display:inline-block;width:${4 * s}px;height:${4 * s}px;border-radius:50%;background:#64748B;margin:0 ${10 * s}px ${2 * s}px"></span>`;
  const extra = opt === 'B'
    ? `<div style="font-family:Inter;font-weight:500;font-size:${11.5 * s}px;color:#CBD5E1;letter-spacing:.01em;margin-top:${4 * s}px">Makers of ProcurePilot${dot}iron-sys.com</div>`
    : '';
  return `
  <div style="display:flex;align-items:center;gap:${18 * s}px">
    <img src="${SYMBOL}" style="height:${(opt === 'B' ? 112 : 104) * s}px;width:auto;flex:none">
    <div style="display:flex;flex-direction:column;gap:${7 * s}px;color:#E2E8F0;text-shadow:0 ${1 * s}px ${10 * s}px rgba(0,0,0,.65)">
      <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:${27 * s}px;line-height:1;letter-spacing:.01em;white-space:nowrap">IRON SYSTEMS</div>
      <div style="font-family:Inter;font-weight:600;font-size:${15 * s}px;line-height:1.2;white-space:nowrap">Powering Businesses with <span style="color:#F97316">Intelligent Technologies.</span></div>
      <div style="font-family:Inter;font-weight:500;font-size:${11 * s}px;color:#A8B3C4;letter-spacing:.02em;white-space:nowrap">${SERVICES.join(dot)}</div>
      ${extra}
    </div>
  </div>`;
}

function page(opt, w, h, s, align) {
  // align: 'li' = text group starts after the LinkedIn logo zone; 'fb' = centred
  const pos = align === 'li'
    ? `left:400px;right:40px;top:0;bottom:0;justify-content:flex-start`
    : `left:0;right:0;top:0;bottom:${Math.round(h * 0.08)}px;justify-content:center`;
  // Photo: cover the frame, keep the shards' bright edge to the right of the text.
  return `<html><head>${FONTS}</head><body style="margin:0;width:${w}px;height:${h}px;background:#0B0F17;overflow:hidden;position:relative">
<div style="position:absolute;inset:0;background:url(${BG}) ${align === 'li' ? '50% 58%' : '50% 50%'}/cover no-repeat"></div>
<div style="position:absolute;inset:0;background:linear-gradient(90deg,rgba(11,15,23,.55),rgba(11,15,23,.25) 50%,rgba(11,15,23,.55))"></div>
<div style="position:absolute;inset:0;background:radial-gradient(${align === 'li' ? '45% 130% at 52% 50%' : '40% 55% at 50% 46%'},rgba(11,15,23,.7),transparent 75%)"></div>
<div style="position:absolute;${pos};display:flex;align-items:center">${block(opt, s)}</div>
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

function overlay(imgFile, w, h, avatar) {
  // Mock of the page's profile picture over the cover (position approximated from each site's desktop layout).
  const img = 'data:image/png;base64,' + b64(imgFile);
  return `<html><body style="margin:0;width:${w}px;height:${h}px;position:relative;background:#18191A">
<img src="${img}" style="position:absolute;left:0;top:0;width:${w}px;height:${avatar.coverH}px">
<div style="position:absolute;left:${avatar.x}px;top:${avatar.y}px;width:${avatar.size}px;height:${avatar.size}px;border-radius:${avatar.round ? '50%' : '8px'};background:#0B0F17;border:${avatar.border}px solid #fff;box-sizing:border-box;display:flex;align-items:center;justify-content:center;color:#94A3B8;font:600 ${Math.round(avatar.size / 7)}px Inter,Arial">logo</div>
</body></html>`;
}

(async () => {
  for (const d of [LI_OUT, FB_OUT, CHECK_OUT]) fs.mkdirSync(d, { recursive: true });
  const browser = await chromium.launch();
  const made = [];
  for (const opt of ['A', 'B']) {
    const li1 = path.join(LI_OUT, `iron-systems-linkedin-cover-option-${opt}-1128x191.png`);
    const li2 = path.join(LI_OUT, `iron-systems-linkedin-cover-option-${opt}-2256x382.png`);
    await shot(browser, page(opt, 1128, 191, 1, 'li'), 1128, 191, 1, li1);
    await shot(browser, page(opt, 1128, 191, 1, 'li'), 1128, 191, 2, li2);
    const fb = path.join(FB_OUT, `iron-systems-facebook-cover-option-${opt}-1702x630.png`);
    await shot(browser, page(opt, 1702, 630, 2.15, 'fb'), 1702, 630, 1, fb);
    // Checks
    await shot(browser, page(opt, 1702, 630, 2.15, 'fb'), 1702, 630, 1,
      path.join(CHECK_OUT, `facebook-option-${opt}-mobile-crop-1120x630.png`), { x: 291, y: 0, width: 1120, height: 630 });
    await shot(browser, overlay(fb, 1702, 760, { coverH: 630, x: 60, y: 500, size: 336, round: true, border: 8 }), 1702, 760, 1,
      path.join(CHECK_OUT, `facebook-option-${opt}-with-profile-picture.png`));
    await shot(browser, overlay(li1, 1128, 260, { coverH: 191, x: 24, y: 130, size: 120, round: false, border: 4 }), 1128, 260, 1,
      path.join(CHECK_OUT, `linkedin-option-${opt}-with-page-logo.png`));
    made.push(li1, li2, fb);
  }
  // Comparison sheet: current covers (LinkedIn v1.3 live, Facebook as set on 2026-12-15) and options A and B.
  const cur = {
    li: path.join(M, 'LinkedIn', 'company-page', 'v1.3-shards_2026-10-23', 'images', 'iron-systems-linkedin-cover-1128x191.png'),
    fb: path.join(M, 'brand', 'iron-systems', 'hero-bg.jpg'),
  };
  const row = (label, li, fb, fbMime) => `<div style="margin:0 0 28px"><div style="font:600 20px Inter,Arial;color:#E2E8F0;margin:0 0 10px">${label}</div>
<div style="display:flex;gap:24px;align-items:flex-start">
<div><div style="font:500 13px Inter,Arial;color:#94A3B8;margin-bottom:6px">LinkedIn 1128 x 191</div><img src="data:image/png;base64,${b64(li)}" style="width:752px;height:auto;display:block"></div>
<div><div style="font:500 13px Inter,Arial;color:#94A3B8;margin-bottom:6px">Facebook 1702 x 630 (shown at 851 x 315)</div><img src="data:${fbMime};base64,${b64(fb)}" style="width:851px;height:315px;object-fit:cover;display:block"></div>
</div></div>`;
  const sheet = `<html><head>${FONTS}</head><body style="margin:0;padding:28px;background:#111827;width:1680px">
${row('Current: LinkedIn v1.3 (live) and Facebook (photo only, set 2026-12-15)', cur.li, cur.fb, 'image/jpeg')}
${row('Option A: clean', path.join(LI_OUT, 'iron-systems-linkedin-cover-option-A-1128x191.png'), path.join(FB_OUT, 'iron-systems-facebook-cover-option-A-1702x630.png'), 'image/png')}
${row('Option B: adds Makers of ProcurePilot and iron-sys.com', path.join(LI_OUT, 'iron-systems-linkedin-cover-option-B-1128x191.png'), path.join(FB_OUT, 'iron-systems-facebook-cover-option-B-1702x630.png'), 'image/png')}
</body></html>`;
  const p = await browser.newPage({ viewport: { width: 1736, height: 400 }, deviceScaleFactor: 1 });
  await p.setContent(sheet);
  await p.waitForTimeout(500);
  const sheetFile = path.join(CHECK_OUT, 'comparison-current-vs-options.png');
  await p.screenshot({ path: sheetFile, fullPage: true });
  await p.close();
  await browser.close();
  for (const f of [...made, sheetFile]) console.log('wrote', path.relative(M, f));
})();
