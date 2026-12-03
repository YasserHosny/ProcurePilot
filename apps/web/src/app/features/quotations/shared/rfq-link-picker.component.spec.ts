import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideNoopAnimations } from '@angular/platform-browser/animations';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
import { Observable, of, throwError } from 'rxjs';

import arCatalog from '../../../../../../../packages/i18n/ar.json';
import enCatalog from '../../../../../../../packages/i18n/en.json';
import { LinkableRfq, RfqApi } from '../../rfq/rfq-api';
import { RfqLinkPickerComponent } from './rfq-link-picker.component';

function rfq(overrides: Partial<LinkableRfq>): LinkableRfq {
  return {
    rfq_id: 'rfq-1',
    reference_number: 12,
    sent_at: '2026-11-30T09:00:00Z',
    needed_by_date: '2026-12-08',
    effective_status: 'sent',
    item_summary: { first_items: ['أرز بسمتي'], item_count: 1 },
    supplier_is_recipient: true,
    supplier_has_reply: false,
    suggested: false,
    ...overrides,
  };
}

describe('RfqLinkPickerComponent (spec 026, PPS-246)', () => {
  let fixture: ComponentFixture<RfqLinkPickerComponent>;
  let translate: TranslateService;
  let listLinkable: jasmine.Spy<(supplierId: string) => Observable<{ items: LinkableRfq[] }>>;

  beforeEach(async () => {
    listLinkable = jasmine.createSpy('listLinkable');
    await TestBed.configureTestingModule({
      imports: [RfqLinkPickerComponent],
      providers: [
        provideTranslateService(),
        provideNoopAnimations(),
        { provide: RfqApi, useValue: { listLinkable } },
      ],
    }).compileComponents();
    translate = TestBed.inject(TranslateService);
    translate.setTranslation('en', enCatalog);
    translate.setTranslation('ar', arCatalog);
    translate.use('en');
    fixture = TestBed.createComponent(RfqLinkPickerComponent);
  });

  const text = (): string => (fixture.nativeElement as HTMLElement).textContent ?? '';
  const choose = (supplierId: string | null): void => {
    fixture.componentRef.setInput('supplierId', supplierId);
    fixture.detectChanges();
  };

  it('waits for a supplier before loading anything', () => {
    choose(null);
    expect(listLinkable).not.toHaveBeenCalled();
    expect(text()).toContain(enCatalog.quotations.rfqLink.supplierHint);
  });

  it('loads the supplier’s RFQs and preselects the suggested one', () => {
    listLinkable.and.returnValue(
      of({ items: [rfq({ rfq_id: 'a' }), rfq({ rfq_id: 'b', reference_number: 13, suggested: true })] }),
    );
    choose('dhahabi');
    expect(listLinkable).toHaveBeenCalledOnceWith('dhahabi');
    expect(fixture.componentInstance.rfqId()).toBe('b');
    expect(text()).toContain('RFQ-000013');
    expect(text()).toContain(enCatalog.quotations.rfqLink.suggested);
  });

  it('never overrides a choice already made, and doesn’t preselect when told not to', () => {
    listLinkable.and.returnValue(
      of({ items: [rfq({ rfq_id: 'a', suggested: true }), rfq({ rfq_id: 'kept' })] }),
    );
    fixture.componentRef.setInput('rfqId', 'kept');
    choose('dhahabi');
    expect(fixture.componentInstance.rfqId()).toBe('kept');

    fixture.componentRef.setInput('rfqId', null);
    fixture.componentRef.setInput('preselect', false);
    fixture.componentInstance.reload();
    fixture.detectChanges();
    expect(fixture.componentInstance.rfqId()).toBeNull();
  });

  it('says when the supplier will be added to the RFQ, or has already replied', () => {
    listLinkable.and.returnValue(
      of({
        items: [
          rfq({ rfq_id: 'new', supplier_is_recipient: false }),
          rfq({ rfq_id: 'old', reference_number: 14, supplier_has_reply: true }),
        ],
      }),
    );
    fixture.componentRef.setInput('rfqId', 'new');
    choose('qassim');
    expect(text()).toContain(enCatalog.quotations.rfqLink.willBeAdded);
    fixture.componentRef.setInput('rfqId', 'old');
    fixture.detectChanges();
    expect(text()).toContain(enCatalog.quotations.rfqLink.replied);
  });

  it('doesn’t warn «already replied» for the RFQ this quote is linked to: that reply is this quote', () => {
    listLinkable.and.returnValue(
      of({ items: [rfq({ rfq_id: 'linked', supplier_has_reply: true })] }),
    );
    fixture.componentRef.setInput('linkedRfqId', 'linked');
    fixture.componentRef.setInput('rfqId', 'linked');
    choose('qassim');
    expect(text()).not.toContain(enCatalog.quotations.rfqLink.replied);
  });

  it('describes each RFQ by its items so two RFQs can be told apart', () => {
    listLinkable.and.returnValue(
      of({
        items: [
          rfq({
            item_summary: { first_items: ['أرز بسمتي', 'زيت دوار الشمس', 'سكر أبيض'], item_count: 4 },
          }),
        ],
      }),
    );
    choose('dhahabi');
    expect(fixture.componentInstance.itemsLabel(fixture.componentInstance.items()[0])).toBe(
      'أرز بسمتي, زيت دوار الشمس, سكر أبيض and 1 more',
    );
  });

  it('shows only the reference and dates in the closed field; the items stay below it', async () => {
    listLinkable.and.returnValue(
      of({ items: [rfq({ suggested: true, item_summary: { first_items: ['أرز بسمتي'], item_count: 1 } })] }),
    );
    choose('dhahabi');
    // mat-select picks up a value set before its options render on the next microtask.
    await fixture.whenStable();
    fixture.detectChanges();
    const trigger = (fixture.nativeElement as HTMLElement).querySelector('.mat-mdc-select-value');
    expect(trigger?.textContent?.trim()).toBe(
      fixture.componentInstance.optionLabel(fixture.componentInstance.items()[0]),
    );
    expect(trigger?.textContent).not.toContain('أرز بسمتي');
  });

  it('shows a retry when the RFQs can’t be loaded', () => {
    listLinkable.and.returnValues(
      throwError(() => new HttpErrorResponse({ status: 503 })),
      of({ items: [rfq({ suggested: true })] }),
    );
    choose('dhahabi');
    expect(text()).toContain(enCatalog.quotations.rfqLink.loadError);
    fixture.componentInstance.reload();
    fixture.detectChanges();
    expect(listLinkable).toHaveBeenCalledTimes(2);
    expect(fixture.componentInstance.rfqId()).toBe('rfq-1');
  });

  it('drops a choice the new supplier can’t be linked to', () => {
    listLinkable.and.returnValues(
      of({ items: [rfq({ rfq_id: 'a', suggested: true })] }),
      of({ items: [rfq({ rfq_id: 'z' })] }),
    );
    choose('dhahabi');
    expect(fixture.componentInstance.rfqId()).toBe('a');
    choose('wafra');
    expect(fixture.componentInstance.rfqId()).toBeNull();
  });

  it('says so when the supplier has no open RFQ, in Arabic too', () => {
    listLinkable.and.returnValue(of({ items: [] }));
    translate.use('ar');
    choose('dhahabi');
    expect(text()).toContain(arCatalog.quotations.rfqLink.empty);
  });
});
