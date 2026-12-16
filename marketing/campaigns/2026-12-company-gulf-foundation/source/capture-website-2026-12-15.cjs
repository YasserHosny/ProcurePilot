// Captures the live redesigned website (www.iron-sys.com) for the "new website" LinkedIn post, 2026-12-15.
// Read-only: opens the public site, scrolls, takes screenshots and the visible text. Nothing is changed.
// Run from marketing/: node campaigns/2026-12-company-gulf-foundation/source/capture-website-2026-12-15.cjs
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const OUT = path.join(__dirname, '..', 'assets', 'drafts', 'website-launch-post', 'captures');

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  await page.goto('https://www.iron-sys.com/', { waitUntil: 'networkidle', timeout: 60000 });
  await page.waitForTimeout(6000); // hero entrance animation
  await page.screenshot({ path: path.join(OUT, 'hero-1440x900@2x.png') });
  // Scroll through the page so reveal animations run, saving a frame per screen.
  const total = await page.evaluate(() => document.documentElement.scrollHeight);
  let i = 0;
  for (let y = 900; y < total; y += 900) {
    await page.evaluate((yy) => window.scrollTo(0, yy), y);
    await page.waitForTimeout(1800);
    i += 1;
    await page.screenshot({ path: path.join(OUT, `section-${String(i).padStart(2, '0')}-1440x900@2x.png`) });
  }
  const text = await page.evaluate(() => document.body.innerText);
  fs.writeFileSync(path.join(OUT, 'page-text.txt'), text);
  await browser.close();
  console.log('captured', i + 1, 'screens; page height', total);
})();
