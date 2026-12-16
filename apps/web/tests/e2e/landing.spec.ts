import AxeBuilder from '@axe-core/playwright';
import { test, expect, type Page } from '@playwright/test';

/**
 * Guest Landing Page E2E Tests: PPS-35 / PPS-36 / PPS-45, and the Ledger redesign.
 *
 * Guarantees:
 * - Unauthenticated "/" displays the landing page (not a redirect to /auth/sign-in)
 * - The page has its sections in order, with four workflow steps and six control facts
 * - Every product screen loads and is captioned as demonstration data
 * - The pilot buttons lead to the pilot panel, which offers the three mail options
 * - Sign in navigates to /auth/sign-in
 * - Iron Systems links point to https://www.iron-sys.com/ with rel noopener
 * - RTL (ar) render has dir="rtl" and Arabic copy
 * - Language toggle flow between EN and Arabic
 * - Screenshot dialog named by caption + axe scan while open + focus return
 * - In the dialog ArrowRight moves on; in Arabic ArrowLeft does
 * - The navigation stays on screen and takes its compact form after scrolling
 * - No em dash or en dash anywhere on the page
 * - No horizontal page scroll at 375px and 360px
 */

const HEADLINE_EN = "The cheapest quote isn't always the cheapest order.";
const HEADLINE_AR = 'أرخص عرض سعر ليس دائمًا أرخص طلبية.';

async function useLocale(page: Page, locale: 'en' | 'ar'): Promise<void> {
  await page.addInitScript((initialLocale) => {
    localStorage.setItem('pp.locale', initialLocale);
    localStorage.setItem('pp.locale.chosen', initialLocale);
  }, locale);
}

/** Scrolls through the page so lazily loaded screens are requested, then waits for them. */
async function loadAllScreens(page: Page): Promise<void> {
  await page.evaluate(async () => {
    const step = Math.max(200, Math.floor(window.innerHeight * 0.8));
    for (let y = 0; y < document.documentElement.scrollHeight; y += step) {
      window.scrollTo(0, y);
      await new Promise((resolve) => setTimeout(resolve, 60));
    }
    window.scrollTo(0, 0);
    await Promise.all(
      Array.from(document.images).map((img) =>
        img.complete ? null : new Promise((resolve) => { img.onload = img.onerror = resolve; })
      )
    );
  });
}

test.describe('Guest Landing Page (PPS-35, PPS-36, PPS-45)', () => {
  test('unauthenticated "/" displays the landing page without redirecting', async ({ page }) => {
    await useLocale(page, 'en');
    await page.goto('/');

    // Verify URL remains "/" and does not redirect to /auth/sign-in
    await expect(page).toHaveURL(/\/$/);

    // Verify hero headline is visible
    const headline = page.locator('.hero-headline');
    await expect(headline).toBeVisible();
    await expect(headline).toContainText(HEADLINE_EN);

    // Verify workflow section is rendered with four steps
    const stepCards = page.locator('.step-card');
    await expect(stepCards).toHaveCount(4);

    // Verify the later sections are rendered
    await expect(page.locator('#evidence-heading')).toContainText('Calculated saving is not yet verified saving.');
    await expect(page.locator('.control-fact')).toHaveCount(6);
    await expect(page.locator('.faq-row')).toHaveCount(4);

    // Verify Iron Systems link
    const ironSysLinks = page.locator('a[href="https://www.iron-sys.com/"]');
    await expect(ironSysLinks.first()).toHaveAttribute('rel', /noopener/);
    await expect(ironSysLinks.first()).toHaveAttribute('target', '_blank');
  });

  test('the hero pilot button leads to the pilot panel, which offers the three mail options', async ({ page }) => {
    await useLocale(page, 'en');
    await page.goto('/');

    const heroCta = page.locator('.hero-primary-btn');
    await expect(heroCta).toBeVisible();
    await expect(heroCta).toHaveText('Talk to us about a pilot');
    await heroCta.click();

    await expect(page).toHaveURL(/#pilot$/);
    const pilotCta = page.locator('.pilot-primary-btn');
    await expect(pilotCta).toBeInViewport();
    await expect(page.locator('.hero-headline')).toBeVisible();

    await pilotCta.click();
    const mailOptions = page.locator('a[mat-menu-item]');
    await expect(mailOptions).toHaveCount(3);
    await expect(mailOptions.first()).toHaveAttribute('href', /^https:\/\/mail\.google\.com\//);
    await expect(mailOptions.last()).toHaveAttribute('href', /^mailto:/);
    await page.keyboard.press('Escape');

    await expect(page.locator('.pilot-whatsapp-btn')).toHaveAttribute('href', /^https:\/\/wa\.me\/\d+\?text=/);
    await expect(page.locator('.pilot-email-link')).toHaveAttribute('href', /^mailto:/);
  });

  test.describe('fresh visitor defaults without explicit choice', () => {
    test.use({ storageState: { cookies: [], origins: [] } });

    test('unauthenticated "/" defaults to Arabic in RTL without query param', async ({ page }) => {
      await page.goto('/');

      await expect(page).toHaveURL(/\/$/);
      const html = page.locator('html');
      await expect(html).toHaveAttribute('dir', 'rtl');
      await expect(html).toHaveAttribute('lang', 'ar');

      const headline = page.locator('.hero-headline');
      await expect(headline).toBeVisible();
      await expect(headline).toContainText(HEADLINE_AR);
    });

    test('unauthenticated "/auth/sign-in" defaults to Arabic in RTL without query param', async ({ page }) => {
      await page.goto('/auth/sign-in');

      await expect(page).toHaveURL(/\/auth\/sign-in$/);
      const html = page.locator('html');
      await expect(html).toHaveAttribute('dir', 'rtl');
      await expect(html).toHaveAttribute('lang', 'ar');
    });
  });

  test('the navigation links jump to their sections and the bar stays on screen in its compact form', async ({ page }) => {
    await useLocale(page, 'en');
    await page.goto('/');

    const header = page.locator('.landing-header');
    await expect(header).not.toHaveClass(/is-scrolled/);

    const links = page.locator('.header-nav-link');
    await expect(links).toHaveCount(3);
    await expect(links).toHaveText(['Product', 'How it works', 'Pilot']);

    await links.nth(1).click();
    await expect(page).toHaveURL(/#how$/);
    await expect(page.locator('#workflow-heading')).toBeInViewport();
    await expect(header).toHaveClass(/is-scrolled/);
    await expect(header).toBeInViewport();

    await links.nth(2).click();
    await expect(page).toHaveURL(/#pilot$/);
    await expect(page.locator('#pilot-heading')).toBeInViewport();

    await links.nth(0).click();
    await expect(page).toHaveURL(/#product$/);
    await expect(page.locator('.hero-preview-image')).toBeInViewport();
  });

  for (const locale of ['en', 'ar'] as const) {
    test(`every product screen loads and is captioned as demonstration data in ${locale}`, async ({ page }) => {
      await useLocale(page, locale);
      await page.goto('/');
      await expect(page.locator('.hero-headline')).toBeVisible();
      await loadAllScreens(page);

      // The phone screen exists as an English capture only, so the Arabic page has one screen fewer.
      const screenCount = locale === 'en' ? 7 : 6;
      const screens = page.locator('figure img');
      await expect(screens).toHaveCount(screenCount);
      const state = await screens.evaluateAll((imgs) =>
        (imgs as HTMLImageElement[]).map((img) => ({
          src: img.getAttribute('src'),
          loaded: img.complete && img.naturalWidth > 0,
          sized: Boolean(img.getAttribute('width')) && Boolean(img.getAttribute('height')),
          alt: (img.getAttribute('alt') ?? '').length,
        }))
      );
      for (const screen of state) {
        expect(screen.src).toMatch(
          screen.src?.includes('phone') ? /^\/landing\/general\/phone-approval\.jpg$/ : new RegExp(`^/landing/real/${locale}/`)
        );
        expect(screen.loaded, `${screen.src} loaded`).toBe(true);
        expect(screen.sized, `${screen.src} has width and height`).toBe(true);
        expect(screen.alt, `${screen.src} has alternative text`).toBeGreaterThan(20);
      }

      const captions = page.locator('.shot-caption, .hero-shot-label');
      await expect(captions).toHaveCount(screenCount);
      const label = locale === 'en' ? 'Demonstration data' : 'بيانات توضيحية';
      for (const caption of await captions.allTextContents()) {
        expect(caption).toContain(label);
      }
    });

    test(`the guide video follows the four steps in ${locale}, with its own recording and no autoplay`, async ({ page }) => {
      await useLocale(page, locale);
      await page.goto('/');
      await expect(page.locator('.hero-headline')).toBeVisible();

      const video = page.locator('#guide video.guide-video');
      await video.scrollIntoViewIfNeeded();
      await expect(page.locator('#guide-heading')).toHaveText(locale === 'en' ? 'See it step by step' : 'شاهد الخطوات');
      await expect(video).toHaveAttribute('src', `/landing/guide/guide-${locale}.mp4`);
      await expect(video).toHaveAttribute('poster', `/landing/guide/guide-${locale}.webp`);
      await expect(video).toHaveAttribute('preload', 'metadata');
      await expect(page.locator('#guide .guide-caption')).toContainText(
        locale === 'en' ? 'Demonstration data' : 'بيانات توضيحية'
      );

      // It waits for the visitor: paused, silent, and the recording itself is reachable.
      await expect
        .poll(() => video.evaluate((el) => (el as HTMLVideoElement).readyState), { timeout: 15_000 })
        .toBeGreaterThanOrEqual(1);
      const state = await video.evaluate((el) => {
        const media = el as HTMLVideoElement;
        return { paused: media.paused, muted: media.muted, autoplay: media.autoplay, duration: Math.round(media.duration) };
      });
      expect(state).toEqual({ paused: true, muted: true, autoplay: false, duration: 76 });
    });

    test(`the page carries no em dash or en dash in ${locale}`, async ({ page }) => {
      await useLocale(page, locale);
      await page.goto('/');
      await expect(page.locator('.hero-headline')).toBeVisible();

      const offenders = await page.evaluate(() => {
        const dashes = /[—–]/;
        const root = document.querySelector('app-landing');
        if (!root) return ['app-landing not found'];
        const strings = [
          (root as HTMLElement).innerText,
          ...Array.from(root.querySelectorAll('[alt]')).map((el) => el.getAttribute('alt') ?? ''),
          ...Array.from(root.querySelectorAll('[aria-label]')).map((el) => el.getAttribute('aria-label') ?? ''),
          ...Array.from(root.querySelectorAll('[title]')).map((el) => el.getAttribute('title') ?? ''),
        ];
        return strings.filter((value) => dashes.test(value));
      });
      expect(offenders).toEqual([]);
    });

    test(`the full landing page has no WCAG 2.1 AA violations in ${locale}`, async ({ page }) => {
      await useLocale(page, locale);
      await page.goto('/');

      await expect(page).toHaveURL(/\/$/);
      await expect(page.locator('html')).toHaveAttribute('lang', locale);
      await expect(page.locator('html')).toHaveAttribute('dir', locale === 'ar' ? 'rtl' : 'ltr');
      await expect(page.locator('.hero-headline')).toBeVisible();
      await expect(page.locator('.step-card')).toHaveCount(4);
      await expect(page.locator('.shot-enlarge-btn')).toHaveCount(4);
      await expect(page.locator('main')).toHaveCount(1);
      await expect(page.locator('h1')).toHaveCount(1);
      await loadAllScreens(page);

      const results = await new AxeBuilder({ page })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
        .analyze();
      expect(results.violations).toEqual([]);
    });

    test(`at 375x812, ${locale} load and language toggle keep the page at the top`, async ({ page }) => {
      await page.setViewportSize({ width: 375, height: 812 });
      await useLocale(page, locale);
      await page.goto('/');

      const html = page.locator('html');
      const headline = page.locator('.hero-headline');
      await expect(html).toHaveAttribute('lang', locale);
      await expect(headline).toContainText(locale === 'en' ? HEADLINE_EN : HEADLINE_AR);
      await expect.poll(() => page.evaluate(() => Math.abs(window.scrollY))).toBeLessThanOrEqual(1);

      await page.getByRole('button', { name: locale === 'en' ? 'عربي' : 'EN', exact: true }).click();

      const nextLocale = locale === 'en' ? 'ar' : 'en';
      await expect(html).toHaveAttribute('lang', nextLocale);
      await expect(html).toHaveAttribute('dir', nextLocale === 'ar' ? 'rtl' : 'ltr');
      await expect(headline).toContainText(nextLocale === 'en' ? HEADLINE_EN : HEADLINE_AR);
      await expect.poll(() => page.evaluate(() => Math.abs(window.scrollY))).toBeLessThanOrEqual(1);
    });

    test(`at 375x812 in ${locale}, every section fits the screen and none makes the page scroll sideways`, async ({ page }) => {
      await page.setViewportSize({ width: 375, height: 812 });
      await useLocale(page, locale);
      await page.goto('/');
      await expect(page.locator('.hero-headline')).toBeVisible();
      await loadAllScreens(page);

      const blocks = page.locator(
        '.landing-header, .landing-hero, .problem-section, .workflow-step, .guide-section, .evidence-section, .control-fact, .control-phone, .maker-card, .pilot-panel, .landing-footer'
      );
      const count = await blocks.count();
      expect(count).toBeGreaterThanOrEqual(18);

      for (let i = 0; i < count; i++) {
        const block = blocks.nth(i);
        await block.scrollIntoViewIfNeeded();
        const box = await block.boundingBox();
        expect(box, `block ${i} has a box`).not.toBeNull();
        if (box) {
          expect(box.x, `block ${i} starts on screen`).toBeGreaterThanOrEqual(-1);
          expect(box.x + box.width, `block ${i} ends on screen`).toBeLessThanOrEqual(376);
        }
        expect(await page.evaluate(() => window.scrollX)).toBe(0);
      }
    });
  }

  for (const width of [375, 360]) {
    test(`no horizontal page scroll at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 667 });
      await page.goto('/');
      await expect(page.locator('.hero-headline')).toBeVisible();

      const hasHorizontalScroll = await page.evaluate(() => {
        return document.documentElement.scrollWidth > document.documentElement.clientWidth;
      });
      expect(hasHorizontalScroll).toBe(false);
    });
  }

  test('Enlarge opens a dialog named by caption, runs axe scan, and Escape closes it returning focus', async ({ page }) => {
    await useLocale(page, 'en');
    await page.goto('/');

    const enlargeBtn = page.locator('.shot-enlarge-btn').first();
    await enlargeBtn.scrollIntoViewIfNeeded();
    await expect(enlargeBtn).toBeVisible();
    await expect(enlargeBtn).toHaveAttribute('aria-label', 'Enlarge screenshot: Quotation review · Demonstration data');
    await enlargeBtn.focus();
    await enlargeBtn.click();

    // Wait for the dialog to be visible
    const dialog = page.locator('mat-dialog-container');
    await expect(dialog).toBeVisible();

    // Verify dialog is named by caption
    const dialogTitle = dialog.locator('[mat-dialog-title]');
    await expect(dialogTitle).toBeVisible();
    await expect(dialogTitle).toHaveText('Quotation review · Demonstration data');
    await expect(dialog.locator('.dialog-image')).toHaveAttribute('src', /^\/landing\/real\/(en|ar)\/step-quote\.webp$/);

    // Run axe scan while dialog is open
    const results = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
      .analyze();
    expect(results.violations).toEqual([]);

    // Close via Escape key
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);

    // Verify focus is returned to the trigger button
    await expect(enlargeBtn).toBeFocused();
  });

  test('in the dialog, Next, Previous and the arrow keys step through the four screens', async ({ page }) => {
    await useLocale(page, 'en');
    await page.goto('/');

    await page.locator('.shot-enlarge-btn').nth(1).click();
    const dialog = page.locator('mat-dialog-container');
    const title = dialog.locator('[mat-dialog-title]');
    const image = dialog.locator('.dialog-image');
    const prevBtn = dialog.locator('.dialog-nav-btn.prev-btn');
    const nextBtn = dialog.locator('.dialog-nav-btn.next-btn');

    await expect(title).toHaveText('Basket split · Demonstration data');
    await expect(image).toHaveAttribute('src', /^\/landing\/real\/(en|ar)\/step-split\.webp$/);

    await nextBtn.click();
    await expect(title).toHaveText('Purchase request · Demonstration data');
    await nextBtn.focus();
    await page.keyboard.press('ArrowRight');
    await expect(title).toHaveText('Savings ledger · Demonstration data');
    await expect(image).toHaveAttribute('src', /^\/landing\/real\/(en|ar)\/step-ledger\.webp$/);
    await expect(nextBtn).toBeDisabled();

    await page.keyboard.press('ArrowLeft');
    await expect(title).toHaveText('Purchase request · Demonstration data');
    await prevBtn.click();
    await prevBtn.click();
    await expect(title).toHaveText('Quotation review · Demonstration data');
    await expect(prevBtn).toBeDisabled();
  });

  test('in RTL / Arabic, ArrowLeft moves forward in the dialog and Arabic captions render', async ({ page }) => {
    await page.goto('/');
    await page.evaluate(() => {
      localStorage.setItem('pp.locale', 'ar');
      localStorage.setItem('pp.locale.chosen', 'ar');
    });
    await page.reload();

    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl');

    const captions = page.locator('.workflow-step .shot-caption');
    await expect(captions.nth(0)).toContainText('مراجعة عرض السعر');
    await expect(captions.nth(1)).toContainText('تقسيم السلة');

    await page.locator('.shot-enlarge-btn').first().click();
    const dialog = page.locator('mat-dialog-container');
    const title = dialog.locator('[mat-dialog-title]');
    await expect(title).toContainText('مراجعة عرض السعر');

    // In RTL, ArrowLeft moves forward to the next screen
    await dialog.locator('.dialog-nav-btn.next-btn').focus();
    await page.keyboard.press('ArrowLeft');
    await expect(title).toContainText('تقسيم السلة');
    await expect(dialog.locator('.dialog-image')).toHaveAttribute('src', '/landing/real/ar/step-split.webp');

    await page.keyboard.press('ArrowRight');
    await expect(title).toContainText('مراجعة عرض السعر');
  });

  test('header Sign in button navigates to /auth/sign-in', async ({ page }) => {
    await page.goto('/');

    const headerSignIn = page.locator('.header-signin-btn');
    await expect(headerSignIn).toBeVisible();
    await headerSignIn.click();

    await page.waitForURL('**/auth/sign-in');
    await expect(page).toHaveURL(/\/auth\/sign-in$/);
  });

  test('footer Sign in link navigates to /auth/sign-in', async ({ page }) => {
    await page.goto('/');

    const footerSignIn = page.locator('.footer-signin-link');
    await expect(footerSignIn).toBeVisible();
    await footerSignIn.click();

    await page.waitForURL('**/auth/sign-in');
    await expect(page).toHaveURL(/\/auth\/sign-in$/);
  });

  test('footer legal links navigate to the privacy and terms pages', async ({ page }) => {
    await page.goto('/');

    const legalLinks = page.locator('.footer-legal-link');
    await expect(legalLinks).toHaveCount(2);
    await legalLinks.nth(0).click();
    await expect(page).toHaveURL(/\/privacy$/);

    await page.goto('/');
    await page.locator('.footer-legal-link').nth(1).click();
    await expect(page).toHaveURL(/\/terms$/);
  });

  test('renders in RTL and Arabic when Arabic locale is selected', async ({ page }) => {
    await page.goto('/');
    await page.evaluate(() => {
      localStorage.setItem('pp.locale', 'ar');
      localStorage.setItem('pp.locale.chosen', 'ar');
    });
    await page.reload();

    const html = page.locator('html');
    await expect(html).toHaveAttribute('dir', 'rtl');
    await expect(html).toHaveAttribute('lang', 'ar');

    const headline = page.locator('.hero-headline');
    await expect(headline).toBeVisible();
    await expect(headline).toContainText(HEADLINE_AR);
    await expect(page.locator('.hero-primary-btn')).toHaveText('تواصل معنا عن التجربة');
    await expect(page.locator('.control-fact')).toHaveCount(6);
  });

  test('toggles language between EN and Arabic on public pages', async ({ page }) => {
    // English comes from the project's base storageState, which seeds localStorage once per
    // context. An addInitScript would re-run on page.reload() and overwrite the toggle's choice.
    await page.goto('/');

    const html = page.locator('html');
    await expect(html).toHaveAttribute('dir', 'ltr');
    await expect(html).toHaveAttribute('lang', 'en');

    const landingToggle = page.getByRole('button', { name: 'عربي' });
    await expect(landingToggle).toBeVisible();
    await landingToggle.click();

    await expect(html).toHaveAttribute('dir', 'rtl');
    await expect(html).toHaveAttribute('lang', 'ar');
    const headline = page.locator('.hero-headline');
    await expect(headline).toContainText(HEADLINE_AR);

    await page.reload();
    await expect(html).toHaveAttribute('dir', 'rtl');
    await expect(html).toHaveAttribute('lang', 'ar');
    await expect(headline).toContainText(HEADLINE_AR);

    await page.goto('/auth/sign-in');
    await expect(html).toHaveAttribute('dir', 'rtl');
    await expect(html).toHaveAttribute('lang', 'ar');

    const signinToggle = page.getByRole('button', { name: 'EN' });
    await expect(signinToggle).toBeVisible();
    await signinToggle.click();
    await expect(html).toHaveAttribute('dir', 'ltr');
    await expect(html).toHaveAttribute('lang', 'en');
  });
});
