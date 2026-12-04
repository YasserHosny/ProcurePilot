import { expect, test, type Page } from '@playwright/test';

import {
  apiAsUser,
  createIsolatedWorkspace,
  createTestProduct,
  createTestSupplier,
  signIn,
} from './support/api';
import { openAsyncSelect } from './support/select';

async function signInUi(page: Page, email: string, password: string): Promise<void> {
  await page.context().clearCookies();
  await page.goto('/auth/sign-in');
  await page.evaluate(() => localStorage.clear());
  await page.fill('input[formControlName="email"]', email);
  await page.fill('input[formControlName="password"]', password);
  await page.click('button[type="submit"]');
  await page.waitForURL('**/home');
}

/**
 * Spec 026, US1 (T021): a quote received outside the RFQ's email thread — here, a photo from
 * WhatsApp — is uploaded with its supplier, the RFQ waiting for that supplier is preselected, and
 * the upload links it, so the quote becomes one of the RFQ's replies.
 */
test.describe('Link an uploaded quote to its RFQ (026, US1)', () => {
  test('uploads a supplier’s quote against the RFQ that was waiting for it', async ({ page }) => {
    const stamp = `${Date.now()}_${Math.floor(Math.random() * 10000)}`;
    const creds = await createIsolatedWorkspace();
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
    const created = await apiAsUser<{ rfq: { id: string; reference_number: number } }>(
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
    const rfqId = created.rfq.id;
    const reference = `RFQ-${String(created.rfq.reference_number).padStart(6, '0')}`;
    await apiAsUser(token, 'POST', `/rfq/${rfqId}/send`, {}, { 'Idempotency-Key': crypto.randomUUID() });

    await signInUi(page, creds.ownerEmail, creds.ownerPassword);
    await page.goto('/quotations/upload');

    // The supplier first; the only RFQ waiting for them is preselected.
    await openAsyncSelect(page, page.getByTestId('upload-supplier-select'));
    await page.locator('mat-option', { hasText: supplier.name }).click();
    await expect(page.getByTestId('rfq-link-selected')).toContainText(reference);

    // A JPEG, as WhatsApp sends it. Unique bytes per run: the upload refuses byte-identical
    // re-uploads. Only the link is checked here; extraction of the image is not.
    const photo = Buffer.concat([
      Buffer.from([0xff, 0xd8, 0xff, 0xe0]),
      Buffer.from(`WhatsApp quote ${stamp}`),
      Buffer.from([0xff, 0xd9]),
    ]);
    const linked = page.waitForResponse(
      (resp) => resp.request().method() === 'PUT' && resp.url().includes('/rfq-link'),
    );
    await page.setInputFiles('input.file-input', {
      name: `IMG-${stamp}-WA0012.jpg`,
      mimeType: 'image/jpeg',
      buffer: photo,
    });
    const startUpload = page.locator('.start-upload-btn');
    if (await startUpload.isVisible()) {
      await startUpload.click();
    }
    const linkResponse = await linked;
    expect(linkResponse.status()).toBe(200);
    await expect(page.getByTestId('rfq-linked')).toContainText(reference);

    // The quote is now one of the RFQ's replies: the RFQ reads «responded» and the supplier replied.
    const quotationId = (linkResponse.request().url().match(/quotations\/([0-9a-f-]{36})/) ?? [])[1]!;
    const detail = await apiAsUser<{ rfq_link: { rfq_id: string; source: string } | null }>(
      token,
      'GET',
      `/quotations/${quotationId}`,
    );
    expect(detail.rfq_link).toEqual(expect.objectContaining({ rfq_id: rfqId, source: 'member_link' }));
    const rfq = await apiAsUser<{
      rfq: { status: string };
      recipients: { supplier_id: string; remind_blocked_reason: string | null }[];
    }>(token, 'GET', `/rfq/${rfqId}`);
    expect(rfq.rfq.status).toBe('responded');
    expect(rfq.recipients.find((r) => r.supplier_id === supplier.id)?.remind_blocked_reason).toBe(
      'replied',
    );
  });
});
