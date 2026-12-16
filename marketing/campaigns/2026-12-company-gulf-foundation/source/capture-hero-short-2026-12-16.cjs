const path = require('path'); const { chromium } = require('playwright');
(async () => {
  const out = path.join(process.cwd(), 'campaigns/2026-12-company-gulf-foundation/assets/drafts/website-launch-post/captures');
  const b = await chromium.launch();
  for (const h of [700, 620]) {
    const p = await b.newPage({ viewport: { width: 1440, height: h }, deviceScaleFactor: 2 });
    await p.goto('https://www.iron-sys.com/', { waitUntil: 'networkidle', timeout: 60000 }); await p.waitForTimeout(6000);
    await p.screenshot({ path: path.join(out, `hero-1440x${h}@2x.png`) }); await p.close();
  }
  await b.close(); console.log('ok');
})();
