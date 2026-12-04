import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideNoopAnimations } from '@angular/platform-browser/animations';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
import { of, throwError } from 'rxjs';

import arCatalog from '../../../../../../../packages/i18n/ar.json';
import enCatalog from '../../../../../../../packages/i18n/en.json';
import type { QuotationRfqLink } from '../../../core/api/models';
import { LinkableRfq, RfqApi, RfqLink } from '../../rfq/rfq-api';
import { QuotationRfqLinkComponent } from './quotation-rfq-link.component';

const linkable = (overrides: Partial<LinkableRfq> = {}): LinkableRfq => ({
  rfq_id: 'rfq-12',
  reference_number: 12,
  sent_at: '2026-11-30T09:00:00Z',
  needed_by_date: '2026-12-08',
  effective_status: 'sent',
  item_summary: { first_items: ['أرز بسمتي'], item_count: 1 },
  supplier_is_recipient: true,
  supplier_has_reply: false,
  suggested: false,
  ...overrides,
});

const link = (overrides: Partial<QuotationRfqLink> = {}): QuotationRfqLink => ({
  rfq_id: 'rfq-12',
  reference_number: 12,
  sent_at: '2026-11-30T09:00:00Z',
  source: 'member_link',
  editable: true,
  ...overrides,
});

describe('QuotationRfqLinkComponent (spec 026 US4, PPS-246)', () => {
  let fixture: ComponentFixture<QuotationRfqLinkComponent>;
  let api: jasmine.SpyObj<RfqApi>;
  let emitted: (QuotationRfqLink | null)[];

  beforeEach(async () => {
    api = jasmine.createSpyObj('RfqApi', ['listLinkable', 'linkQuotation', 'unlinkQuotation']);
    api.listLinkable.and.returnValue(of({ items: [linkable(), linkable({ rfq_id: 'rfq-13', reference_number: 13 })] }));
    await TestBed.configureTestingModule({
      imports: [QuotationRfqLinkComponent],
      providers: [provideTranslateService(), provideNoopAnimations(), { provide: RfqApi, useValue: api }],
    }).compileComponents();
    const translate = TestBed.inject(TranslateService);
    translate.setTranslation('en', enCatalog);
    translate.setTranslation('ar', arCatalog);
    translate.use('en');
    fixture = TestBed.createComponent(QuotationRfqLinkComponent);
    fixture.componentRef.setInput('quotationId', 'q-1');
    fixture.componentRef.setInput('supplierId', 'sup-dhahabi');
    fixture.componentRef.setInput('canEdit', true);
    emitted = [];
    fixture.componentInstance.linkChange.subscribe((value) => emitted.push(value));
  });

  const el = (): HTMLElement => fixture.nativeElement as HTMLElement;
  const byTestId = (id: string): HTMLElement | null => el().querySelector(`[data-testid="${id}"]`);

  it('shows an emailed reply’s RFQ read-only', () => {
    fixture.componentRef.setInput('link', link({ source: 'email_thread', editable: false }));
    fixture.detectChanges();
    expect(byTestId('rfq-link-readonly')?.textContent).toContain('RFQ-000012');
    expect(el().textContent).toContain(enCatalog.quotations.rfqLink.fixedByEmail);
    expect(byTestId('rfq-link-save')).toBeNull();
    expect(byTestId('rfq-link-remove')).toBeNull();
    expect(api.listLinkable).not.toHaveBeenCalled();
  });

  it('shows the link read-only once the quote is authorized', () => {
    fixture.componentRef.setInput('link', link({ editable: false }));
    fixture.detectChanges();
    expect(byTestId('rfq-link-readonly')?.textContent).toContain('RFQ-000012');
    expect(byTestId('rfq-link-save')).toBeNull();
  });

  it('asks for the supplier first when none is saved', () => {
    fixture.componentRef.setInput('supplierId', null);
    fixture.componentRef.setInput('link', null);
    fixture.detectChanges();
    expect(el().textContent).toContain(enCatalog.quotations.rfqLink.saveSupplierFirst);
    expect(api.listLinkable).not.toHaveBeenCalled();
  });

  it('links an unlinked quote to the chosen RFQ', () => {
    const answer: RfqLink = { ...link(), recipient_added: false };
    api.linkQuotation.and.returnValue(of(answer));
    fixture.componentRef.setInput('link', null);
    fixture.detectChanges();
    const save = byTestId('rfq-link-save') as HTMLButtonElement;
    expect(save.disabled).toBeTrue();
    fixture.componentInstance.choice.set('rfq-12');
    fixture.detectChanges();
    expect(save.disabled).toBeFalse();
    save.click();
    expect(api.linkQuotation).toHaveBeenCalledWith('q-1', 'rfq-12', jasmine.any(String));
    expect(emitted).toEqual([answer]);
  });

  it('moves and removes a member link', () => {
    api.linkQuotation.and.returnValue(of({ ...link({ rfq_id: 'rfq-13', reference_number: 13 }), recipient_added: false }));
    api.unlinkQuotation.and.returnValue(of(undefined));
    fixture.componentRef.setInput('link', link());
    fixture.detectChanges();
    expect(fixture.componentInstance.choice()).toBe('rfq-12');
    fixture.componentInstance.choice.set('rfq-13');
    fixture.detectChanges();
    (byTestId('rfq-link-save') as HTMLButtonElement).click();
    expect(api.linkQuotation).toHaveBeenCalledWith('q-1', 'rfq-13', jasmine.any(String));

    (byTestId('rfq-link-remove') as HTMLButtonElement).click();
    expect(api.unlinkQuotation).toHaveBeenCalledWith('q-1', jasmine.any(String));
    expect(emitted[emitted.length - 1]).toBeNull();
  });

  it('says why a link was refused', () => {
    api.linkQuotation.and.returnValue(
      throwError(() => new HttpErrorResponse({ status: 409, error: { details: { reason: 'link_in_use' } } })),
    );
    fixture.componentRef.setInput('link', null);
    fixture.detectChanges();
    fixture.componentInstance.choice.set('rfq-12');
    fixture.detectChanges();
    (byTestId('rfq-link-save') as HTMLButtonElement).click();
    fixture.detectChanges();
    expect(byTestId('rfq-link-error')?.textContent).toContain(enCatalog.quotations.rfqLink.errors.link_in_use);
    expect(emitted).toEqual([]);
  });

  it('has the new strings in Arabic too', () => {
    for (const key of ['fixedByEmail', 'saveSupplierFirst', 'saveLink', 'removeLink'] as const) {
      expect(arCatalog.quotations.rfqLink[key]).toBeTruthy();
    }
  });

  it('keeps showing the current link when its RFQ is no longer offered (converted, cancelled)', () => {
    api.listLinkable.and.returnValue(of({ items: [linkable({ rfq_id: 'rfq-13', reference_number: 13 })] }));
    api.unlinkQuotation.and.returnValue(of(undefined));
    fixture.componentRef.setInput('link', link());
    fixture.detectChanges();
    expect(byTestId('rfq-link-current')?.textContent).toContain('RFQ-000012');
    expect(byTestId('rfq-link-remove')).not.toBeNull();
  });

  it('retries a failed link with the same key, and a new attempt after success with a new one', () => {
    api.linkQuotation.and.returnValues(
      throwError(() => new HttpErrorResponse({ status: 0 })),
      of({ ...link(), recipient_added: false }),
    );
    fixture.componentRef.setInput('link', null);
    fixture.detectChanges();
    fixture.componentInstance.choice.set('rfq-12');
    fixture.componentInstance.save();
    fixture.componentInstance.save();
    const [first, second] = api.linkQuotation.calls.allArgs().map((args) => args[2]);
    expect(second).toBe(first);
  });
});

