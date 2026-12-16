// LinkedIn post images v2 for the website restyle (2026-12-15). Designed images, no screenshot (Yasser:
// "it's like a restyling ... make an image for it not just take a screenshot"). Drafts for his approval.
//   C: "A NEW LOOK." in a steel finish over the forged-steel photo, the address in orange.
//   D: the steel IRON SYSTEMS wordmark with a white square "VISIT IRON-SYS.COM" button, echoing the site's hero.
// Sizes: 1080x1350 (feed) and 1200x627 (landscape).
// Run from marketing/: node campaigns/2026-12-company-gulf-foundation/source/render-website-post-v2-2026-12-15.cjs
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const M = path.join(__dirname, '..', '..', '..');
const DIR = path.join(__dirname, '..', 'assets', 'drafts', 'website-launch-post', 'v2');
const b64 = (p) => fs.readFileSync(p).toString('base64');
const BG = 'data:image/jpeg;base64,' + b64(path.join(M, 'brand', 'iron-systems', 'hero-bg.jpg'));
const FONTS = '<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@125,500;125,800&family=Inter:wght@400;500;600&display=block" rel="stylesheet">';
const HERO = 'data:image/png;base64,' + b64(path.join(M, 'campaigns', '2026-12-company-gulf-foundation', 'assets', 'drafts', 'website-launch-post', 'captures', 'hero-1440x900@2x.png'));
const steel = 'background:linear-gradient(180deg,#FFFFFF 0%,#E2E8F0 45%,#94A3B8 100%);-webkit-background-clip:text;background-clip:text;color:transparent';

const frame = (w, h, pos, bright, inner) => `<html><head>${FONTS}</head><body style="margin:0;width:${w}px;height:${h}px;background:#07090E;overflow:hidden;position:relative;color:#F1F5F9;font-family:Inter">
<div style="position:absolute;inset:0;background:url(${BG}) ${pos}/cover no-repeat;filter:saturate(.9) brightness(${bright})"></div>
<div style="position:absolute;inset:0;background:linear-gradient(115deg,rgba(7,9,14,.92) 0%,rgba(7,9,14,.55) 45%,rgba(7,9,14,.2) 70%,rgba(7,9,14,.6) 100%)"></div>
<div style="position:absolute;inset:0;background:linear-gradient(115deg,transparent 52%,rgba(255,255,255,.05) 58%,transparent 64%)"></div>
${inner}</body></html>`;

function optionC(w, h) {
  const p = h > w;
  const s = p ? 1 : .62;
  return frame(w, h, p ? '72% 50%' : '60% 50%', .75, `
<div style="position:absolute;left:${p ? 96 : 80}px;top:${p ? 96 : 64}px;font-weight:500;font-size:${20 * s + (p ? 0 : 3)}px;letter-spacing:.34em;color:#94A3B8">IRON SYSTEMS</div>
<div style="position:absolute;left:${p ? 96 : 80}px;right:${p ? 96 : 80}px;top:0;bottom:0;display:flex;flex-direction:column;justify-content:center">
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:${150 * s}px;line-height:.98;letter-spacing:.02em;${steel}">A NEW<br>LOOK.</div>
  <div style="margin-top:${42 * s}px;font-size:${30 * s + (p ? 0 : 4)}px;letter-spacing:.02em;color:#CBD5E1;max-width:${p ? 760 : 620}px;line-height:1.4">Same engineering. A sharper way to show it.</div>
</div>
<div style="position:absolute;left:${p ? 96 : 80}px;bottom:${p ? 96 : 60}px;font-weight:600;font-size:${p ? 26 : 20}px;letter-spacing:.24em;color:#F97316">IRON-SYS.COM</div>`);
}

function optionD(w, h) {
  const p = h > w;
  const s = p ? 1 : .74;
  return frame(w, h, p ? '65% 50%' : '55% 50%', .7, `
<div style="position:absolute;inset:0;background:radial-gradient(${p ? '60% 35%' : '50% 60%'} at 50% 50%,rgba(7,9,14,.75),transparent 80%)"></div>
<div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:${34 * s}px">
  <div style="font-weight:500;font-size:${18 * s}px;letter-spacing:.34em;color:#94A3B8">THE WEBSITE, RESTYLED</div>
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:${84 * s}px;letter-spacing:.14em;padding-left:.14em;white-space:nowrap;${steel}">IRON SYSTEMS</div>
  <div style="font-size:${27 * s}px;letter-spacing:.04em;color:#CBD5E1;white-space:nowrap">Powering Businesses with <span style="color:#F97316">Intelligent Technologies.</span></div>
  <div style="margin-top:${18 * s}px;background:#F8FAFC;color:#07090E;font-weight:600;font-size:${19 * s}px;letter-spacing:.26em;padding:${24 * s}px ${44 * s}px">VISIT IRON-SYS.COM</div>
</div>`);
}

function optionE(w, h, headline = 'A SHARPER<br>LOOK.', o = {}) {
  // The restyled hero as a crafted object: a slim dark browser frame at a slight 3D angle, partly off the edge.
  const p = h > w;
  const fw = o.fw || (p ? 1180 : 900);
  return frame(w, h, '50% 50%', .45, `
<div style="position:absolute;inset:0;background:linear-gradient(180deg,rgba(7,9,14,.5),rgba(7,9,14,.85))"></div>
<div style="position:absolute;left:${p ? 96 : 64}px;top:${p ? 110 : 0}px;${p ? '' : 'bottom:0;'}display:flex;flex-direction:column;justify-content:center;gap:${p ? 26 : 16}px;width:${p ? 888 : 520}px">
  <div style="font-weight:500;font-size:${p ? 20 : 14}px;letter-spacing:.34em;color:#94A3B8">IRON SYSTEMS</div>
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:${o.size || (p ? 92 : (headline.includes('SHARPER') ? 50 : 37))}px;line-height:1.02;white-space:nowrap;letter-spacing:.02em;${steel}" id="hl">${headline}</div>
  <div style="font-weight:600;font-size:${p ? 24 : 16}px;letter-spacing:.24em;color:#F97316">IRON-SYS.COM</div>
</div>
<div style="position:absolute;${o.framePos || (p ? 'left:150px;top:640px' : 'left:470px;top:110px')};perspective:1800px">
  <div style="width:${fw}px;transform:rotateY(-20deg) rotateX(8deg) rotateZ(1deg);transform-origin:left center;border:1px solid rgba(148,163,184,.35);background:#0B0F17;box-shadow:0 50px 120px rgba(0,0,0,.75)">
    <div style="height:${p ? 34 : 26}px;display:flex;align-items:center;gap:8px;padding-left:16px;border-bottom:1px solid rgba(148,163,184,.2)">
      <span style="width:9px;height:9px;border-radius:50%;background:#334155"></span><span style="width:9px;height:9px;border-radius:50%;background:#334155"></span><span style="width:9px;height:9px;border-radius:50%;background:#334155"></span>
      <span style="margin-left:24px;font-size:${p ? 14 : 12}px;letter-spacing:.08em;color:#64748B">iron-sys.com</span></div>
    <img src="${o.hero || HERO}" style="display:block;width:100%;height:auto">
  </div>
  <div style="width:${fw}px;height:120px;margin-top:6px;transform:rotateY(-20deg) rotateX(8deg) scaleY(-1);transform-origin:left center;background:url(${o.hero || HERO}) center bottom/100% auto no-repeat;opacity:${o.noReflection ? 0 : .08};-webkit-mask-image:linear-gradient(180deg,#000,transparent)"></div>
</div>`);
}
(async () => {
  fs.mkdirSync(DIR, { recursive: true });
  const browser = await chromium.launch();
  const shot = async (html, w, h, file) => {
    const pg = await browser.newPage({ viewport: { width: w, height: h } });
    await pg.setContent(html); await pg.evaluate(() => document.fonts.ready); await pg.waitForTimeout(500);
    await pg.screenshot({ path: path.join(DIR, file) }); await pg.close();
  };
  for (const [name, fn] of [['C-new-look', optionC], ['D-wordmark-button', optionD], ['E-angled-browser', optionE]]) {
    await shot(fn(1080, 1350), 1080, 1350, `website-restyle-option-${name}-1080x1350.png`);
    await shot(fn(1200, 627), 1200, 627, `website-restyle-option-${name}-1200x627.png`);
  }
  // v3 (2026-12-15): Yasser liked E, asked for a more exciting headline than A SHARPER LOOK. Three variants, new folder.
  const V3 = path.join(DIR, '..', 'v3');
  fs.mkdirSync(V3, { recursive: true });
  for (const [slug, hl] of [['the-new-look-is-live', 'THE NEW LOOK<br>IS LIVE.'], ['see-whats-changed', 'SEE WHAT\u2019S<br>CHANGED.'], ['come-see-whats-new', 'COME SEE<br>WHAT\u2019S NEW.']]) {
    for (const [w, h] of [[1200, 627], [1080, 1350]]) {
      const pg = await browser.newPage({ viewport: { width: w, height: h } });
      await pg.setContent(optionE(w, h, hl)); await pg.evaluate(() => document.fonts.ready); await pg.waitForTimeout(500);
      await pg.screenshot({ path: path.join(V3, `website-restyle-E-${slug}-${w}x${h}.png`) }); await pg.close();
    }
  }  // v4 (2026-12-16): Yasser: back to "A SHARPER LOOK." on one line, the site URL as the second line, image E.
  const V4 = path.join(DIR, '..', 'v4');
  fs.mkdirSync(V4, { recursive: true });
  for (const [w, h, o] of [[1200, 627, { size: 34, framePos: 'left:540px;top:110px' }], [1080, 1350, { size: 66 }]]) {
    const pg = await browser.newPage({ viewport: { width: w, height: h } });
    await pg.setContent(optionE(w, h, 'A SHARPER LOOK.', o)); await pg.evaluate(() => document.fonts.ready); await pg.waitForTimeout(500);
    await pg.screenshot({ path: path.join(V4, `website-restyle-E-a-sharper-look-${w}x${h}.png`) }); await pg.close();
  }  // v5 (2026-12-16): Yasser approved E but wants the headline and text to invite people to check the services and
  // see the products. One-line headline, auto-fitted to the space left of the browser frame.
  const V5 = path.join(DIR, '..', 'v5');
  fs.mkdirSync(V5, { recursive: true });
  for (const [slug, hl] of [['see-what-we-build', 'SEE WHAT WE BUILD.'], ['explore-our-work', 'EXPLORE OUR WORK.']]) {
    for (const [w, h, o, maxW] of [[1200, 627, { size: 38, framePos: 'left:600px;top:110px' }, 500], [1080, 1350, { size: 66 }, 888]]) {
      const pg = await browser.newPage({ viewport: { width: w, height: h } });
      await pg.setContent(optionE(w, h, hl, o)); await pg.evaluate(() => document.fonts.ready);
      await pg.evaluate((mw) => { const el = document.getElementById('hl'); el.style.display = 'inline-block'; el.style.alignSelf = 'flex-start'; let s = parseFloat(getComputedStyle(el).fontSize); while (el.scrollWidth > mw && s > 20) { s -= 1; el.style.fontSize = s + 'px'; } }, maxW);
      await pg.waitForTimeout(400);
      await pg.screenshot({ path: path.join(V5, `website-restyle-E-${slug}-${w}x${h}.png`) }); await pg.close();
    }
  }  // v6 (2026-12-16): Yasser: headline "A Sharper look" (one line, URL second), and less space between the navbar and
  // the hero text in the screenshot: the live site captured at a shorter window (1440x620), where its own layout
  // brings the text closer to the navbar.
  const V6 = path.join(DIR, '..', 'v6');
  fs.mkdirSync(V6, { recursive: true });
  const HERO620 = 'data:image/png;base64,' + b64(path.join(DIR, '..', 'captures', 'hero-1440x620@2x.png'));
  for (const [w, h, o, maxW] of [[1200, 627, { size: 38, framePos: 'left:590px;top:140px', hero: HERO620, fw: 760, noReflection: true }, 500], [1080, 1350, { size: 66, framePos: 'left:120px;top:520px', hero: HERO620, fw: 1000, noReflection: true }, 888]]) {
    const pg = await browser.newPage({ viewport: { width: w, height: h } });
    await pg.setContent(optionE(w, h, 'A SHARPER LOOK.', o)); await pg.evaluate(() => document.fonts.ready);
    await pg.evaluate((mw) => { const el = document.getElementById('hl'); el.style.display = 'inline-block'; el.style.alignSelf = 'flex-start'; let s = parseFloat(getComputedStyle(el).fontSize); while (el.scrollWidth > mw && s > 20) { s -= 1; el.style.fontSize = s + 'px'; } }, maxW);
    await pg.waitForTimeout(400);
    await pg.screenshot({ path: path.join(V6, `website-restyle-E-a-sharper-look-${w}x${h}.png`) }); await pg.close();
  }  await browser.close();
  console.log('done');
})();
