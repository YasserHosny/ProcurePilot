// Week 1 images, Claude's version (2026-12-15), made from image-brief-week-1.md. Drafts for Yasser's approval.
// GF-01/GF-04 (one image) and the GF-02 carousel (5 PNGs + 1 PDF). GF-03 waits for a real product screen.
// Run from marketing/: node campaigns/2026-12-company-gulf-foundation/source/render-week1-claude.cjs
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const M = path.join(__dirname, '..', '..', '..');
const OUT = path.join(__dirname, '..', 'assets', 'drafts', 'images', 'claude');
const b64 = (p) => fs.readFileSync(p).toString('base64');
const BG = 'data:image/jpeg;base64,' + b64(path.join(M, 'brand', 'iron-systems', 'hero-bg.jpg'));
const FONTS = '<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@125,500;125,800&family=Inter:wght@400;500&display=block" rel="stylesheet">';
const W = 1080, H = 1350;

const shell = (bgCss, inner, w = W, h = H) => `<html><head>${FONTS}</head><body style="margin:0;width:${w}px;height:${h}px;background:#0B0F17;overflow:hidden;position:relative;color:#F1F5F9">
${bgCss}
${inner}
</body></html>`;

const photo = (bright, pos) => `<div style="position:absolute;inset:0;background:url(${BG}) ${pos}/cover no-repeat;filter:saturate(.85) brightness(${bright})"></div>
<div style="position:absolute;inset:0;background:linear-gradient(180deg,rgba(11,15,23,.45),rgba(11,15,23,.1) 40%,rgba(11,15,23,.6))"></div>`;

const rule = (w, dir) => `<span style="display:inline-block;width:${w}px;height:2px;background:linear-gradient(90deg,${dir === 'l' ? 'transparent,#94A3B8' : '#94A3B8,transparent'});opacity:.7"></span>`;

function gf01(w = W, h = H) {
  return shell(photo(.6, '58% 50%') + `<div style="position:absolute;inset:0;background:radial-gradient(55% 32% at 50% 47%,rgba(11,15,23,.8),transparent 80%)"></div>`, `
<div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:34px;padding-bottom:40px;text-shadow:0 2px 20px rgba(0,0,0,.6)">
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:76px;letter-spacing:.16em;padding-left:.16em;white-space:nowrap">IRON SYSTEMS</div>
  <div style="display:flex;align-items:center;gap:22px">${rule(70, 'l')}<div style="font-family:Inter;font-weight:400;font-size:27px;letter-spacing:.05em;color:#CBD5E1;white-space:nowrap">Powering Businesses with <span style="color:#F97316">Intelligent Technologies.</span></div>${rule(70, 'r')}</div>
</div>
<div style="position:absolute;left:0;right:0;bottom:80px;text-align:center;font-family:Inter;font-weight:500;font-size:20px;letter-spacing:.3em;color:#94A3B8">IRON-SYS.COM</div>`, w, h);
}

const SLIDES = [
  { head: 'THE CHEAPEST QUOTE ISN’T ALWAYS THE CHEAPEST ORDER.', body: '<div style="font-size:34px;color:#CBD5E1">An example with two detergent quotes.</div>', orangeRule: true },
  { head: 'TWO QUOTES, TWO PACK SIZES', body: row('Supplier A', '25 kg drum', 'SAR 85') + row('Supplier B', '10 kg pail', 'SAR 36') },
  { head: 'PER KILO, A LOOKS CHEAPER', body: row('Supplier A', 'per kg', 'SAR 3.40') + row('Supplier B', 'per kg', 'SAR 3.60') },
  { head: 'ADD DELIVERY FOR A 50 KG ORDER', body: calc('Supplier A', '2 drums SAR 170 + delivery SAR 45', 'SAR 215', false) + calc('Supplier B', '5 pails SAR 180 + delivery SAR 0', 'SAR 180', true) },
  { head: 'COMPARE PACK FOR PACK, WITH DELIVERY INCLUDED.', body: '<div style="font-size:34px;line-height:1.45;color:#CBD5E1">ProcurePilot does this for every quote and shows the scoring.</div><div style="margin-top:44px;font-size:30px;letter-spacing:.04em;color:#F1F5F9">procurepilot.iron-sys.com</div>', orangeRule: true },
];

function row(who, what, price) {
  return `<div style="display:flex;align-items:baseline;justify-content:space-between;padding:30px 0;border-bottom:1px solid rgba(148,163,184,.25)">
  <div><div style="font-size:24px;letter-spacing:.2em;color:#94A3B8;text-transform:uppercase">${who}</div><div style="font-size:34px;margin-top:8px;color:#E2E8F0">${what}</div></div>
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:56px;color:#F1F5F9">${price}</div></div>`;
}
function calc(who, how, total, orange) {
  return `<div style="padding:30px 0;border-bottom:1px solid rgba(148,163,184,.25)">
  <div style="font-size:24px;letter-spacing:.2em;color:#94A3B8;text-transform:uppercase">${who}</div>
  <div style="display:flex;align-items:baseline;justify-content:space-between;margin-top:8px"><div style="font-size:30px;color:#CBD5E1">${how}</div>
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:60px;color:${orange ? '#F97316' : '#F1F5F9'};white-space:nowrap;margin-left:24px">${total}</div></div></div>`;
}

function slide(s, i) {
  return shell(photo(.22, '50% 50%') + '<div style="position:absolute;inset:0;background:rgba(11,15,23,.55)"></div>', `
<div style="position:absolute;left:96px;right:96px;top:96px;display:flex;justify-content:space-between;font-family:Inter;font-weight:500;font-size:20px;letter-spacing:.18em;color:#94A3B8">
  <span>EXAMPLE WITH MADE-UP NUMBERS</span><span>${i + 1}/5</span></div>
<div style="position:absolute;left:96px;right:96px;top:0;bottom:0;display:flex;flex-direction:column;justify-content:center;font-family:Inter">
  <div style="font-family:Archivo;font-stretch:125%;font-weight:800;font-size:${s.head.length > 34 ? 56 : 60}px;line-height:1.14;letter-spacing:.04em">${s.head}</div>
  <span style="display:block;width:96px;height:3px;margin:44px 0 48px;background:${s.orangeRule ? '#F97316' : '#94A3B8'};opacity:${s.orangeRule ? 1 : .6}"></span>
  ${s.body}
</div>
<div style="position:absolute;left:96px;bottom:90px;font-family:Inter;font-weight:500;font-size:20px;letter-spacing:.3em;color:#64748B">IRON SYSTEMS</div>`);
}

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch();
  const shot = async (html, file, w = W, h = H) => {
    const p = await browser.newPage({ viewport: { width: w, height: h } });
    await p.setContent(html); await p.evaluate(() => document.fonts.ready); await p.waitForTimeout(500);
    await p.screenshot({ path: path.join(OUT, file) }); await p.close();
  };
  await shot(gf01(), 'iron-systems-gf01-1080x1350.png');
  await shot(gf01(1080, 1080), 'iron-systems-gf01-1080x1080.png', 1080, 1080);
  await shot(gf01(1080, 1920), 'iron-systems-gf01-story-1080x1920.png', 1080, 1920);
  for (let i = 0; i < SLIDES.length; i++) await shot(slide(SLIDES[i], i), `iron-systems-gf02-slide-${i + 1}-1080x1350.png`);
  // PDF of the 5 slides
  const pdfHtml = `<html><head>${FONTS}<style>@page{size:${W}px ${H}px;margin:0}body{margin:0}img{display:block;width:${W}px;height:${H}px;page-break-after:always}</style></head><body>${
    SLIDES.map((_, i) => `<img src="data:image/png;base64,${b64(path.join(OUT, `iron-systems-gf02-slide-${i + 1}-1080x1350.png`))}">`).join('')}</body></html>`;
  const p = await browser.newPage();
  await p.setContent(pdfHtml); await p.waitForTimeout(300);
  await p.pdf({ path: path.join(OUT, 'iron-systems-gf02-carousel.pdf'), width: `${W}px`, height: `${H}px`, printBackground: true });
  await p.close();
  await browser.close();
  console.log('done', OUT);
})();
