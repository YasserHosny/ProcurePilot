import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

import {
  apiAsUser,
  createIsolatedWorkspace,
  createTestProduct,
  createTestSupplier,
  signIn,
  type Credentials,
} from './support/api';
import { openAsyncSelect } from './support/select';

/**
 * Spec 026 (T036): the RFQ link on the upload page and in quotation review meets WCAG 2.1 AA in
 * English and Arabic (RTL), with a supplier chosen, an RFQ preselected, and a quote linked.
 */

const WCAG_21_AA = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];

/** A real 8×8 JPEG, so review's image preview loads and is scanned (PPS-257). */
const WHITE_JPEG = Buffer.from(
  '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABALDA4MChAODQ4SERATGCgaGBYWGDEjJR0oOjM9PDkzODdASFxOQERXRTc4UG1RV19iZ2hnPk1xeXBkeFxlZ2P/2wBDARESEhgVGC8aGi9jQjhCY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2P/wAARCAAIAAgDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD0CiiigD//2Q==',
  'base64',
);

async function scan(page: Page) {
  return (
    new AxeBuilder({ page })
      .withTags(WCAG_21_AA)
      .exclude('.nav-item.disabled')
      .analyze()
  );
}

function describeViolations(results: Awaited<ReturnType<typeof scan>>): string {
  return results.violations
    .map((v) => `${v.id} (${v.impact}): ${v.help} — ${v.nodes.length} node(s)`)
    .join('\n');
}

async function signInUi(page: Page, creds: Credentials): Promise<void> {
  await page.context().clearCookies();
  await page.goto('/auth/sign-in');
  await page.evaluate(() => localStorage.clear());
  await page.fill('input[formControlName="email"]', creds.ownerEmail);
  await page.fill('input[formControlName="password"]', creds.ownerPassword);
  await page.click('button[type="submit"]');
  await page.waitForURL('**/home');
}

async function seedRfq(creds: Credentials, stamp: string): Promise<{ supplierName: string }> {
  const token = await signIn(creds.ownerEmail, creds.ownerPassword);
  const product = await createTestProduct(token, {
    tenant_name: `Basmati rice ${stamp}`,
    base_unit: 'kilogram',
    pack_count: 1,
    unit_size: '10',
  });
  const supplier = await createTestSupplier(token, `Al Dhahabi Catering ${stamp}`);
  await apiAsUser(token, 'PATCH', `/suppliers/${supplier.id}`, {
    contact_email: `dhahabi_${stamp}@example.test`,
  });
  const neededBy = new Date(Date.now() + 7 * 86_400_000).toISOString().split('T')[0]!;
  const created = await apiAsUser<{ rfq: { id: string } }>(
    token,
    'POST',
    '/rfq',
    {
      lines: [{ workspace_product_id: product.id, quantity: '25' }],
      recipient_supplier_ids: [supplier.id],
      needed_by_date: neededBy,
    },
    { 'Idempotency-Key': crypto.randomUUID() },
  );
  await apiAsUser(token, 'POST', `/rfq/${created.rfq.id}/send`, {}, {
    'Idempotency-Key': crypto.randomUUID(),
  });
  return { supplierName: supplier.name };
}

for (const locale of ['en', 'ar'] as const) {
  test(`the RFQ link on upload and in review has no WCAG 2.1 AA violations (${locale}) @a11y`, async ({
    page,
  }) => {
    const stamp = `${Date.now()}_${Math.floor(Math.random() * 10000)}`;
    const creds = await createIsolatedWorkspace();
    const { supplierName } = await seedRfq(creds, stamp);
    await signInUi(page, creds);
    if (locale === 'ar') {
      await page.click('.account-btn');
      await page.click('button:has-text("العربية")');
    }

    await page.goto('/quotations/upload');
    if (locale === 'ar') {
      await expect(page.locator('html')).toHaveAttribute('dir', 'rtl');
    }
    await openAsyncSelect(page, page.getByTestId('upload-supplier-select'));
    await page.locator('mat-option', { hasText: supplierName }).click();
    await expect(page.getByTestId('rfq-link-selected')).toBeVisible();
    const upload = await scan(page);
    expect(upload.violations, describeViolations(upload)).toEqual([]);

    const linked = page.waitForResponse(
      (resp) => resp.request().method() === 'PUT' && resp.url().includes('/rfq-link'),
    );
    await page.setInputFiles('input.file-input', {
      name: `IMG-${stamp}-WA0012.jpg`,
      mimeType: 'image/jpeg',
      // Unique bytes after the image's end marker: the upload refuses byte-identical re-uploads.
      buffer: Buffer.concat([WHITE_JPEG, Buffer.from(`a11y ${stamp}`)]),
    });
    const startUpload = page.locator('.start-upload-btn');
    if (await startUpload.isVisible()) {
      await startUpload.click();
    }
    const quotationId = ((await linked).url().match(/quotations\/([0-9a-f-]{36})/) ?? [])[1]!;

    await page.goto(`/quotations/${quotationId}/review`);
    // Editable or read-only depends on how far extraction of the photo got; either way the section
    // names the linked RFQ, and both forms are scanned.
    await expect(page.locator('app-quotation-rfq-link')).toContainText('RFQ-', { timeout: 15000 });
    // The photo preview is scanned once loaded: in an iframe its image had no alt (PPS-257).
    await expect(page.locator('img.image-preview[data-preview-loaded="true"]')).toBeVisible({ timeout: 15000 });
    const review = await scan(page);
    expect(review.violations, describeViolations(review)).toEqual([]);

    // PPS-264: the photo opens full size from the keyboard, the open viewer is clean, and Esc returns
    // focus to the photo.
    const openFullSize = page.locator('button.image-open');
    await openFullSize.focus();
    await page.keyboard.press('Enter');
    const viewer = page.getByRole('dialog');
    await expect(viewer.locator('img.viewer-image')).toBeVisible();
    await expect
      .poll(() => viewer.locator('img.viewer-image').evaluate((img: HTMLImageElement) => img.naturalWidth))
      .toBeGreaterThan(0);
    const zoomIn = locale === 'ar' ? 'تكبير' : 'Zoom in';
    await viewer.getByRole('button', { name: zoomIn, exact: true }).click();
    await expect(viewer.locator('.zoom-level')).not.toHaveText(locale === 'ar' ? 'ملاءمة' : 'Fit');
    const open = await scan(page);
    expect(open.violations, describeViolations(open)).toEqual([]);
    // Into the scrollable photo, as a keyboard user does to pan it. (On a button whose tooltip shows,
    // the first Esc closes the tooltip, per WCAG 1.4.13.)
    await viewer.locator('.viewer-stage').focus();
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Escape');
    await expect(viewer).toBeHidden();
    await expect(openFullSize).toBeFocused();
  });
}
