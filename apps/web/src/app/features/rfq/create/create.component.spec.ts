import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { RfqCreateComponent } from './create.component';
import { RfqApi, Rfq, RfqDetail, RfqCreateResponse } from '../rfq-api';
import { ApiService } from '../../../core/api/api.service';
import { provideHttpClient, HttpErrorResponse, withXhr } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ActivatedRoute, Router, provideRouter } from '@angular/router';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { CatalogueConfirmDialogComponent } from '../../catalogue/confirm-dialog/confirm-dialog.component';
import { of, throwError, Subject } from 'rxjs';
import { provideNoopAnimations } from '@angular/platform-browser/animations';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
import { Product, Supplier } from '../../../core/api/models';
import enCatalog from '../../../../../../../packages/i18n/en.json';
import arCatalog from '../../../../../../../packages/i18n/ar.json';
import { RfqReplyCapture } from '../reply-capture';

describe('RfqCreateComponent', () => {
  let component: RfqCreateComponent;
  let fixture: ComponentFixture<RfqCreateComponent>;
  let rfqApiSpy: jasmine.SpyObj<RfqApi>;
  let apiSpy: jasmine.SpyObj<ApiService>;
  let snackBarSpy: jasmine.SpyObj<MatSnackBar>;
  let dialogSpy: jasmine.SpyObj<MatDialog>;
  let replyCaptureSpy: jasmine.SpyObj<RfqReplyCapture>;
  let router: Router;
  let translate: TranslateService;
  let routeId: string | null;
  let fromId: string | null;
  let fromSplitId: string | null;

  beforeEach(async () => {
    jasmine.clock().install();
    jasmine.clock().mockDate(new Date(2026, 9, 28));
    routeId = null;
    fromId = null;
    fromSplitId = null;
    rfqApiSpy = jasmine.createSpyObj('RfqApi', ['createRfq', 'getRfq', 'updateRfq', 'sendRfq']);
    apiSpy = jasmine.createSpyObj('ApiService', ['products', 'suppliers', 'getBasketSplitJob']);
    snackBarSpy = jasmine.createSpyObj('MatSnackBar', ['open']);
    dialogSpy = jasmine.createSpyObj('MatDialog', ['open']);
    replyCaptureSpy = jasmine.createSpyObj<RfqReplyCapture>('RfqReplyCapture', ['isOff']);
    replyCaptureSpy.isOff.and.returnValue(of(false));
    dialogSpy.open.and.returnValue({
      afterClosed: () => of(true),
    } as MatDialogRef<CatalogueConfirmDialogComponent, boolean>);
    rfqApiSpy.sendRfq.and.returnValue(
      of({
        rfq: { id: 'rfq-default', status: 'sent' } as Rfq,
        recipients: [],
      }),
    );
    rfqApiSpy.updateRfq.and.returnValue(
      of({
        rfq: { id: 'rfq-default', status: 'draft' } as Rfq,
        lines: [],
        recipients: [],
        rejected_recipients: [],
      }),
    );

    apiSpy.products.and.returnValue(
      of({ items: [{ id: 'prod-1', tenant_name: 'Product 1' } as Product], next_cursor: null }),
    );
    apiSpy.suppliers.and.returnValue(
      of({
        items: [{ id: 'sup-1', name: 'Supplier 1', contact_email: 'sup@test.com' } as Supplier],
        next_cursor: null,
      }),
    );

    await TestBed.configureTestingModule({
      imports: [RfqCreateComponent],
      providers: [
        provideTranslateService(),
        provideHttpClient(withXhr()),
        provideHttpClientTesting(),
        provideNoopAnimations(),
        provideRouter([]),
        { provide: RfqApi, useValue: rfqApiSpy },
        { provide: ApiService, useValue: apiSpy },
        { provide: MatSnackBar, useValue: snackBarSpy },
        { provide: MatDialog, useValue: dialogSpy },
        { provide: RfqReplyCapture, useValue: replyCaptureSpy },
        {
          provide: ActivatedRoute,
          useValue: {
            snapshot: {
              paramMap: {
                get: (key: string) => (key === 'id' ? routeId : null),
              },
              queryParamMap: {
                get: (key: string) =>
                  key === 'from' ? fromId : key === 'from_split' ? fromSplitId : null,
              },
            },
          },
        },
      ],
    })
      .overrideProvider(MatSnackBar, { useValue: snackBarSpy })
      .overrideProvider(MatDialog, { useValue: dialogSpy })
      .compileComponents();

    router = TestBed.inject(Router);
    spyOn(router, 'navigate').and.returnValue(Promise.resolve(true));

    translate = TestBed.inject(TranslateService);
    const enMerged = {
      ...enCatalog,
      rfq: {
        ...enCatalog.rfq,
        create: {
          ...enCatalog.rfq.create,
          saveError: 'SAVE FALLBACK',
        },
      },
    };
    translate.setTranslation('en', enMerged, true);
    translate.setTranslation('ar', arCatalog, true);
    translate.use('en');

    fixture = TestBed.createComponent(RfqCreateComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => {
    jasmine.clock().uninstall();
  });


  // Finding 40: typing 22/10/2026 used to give 02/10/2026 -- the first keystroke synced the
  // adapter's locale, and Material reformats the input on every locale change, wiping the "2".
  for (const [lang, typed] of [['en', '22/10/2026'], ['ar', '22/10/2026'], ['ar', '٢٢/١٠/٢٠٢٦']]) {
    it(`keeps a day-first date typed key by key (${lang}, ${typed})`, () => {
      // Open the form with the workspace already in this language, as on hosted.
      fixture.destroy();
      translate.use(lang);
      fixture = TestBed.createComponent(RfqCreateComponent);
      component = fixture.componentInstance;
      fixture.detectChanges();
      const input = fixture.nativeElement.querySelector(
        'input[formcontrolname="neededByDate"]',
      ) as HTMLInputElement;
      for (const key of typed) {
        input.value += key;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
      }
      input.dispatchEvent(new Event('blur'));
      fixture.detectChanges();

      const value = component.form.controls.neededByDate.value;
      expect([value?.getFullYear(), value?.getMonth(), value?.getDate()]).toEqual([2026, 9, 22]);
      expect(input.value).toBe('22/10/2026');
    });
  }

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('keeps the create key after a lost response only while the form is unchanged', () => {
    rfqApiSpy.createRfq.and.returnValue(throwError(() => new HttpErrorResponse({ status: 503 })));
    component.form.patchValue({
      lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
      supplierIds: ['sup-1'],
      neededByDate: new Date(2026, 11, 1),
    });
    component.onSave();
    const first = rfqApiSpy.createRfq.calls.mostRecent().args[1];
    expect(first).toEqual(jasmine.any(String));

    component.onSave();
    expect(rfqApiSpy.createRfq.calls.mostRecent().args[1]).toBe(first);

    component.form.patchValue({ lines: [{ workspace_product_id: 'prod-1', quantity: '12' }] });
    component.onSave();
    const edited = rfqApiSpy.createRfq.calls.mostRecent().args[1];
    expect(edited).not.toBe(first);

    component.onSave();
    expect(rfqApiSpy.createRfq.calls.mostRecent().args[1]).toBe(edited);
  });

  it('rejects tenant terms over 4000 characters and accepts exactly 4000', () => {
    component.form.patchValue({
      lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
      supplierIds: ['sup-1'],
      neededByDate: new Date(2026, 11, 1),
      tenantTerms: 'x'.repeat(4001),
    });

    fixture.detectChanges();
    expect(component.form.controls.tenantTerms.invalid).toBeTrue();
    component.form.controls.tenantTerms.setValue('x'.repeat(4000));
    fixture.detectChanges();
    expect(component.form.controls.tenantTerms.valid).toBeTrue();
    expect(component.form.valid).toBeTrue();
  });

  it('should show rejection reason for suppliers without email, show snackbar, and switch to edit mode on second save', () => {
    rfqApiSpy.createRfq.and.returnValue(
      of({
        rfq: { id: 'rfq-1', status: 'draft' } as Rfq,
        lines: [],
        recipients: [],
        rejected_recipients: [{ supplier_id: 'sup-1', reason: 'missing_contact_email' }],
      }),
    );

    component.form.patchValue({
      lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
      supplierIds: ['sup-1'],
      neededByDate: new Date(2026, 11, 1),
    });

    component.onSave();

    expect(component.rejectedSuppliers().length).toBe(1);
    expect(component.rejectedSuppliers()[0].reason).toBe('missing_contact_email');
    expect(component.rfqId()).toBe('rfq-1');
    expect(snackBarSpy.open).toHaveBeenCalledWith('Draft saved', 'Close', { duration: 4000 });
    expect(router.navigate).toHaveBeenCalledWith(['/rfq', 'rfq-1', 'edit'], { replaceUrl: true });

    // A second save updates via PUT instead of creating a duplicate
    rfqApiSpy.updateRfq.and.returnValue(
      of({
        rfq: { id: 'rfq-1', status: 'draft' } as Rfq,
        lines: [],
        recipients: [],
        rejected_recipients: [],
      }),
    );
    component.onSave();
    expect(rfqApiSpy.updateRfq).toHaveBeenCalledWith(
      'rfq-1',
      jasmine.objectContaining({ needed_by_date: '2026-12-01' }), jasmine.any(String));
  });

  it('should call sendRfq when explicit send is triggered, show snackbar, and navigate to history', () => {
    component.rfqId.set('rfq-1');
    component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
    component.form.patchValue({
      lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
      supplierIds: ['sup-1'],
      neededByDate: new Date(2026, 11, 15),
    });
    rfqApiSpy.sendRfq.and.returnValue(
      of({
        rfq: { id: 'rfq-1', status: 'sent' } as Rfq,
        recipients: [{ id: 'rec-1', status: 'sent' }, { id: 'rec-2', status: 'sent' }] as never[],
      }),
    );

    component.onSend();
    expect(rfqApiSpy.sendRfq).toHaveBeenCalledWith('rfq-1', jasmine.any(String));
    expect(snackBarSpy.open).toHaveBeenCalledWith('RFQ sent. Suppliers emailed: 2', 'Close', {
      duration: 5000,
    });
    expect(router.navigate).toHaveBeenCalledWith(['/rfq/history']);
  });

  it('stays on the page and reports partial delivery', () => {
    component.rfqId.set('rfq-1');
    component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
    component.form.patchValue({
      lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
      supplierIds: ['sup-1'],
      neededByDate: new Date(2026, 11, 15),
    });
    rfqApiSpy.sendRfq.and.returnValue(of({
      rfq: { id: 'rfq-1', status: 'sent' } as Rfq,
      recipients: [{ status: 'sent' }, { status: 'failed' }] as never[],
    }));
    component.onSend();
    expect(snackBarSpy.open).toHaveBeenCalledWith(jasmine.stringMatching('rfq.create.sentPartial|Sent to'), jasmine.any(String), jasmine.any(Object));
    expect(router.navigate).not.toHaveBeenCalled();
  });

  it('stays on the page and reports no delivery', () => {
    component.rfqId.set('rfq-1');
    component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
    component.form.patchValue({
      lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
      supplierIds: ['sup-1'],
      neededByDate: new Date(2026, 11, 15),
    });
    rfqApiSpy.sendRfq.and.returnValue(of({
      rfq: { id: 'rfq-1', status: 'draft' } as Rfq,
      recipients: [{ status: 'failed' }] as never[],
    }));
    component.onSend();
    expect(snackBarSpy.open).toHaveBeenCalledWith(jasmine.stringMatching('rfq.create.sentNone|No suppliers'), jasmine.any(String), jasmine.any(Object));
    expect(router.navigate).not.toHaveBeenCalled();
  });

  it('prefills form in edit mode with local date and calls updateRfq (PUT) on save', () => {
    routeId = 'rfq-edit-1';
    const mockDetail: RfqDetail = {
      rfq: {
        id: 'rfq-edit-1',
        tenant_id: 't-1',
        created_by_membership_id: 'm-1',
        status: 'draft',
        needed_by_date: '2026-11-15',
        tenant_terms: 'Net 30 delivery',
        idempotency_key: 'k-1',
        created_at: '2026-10-01T00:00:00Z',
      },
      lines: [
        {
          id: 'line-1',
          tenant_id: 't-1',
          rfq_id: 'rfq-edit-1',
          workspace_product_id: 'prod-1',
          quantity: '25',
          created_at: '2026-10-01T00:00:00Z',
        },
      ],
      recipients: [
        {
          id: 'rec-1',
          tenant_id: 't-1',
          rfq_id: 'rfq-edit-1',
          supplier_id: 'sup-1',
          status: 'draft',
          outbound_message_id: null,
          sent_at: null,
          created_at: '2026-10-01T00:00:00Z',
        },
      ],
    };
    rfqApiSpy.getRfq.and.returnValue(of(mockDetail));
    rfqApiSpy.updateRfq.and.returnValue(
      of({
        rfq: mockDetail.rfq,
        lines: mockDetail.lines,
        recipients: mockDetail.recipients,
        rejected_recipients: [],
      }),
    );

    const editFixture = TestBed.createComponent(RfqCreateComponent);
    const editComp = editFixture.componentInstance;
    editFixture.detectChanges();

    expect(rfqApiSpy.getRfq).toHaveBeenCalledWith('rfq-edit-1');
    expect(editComp.isEditMode()).toBeTrue();
    expect(editComp.form.getRawValue().lines).toEqual([
      { workspace_product_id: 'prod-1', quantity: '25' },
    ]);
    expect(editComp.form.controls.supplierIds.value).toEqual(['sup-1']);
    expect(editComp.form.controls.tenantTerms.value).toBe('Net 30 delivery');

    const dateVal = editComp.form.controls.neededByDate.value;
    expect(dateVal?.getFullYear()).toBe(2026);
    expect(dateVal?.getMonth()).toBe(10); // November is 10 in 0-indexed local month
    expect(dateVal?.getDate()).toBe(15);

    const heading = (editFixture.nativeElement as HTMLElement).querySelector('h1');
    expect(heading?.textContent).toContain('Edit RFQ draft');

    editComp.onSave();
    expect(rfqApiSpy.updateRfq).toHaveBeenCalledWith('rfq-edit-1', {
      lines: [{ workspace_product_id: 'prod-1', quantity: '25' }],
      recipient_supplier_ids: ['sup-1'],
      needed_by_date: '2026-11-15',
      tenant_terms: 'Net 30 delivery',
    }, jasmine.any(String));
    expect(snackBarSpy.open).toHaveBeenCalledWith('Draft saved', 'Close', { duration: 4000 });
  });

  it('edit mode with line whose product id is not in products response clears display, marks line invalid, and renders error', async () => {
    routeId = 'rfq-edit-inactive';
    const editDetailWithInactive: RfqDetail = {
      rfq: {
        id: 'rfq-edit-inactive',
        tenant_id: 't-1',
        created_by_membership_id: 'm-1',
        status: 'draft',
        needed_by_date: '2026-11-15',
        tenant_terms: 'Some terms',
        idempotency_key: 'edit-key',
        created_at: '2026-10-01T00:00:00Z',
      },
      lines: [
        {
          id: 'l-edit-inactive',
          tenant_id: 't-1',
          rfq_id: 'rfq-edit-inactive',
          workspace_product_id: 'prod-inactive-uuid',
          quantity: '15',
          created_at: '2026-10-01T00:00:00Z',
        },
      ],
      recipients: [],
    };
    rfqApiSpy.getRfq.and.returnValue(of(editDetailWithInactive));

    const editFixture = TestBed.createComponent(RfqCreateComponent);
    const editComp = editFixture.componentInstance;
    editFixture.detectChanges();
    await editFixture.whenStable();
    editFixture.detectChanges();

    const lineControl = editComp.linesFormArray.at(0).get('workspace_product_id');
    expect(lineControl?.value).toBe('prod-inactive-uuid');
    expect(lineControl?.invalid).toBeTrue();
    expect(lineControl?.hasError('invalidProduct')).toBeTrue();
    expect(lineControl?.touched).toBeTrue();

    const productInput = editFixture.nativeElement.querySelector(
      'input[formcontrolname="workspace_product_id"]',
    ) as HTMLInputElement;
    expect(productInput.value).toBe('');

    const matError = editFixture.nativeElement.querySelector('mat-error');
    expect(matError).not.toBeNull();
    expect(matError?.textContent?.trim()).toBe('Select a product from the catalogue.');
  });

  it('paginates active products across multiple pages: validates page-2 product in edit mode, displays label, and filters by picker', async () => {
    routeId = 'rfq-edit-page-2';
    const page1Product: Product = {
      id: 'prod-p1',
      tenant_name: 'Product Page 1',
      variant: null,
    } as Product;
    const page2Product: Product = {
      id: 'prod-p2',
      tenant_name: 'Product Page 2',
      variant: 'Special Variant',
    } as Product;

    apiSpy.products.and.callFake((params?: { cursor?: string; limit?: number; status?: 'active' | 'archived' | 'all'; q?: string }) => {
      if (params?.cursor === 'c2') {
        return of({ items: [page2Product], next_cursor: null });
      }
      return of({ items: [page1Product], next_cursor: 'c2' });
    });
    apiSpy.products.calls.reset();

    const editDetailWithPage2: RfqDetail = {
      rfq: {
        id: 'rfq-edit-page-2',
        tenant_id: 't-1',
        created_by_membership_id: 'm-1',
        status: 'draft',
        needed_by_date: '2026-11-15',
        tenant_terms: 'Page 2 terms',
        idempotency_key: 'edit-key-p2',
        created_at: '2026-10-01T00:00:00Z',
      },
      lines: [
        {
          id: 'l-edit-page-2',
          tenant_id: 't-1',
          rfq_id: 'rfq-edit-page-2',
          workspace_product_id: 'prod-p2',
          quantity: '5',
          created_at: '2026-10-01T00:00:00Z',
        },
      ],
      recipients: [],
    };
    rfqApiSpy.getRfq.and.returnValue(of(editDetailWithPage2));

    const editFixture = TestBed.createComponent(RfqCreateComponent);
    const editComp = editFixture.componentInstance;
    editFixture.detectChanges();
    await editFixture.whenStable();
    editFixture.detectChanges();

    expect(apiSpy.products).toHaveBeenCalledTimes(2);
    expect(apiSpy.products.calls.argsFor(0)[0]).toEqual({ limit: 100, status: 'active' });
    expect(apiSpy.products.calls.argsFor(1)[0]).toEqual({ limit: 100, status: 'active', cursor: 'c2' });

    const lineControl = editComp.linesFormArray.at(0).get('workspace_product_id');
    expect(lineControl?.value).toBe('prod-p2');
    expect(lineControl?.valid).toBeTrue();
    expect(lineControl?.hasError('invalidProduct')).toBeFalse();

    const productInput = editFixture.nativeElement.querySelector(
      'input[formcontrolname="workspace_product_id"]',
    ) as HTMLInputElement;
    expect(productInput.value).toBe(editComp.productLabel(page2Product));
    expect(editComp.displayProduct('prod-p2')).toBe(editComp.productLabel(page2Product));

    const filterResults = editComp.getFilteredProducts('Page 2');
    expect(filterResults.some((p) => p.id === 'prod-p2')).toBeTrue();
  });

  it('shows non-draft message and hides editable form when RFQ is not a draft', () => {
    routeId = 'rfq-sent-1';
    const sentDetail: RfqDetail = {
      rfq: {
        id: 'rfq-sent-1',
        tenant_id: 't-1',
        created_by_membership_id: 'm-1',
        status: 'sent',
        needed_by_date: '2026-11-15',
        tenant_terms: null,
        idempotency_key: 'k-1',
        created_at: '2026-10-01T00:00:00Z',
      },
      lines: [],
      recipients: [],
    };
    rfqApiSpy.getRfq.and.returnValue(of(sentDetail));

    const sentFixture = TestBed.createComponent(RfqCreateComponent);
    sentFixture.detectChanges();

    const el = sentFixture.nativeElement as HTMLElement;
    const notice = el.querySelector('[data-testid="rfq-not-draft-notice"]');
    expect(notice).not.toBeNull();
    expect(notice?.textContent).toContain('Only draft RFQs can be edited');
    expect(el.querySelector('form')).toBeNull();
  });

  it('sends the picked local calendar date and uses the fallback for an unknown error code', () => {
    rfqApiSpy.createRfq.and.returnValue(
      throwError(
        () =>
          new HttpErrorResponse({
            status: 422,
            error: { code: 'invalid_date', message: 'Invalid needed-by date' },
          }),
      ),
    );
    component.form.patchValue({
      lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
      supplierIds: ['sup-1'],
      neededByDate: new Date(2026, 11, 20),
    });
    component.onSave();
    expect(rfqApiSpy.createRfq).toHaveBeenCalledWith(
      jasmine.objectContaining({ needed_by_date: '2026-12-20' }), jasmine.any(String));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[role="alert"]')?.textContent).toContain(
      'SAVE FALLBACK',
    );
    expect(fixture.nativeElement.querySelector('[role="alert"]')?.textContent).not.toContain(
      'Invalid needed-by date',
    );
  });

  it('translates validation errors and known field labels', () => {
    rfqApiSpy.createRfq.and.returnValue(
      throwError(
        () =>
          new HttpErrorResponse({
            status: 422,
            error: {
              code: 'validation.invalid_request',
              message: 'Request validation failed.',
              details: [{ loc: ['body', 'needed_by_date'], msg: 'Invalid date', type: 'date_parsing' }],
            },
          }),
      ),
    );
    component.form.patchValue({
      lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
      supplierIds: ['sup-1'],
      neededByDate: new Date(2026, 11, 20),
    });

    component.onSave();
    fixture.detectChanges();

    const alert = fixture.nativeElement.querySelector('[role="alert"]') as HTMLElement;
    expect(alert.textContent).toContain('Please check the following RFQ fields:');
    expect(alert.textContent).toContain('Needed By Date');
    expect(alert.textContent).not.toContain('Request validation failed.');
  });

  it('shows translated not-found text instead of the server message', () => {
    rfqApiSpy.createRfq.and.returnValue(
      throwError(
        () =>
          new HttpErrorResponse({
            status: 404,
            error: { code: 'not_found', message: 'Resource was not found.' },
          }),
      ),
    );
    component.form.patchValue({
      lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
      supplierIds: ['sup-1'],
      neededByDate: new Date(2026, 11, 20),
    });
    component.onSave();
    fixture.detectChanges();

    const alert = fixture.nativeElement.querySelector('[role="alert"]') as HTMLElement;
    expect(alert.textContent).toContain('The requested RFQ resource could not be found.');
    expect(alert.textContent).not.toContain('Resource was not found.');
  });

  it('uses the save fallback for an unknown server code', () => {
    rfqApiSpy.createRfq.and.returnValue(
      throwError(
        () =>
          new HttpErrorResponse({
            status: 400,
            error: { code: 'unknown.code', message: 'Untrusted server detail' },
          }),
      ),
    );
    component.form.patchValue({
      lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
      supplierIds: ['sup-1'],
      neededByDate: new Date(2026, 11, 20),
    });
    component.onSave();
    fixture.detectChanges();

    const alert = fixture.nativeElement.querySelector('[role="alert"]') as HTMLElement;
    expect(alert.textContent).toContain('SAVE FALLBACK');
    expect(alert.textContent).not.toContain('Untrusted server detail');
  });

  describe('Product autocomplete and Arabic normalisation (R5)', () => {
    beforeEach(() => {
      component.products.set([
        { id: 'p-rice', tenant_name: 'أرز بسمتي', variant: '5 كجم' } as Product,
        { id: 'p-sugar', tenant_name: 'سكر أبيض ناعم 10 كجم', variant: null } as Product,
        { id: 'p-milk', tenant_name: 'Fresh Milk', variant: 'Whole 2L' } as Product,
      ]);
      fixture.detectChanges();
    });

    it('filters products anywhere in tenant_name and variant with Arabic-aware normalisation', () => {
      // أرز بسمتي found by ارز
      const riceMatches = component.getFilteredProducts('ارز');
      expect(riceMatches.some((p) => p.id === 'p-rice')).toBeTrue();

      // سكر found inside سكر أبيض ناعم 10 كجم
      const sugarMatches = component.getFilteredProducts('سكر');
      expect(sugarMatches.some((p) => p.id === 'p-sugar')).toBeTrue();

      // variant match
      const milkMatches = component.getFilteredProducts('whole');
      expect(milkMatches.some((p) => p.id === 'p-milk')).toBeTrue();

      // empty / non-matching
      const emptyMatches = component.getFilteredProducts('منتج_غير_موجود');
      expect(emptyMatches.length).toBe(0);
    });

    it('formats product label via displayProduct', () => {
      expect(component.displayProduct('p-rice')).toBe('أرز بسمتي (5 كجم)');
      expect(component.displayProduct('p-sugar')).toBe('سكر أبيض ناعم 10 كجم');
      expect(component.displayProduct('unknown-uuid')).toBe('');
      expect(component.displayProduct('')).toBe('');
    });

    it('marks workspace_product_id control invalid (required) when typed text is not a picked product', () => {
      const line = component.linesFormArray.at(0);
      line.get('workspace_product_id')?.setValue('invalid-typed-text');
      line.get('workspace_product_id')?.updateValueAndValidity();
      expect(line.get('workspace_product_id')?.valid).toBeFalse();
      expect(line.get('workspace_product_id')?.hasError('required')).toBeTrue();

      // valid product id
      line.get('workspace_product_id')?.setValue('p-rice');
      line.get('workspace_product_id')?.updateValueAndValidity();
      expect(line.get('workspace_product_id')?.valid).toBeTrue();
    });
  });

  describe('Focus moves to Quantity after product picked (R1)', () => {
    it('moves focus to the quantity input when onProductSelected is called', fakeAsync(() => {
      const inputs = component.quantityInputs();
      expect(inputs.length).toBeGreaterThan(0);
      const focusSpy = spyOn(inputs[0].nativeElement, 'focus').and.callThrough();

      component.onProductSelected(0);
      tick();
      expect(focusSpy).toHaveBeenCalled();
    }));
  });

  describe('Supplier email in options and trigger shows names only (R4)', () => {
    it('shows supplier email in picker option and only names in trigger', () => {
      component.suppliers.set([
        { id: 's-1', name: 'Al-Ahram Supplies', contact_email: 'sales@ahram.test' } as Supplier,
        { id: 's-2', name: 'Nile Traders', contact_email: 'nile@traders.test' } as Supplier,
      ]);
      component.form.controls.supplierIds.setValue(['s-1', 's-2']);
      fixture.detectChanges();

      expect(component.selectedSupplierNames()).toBe('Al-Ahram Supplies, Nile Traders');

      const compiled = fixture.nativeElement as HTMLElement;
      const select = compiled.querySelector('mat-select[formControlName="supplierIds"]');
      expect(select).toBeTruthy();
    });
  });

  describe('Arabic free text dir="auto" (R3)', () => {
    it('renders tenantTerms textarea and product input with dir="auto"', () => {
      const textarea = fixture.nativeElement.querySelector(
        'textarea[formControlName="tenantTerms"]',
      ) as HTMLTextAreaElement;
      expect(textarea).toBeTruthy();
      expect(textarea.getAttribute('dir')).toBe('auto');

      const productInput = fixture.nativeElement.querySelector(
        'input[formControlName="workspace_product_id"]',
      ) as HTMLInputElement;
      expect(productInput).toBeTruthy();
      expect(productInput.getAttribute('dir')).toBe('auto');
    });
  });

  describe('Duplicate RFQ (create side)', () => {
    const mockSourceDetail: RfqDetail = {
      rfq: {
        id: 'rfq-src-1',
        tenant_id: 't-1',
        created_by_membership_id: 'm-1',
        status: 'sent',
        needed_by_date: '2026-09-01',
        tenant_terms: 'Original duplicate terms',
        idempotency_key: 'src-key',
        created_at: '2026-09-01T00:00:00Z',
      },
      lines: [
        {
          id: 'l-1',
          tenant_id: 't-1',
          rfq_id: 'rfq-src-1',
          workspace_product_id: 'prod-1',
          quantity: '50.000000',
          created_at: '2026-09-01T00:00:00Z',
        },
      ],
      recipients: [
        {
          id: 'r-1',
          tenant_id: 't-1',
          rfq_id: 'rfq-src-1',
          supplier_id: 'sup-1',
          status: 'sent',
          outbound_message_id: null,
          sent_at: null,
          created_at: '2026-09-01T00:00:00Z',
        },
        {
          id: 'r-2',
          tenant_id: 't-1',
          rfq_id: 'rfq-src-1',
          supplier_id: 'sup-inactive',
          status: 'sent',
          outbound_message_id: null,
          sent_at: null,
          created_at: '2026-09-01T00:00:00Z',
        },
      ],
    };

    it('pre-fills new draft from earlier RFQ with lines, active suppliers, terms, and leaves neededByDate empty', () => {
      fromId = 'rfq-src-1';
      rfqApiSpy.getRfq.and.returnValue(of(mockSourceDetail));

      const dupFixture = TestBed.createComponent(RfqCreateComponent);
      const dupComp = dupFixture.componentInstance;
      dupFixture.detectChanges();

      expect(rfqApiSpy.getRfq).toHaveBeenCalledWith('rfq-src-1');
      expect(dupComp.isEditMode()).toBeFalse();
      expect(dupComp.rfqId()).toBeNull();
      expect(dupComp.isDuplicated()).toBeTrue();

      // Lines prefilled in order and trimmed
      expect(dupComp.form.getRawValue().lines).toEqual([
        { workspace_product_id: 'prod-1', quantity: '50' },
      ]);
      // Only active supplier with email (sup-1), sup-inactive filtered out
      expect(dupComp.form.controls.supplierIds.value).toEqual(['sup-1']);
      // Terms prefilled
      expect(dupComp.form.controls.tenantTerms.value).toBe('Original duplicate terms');
      // Needed by date left empty
      expect(dupComp.form.controls.neededByDate.value).toBeNull();

      // Notice rendered
      const notice = dupFixture.nativeElement.querySelector('.duplicate-notice');
      expect(notice).toBeTruthy();
    });

    it('saving a duplicated RFQ calls createRfq, not updateRfq', () => {
      fromId = 'rfq-src-1';
      rfqApiSpy.getRfq.and.returnValue(of(mockSourceDetail));
      rfqApiSpy.createRfq.and.returnValue(
        of({
          rfq: { id: 'rfq-new-dup', status: 'draft' } as Rfq,
          lines: [],
          recipients: [],
          rejected_recipients: [],
        }),
      );

      const dupFixture = TestBed.createComponent(RfqCreateComponent);
      const dupComp = dupFixture.componentInstance;
      dupFixture.detectChanges();

      dupComp.form.controls.neededByDate.setValue(new Date(2026, 11, 25));
      dupFixture.detectChanges();

      dupComp.onSave();

      expect(rfqApiSpy.createRfq).toHaveBeenCalled();
      expect(rfqApiSpy.updateRfq).not.toHaveBeenCalled();
      expect(dupComp.rfqId()).toBe('rfq-new-dup');
    });

    it('shows error card and keeps empty form when loading source RFQ fails in duplicate mode', () => {
      fromId = 'rfq-src-missing';
      rfqApiSpy.getRfq.and.returnValue(
        throwError(
          () =>
            new HttpErrorResponse({
              status: 404,
              error: { code: 'not_found', message: 'Not found' },
            }),
        ),
      );

      const dupFixture = TestBed.createComponent(RfqCreateComponent);
      const dupComp = dupFixture.componentInstance;
      dupFixture.detectChanges();

      expect(dupComp.errorMessage()).toBeTruthy();
      expect(dupComp.linesFormArray.length).toBe(1);
      expect(dupComp.form.controls.tenantTerms.value).toBe('');
      expect(dupFixture.nativeElement.querySelector('.form-card.loading-card')).toBeNull();
    });

    it('duplicate with source line whose product id is not in products response clears display, marks line invalid, and renders error', async () => {
      fromId = 'rfq-src-inactive-prod';
      const detailWithInactiveProd: RfqDetail = {
        rfq: {
          id: 'rfq-src-inactive-prod',
          tenant_id: 't-1',
          created_by_membership_id: 'm-1',
          status: 'sent',
          needed_by_date: '2026-09-01',
          tenant_terms: 'Original duplicate terms',
          idempotency_key: 'src-key-2',
          created_at: '2026-09-01T00:00:00Z',
        },
        lines: [
          {
            id: 'l-inactive',
            tenant_id: 't-1',
            rfq_id: 'rfq-src-inactive-prod',
            workspace_product_id: 'prod-inactive-uuid',
            quantity: '10',
            created_at: '2026-09-01T00:00:00Z',
          },
        ],
        recipients: [],
      };
      rfqApiSpy.getRfq.and.returnValue(of(detailWithInactiveProd));

      const dupFixture = TestBed.createComponent(RfqCreateComponent);
      const dupComp = dupFixture.componentInstance;
      dupFixture.detectChanges();
      await dupFixture.whenStable();
      dupFixture.detectChanges();

      const lineControl = dupComp.linesFormArray.at(0).get('workspace_product_id');
      expect(lineControl?.value).toBe('prod-inactive-uuid');
      expect(lineControl?.invalid).toBeTrue();
      expect(lineControl?.hasError('invalidProduct')).toBeTrue();
      expect(lineControl?.touched).toBeTrue();

      const productInput = dupFixture.nativeElement.querySelector(
        'input[formcontrolname="workspace_product_id"]',
      ) as HTMLInputElement;
      expect(productInput.value).toBe('');

      const matError = dupFixture.nativeElement.querySelector('mat-error');
      expect(matError).not.toBeNull();
      expect(matError?.textContent?.trim()).toBe('Select a product from the catalogue.');
    });
  });

  describe('Never send what is not on screen (PPS-90)', () => {
    it('dirty form -> send saves then sends (spy order)', () => {
      component.rfqId.set('rfq-edit-1');
      component.isEditMode.set(true);
      component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
      component.suppliers.set([{ id: 'sup-1', name: 'Supplier 1', contact_email: 'sup@test.com' } as Supplier]);
      component.form.patchValue({
        lines: [{ workspace_product_id: 'prod-1', quantity: '50' }],
        supplierIds: ['sup-1'],
        neededByDate: new Date(2026, 11, 15),
      });
      component.form.markAsDirty();

      rfqApiSpy.updateRfq.and.returnValue(
        of({
          rfq: { id: 'rfq-edit-1', status: 'draft' } as Rfq,
          lines: [],
          recipients: [],
          rejected_recipients: [],
        }),
      );
      rfqApiSpy.sendRfq.and.returnValue(
        of({
          rfq: { id: 'rfq-edit-1', status: 'sent' } as Rfq,
          recipients: [{ id: 'rec-1', status: 'sent' }] as never[],
        }),
      );

      component.onSend();

      expect(dialogSpy.open).toHaveBeenCalled();
      expect(rfqApiSpy.updateRfq).toHaveBeenCalledBefore(rfqApiSpy.sendRfq);
      expect(rfqApiSpy.sendRfq).toHaveBeenCalledWith('rfq-edit-1', jasmine.any(String));
    });

    it('invalid form -> neither call', () => {
      component.rfqId.set('rfq-edit-1');
      component.isEditMode.set(true);
      component.form.controls.lines.at(0).get('quantity')?.setValue('');
      expect(component.form.invalid).toBeTrue();

      component.onSend();

      expect(dialogSpy.open).not.toHaveBeenCalled();
      expect(rfqApiSpy.updateRfq).not.toHaveBeenCalled();
      expect(rfqApiSpy.sendRfq).not.toHaveBeenCalled();
    });

    it('canDeactivate asks only when dirty', () => {
      dialogSpy.open.calls.reset();
      expect(component.form.dirty).toBeFalse();
      const allowWhenPristine = component.canDeactivate();
      expect(allowWhenPristine).toBeTrue();
      expect(dialogSpy.open).not.toHaveBeenCalled();

      component.form.markAsDirty();
      const result$ = component.canDeactivate();
      expect(dialogSpy.open).toHaveBeenCalledWith(
        CatalogueConfirmDialogComponent,
        jasmine.objectContaining({
          data: jasmine.objectContaining({
            titleKey: 'rfq.create.discardChangesTitle',
            messageKey: 'rfq.create.discardChangesMessage',
            isDestructive: true,
          }),
        }),
      );
      expect(result$).not.toBe(true);
    });

    it('no prompt after successful save or send', () => {
      component.form.markAsDirty();
      component.rfqId.set('rfq-edit-1');
      component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
      component.suppliers.set([{ id: 'sup-1', name: 'Supplier 1', contact_email: 'sup@test.com' } as Supplier]);
      component.form.patchValue({
        lines: [{ workspace_product_id: 'prod-1', quantity: '50' }],
        supplierIds: ['sup-1'],
        neededByDate: new Date(2026, 11, 15),
      });

      rfqApiSpy.updateRfq.and.returnValue(
        of({
          rfq: { id: 'rfq-edit-1', status: 'draft' } as Rfq,
          lines: [],
          recipients: [],
          rejected_recipients: [],
        }),
      );

      component.onSave();
      expect(component.form.dirty).toBeFalse();

      dialogSpy.open.calls.reset();
      const canLeave = component.canDeactivate();
      expect(canLeave).toBeTrue();
      expect(dialogSpy.open).not.toHaveBeenCalled();
    });

    it('send with a past date calls neither updateRfq nor sendRfq and opens no dialog', () => {
      component.rfqId.set('rfq-edit-1');
      component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
      component.suppliers.set([{ id: 'sup-1', name: 'Al-Ahram Supplies', contact_email: 'sup@test.com' } as Supplier]);
      component.form.patchValue({
        lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
        supplierIds: ['sup-1'],
        neededByDate: new Date(2026, 8, 1), // Sept 1, 2026 is past relative to Oct 2026
      });

      component.onSend();

      expect(dialogSpy.open).not.toHaveBeenCalled();
      expect(rfqApiSpy.updateRfq).not.toHaveBeenCalled();
      expect(rfqApiSpy.sendRfq).not.toHaveBeenCalled();
      expect(component.form.controls.neededByDate.touched).toBeTrue();
      expect(component.form.controls.neededByDate.hasError('pastDate')).toBeTrue();
    });

    it('dialog data contains supplier names and the date without past-date warning when needed-by is valid', () => {
      dialogSpy.open.and.returnValue({
        afterClosed: () => of(false),
      } as MatDialogRef<CatalogueConfirmDialogComponent, boolean>);
      component.rfqId.set('rfq-edit-1');
      component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
      component.suppliers.set([{ id: 'sup-1', name: 'Al-Ahram Supplies', contact_email: 'sup@test.com' } as Supplier]);
      const futureDate = new Date();
      futureDate.setDate(futureDate.getDate() + 10);
      component.form.patchValue({
        lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
        supplierIds: ['sup-1'],
        neededByDate: futureDate,
      });

      component.onSend();

      expect(dialogSpy.open).toHaveBeenCalledWith(
        CatalogueConfirmDialogComponent,
        jasmine.objectContaining({
          data: jasmine.objectContaining({
            suppliers: jasmine.stringMatching(/Al-Ahram Supplies/),
            date: jasmine.any(String),
          }),
        }),
      );
      const dialogData = dialogSpy.open.calls.mostRecent().args[1]?.data as Record<string, unknown>;
      expect(dialogData['warningKey']).toBeUndefined();
    });

    it('opens one send dialog when Send is clicked twice while the email check is pending', () => {
      const pending = new Subject<boolean>();
      replyCaptureSpy.isOff.and.returnValue(pending.asObservable());
      dialogSpy.open.and.returnValue({
        afterClosed: () => of(false),
      } as MatDialogRef<CatalogueConfirmDialogComponent, boolean>);
      component.rfqId.set('rfq-edit-1');
      component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
      component.suppliers.set([{ id: 'sup-1', name: 'Al-Ahram Supplies', contact_email: 'sup@test.com' } as Supplier]);
      const futureDate = new Date();
      futureDate.setDate(futureDate.getDate() + 10);
      component.form.patchValue({
        lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
        supplierIds: ['sup-1'],
        neededByDate: futureDate,
      });

      component.onSend();
      component.onSend();
      pending.next(false);
      pending.complete();

      expect(replyCaptureSpy.isOff).toHaveBeenCalledTimes(1);
      expect(dialogSpy.open).toHaveBeenCalledTimes(1);
    });

    it('warns in the send dialog when email ingestion is off', () => {
      replyCaptureSpy.isOff.and.returnValue(of(true));
      dialogSpy.open.and.returnValue({
        afterClosed: () => of(false),
      } as MatDialogRef<CatalogueConfirmDialogComponent, boolean>);
      component.rfqId.set('rfq-edit-1');
      component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
      component.suppliers.set([{ id: 'sup-1', name: 'Al-Ahram Supplies', contact_email: 'sup@test.com' } as Supplier]);
      const futureDate = new Date();
      futureDate.setDate(futureDate.getDate() + 10);
      component.form.patchValue({
        lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
        supplierIds: ['sup-1'],
        neededByDate: futureDate,
      });

      component.onSend();

      const dialogData = dialogSpy.open.calls.mostRecent().args[1]?.data as Record<string, unknown>;
      expect(dialogData['warningKey']).toBe('rfq.send.replyCaptureOffWarning');
      expect(dialogData['confirmKey']).toBe('rfq.history.confirmSendButton');
    });

    it('formats plural confirm message for 1 item', () => {
      dialogSpy.open.and.returnValue({
        afterClosed: () => of(false),
      } as MatDialogRef<CatalogueConfirmDialogComponent, boolean>);
      component.rfqId.set('rfq-edit-1');
      component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
      component.suppliers.set([{ id: 'sup-1', name: 'Al-Ahram Supplies', contact_email: 'sup@test.com' } as Supplier]);
      const futureDate = new Date();
      futureDate.setDate(futureDate.getDate() + 10);
      component.form.patchValue({
        lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
        supplierIds: ['sup-1'],
        neededByDate: futureDate,
      });

      component.onSend();

      expect(dialogSpy.open).toHaveBeenCalled();
      const dialogData = dialogSpy.open.calls.mostRecent().args[1]?.data as Record<string, unknown>;
      expect(dialogData['messageKey']).toBe('rfq.create.confirmSendMessage.one');
      const message = translate.instant(dialogData['messageKey'] as string, dialogData['messageParams'] as Record<string, unknown>);
      expect(message).toContain('1 item');
    });

    it('formats plural confirm message for 3 items', () => {
      dialogSpy.open.and.returnValue({
        afterClosed: () => of(false),
      } as MatDialogRef<CatalogueConfirmDialogComponent, boolean>);
      component.rfqId.set('rfq-edit-1');
      component.products.set([
        { id: 'prod-1', tenant_name: 'Product 1' } as Product,
        { id: 'prod-2', tenant_name: 'Product 2' } as Product,
        { id: 'prod-3', tenant_name: 'Product 3' } as Product,
      ]);
      component.suppliers.set([{ id: 'sup-1', name: 'Al-Ahram Supplies', contact_email: 'sup@test.com' } as Supplier]);
      const futureDate = new Date();
      futureDate.setDate(futureDate.getDate() + 10);

      component.addLine();
      component.addLine();

      component.form.patchValue({
        lines: [
          { workspace_product_id: 'prod-1', quantity: '10' },
          { workspace_product_id: 'prod-2', quantity: '20' },
          { workspace_product_id: 'prod-3', quantity: '30' },
        ],
        supplierIds: ['sup-1'],
        neededByDate: futureDate,
      });

      component.onSend();

      expect(dialogSpy.open).toHaveBeenCalled();
      const dialogData = dialogSpy.open.calls.mostRecent().args[1]?.data as Record<string, unknown>;
      expect(dialogData['messageKey']).toBe('rfq.create.confirmSendMessage.other');
      const message = translate.instant(dialogData['messageKey'] as string, dialogData['messageParams'] as Record<string, unknown>);
      expect(message).toContain('3 items');
    });

    it('formats Arabic plural confirm message for 1 and 3 items', () => {
      translate.setTranslation(
        'ar',
        {
          rfq: {
            create: {
              confirmSendMessage: {
                one: 'هل تريد إرسال طلب عرض الأسعار هذا إلى {{suppliers}} لسلعة واحدة، وتاريخ الحاجة {{date}}؟',
                few: 'هل تريد إرسال طلب عرض الأسعار هذا إلى {{suppliers}} لـ {{itemCount}} سلع، وتاريخ الحاجة {{date}}؟',
                many: 'هل تريد إرسال طلب عرض الأسعار هذا إلى {{suppliers}} لـ {{itemCount}} سلعة، وتاريخ الحاجة {{date}}؟',
                other: 'هل تريد إرسال طلب عرض الأسعار هذا إلى {{suppliers}} لـ {{itemCount}} سلعة، وتاريخ الحاجة {{date}}؟',
              },
            },
          },
        },
        true,
      );
      translate.use('ar');

      dialogSpy.open.and.returnValue({
        afterClosed: () => of(false),
      } as MatDialogRef<CatalogueConfirmDialogComponent, boolean>);
      component.rfqId.set('rfq-edit-1');
      component.products.set([
        { id: 'prod-1', tenant_name: 'Product 1' } as Product,
        { id: 'prod-2', tenant_name: 'Product 2' } as Product,
        { id: 'prod-3', tenant_name: 'Product 3' } as Product,
      ]);
      component.suppliers.set([{ id: 'sup-1', name: 'Al-Ahram Supplies', contact_email: 'sup@test.com' } as Supplier]);
      const futureDate = new Date();
      futureDate.setDate(futureDate.getDate() + 10);

      // 1 item in Arabic
      component.form.patchValue({
        lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
        supplierIds: ['sup-1'],
        neededByDate: futureDate,
      });
      component.onSend();
      let dialogData = dialogSpy.open.calls.mostRecent().args[1]?.data as Record<string, unknown>;
      expect(dialogData['messageKey']).toBe('rfq.create.confirmSendMessage.one');
      let msg = translate.instant(dialogData['messageKey'] as string, dialogData['messageParams'] as Record<string, unknown>);
      expect(msg).toContain('سلعة واحدة');

      // 3 items in Arabic
      component.addLine();
      component.addLine();
      component.form.patchValue({
        lines: [
          { workspace_product_id: 'prod-1', quantity: '10' },
          { workspace_product_id: 'prod-2', quantity: '20' },
          { workspace_product_id: 'prod-3', quantity: '30' },
        ],
      });
      component.onSend();
      dialogData = dialogSpy.open.calls.mostRecent().args[1]?.data as Record<string, unknown>;
      expect(dialogData['messageKey']).toBe('rfq.create.confirmSendMessage.few');
      msg = translate.instant(dialogData['messageKey'] as string, dialogData['messageParams'] as Record<string, unknown>);
      expect(msg).toContain('سلع');
    });

    it('disables form controls while updateRfq is pending in saveDraftAndSend and re-enables on error', () => {
      const updateSubject = new Subject<RfqCreateResponse>();
      rfqApiSpy.updateRfq.and.returnValue(updateSubject.asObservable());

      component.rfqId.set('rfq-edit-1');
      component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
      component.suppliers.set([{ id: 'sup-1', name: 'Al-Ahram Supplies', contact_email: 'sup@test.com' } as Supplier]);
      const futureDate = new Date();
      futureDate.setDate(futureDate.getDate() + 10);

      component.form.patchValue({
        lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
        supplierIds: ['sup-1'],
        neededByDate: futureDate,
      });
      component.form.markAsDirty();

      dialogSpy.open.and.returnValue({
        afterClosed: () => of(true),
      } as MatDialogRef<CatalogueConfirmDialogComponent, boolean>);

      component.onSend();

      // updateRfq is now in flight
      expect(rfqApiSpy.updateRfq).toHaveBeenCalled();
      expect(component.isSaving()).toBeTrue();
      expect(component.form.disabled).toBeTrue();

      // Emit error to fail the pending update
      updateSubject.error(new HttpErrorResponse({ status: 500 }));

      expect(component.isSaving()).toBeFalse();
      expect(component.form.disabled).toBeFalse();
      expect(component.errorMessage()).toBeTruthy();
    });
  });

  describe('Past dates and repeated products (PPS-91)', () => {
    it('sets min date to today and marks past needed-by date invalid with pastDate error', () => {
      const today = new Date();
      today.setHours(0, 0, 0, 0);

      expect(component.minDate.getTime()).toBeLessThanOrEqual(today.getTime());

      // Past date: yesterday
      const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
      component.form.controls.neededByDate.setValue(yesterday);
      component.form.controls.neededByDate.updateValueAndValidity();
      expect(component.form.controls.neededByDate.invalid).toBeTrue();
      expect(component.form.controls.neededByDate.hasError('pastDate')).toBeTrue();

      // Today is valid
      component.form.controls.neededByDate.setValue(today);
      component.form.controls.neededByDate.updateValueAndValidity();
      expect(component.form.controls.neededByDate.hasError('pastDate')).toBeFalse();

      // Future date is valid
      const future = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 7);
      component.form.controls.neededByDate.setValue(future);
      component.form.controls.neededByDate.updateValueAndValidity();
      expect(component.form.controls.neededByDate.hasError('pastDate')).toBeFalse();
    });

    it('marks later line invalid with "Already on line N" when product is duplicated across lines', () => {
      component.products.set([
        { id: 'prod-1', tenant_name: 'Product 1' } as Product,
        { id: 'prod-2', tenant_name: 'Product 2' } as Product,
      ]);
      component.addLine(); // Now has 2 lines

      const line0 = component.linesFormArray.at(0);
      const line1 = component.linesFormArray.at(1);

      line0.get('workspace_product_id')?.setValue('prod-1');
      line1.get('workspace_product_id')?.setValue('prod-1');

      component.form.updateValueAndValidity();

      // Line 0 is the first line: valid
      expect(line0.get('workspace_product_id')?.hasError('duplicateProduct')).toBeFalse();
      // Line 1 is the later line: invalid with line: 1
      expect(line1.get('workspace_product_id')?.invalid).toBeTrue();
      expect(line1.get('workspace_product_id')?.getError('duplicateProduct')).toEqual({ line: 1 });

      // In autocomplete, prod-1 is disabled for line 1, but NOT for line 0
      expect(component.isProductSelectedOnOtherLine('prod-1', 1)).toBeTrue();
      expect(component.isProductSelectedOnOtherLine('prod-1', 0)).toBeFalse();

      // Changing line 1 to prod-2 clears the duplicate error
      line1.get('workspace_product_id')?.setValue('prod-2');
      component.form.updateValueAndValidity();
      expect(line1.get('workspace_product_id')?.hasError('duplicateProduct')).toBeFalse();
    });

    it('maps 422 API errors with needed_by_in_past and duplicate_product reasons to user-friendly messages', () => {
      const pastErr = new HttpErrorResponse({
        status: 422,
        error: { details: { reason: 'needed_by_in_past' } },
      });
      const pastMsg = (component as unknown as { getErrorMessage: (e: unknown, f: string) => string }).getErrorMessage(
        pastErr,
        'rfq.create.saveError',
      );
      expect(pastMsg).toBe("The needed-by date can't be in the past");

      const dupErr = new HttpErrorResponse({
        status: 422,
        error: { reason: 'duplicate_product' },
      });
      const dupMsg = (component as unknown as { getErrorMessage: (e: unknown, f: string) => string }).getErrorMessage(
        dupErr,
        'rfq.create.saveError',
      );
      expect(dupMsg).toBe('The same product cannot be added more than once');
    });
  });

  describe('Feedback on the form (PPS-92)', () => {
    it('shows hint text with the format derived from date adapter', () => {
      fixture.detectChanges();
      const hints = fixture.nativeElement.querySelectorAll('mat-hint');
      const textContents = Array.from(hints).map((h: unknown) => (h as HTMLElement).textContent?.trim());
      expect(textContents.some((t) => t?.includes(component.dateFormatHint))).toBeTrue();
      expect(component.dateFormatHint).toMatch(/DD\/MM\/YYYY|MM\/DD\/YYYY/);
    });

    it('displays mat-error for required and matDatepickerParse on neededByDate', () => {
      const neededByControl = component.form.controls.neededByDate;
      neededByControl.markAsTouched();
      fixture.detectChanges();

      let errorEls = fixture.nativeElement.querySelectorAll('mat-error');
      let texts = Array.from(errorEls).map((el: unknown) => (el as HTMLElement).textContent?.trim());
      expect(texts.some((t) => t?.includes('Needed by date is required'))).toBeTrue();

      neededByControl.setErrors({ matDatepickerParse: { text: 'invalid-date' } });
      fixture.detectChanges();
      errorEls = fixture.nativeElement.querySelectorAll('mat-error');
      texts = Array.from(errorEls).map((el: unknown) => (el as HTMLElement).textContent?.trim());
      expect(texts.some((t) => t?.includes(`Enter a date as ${component.dateFormatHint}`))).toBeTrue();
    });

    it('does not leave quantity touched or invalid-styled right after product selection', fakeAsync(() => {
      fixture.detectChanges();
      const qtyInputEl = fixture.nativeElement.querySelector(
        'input[formcontrolname="quantity"]',
      ) as HTMLInputElement;

      const line0Qty = component.linesFormArray.at(0).get('quantity');
      expect(line0Qty?.touched).toBeFalse();

      component.onProductSelected(0);
      tick();
      fixture.detectChanges();

      expect(line0Qty?.touched).toBeFalse();
      expect(qtyInputEl.classList.contains('ng-touched')).toBeFalse();
    }));

    it('clicking save on invalid form calls no API and touches all controls', () => {
      expect(component.form.invalid).toBeTrue();

      component.onSave();

      expect(rfqApiSpy.createRfq).not.toHaveBeenCalled();
      expect(rfqApiSpy.updateRfq).not.toHaveBeenCalled();
      expect(component.form.touched).toBeTrue();
      expect(component.linesFormArray.at(0).get('workspace_product_id')?.touched).toBeTrue();
      expect(component.linesFormArray.at(0).get('quantity')?.touched).toBeTrue();
      expect(component.form.controls.supplierIds.touched).toBeTrue();
      expect(component.form.controls.neededByDate.touched).toBeTrue();
    });

    it('addLine focuses the new line product input', fakeAsync(() => {
      fixture.detectChanges();
      expect(component.linesFormArray.length).toBe(1);

      component.addLine();
      expect(component.linesFormArray.length).toBe(2);
      fixture.detectChanges();

      tick();
      fixture.detectChanges();

      const productInputs = fixture.nativeElement.querySelectorAll(
        'input[formcontrolname="workspace_product_id"]',
      );
      expect(productInputs.length).toBe(2);
      expect(document.activeElement).toBe(productInputs[1]);
    }));

    it('focuses the first line product input after onSave() on an invalid form', fakeAsync(() => {
      fixture.detectChanges();
      expect(component.form.valid).toBeFalse();

      component.onSave();
      tick();
      fixture.detectChanges();

      const productInput = fixture.nativeElement.querySelector(
        'input[formcontrolname="workspace_product_id"]',
      );
      expect(document.activeElement).toBe(productInput);
    }));

    it('focuses the needed-by input after onSave() when needed-by is the first invalid control', fakeAsync(() => {
      component.products.set([{ id: 'prod-1', tenant_name: 'Product 1' } as Product]);
      component.suppliers.set([{ id: 'sup-1', name: 'Supplier 1', contact_email: 'sup@test.com' } as Supplier]);
      component.form.patchValue({
        lines: [{ workspace_product_id: 'prod-1', quantity: '10' }],
        supplierIds: ['sup-1'],
        neededByDate: null,
      });
      fixture.detectChanges();

      component.onSave();
      tick();
      fixture.detectChanges();

      const neededByInput = fixture.nativeElement.querySelector(
        'input[formcontrolname="neededByDate"]',
      );
      expect(document.activeElement).toBe(neededByInput);
    }));
  });

  describe('PPS-179 / P-145 improvements', () => {
    it('shows translated error text for quantity and suppliers on invalid submit', () => {
      component.onSave();
      fixture.detectChanges();

      const errors = Array.from(fixture.nativeElement.querySelectorAll('mat-error')).map(
        (e: unknown) => (e as HTMLElement).textContent?.trim(),
      );

      expect(errors).toContain(enCatalog.rfq.create.quantityRequired);
      expect(errors).toContain(enCatalog.rfq.create.suppliersRequired);

      const qtyControl = component.linesFormArray.at(0).get('quantity');
      qtyControl?.setValue(0);
      qtyControl?.markAsTouched();
      fixture.detectChanges();

      const updatedErrors = Array.from(fixture.nativeElement.querySelectorAll('mat-error')).map(
        (e: unknown) => (e as HTMLElement).textContent?.trim(),
      );
      expect(updatedErrors).toContain(enCatalog.rfq.create.quantityMin);
    });

    it('translates rejected supplier reasons and names known suppliers', () => {
      const knownSupplier = { id: 'sup-1', name: 'Acme Supplies', contact_email: null, status: 'active', created_at: '' } as Supplier;
      component.allLoadedSuppliers.set([knownSupplier]);
      component.suppliers.set([knownSupplier]);
      component.rejectedSuppliers.set([
        { supplier_id: 'sup-1', reason: 'missing_contact_email' },
        { supplier_id: 'sup-99', reason: 'not_found' },
        { supplier_id: 'sup-88', reason: 'unknown_code' },
      ]);
      fixture.detectChanges();

      const rejectionsList = fixture.nativeElement.querySelectorAll('.rejections-card li');
      const items = Array.from(rejectionsList).map((li: unknown) => (li as HTMLElement).textContent?.trim());

      expect(items[0]).toContain('Acme Supplies');
      expect(items[0]).toContain(enCatalog.rfq.create.rejectedReasons.missing_contact_email);

      expect(items[1]).toContain('sup-99');
      expect(items[1]).toContain(enCatalog.rfq.create.rejectedReasons.not_found);

      expect(items[2]).toContain('sup-88');
      expect(items[2]).toContain(enCatalog.rfq.create.rejectedReasons.generic);
    });

    it('uses <h1> for the page title', () => {
      const h1 = fixture.nativeElement.querySelector('.header h1');
      expect(h1).withContext('<h1> should exist in .header').not.toBeNull();
      expect(h1.textContent?.trim()).toBe(enCatalog.rfq.create.title);

      const h2 = fixture.nativeElement.querySelector('.header h2');
      expect(h2).withContext('<h2> should not be used as page title in .header').toBeNull();
    });

    it('provides translated date format hint keys in English and Arabic', () => {
      translate.use('en');
      fixture.detectChanges();
      expect(enCatalog.rfq.create.dateFormatDayFirst).toBe('DD/MM/YYYY');
      expect(enCatalog.rfq.create.dateFormatMonthFirst).toBe('MM/DD/YYYY');
      expect(component.dateFormatHint).toBe('DD/MM/YYYY');

      translate.use('ar');
      fixture.detectChanges();
      expect(arCatalog.rfq.create.dateFormatDayFirst).toBe('يوم/شهر/سنة');
      expect(arCatalog.rfq.create.dateFormatMonthFirst).toBe('شهر/يوم/سنة');
      expect(component.dateFormatHint).toBe('يوم/شهر/سنة');

      expect(typeof enCatalog.rfq.create.suppliersNoEmailHint).toBe('string');
      expect(typeof arCatalog.rfq.create.suppliersNoEmailHint).toBe('string');
      translate.use('en');
    });

    it('isolates direction of the Terms counter markup using <bdi dir="ltr">', () => {
      fixture.detectChanges();
      const bdi = fixture.nativeElement.querySelector('mat-hint bdi[dir="ltr"]');
      expect(bdi).withContext('terms counter should use <bdi dir="ltr">').not.toBeNull();
      expect(bdi?.textContent?.trim()).toBe('0 / 4000');

      component.form.controls.tenantTerms.setValue('Hello');
      fixture.detectChanges();
      expect(bdi?.textContent?.trim()).toBe('5 / 4000');
    });

    it('includes line context in accessible names and startsWith visible label text in en and ar', () => {
      component.addLine();
      fixture.detectChanges();

      const productInputs = fixture.nativeElement.querySelectorAll('input[formcontrolname="workspace_product_id"]');
      const quantityInputs = fixture.nativeElement.querySelectorAll('input[formcontrolname="quantity"]');
      const removeButtons = fixture.nativeElement.querySelectorAll('.line-row button[mat-icon-button]');

      expect(productInputs.length).toBe(2);
      expect(quantityInputs.length).toBe(2);
      expect(removeButtons.length).toBe(2);

      translate.use('en');
      fixture.detectChanges();

      const enProdLabel = enCatalog.rfq.create.productIdLabel;
      const enQtyLabel = enCatalog.rfq.create.quantityLabel;

      const p1Label = productInputs[0].getAttribute('aria-label');
      const p2Label = productInputs[1].getAttribute('aria-label');
      expect(p1Label?.startsWith(enProdLabel)).toBeTrue();
      expect(p1Label).toContain('1');
      expect(p2Label?.startsWith(enProdLabel)).toBeTrue();
      expect(p2Label).toContain('2');

      const q1Label = quantityInputs[0].getAttribute('aria-label');
      const q2Label = quantityInputs[1].getAttribute('aria-label');
      expect(q1Label?.startsWith(enQtyLabel)).toBeTrue();
      expect(q1Label).toContain('1');
      expect(q2Label?.startsWith(enQtyLabel)).toBeTrue();
      expect(q2Label).toContain('2');

      const r1Label = removeButtons[0].getAttribute('aria-label');
      const r2Label = removeButtons[1].getAttribute('aria-label');
      expect(r1Label).toContain('1');
      expect(r2Label).toContain('2');

      translate.use('ar');
      fixture.detectChanges();

      const arProdLabel = arCatalog.rfq.create.productIdLabel;
      const arQtyLabel = arCatalog.rfq.create.quantityLabel;

      const arP1Label = productInputs[0].getAttribute('aria-label');
      const arP2Label = productInputs[1].getAttribute('aria-label');
      expect(arP1Label?.startsWith(arProdLabel)).toBeTrue();
      expect(arP1Label).toContain('1');
      expect(arP2Label?.startsWith(arProdLabel)).toBeTrue();
      expect(arP2Label).toContain('2');

      const arQ1Label = quantityInputs[0].getAttribute('aria-label');
      const arQ2Label = quantityInputs[1].getAttribute('aria-label');
      expect(arQ1Label?.startsWith(arQtyLabel)).toBeTrue();
      expect(arQ1Label).toContain('1');
      expect(arQ2Label?.startsWith(arQtyLabel)).toBeTrue();
      expect(arQ2Label).toContain('2');

      translate.use('en');
    });

    it('loads suppliers across multiple pages and shows hint for suppliers without email', () => {
      apiSpy.suppliers.calls.reset();
      apiSpy.suppliers.and.returnValues(
        of({
          items: [
            { id: 's-1', name: 'Sup 1', contact_email: 's1@example.com', status: 'active', created_at: '' } as Supplier,
            { id: 's-2', name: 'Sup 2', contact_email: null, status: 'active', created_at: '' } as Supplier,
          ],
          next_cursor: 'cursor-page-2',
        }),
        of({
          items: [
            { id: 's-3', name: 'Sup 3', contact_email: 's3@example.com', status: 'active', created_at: '' } as Supplier,
            { id: 's-4', name: 'Sup 4', contact_email: '', status: 'active', created_at: '' } as Supplier,
          ],
          next_cursor: null,
        }),
      );

      const pageFixture = TestBed.createComponent(RfqCreateComponent);
      const pageComp = pageFixture.componentInstance;
      pageFixture.detectChanges();

      expect(apiSpy.suppliers.calls.count()).toBe(2);
      expect(apiSpy.suppliers.calls.argsFor(0)[0]).toEqual({ limit: 100, status: 'active' });
      expect(apiSpy.suppliers.calls.argsFor(1)[0]).toEqual({ limit: 100, status: 'active', cursor: 'cursor-page-2' });

      expect(pageComp.suppliers().map((s) => s.id)).toEqual(['s-1', 's-3']);
      expect(pageComp.excludedSupplierCount()).toBe(2);

      pageFixture.detectChanges();
      const hints = Array.from(pageFixture.nativeElement.querySelectorAll('mat-hint')).map(
        (h: unknown) => (h as HTMLElement).textContent?.trim(),
      );
      const expectedHint = translate.instant('rfq.create.suppliersNoEmailHint', { count: 2 });
      expect(hints.some((h) => h?.includes(expectedHint))).toBeTrue();
    });

    it('shows Retry button on load failure and clicking Retry reloads data and enables Save', () => {
      apiSpy.products.and.returnValue(throwError(() => new Error('Load failure')));
      apiSpy.suppliers.and.returnValue(throwError(() => new Error('Load failure')));

      const errFixture = TestBed.createComponent(RfqCreateComponent);
      const errComp = errFixture.componentInstance;
      errFixture.detectChanges();

      const alert = errFixture.nativeElement.querySelector('.load-error-alert[role="alert"]');
      expect(alert).not.toBeNull();
      expect(alert.textContent).toContain(enCatalog.rfq.create.initialLoadError);

      const submitBtn = errFixture.nativeElement.querySelector('button[type="submit"]') as HTMLButtonElement;
      expect(submitBtn.disabled).toBeTrue();

      apiSpy.products.and.returnValue(
        of({ items: [{ id: 'prod-1', tenant_name: 'Product 1' } as Product], next_cursor: null }),
      );
      apiSpy.suppliers.and.returnValue(
        of({ items: [{ id: 'sup-1', name: 'Supplier 1', contact_email: 's@test.com' } as Supplier], next_cursor: null }),
      );

      const retryBtn = alert.querySelector('button') as HTMLButtonElement;
      expect(retryBtn).not.toBeNull();
      retryBtn.click();
      errFixture.detectChanges();

      expect(errComp.initialLoadError()).toBeNull();
      expect(errFixture.nativeElement.querySelector('.load-error-alert')).toBeNull();
      expect(errComp.isDataLoaded()).toBeTrue();
    });

    it('edit mode keeps an out-of-list recipient visible and selected with warning marker', () => {
      routeId = 'rfq-edit-extra';
      const detailWithExtra: RfqDetail = {
        rfq: {
          id: 'rfq-edit-extra',
          status: 'draft',
          needed_by_date: '2026-12-01',
          tenant_id: 't-1',
          created_by_membership_id: 'm-1',
          tenant_terms: '',
          idempotency_key: 'idem-1',
          created_at: '2026-10-01T00:00:00Z',
        },
        lines: [{ id: 'l-1', tenant_id: 't-1', rfq_id: 'rfq-edit-extra', workspace_product_id: 'prod-1', quantity: '10', created_at: '' }],
        recipients: [
          {
            id: 'rec-1',
            tenant_id: 't-1',
            rfq_id: 'rfq-edit-extra',
            supplier_id: 'sup-archived',
            supplier_name: 'Archived Supplier',
            supplier_contact_email: null,
            status: 'draft',
            outbound_message_id: null,
            sent_at: null,
            created_at: '',
          },
        ],
      };
      rfqApiSpy.getRfq.and.returnValue(of(detailWithExtra));
      apiSpy.suppliers.and.returnValue(
        of({
          items: [{ id: 'sup-1', name: 'Active Supplier', contact_email: 'sup@test.com' } as Supplier],
          next_cursor: null,
        }),
      );

      const editFixture = TestBed.createComponent(RfqCreateComponent);
      const editComp = editFixture.componentInstance;
      editFixture.detectChanges();

      expect(editComp.form.controls.supplierIds.value).toContain('sup-archived');

      const archivedInSuppliers = editComp.suppliers().find((s) => s.id === 'sup-archived');
      expect(archivedInSuppliers).toBeDefined();
      expect(archivedInSuppliers?.name).toBe('Archived Supplier');

      expect(editComp.selectedSupplierNames()).toContain('Archived Supplier');
    });
  });
  it('keeps create and update keys separate, reuses failures and blocks duplicate saves', () => {
    component.form.patchValue({ lines: [{ workspace_product_id: 'prod-1', quantity: '10' }], supplierIds: ['sup-1'], neededByDate: new Date(2026, 11, 1) });
    const pending = new Subject<RfqCreateResponse>();
    rfqApiSpy.createRfq.and.returnValue(pending);
    component.onSave();
    component.onSave();
    expect(rfqApiSpy.createRfq).toHaveBeenCalledTimes(1);
    const createKey = rfqApiSpy.createRfq.calls.mostRecent().args[1];
    pending.error(new HttpErrorResponse({ status: 0 }));
    rfqApiSpy.createRfq.and.returnValue(of({ rfq: { id: 'created', status: 'draft' } as Rfq, lines: [], recipients: [], rejected_recipients: [] }));
    component.onSave();
    expect(rfqApiSpy.createRfq.calls.mostRecent().args[1]).toBe(createKey);
    rfqApiSpy.updateRfq.and.returnValue(throwError(() => new HttpErrorResponse({ status: 503 })));
    component.onSave();
    const updateKey = rfqApiSpy.updateRfq.calls.mostRecent().args[2];
    expect(updateKey).not.toBe(createKey);
    component.onSave();
    expect(rfqApiSpy.updateRfq.calls.mostRecent().args[2]).toBe(updateKey);
  });

  for (const status of [0, 503]) {
    it(`reuses the create-form send key after ${status}, then rotates after success`, () => {
      component.rfqId.set('rfq-1');
      component.form.patchValue({ lines: [{ workspace_product_id: 'prod-1', quantity: '10' }], supplierIds: ['sup-1'], neededByDate: new Date(2026, 11, 1) });
      component.form.markAsPristine();
      rfqApiSpy.sendRfq.and.returnValue(throwError(() => new HttpErrorResponse({ status })));
      component.onSend();
      const key = rfqApiSpy.sendRfq.calls.mostRecent().args[1];
      rfqApiSpy.sendRfq.and.returnValue(of({ rfq: { id: 'rfq-1', status: 'sent' } as Rfq, recipients: [] }));
      component.onSend();
      expect(rfqApiSpy.sendRfq.calls.mostRecent().args[1]).toBe(key);
      component.onSend();
      expect(rfqApiSpy.sendRfq.calls.mostRecent().args[1]).not.toBe(key);
    });
  }

  // PPS-209: a standalone split is an estimate; the way to act on it is a fresh RFQ.
  describe('from a standalone basket split', () => {
    const splitJob = {
      id: 'job-1',
      supplier_ids: ['sup-1', 'sup-9'],
      items: [{ workspace_product_id: 'prod-1', quantity: '100.000000' }],
      status: 'completed',
      pack_snapshot: { 'prod-1': { base_quantity: '10', base_unit: 'kilogram' } },
    };

    function openFromSplit(): void {
      fixture.destroy();
      fromSplitId = 'job-1';
      fixture = TestBed.createComponent(RfqCreateComponent);
      component = fixture.componentInstance;
      fixture.detectChanges();
    }

    it('prefills the lines in packs and the suppliers that can receive an RFQ', () => {
      apiSpy.getBasketSplitJob.and.returnValue(of(splitJob as unknown as import('../../../core/api/models').BasketSplitJob));
      openFromSplit();

      expect(apiSpy.getBasketSplitJob).toHaveBeenCalledWith('job-1');
      expect(component.linesFormArray.getRawValue()).toEqual([
        { workspace_product_id: 'prod-1', quantity: '10' }, // 100 kg in 10 kg packs
      ]);
      // sup-9 is not an active supplier with an email, so only sup-1 is selected.
      expect(component.form.controls.supplierIds.value).toEqual(['sup-1']);
      expect(component.form.controls.neededByDate.value).toBeNull();
    });

    // Review: a supplier the buyer excluded from the split must not be asked for a quote.
    it('does not preselect a supplier that was excluded from the split', () => {
      apiSpy.suppliers.and.returnValue(
        of({
          items: [
            { id: 'sup-1', name: 'Supplier 1', contact_email: 'a@test.com' } as Supplier,
            { id: 'sup-2', name: 'Supplier 2', contact_email: 'b@test.com' } as Supplier,
          ],
          next_cursor: null,
        }),
      );
      apiSpy.getBasketSplitJob.and.returnValue(
        of({
          ...splitJob,
          supplier_ids: ['sup-1', 'sup-2'],
          request_settings: { risk_tolerance: 'low', urgency: 'normal', excluded_supplier_ids: ['sup-2'], weights: {} },
        } as unknown as import('../../../core/api/models').BasketSplitJob),
      );
      openFromSplit();

      expect(component.form.controls.supplierIds.value).toEqual(['sup-1']);
    });

    // Review: an unknown pack size must not turn base units into a pack count.
    it('leaves the quantity empty when the pack size of a product is unknown', () => {
      apiSpy.getBasketSplitJob.and.returnValue(
        of({
          ...splitJob,
          items: [{ workspace_product_id: 'prod-gone', quantity: '100.000000' }],
          pack_snapshot: null,
        } as unknown as import('../../../core/api/models').BasketSplitJob),
      );
      openFromSplit();

      const [line] = component.linesFormArray.getRawValue();
      expect(line.quantity).toBe('');
    });

    // Review: a product that is no longer active shows its problem straight away.
    it('marks a line whose product is no longer active', () => {
      apiSpy.getBasketSplitJob.and.returnValue(
        of({
          ...splitJob,
          items: [{ workspace_product_id: 'prod-gone', quantity: '5.000000' }],
          pack_snapshot: { 'prod-gone': { base_quantity: '1', base_unit: 'each' } },
        } as unknown as import('../../../core/api/models').BasketSplitJob),
      );
      openFromSplit();

      expect(component.linesFormArray.at(0).get('workspace_product_id')?.touched).toBeTrue();
    });

    it('opens an empty form and says so when the split cannot be loaded', () => {
      apiSpy.getBasketSplitJob.and.returnValue(throwError(() => new Error('gone')));
      openFromSplit();

      expect(component.errorMessage()).toBeTruthy();
      expect(component.linesFormArray.length).toBe(1);
      expect(component.form.controls.supplierIds.value).toEqual([]);
    });
  });
});
