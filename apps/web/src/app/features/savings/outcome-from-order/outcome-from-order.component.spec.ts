import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideNoopAnimations } from '@angular/platform-browser/animations';
import { MatSnackBar } from '@angular/material/snack-bar';
import { ActivatedRoute, Router, provideRouter } from '@angular/router';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
import { type Observable, Subject, map, of, throwError } from 'rxjs';
import enCatalog from '../../../../../../../packages/i18n/en.json';
import arCatalog from '../../../../../../../packages/i18n/ar.json';

import { SessionService } from '../../../core/auth/session.service';
import { toLocalMidnightIso } from '../../../core/format/iso-date';
import {
  type PurchaseOutcomeCreate,
  type PurchaseOutcomeCreated,
  type PurchaseOutcomePrefill,
  SavingsApiService,
} from '../savings-api';
import { OutcomeFromOrderComponent } from './outcome-from-order.component';

const DIFFERS =
  'A line was already recorded with other figures, so what you entered for it was not saved. Open «View saving» on that line to see what was recorded.';

/** A token for `sub` in workspace `tenant`, as the session stores it. */
function tokenFor(sub: string, tenant = 'tenant-1'): string {
  return `h.${btoa(JSON.stringify({ sub, tenant_id: tenant })).replace(/=+$/, '')}.s`;
}

/** What the API answers for a recorded outcome: the figures it stored, here the ones sent. */
function recorded(body: PurchaseOutcomeCreate): Observable<PurchaseOutcomeCreated> {
  return of({
    purchase_record: {
      quantity: body.quantity,
      total_paid: body.total_paid,
      delivery_result: body.delivery_result,
    },
  } as PurchaseOutcomeCreated);
}

describe('OutcomeFromOrderComponent', () => {
  let fixture: ComponentFixture<OutcomeFromOrderComponent>;
  let component: OutcomeFromOrderComponent;
  let api: jasmine.SpyObj<SavingsApiService>;
  let storedToken: string | null;

  const prefill: PurchaseOutcomePrefill = {
    purchase_order_id: 'order-1',
    order_number: 'PO-1001',
    status: 'received',
    supplier_id: 'supplier-1',
    order_date: '2026-10-15',
    delivery_result: 'delivered',
    lines: [
      {
        purchase_order_line_id: 'line-1',
        line_number: 1,
        description: 'Eggs carton',
        workspace_product_id: 'prod-eggs',
        ordered_packs: '2.000000',
        pack_base_quantity: '30.000000',
        quantity: '60.000000',
        base_unit: 'each',
        unit_price: { amount: '5.5000', currency: 'EGP' },
        total_paid: { amount: '330.0000', currency: 'EGP' },
        tax: { amount: '0.0000', currency: 'EGP' },
        recordable: true,
        reason: null,
        recorded_saving_id: null,
      },
      {
        purchase_order_line_id: 'line-2',
        line_number: 2,
        description: 'Delivery fee',
        workspace_product_id: null,
        ordered_packs: '1.000000',
        pack_base_quantity: null,
        quantity: '1.000000',
        base_unit: 'each',
        unit_price: { amount: '50.0000', currency: 'EGP' },
        total_paid: { amount: '50.0000', currency: 'EGP' },
        tax: { amount: '0.0000', currency: 'EGP' },
        recordable: false,
        reason: 'no_product',
        recorded_saving_id: null,
      },
    ],
  };

  beforeEach(async () => {
    api = jasmine.createSpyObj<SavingsApiService>('SavingsApiService', [
      'getPurchasePrefill',
      'recordPurchase',
    ]);
    api.getPurchasePrefill.and.returnValue(of(prefill));
    api.recordPurchase.and.callFake(recorded);
    storedToken = tokenFor('buyer-1');

    await TestBed.configureTestingModule({
      imports: [OutcomeFromOrderComponent],
      providers: [
        provideTranslateService(),
        provideNoopAnimations(),
        provideRouter([]),
        { provide: SavingsApiService, useValue: api },
        {
          provide: SessionService,
          useValue: {
            get accessToken() {
              return storedToken;
            },
          },
        },
        { provide: ActivatedRoute, useValue: { snapshot: { paramMap: { get: () => 'order-1' } } } },
      ],
    }).compileComponents();
    TestBed.inject(TranslateService).setTranslation('en', {
      rfq: { email: { units: { each: 'piece' } } },
      orders: { create: { packUnit: 'pack of {{size}} {{unit}}' } },
      savings: {
        fromOrder: {
          conversion: '{{packs}} × {{pack}} = {{quantity}} {{unit}}',
          reasons: { no_product: 'Not linked to a catalogue product' },
          notRecordable: 'Order not recordable',
          saveError: 'Save failed',
        },
      },
    });
    TestBed.inject(TranslateService).use('en');
    fixture = TestBed.createComponent(OutcomeFromOrderComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('pre-fills one line per PO line in base units, with unlinked lines not selectable', () => {
    expect(api.getPurchasePrefill).toHaveBeenCalledWith('order-1');
    expect(component.lines().map((l) => l.include)).toEqual([true, false]);
    expect(component.deliveryResult()).toBe('delivered');
    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    // Unit name comes from the shared rfq.email.units catalogue; assert the conversion, not the label.
    expect(text).toMatch(/2 × pack of 30 (\S+) = 60 \1/);
    expect(text).toContain('Not linked to a catalogue product');
    expect(component.unitPrice(component.lines()[0])).toBe('5.5000');
  });

  it('pre-fills inputs without trailing zeros', async () => {
    fixture.detectChanges();
    await fixture.whenStable();
    const host = fixture.nativeElement as HTMLElement;
    const qtyInput = host.querySelector<HTMLInputElement>('[data-testid="line-quantity"]');
    const totalInput = host.querySelector<HTMLInputElement>('[data-testid="line-total"]');
    expect(qtyInput?.value).toBe('60');
    expect(totalInput?.value).toBe('330');
    expect(component.lines()[0].quantity).toBe('60');
    expect(component.lines()[0].total).toBe('330');
  });

  it('keeps the net total trimmed and shows the excluded tax in both languages', async () => {
    const translate = TestBed.inject(TranslateService);
    translate.setTranslation('en', enCatalog, true);
    translate.setTranslation('ar', arCatalog, true);
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [{ ...prefill.lines[0],
      total_paid: { amount: '1200.0000', currency: 'SAR' },
      tax: { amount: '180.0000', currency: 'SAR' },
    }] }));
    component.load();
    fixture.detectChanges();
    await fixture.whenStable();
    const host = fixture.nativeElement as HTMLElement;
    expect(host.querySelector<HTMLInputElement>('[data-testid="line-total"]')?.value).toBe('1200');
    expect(host.querySelector('[data-testid="excluded-tax-hint"]')?.textContent).toContain('Excludes tax');
    expect(host.querySelector('[data-testid="excluded-tax-hint"]')?.textContent).toContain('180');
    translate.use('ar');
    fixture.detectChanges();
    expect(host.querySelector('[data-testid="excluded-tax-hint"]')?.textContent).toContain('لا يشمل الضريبة');
  });

  it('does not show an excluded-tax hint for zero tax', () => {
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [{ ...prefill.lines[0],
      tax: { amount: '0.0000', currency: 'EGP' },
    }] }));
    component.load();
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).querySelector('[data-testid="excluded-tax-hint"]')).toBeNull();
  });

  it('sends trimmed values when saving unedited pre-filled line', () => {
    const router = TestBed.inject(Router);
    spyOn(router, 'navigate').and.resolveTo(true);

    component.submit();

    expect(api.recordPurchase).toHaveBeenCalledTimes(1);
    const [body] = api.recordPurchase.calls.mostRecent().args;
    expect(body.quantity).toBe('60');
    expect(body.total_paid).toEqual({ amount: '330', currency: 'EGP' });
  });

  it('keeps full precision on save when unedited', () => {
    const precisionPrefill: PurchaseOutcomePrefill = {
      ...prefill,
      lines: [
        {
          ...prefill.lines[0],
          quantity: '12.345678',
          total_paid: { amount: '1230.5000', currency: 'EGP' },
        },
      ],
    };
    api.getPurchasePrefill.and.returnValue(of(precisionPrefill));
    component.load();

    const router = TestBed.inject(Router);
    spyOn(router, 'navigate').and.resolveTo(true);
    component.submit();

    expect(api.recordPurchase).toHaveBeenCalledTimes(1);
    const [body] = api.recordPurchase.calls.mostRecent().args;
    expect(body.quantity).toBe('12.345678');
    expect(body.total_paid.amount).toBe('1230.5');
  });

  it('records the selected lines linked to their PO line, with edits, then opens the ledger', () => {
    const router = TestBed.inject(Router);
    spyOn(router, 'navigate').and.resolveTo(true);
    component.update(0, { quantity: '58', total: '319' });

    component.submit();

    expect(api.recordPurchase).toHaveBeenCalledTimes(1);
    const [body, key] = api.recordPurchase.calls.mostRecent().args;
    expect(body).toEqual({
      workspace_product_id: 'prod-eggs',
      supplier_id: 'supplier-1',
      purchase_order_line_id: 'line-1',
      quantity: '58',
      base_unit: 'each',
      unit_price: { amount: '5.5000', currency: 'EGP' },
      total_paid: { amount: '319', currency: 'EGP' },
      delivery_result: 'delivered',
      ordered_at: toLocalMidnightIso('2026-10-15'),
      notes: null,
    });
    expect(key).toMatch(/^[0-9a-f-]{36}$/);
    expect(router.navigate).toHaveBeenCalledWith(['/savings']);
  });

  // PPS-250: a saving recorded on submit can be corrected while it is pending.
  it('leaves an automatically recorded line unticked, explains it, and records it when ticked', async () => {
    const automatic = {
      ...prefill.lines[0],
      recorded_saving_id: 'saving-auto',
      correction: true,
    };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [automatic, prefill.lines[1]] }));
    const translate = TestBed.inject(TranslateService);
    translate.setTranslation('en', enCatalog, true);
    translate.setTranslation('ar', arCatalog, true);
    component.load();
    fixture.detectChanges();
    await fixture.whenStable();
    const note = () =>
      (fixture.nativeElement as HTMLElement).querySelector('[data-testid="line-correction"]')?.textContent ?? '';

    expect(component.lines().map((l) => l.include)).toEqual([false, false]);
    expect(note()).toContain('Recorded automatically when the order was submitted.');
    expect(note()).toContain('View saving');
    translate.use('ar');
    fixture.detectChanges();
    expect(note()).toContain('سُجّل تلقائياً عند إرسال الأمر.');

    spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    component.update(0, { include: true, quantity: '58', total: '319' });
    component.submit();

    const [body] = api.recordPurchase.calls.mostRecent().args;
    expect(body.purchase_order_line_id).toBe('line-1');
    expect(body.corrects_saving_id).toBe('saving-auto');
    expect(body.total_paid).toEqual({ amount: '319', currency: 'EGP' });
  });

  it('keeps edits on lines that did not change when a save fails and the form reloads', () => {
    const automatic = { ...prefill.lines[0], recorded_saving_id: 'saving-auto', correction: true };
    const other = {
      ...prefill.lines[0],
      purchase_order_line_id: 'line-3',
      line_number: 3,
      recorded_saving_id: 'saving-other',
      correction: true,
    };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [automatic, other] }));
    component.load();
    component.update(0, { include: true, quantity: '58', total: '319' });
    component.update(1, { include: true, quantity: '20', total: '100' });
    component.deliveryResult.set('disputed');
    // Line 3 was withdrawn and submitted again meanwhile: it now has another saving.
    api.getPurchasePrefill.and.returnValue(
      of({ ...prefill, lines: [automatic, { ...other, recorded_saving_id: 'saving-newer' }] }),
    );
    api.recordPurchase.and.returnValue(
      throwError(
        () =>
          new HttpErrorResponse({
            status: 409,
            error: { code: 'conflict', message: 'x', details: { reason: 'saving_changed' }, trace_id: 't' },
          }),
      ),
    );

    component.submit();

    const [kept, reset] = component.lines();
    expect([kept.include, kept.quantity, kept.total]).toEqual([true, '58', '319']);
    expect([reset.include, reset.quantity, reset.total]).toEqual([false, '60', '330']);
    expect(component.deliveryResult()).toBe('disputed');
  });

  // PPS-267: a save whose response was lost may have committed; until a reload shows what was
  // stored, a retry with the same key would be confirmed with the earlier figures.
  it('allows saving again only after the form has reloaded from a failed save', () => {
    api.recordPurchase.and.returnValue(throwError(() => new HttpErrorResponse({ status: 0 })));
    api.getPurchasePrefill.and.returnValue(throwError(() => new HttpErrorResponse({ status: 0 })));
    component.submit();
    fixture.detectChanges();

    expect(component.canSubmit()).toBeFalse();
    const retry = (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
      '[data-testid="reload-after-save-error"]',
    );
    expect(retry).not.toBeNull();

    api.getPurchasePrefill.and.returnValue(of(prefill));
    retry?.click();
    fixture.detectChanges();

    expect(component.canSubmit()).toBeTrue();
    expect(
      (fixture.nativeElement as HTMLElement).querySelector('[data-testid="reload-after-save-error"]'),
    ).toBeNull();
    // The reload failure is gone; the save's own error stays until the next save.
    expect(component.errorMessage()).toBe('Save failed');
  });

  it('explains, without a retry, when the order can no longer be recorded after a failed save', () => {
    api.recordPurchase.and.returnValue(throwError(() => new HttpErrorResponse({ status: 0 })));
    api.getPurchasePrefill.and.returnValue(
      throwError(
        () =>
          new HttpErrorResponse({
            status: 409,
            error: { code: 'conflict', message: 'x', details: { reason: 'purchase_order_not_recordable' }, trace_id: 't' },
          }),
      ),
    );

    component.submit();
    fixture.detectChanges();

    expect(component.errorMessage()).toBe('Save failed Order not recordable');
    expect(
      (fixture.nativeElement as HTMLElement).querySelector('[data-testid="reload-after-save-error"]'),
    ).toBeNull();
    expect(component.canSubmit()).toBeFalse();
  });

  // A retry reuses the line's key: when an earlier attempt was stored after all, the API answers
  // with those figures, which the form must not confirm as the ones on screen.
  it('does not confirm a line the API recorded with other figures', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    api.recordPurchase.and.returnValue(
      of({
        purchase_record: {
          quantity: '60.000000',
          total_paid: { amount: '330.0000', currency: 'EGP' },
          delivery_result: 'delivered',
        },
      } as PurchaseOutcomeCreated),
    );
    const navigate = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    const loads = api.getPurchasePrefill.calls.count();
    component.update(0, { total: '319' });

    component.submit();

    expect(navigate).not.toHaveBeenCalled();
    expect(component.errorMessage()).toBe(DIFFERS);
    expect(api.getPurchasePrefill.calls.count()).toBe(loads + 1);
    fixture.detectChanges();
    expect(
      (fixture.nativeElement as HTMLElement).querySelector('[data-testid="line-recorded-differently"]'),
    ).not.toBeNull();
  });

  it('compares the stored total exactly, not as a floating-point number', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    api.recordPurchase.and.returnValue(
      of({
        purchase_record: {
          quantity: '60.000000',
          total_paid: { amount: '2000000000000.0000', currency: 'EGP' },
          delivery_result: 'delivered',
        },
      } as PurchaseOutcomeCreated),
    );
    const navigate = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    component.update(0, { total: '2000000000000.0001' });

    component.submit();

    expect(navigate).not.toHaveBeenCalled();
    expect(component.errorMessage()).toBe(DIFFERS);
  });

  it('still reports a line recorded with other figures when a later line fails to save', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    const second = { ...prefill.lines[0], purchase_order_line_id: 'line-3', line_number: 3 };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [prefill.lines[0], second] }));
    component.load();
    let calls = 0;
    api.recordPurchase.and.callFake((body) =>
      calls++ === 0
        ? recorded({ ...body, total_paid: { amount: '1.0000', currency: 'EGP' } })
        : throwError(() => new HttpErrorResponse({ status: 0 })),
    );

    component.submit();
    fixture.detectChanges();

    expect(component.errorMessage()).toContain(DIFFERS);
    const marked = (fixture.nativeElement as HTMLElement).querySelectorAll(
      '[data-testid="line-recorded-differently"]',
    );
    expect(marked.length).toBe(1);
  });

  it('confirms a line recorded with the same figures written differently', () => {
    api.recordPurchase.and.returnValue(
      of({
        purchase_record: {
          quantity: '60.000000',
          total_paid: { amount: '330.0000', currency: 'EGP' },
          delivery_result: 'delivered',
        },
      } as PurchaseOutcomeCreated),
    );
    const navigate = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);

    component.submit();

    expect(navigate).toHaveBeenCalledWith(['/savings']);
  });

  it('saves every line with the delivery result chosen when saving started', () => {
    const second = { ...prefill.lines[0], purchase_order_line_id: 'line-3', line_number: 3 };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [prefill.lines[0], second] }));
    component.load();
    const first = new Subject<PurchaseOutcomeCreated>();
    let calls = 0;
    api.recordPurchase.and.callFake((body) => (calls++ === 0 ? first : recorded(body)));
    spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);

    component.submit();
    component.deliveryResult.set('disputed');
    recorded(api.recordPurchase.calls.first().args[0]).subscribe((value) => first.next(value));
    first.complete();

    expect(api.recordPurchase.calls.allArgs().map(([body]) => body.delivery_result)).toEqual([
      'delivered',
      'delivered',
    ]);
  });

  it('links a line recorded with other figures to the saving the API returned, even if the reload fails', () => {
    const automatic = { ...prefill.lines[0], recorded_saving_id: 'saving-auto', correction: true };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [automatic, prefill.lines[1]] }));
    component.load();
    component.update(0, { include: true, total: '319' });
    api.recordPurchase.and.returnValue(
      of({
        purchase_record: {
          quantity: '60.000000',
          total_paid: { amount: '330.0000', currency: 'EGP' },
          delivery_result: 'delivered',
        },
        saving_record: { id: 'saving-manual' },
      } as PurchaseOutcomeCreated),
    );
    api.getPurchasePrefill.and.returnValue(throwError(() => new HttpErrorResponse({ status: 0 })));

    component.submit();
    fixture.detectChanges();

    const links = Array.from(
      (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLAnchorElement>('[data-testid="outcome-line"] a'),
    ).map((a) => a.getAttribute('href'));
    expect(links).toContain('/savings/saving-manual/evidence');
    expect(links).not.toContain('/savings/saving-auto/evidence');
  });

  it('keeps a line marked as recorded differently when a later retry fails again', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    const second = { ...prefill.lines[0], purchase_order_line_id: 'line-3', line_number: 3 };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [prefill.lines[0], second] }));
    component.load();
    let calls = 0;
    api.recordPurchase.and.callFake((body) =>
      calls++ === 0
        ? recorded({ ...body, total_paid: { amount: '1.0000', currency: 'EGP' } })
        : throwError(() => new HttpErrorResponse({ status: 0 })),
    );
    component.submit();
    // The reload shows line 1 as recorded; only line 3 is retried, and fails again.
    const done = { ...prefill.lines[0], recordable: false, reason: 'already_recorded' as const };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [done, second] }));
    component.load(true);

    component.submit();
    fixture.detectChanges();

    expect(
      (fixture.nativeElement as HTMLElement).querySelectorAll('[data-testid="line-recorded-differently"]').length,
    ).toBe(1);
  });

  it('finishes saving every selected line after the form was left, without opening the ledger', () => {
    const second = { ...prefill.lines[0], purchase_order_line_id: 'line-3', line_number: 3 };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [prefill.lines[0], second] }));
    component.load();
    const pending = new Subject<PurchaseOutcomeCreated>();
    let calls = 0;
    api.recordPurchase.and.callFake((body) => (calls++ === 0 ? pending : recorded(body)));
    const navigate = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    component.submit();
    const body = api.recordPurchase.calls.mostRecent().args[0];

    fixture.destroy();
    recorded(body).subscribe((value) => pending.next(value));
    pending.complete();

    expect(api.recordPurchase).toHaveBeenCalledTimes(2);
    expect(navigate).not.toHaveBeenCalled();
  });

  it('keeps the cancelled-order warning when a later line then fails to save', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    const second = { ...prefill.lines[0], purchase_order_line_id: 'line-3', line_number: 3 };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [prefill.lines[0], second] }));
    component.load();
    const refused = new HttpErrorResponse({
      status: 409,
      error: { code: 'conflict', message: 'x', details: { reason: 'purchase_order_not_recordable' }, trace_id: 't' },
    });
    let calls = 0;
    api.recordPurchase.and.callFake((body) =>
      calls++ === 0
        ? recorded(body).pipe(map((created) => ({ ...created, saving_current: false })))
        : throwError(() => refused),
    );
    api.getPurchasePrefill.and.returnValue(throwError(() => refused));

    component.submit();

    expect(component.errorMessage()).toContain(
      'This order was cancelled meanwhile: an outcome was recorded for a line but no longer counts.',
    );
  });

  it('does not confirm an outcome whose order was cancelled before the retry', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    api.recordPurchase.and.callFake((body) =>
      recorded(body).pipe(map((created) => ({ ...created, saving_current: false }))),
    );
    const navigate = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);

    component.submit();

    expect(navigate).not.toHaveBeenCalled();
    expect(component.errorMessage()).toBe(
      'This order was cancelled meanwhile: an outcome was recorded for a line but no longer counts.',
    );
  });

  it('keeps explaining the cancelled order when the reload is refused', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    api.recordPurchase.and.callFake((body) =>
      recorded(body).pipe(map((created) => ({ ...created, saving_current: false }))),
    );
    api.getPurchasePrefill.and.returnValue(
      throwError(
        () =>
          new HttpErrorResponse({
            status: 409,
            error: { code: 'conflict', message: 'x', details: { reason: 'purchase_order_not_recordable' }, trace_id: 't' },
          }),
      ),
    );

    component.submit();

    expect(component.errorMessage()).toContain(
      'This order was cancelled meanwhile: an outcome was recorded for a line but no longer counts.',
    );
    expect(component.canSubmit()).toBeFalse();
  });

  it('links a line that had no saving to the one its save was answered with, once', () => {
    api.recordPurchase.and.returnValue(
      of({
        purchase_record: {
          quantity: '60.000000',
          total_paid: { amount: '330.0000', currency: 'EGP' },
          delivery_result: 'delivered',
        },
        saving_record: { id: 'saving-earlier' },
      } as PurchaseOutcomeCreated),
    );
    component.update(0, { total: '319' });
    api.getPurchasePrefill.and.returnValue(throwError(() => new HttpErrorResponse({ status: 0 })));

    component.submit();
    fixture.detectChanges();

    const [line] = Array.from(
      (fixture.nativeElement as HTMLElement).querySelectorAll('[data-testid="outcome-line"]'),
    );
    const links = Array.from(line.querySelectorAll('a')).map((a) => a.getAttribute('href'));
    expect(links).toEqual(['/savings/saving-earlier/evidence']);
  });

  it('keeps the save error in the banner when the reload after it fails', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    api.recordPurchase.and.returnValue(
      throwError(
        () =>
          new HttpErrorResponse({
            status: 409,
            error: { code: 'conflict', message: 'x', details: { reason: 'saving_changed' }, trace_id: 't' },
          }),
      ),
    );
    api.getPurchasePrefill.and.returnValue(throwError(() => new HttpErrorResponse({ status: 0 })));

    component.submit();

    expect(component.errorMessage()).toContain('A saving on this order changed since the page was opened.');
  });

  // PPS-268: each request carries the token stored when it is sent, so a sign-in elsewhere on
  // this browser would record the remaining lines as someone else.
  it('stops sending lines when someone else signs in on this browser mid-save', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    const second = { ...prefill.lines[0], purchase_order_line_id: 'line-3', line_number: 3 };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [prefill.lines[0], second] }));
    component.load();
    const pending = new Subject<PurchaseOutcomeCreated>();
    let calls = 0;
    api.recordPurchase.and.callFake((body) => (calls++ === 0 ? pending : recorded(body)));
    const navigate = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    const loads = api.getPurchasePrefill.calls.count();
    component.submit();
    const body = api.recordPurchase.calls.mostRecent().args[0];

    storedToken = tokenFor('buyer-2');
    recorded(body).subscribe((value) => pending.next(value));
    pending.complete();
    fixture.detectChanges();

    expect(api.recordPurchase).toHaveBeenCalledTimes(1);
    expect(navigate).not.toHaveBeenCalled();
    expect(component.errorMessage()).toBe(
      'You were signed in as someone else, or into another workspace, while saving. The lines marked below were not saved: sign in again and check this order.',
    );
    expect(api.getPurchasePrefill.calls.count()).toBe(loads);
    expect(component.canSubmit()).toBeFalse();
    const unsent = (fixture.nativeElement as HTMLElement).querySelectorAll('[data-testid="line-not-sent"]');
    expect(unsent.length).toBe(1);
  });

  it('does not save a form loaded by someone else after a sign-in on this browser', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    storedToken = tokenFor('buyer-2');

    component.submit();
    fixture.detectChanges();

    expect(api.recordPurchase).not.toHaveBeenCalled();
    expect(component.errorMessage()).toContain('You were signed in as someone else');
    expect(
      (fixture.nativeElement as HTMLElement).querySelectorAll('[data-testid="line-not-sent"]').length,
    ).toBe(1);
    expect(component.canSubmit()).toBeFalse();
  });

  it('treats a failed line after a sign-in change as not saved, without reloading as the new session', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    const second = { ...prefill.lines[0], purchase_order_line_id: 'line-3', line_number: 3 };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [prefill.lines[0], second] }));
    component.load();
    const pending = new Subject<PurchaseOutcomeCreated>();
    api.recordPurchase.and.returnValue(pending);
    const loads = api.getPurchasePrefill.calls.count();
    component.submit();

    storedToken = tokenFor('buyer-2');
    pending.error(new HttpErrorResponse({ status: 500 }));
    fixture.detectChanges();

    expect(api.getPurchasePrefill.calls.count()).toBe(loads);
    expect(component.errorMessage()).toContain('You were signed in as someone else');
    expect(
      (fixture.nativeElement as HTMLElement).querySelectorAll('[data-testid="line-not-sent"]').length,
    ).toBe(2);
    expect(component.canSubmit()).toBeFalse();
  });

  it('does not let Retry reload the form as someone who signed in after a failed save', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    api.recordPurchase.and.returnValue(throwError(() => new HttpErrorResponse({ status: 0 })));
    api.getPurchasePrefill.and.returnValue(throwError(() => new HttpErrorResponse({ status: 0 })));
    component.submit();
    fixture.detectChanges();
    const loads = api.getPurchasePrefill.calls.count();
    api.getPurchasePrefill.and.returnValue(of(prefill));

    storedToken = tokenFor('buyer-2');
    (fixture.nativeElement as HTMLElement)
      .querySelector<HTMLButtonElement>('[data-testid="reload-after-save-error"]')
      ?.click();
    fixture.detectChanges();

    expect(api.getPurchasePrefill.calls.count()).toBe(loads);
    expect(component.errorMessage()).toContain('You were signed in as someone else');
    expect(component.canSubmit()).toBeFalse();
  });

  it('keeps saving across a token refresh for the same person', () => {
    const second = { ...prefill.lines[0], purchase_order_line_id: 'line-3', line_number: 3 };
    api.getPurchasePrefill.and.returnValue(of({ ...prefill, lines: [prefill.lines[0], second] }));
    component.load();
    const pending = new Subject<PurchaseOutcomeCreated>();
    let calls = 0;
    api.recordPurchase.and.callFake((body) => (calls++ === 0 ? pending : recorded(body)));
    const navigate = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    component.submit();
    const body = api.recordPurchase.calls.mostRecent().args[0];

    storedToken = `${tokenFor('buyer-1')}-refreshed`.replace('.s-refreshed', '.t');
    recorded(body).subscribe((value) => pending.next(value));
    pending.complete();

    expect(api.recordPurchase).toHaveBeenCalledTimes(2);
    expect(navigate).toHaveBeenCalledWith(['/savings']);
  });

  it('explains when a saving changed since the page was opened', () => {
    TestBed.inject(TranslateService).setTranslation('en', enCatalog, true);
    api.recordPurchase.and.returnValue(
      throwError(
        () =>
          new HttpErrorResponse({
            status: 409,
            error: { code: 'conflict', message: 'x', details: { reason: 'saving_changed' }, trace_id: 't' },
          }),
      ),
    );
    component.submit();
    expect(component.errorMessage()).toBe(
      'A saving on this order changed since the page was opened. Check the lines below and save again.',
    );
  });

  it('blocks saving an invalid quantity', () => {
    component.update(0, { quantity: '0' });
    expect(component.canSubmit()).toBeFalse();
    component.update(0, { quantity: 'abc' });
    expect(component.canSubmit()).toBeFalse();
  });

  it('reuses the same idempotency key when a failed save is retried', () => {
    api.recordPurchase.and.returnValue(
      throwError(() => new HttpErrorResponse({ status: 503, error: { code: 'x', message: 'x', trace_id: 't' } })),
    );
    component.submit();
    const firstKey = api.recordPurchase.calls.mostRecent().args[1];
    expect(component.errorMessage()).toBe('Save failed');

    api.recordPurchase.and.callFake(recorded);
    spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    component.submit();
    expect(api.recordPurchase).toHaveBeenCalledTimes(2);
    expect(api.recordPurchase.calls.argsFor(1)[1]).toBe(firstKey);
  });

  it('explains when the order cannot be recorded', () => {
    api.getPurchasePrefill.and.returnValue(
      throwError(
        () =>
          new HttpErrorResponse({
            status: 409,
            error: { code: 'conflict', message: 'x', details: { reason: 'purchase_order_not_recordable' }, trace_id: 't' },
          }),
      ),
    );
    component.load();
    expect(component.errorMessage()).toBe('Order not recordable');
  });
  // PPS-266: the toast after saving one line said «1 purchase outcomes recorded.».
  it('confirms one saved outcome in the singular, in English and Arabic', async () => {
    const translate = TestBed.inject(TranslateService);
    translate.setTranslation('en', enCatalog, true);
    translate.setTranslation('ar', arCatalog, true);
    spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    // The component's own instance: MatSnackBarModule in its imports provides one.
    const open = spyOn((component as unknown as { snackBar: MatSnackBar }).snackBar, 'open');

    component.submit();
    translate.use('ar');
    await fixture.whenStable();
    component.submit();

    expect(open.calls.allArgs().map(([message]) => message)).toEqual([
      '1 purchase outcome recorded.',
      'تم تسجيل نتيجة شراء واحدة.',
    ]);
  });

  // P-187: «Save 1 outcomes» was a hardcoded plural.
  it('says «Save 1 outcome» for one line, in English and Arabic', async () => {
    const translate = TestBed.inject(TranslateService);
    translate.setTranslation('en', enCatalog, true);
    translate.setTranslation('ar', arCatalog, true);
    fixture.detectChanges();
    await fixture.whenStable();
    const button = () => (fixture.nativeElement as HTMLElement).querySelector('[data-testid="save-outcomes"]');

    expect(component.selectedCount()).toBe(1);
    expect(button()?.textContent?.trim()).toBe('Save 1 outcome');
    translate.use('ar');
    fixture.detectChanges();
    expect(button()?.textContent?.trim()).toBe('حفظ نتيجة واحدة');
  });
});
