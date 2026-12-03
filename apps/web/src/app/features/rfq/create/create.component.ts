import { Component, OnInit, inject, signal, ChangeDetectionStrategy, ElementRef, viewChildren } from '@angular/core';

import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { ReactiveFormsModule, FormBuilder, Validators, FormArray, AbstractControl, ValidationErrors, ValidatorFn } from '@angular/forms';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatAutocompleteModule } from '@angular/material/autocomplete';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatDatepickerModule } from '@angular/material/datepicker';
import { DateAdapter } from '@angular/material/core';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { EMPTY, Observable, expand, forkJoin, map, reduce, finalize } from 'rxjs';
import { HttpErrorResponse } from '@angular/common/http';

import { RfqActionKeys, Rfq, RfqApi, RfqDetail } from '../rfq-api';
import { ApiService } from '../../../core/api/api.service';
import { Product, Supplier } from '../../../core/api/models';
import { parseIsoDateLocal, toIsoDateOrNull } from '../../../core/format/iso-date';
import { AppDateAdapter, provideAppDateAdapter } from '../../../core/i18n/date-adapter';
import { FormatService } from '../../../core/format/format.service';
import { trimDecimal } from '../../../core/format/trim-decimal';
import { normaliseSearchText } from '../../../core/format/search-normalise';
import { REPLY_CAPTURE_OFF_WARNING, RfqReplyCapture } from '../reply-capture';
import { CatalogueConfirmDialogComponent } from '../../catalogue/confirm-dialog/confirm-dialog.component';

@Component({
  providers: [provideAppDateAdapter()],
  selector: 'app-rfq-create',
  standalone: true,
  imports: [
    RouterModule,
    ReactiveFormsModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    MatAutocompleteModule,
    MatButtonModule,
    MatIconModule,
    MatDatepickerModule,
    MatProgressSpinnerModule,
    MatDialogModule,
    TranslatePipe,
],
  templateUrl: './create.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './create.component.scss',
})
export class RfqCreateComponent implements OnInit {
  private readonly actionKeys = new RfqActionKeys();
  private readonly fb = inject(FormBuilder);
  private readonly rfqApi = inject(RfqApi);
  private readonly apiService = inject(ApiService);
  private readonly translate = inject(TranslateService);
  private readonly snackBar = inject(MatSnackBar);
  private readonly dialog = inject(MatDialog);
  private readonly replyCapture = inject(RfqReplyCapture);
  // Set while the email-settings check runs, so a second click can't open a second send dialog.
  private openingSendConfirm = false;
  private readonly formatService = inject(FormatService);
  private readonly elementRef = inject(ElementRef);
  private readonly dateAdapter = inject<DateAdapter<Date>>(DateAdapter, { optional: true });
  private readonly route = inject(ActivatedRoute, { optional: true });
  private readonly router = inject(Router, { optional: true });

  readonly quantityInputs = viewChildren<ElementRef<HTMLInputElement>>('quantityInput');
  readonly productInputs = viewChildren<ElementRef<HTMLInputElement>>('productInput');

  readonly minDate = (() => {
    const d = new Date();
    d.setHours(0, 0, 0, 0);
    return d;
  })();

  get dateFormatHint(): string {
    const isDayFirst = (this.dateAdapter as unknown as AppDateAdapter)?.isDayFirst
      ? (this.dateAdapter as unknown as AppDateAdapter).isDayFirst()
      : true;
    return isDayFirst
      ? this.translate.instant('rfq.create.dateFormatDayFirst')
      : this.translate.instant('rfq.create.dateFormatMonthFirst');
  }

  readonly products = signal<Product[]>([]);
  readonly suppliers = signal<Supplier[]>([]);

  private readonly pastDateValidator: ValidatorFn = (control: AbstractControl): ValidationErrors | null => {
    const val = control.value;
    if (!val) return null;
    const d = typeof val === 'string' ? parseIsoDateLocal(val) : val;
    if (!d || isNaN(d.getTime())) return null;
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const target = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    return target.getTime() < today.getTime() ? { pastDate: true } : null;
  };

  private readonly productValidator = (control: AbstractControl): ValidationErrors | null => {
    const value = control.value;
    if (!value || typeof value !== 'string' || value.trim() === '') {
      return { required: true };
    }
    const products = this.products();
    if (products.length > 0 && !products.some((p) => p.id === value)) {
      return { required: true, invalidProduct: true };
    }
    return null;
  };

  private readonly duplicateProductsValidator: ValidatorFn = (control: AbstractControl): ValidationErrors | null => {
    const formArray = control as FormArray;
    if (!formArray || !formArray.controls) return null;

    const seen = new Map<string, number>();
    let hasDuplicate = false;

    formArray.controls.forEach((group, idx) => {
      const prodControl = group.get('workspace_product_id');
      const prodId = prodControl?.value;
      if (prodId && typeof prodId === 'string' && prodId.trim() !== '') {
        if (seen.has(prodId)) {
          const firstLine = seen.get(prodId)!;
          const currentErrors = prodControl?.errors || {};
          prodControl?.setErrors({ ...currentErrors, duplicateProduct: { line: firstLine } });
          hasDuplicate = true;
        } else {
          seen.set(prodId, idx + 1);
          if (prodControl?.hasError('duplicateProduct')) {
            const rest = { ...(prodControl.errors || {}) };
            delete rest['duplicateProduct'];
            prodControl.setErrors(Object.keys(rest).length ? rest : null);
          }
        }
      } else {
        if (prodControl?.hasError('duplicateProduct')) {
          const rest = { ...(prodControl.errors || {}) };
          delete rest['duplicateProduct'];
          prodControl.setErrors(Object.keys(rest).length ? rest : null);
        }
      }
    });

    return hasDuplicate ? { duplicateProducts: true } : null;
  };

  readonly form = this.fb.nonNullable.group({
    lines: this.fb.array(
      [
        this.fb.nonNullable.group({
          workspace_product_id: ['', [Validators.required, this.productValidator]],
          quantity: ['', [Validators.required, Validators.min(0.01)]],
        }),
      ],
      [Validators.required, this.duplicateProductsValidator],
    ),
    supplierIds: [[] as string[], Validators.required],
    neededByDate: this.fb.control<Date | null>(null, [Validators.required, this.pastDateValidator]),
    tenantTerms: ['', Validators.maxLength(4000)],
  });

  readonly isEditMode = signal(false);
  readonly isDuplicated = signal(false);
  readonly isLoadingRfq = signal(false);
  readonly isNotDraft = signal(false);
  readonly isSaving = signal(false);
  readonly isSending = signal(false);
  readonly rfqId = signal<string | null>(null);
  readonly rfqStatus = signal<Rfq['status'] | null>(null);
  readonly rejectedSuppliers = signal<{ supplier_id: string; reason: string }[]>([]);
  readonly allLoadedSuppliers = signal<Supplier[]>([]);
  readonly excludedSupplierCount = signal<number>(0);
  readonly isDataLoaded = signal(false);
  readonly initialLoadError = signal<string | null>(null);
  readonly errorMessage = signal<string | null>(null);

  productLabel(prod: Product): string {
    return prod.variant ? `${prod.tenant_name} (${prod.variant})` : prod.tenant_name;
  }

  readonly displayProduct = (value: string): string => {
    if (!value) return '';
    const prod = this.products().find((p) => p.id === value);
    return prod ? this.productLabel(prod) : '';
  };

  getFilteredProducts(value: string | null | undefined): Product[] {
    const prods = this.products();
    if (!value) return prods;
    if (prods.some((p) => p.id === value)) {
      return prods;
    }
    const q = normaliseSearchText(value);
    if (!q) return prods;
    return prods.filter((p) => {
      const name = normaliseSearchText(p.tenant_name);
      const variant = p.variant ? normaliseSearchText(p.variant) : '';
      return name.includes(q) || variant.includes(q);
    });
  }

  onProductSelected(index: number): void {
    const qtyControl = this.linesFormArray.at(index)?.get('quantity');
    setTimeout(() => {
      const inputs = this.quantityInputs();
      const target = inputs[index]?.nativeElement;
      if (target) {
        target.focus();
      }
      qtyControl?.markAsUntouched();
    }, 0);
  }

  isProductSelectedOnOtherLine(productId: string, currentIndex: number): boolean {
    if (!productId) return false;
    return this.linesFormArray.controls.some((group, i) => {
      return i < currentIndex && group.get('workspace_product_id')?.value === productId;
    });
  }

  selectedSupplierNames(): string {
    const selectedIds = this.form.getRawValue().supplierIds;
    if (!selectedIds || selectedIds.length === 0) return '';
    const map = new Map(this.suppliers().map((s) => [s.id, s.name]));
    return selectedIds
      .map((id) => map.get(id))
      .filter((name): name is string => !!name)
      .join(', ');
  }

  private revalidateLines(): void {
    this.linesFormArray.controls.forEach((c) => {
      c.get('workspace_product_id')?.updateValueAndValidity();
    });
  }

  ngOnInit(): void {
    this.loadInitialData();
  }

  retryInitialLoad(): void {
    this.loadInitialData();
  }

  loadInitialData(): void {
    this.initialLoadError.set(null);
    this.isDataLoaded.set(false);

    const routeId = this.route?.snapshot?.paramMap?.get('id') ?? null;
    if (routeId) {
      this.isEditMode.set(true);
      this.rfqId.set(routeId);
      this.loadEditModeData(routeId);
      return;
    }

    const fromSplitId = this.route?.snapshot?.queryParamMap?.get('from_split') ?? null;
    if (fromSplitId) {
      this.loadSplitData(fromSplitId);
      return;
    }

    const fromId = this.route?.snapshot?.queryParamMap?.get('from') ?? null;
    if (fromId) {
      this.loadDuplicateData(fromId);
      return;
    }

    this.loadCreateModeData();
  }

  private loadCreateModeData(): void {
    forkJoin({
      products: this.loadAllActiveProducts(),
      suppliers: this.loadAllActiveSuppliers(),
    }).subscribe({
      next: ({ products, suppliers }) => {
        this.products.set(products);
        this.revalidateLines();
        this.allLoadedSuppliers.set(suppliers);
        this.excludedSupplierCount.set(suppliers.filter((s) => !s.contact_email).length);
        this.suppliers.set(suppliers.filter((s) => !!s.contact_email));
        this.isDataLoaded.set(true);
        this.initialLoadError.set(null);
      },
      error: () => {
        this.isDataLoaded.set(false);
        this.initialLoadError.set(this.translate.instant('rfq.create.initialLoadError'));
      },
    });
  }

  private loadAllActiveSuppliers(): Observable<Supplier[]> {
    return this.apiService.suppliers({ limit: 100, status: 'active' }).pipe(
      expand((res) =>
        res.next_cursor
          ? this.apiService.suppliers({ limit: 100, status: 'active', cursor: res.next_cursor })
          : EMPTY,
      ),
      reduce((acc, res) => acc.concat(res.items), [] as Supplier[]),
    );
  }

  private loadAllActiveProducts(): Observable<Product[]> {
    return this.apiService.products({ limit: 100, status: 'active' }).pipe(
      expand((res) =>
        res.next_cursor
          ? this.apiService.products({ limit: 100, status: 'active', cursor: res.next_cursor })
          : EMPTY,
      ),
      reduce((acc, res) => acc.concat(res.items), [] as Product[]),
    );
  }

  /**
   * Starts an RFQ from a basket split: the split's suppliers and quantities, so fresh quotes can
   * confirm what the split only estimated. The needed-by date and terms are left for the buyer.
   */
  private loadSplitData(jobId: string): void {
    this.isLoadingRfq.set(true);
    this.errorMessage.set(null);
    this.initialLoadError.set(null);

    forkJoin({
      products: this.loadAllActiveProducts(),
      suppliers: this.loadAllActiveSuppliers(),
      job: this.apiService.getBasketSplitJob(jobId),
    }).subscribe({
      next: ({ products, suppliers, job }) => {
        this.products.set(products);
        this.allLoadedSuppliers.set(suppliers);
        this.excludedSupplierCount.set(suppliers.filter((s) => !s.contact_email).length);
        const withEmail = suppliers.filter((s) => !!s.contact_email);
        this.suppliers.set(withEmail);

        this.linesFormArray.clear();
        for (const item of job.items) {
          const product = products.find((p) => p.id === item.workspace_product_id);
          const saved = parseFloat(job.pack_snapshot?.[item.workspace_product_id]?.base_quantity ?? '');
          // The pack saved on the job, else the product's (a product without pack data is sold
          // loose); with neither, the pack is unknown and the buyer enters the quantity.
          const packBase =
            saved > 0 ? saved : product ? parseFloat(product.pack?.base_quantity ?? '') || 1 : null;
          const packs = packBase ? Math.round((parseFloat(item.quantity) / packBase) * 1e6) / 1e6 : null;
          const lineGroup = this.fb.nonNullable.group({
            workspace_product_id: [item.workspace_product_id, [Validators.required, this.productValidator]],
            quantity: [packs === null ? '' : String(packs), [Validators.required, Validators.min(0.01)]],
          });
          if (!product) lineGroup.get('workspace_product_id')?.markAsTouched();
          this.linesFormArray.push(lineGroup);
        }
        if (this.linesFormArray.length === 0) this.addLine();

        const sendable = new Set(withEmail.map((s) => s.id));
        // Suppliers the buyer excluded from the split are not asked for a quote.
        const excluded = new Set(job.request_settings?.excluded_supplier_ids ?? []);
        this.form.patchValue({
          supplierIds: job.supplier_ids.filter((id) => sendable.has(id) && !excluded.has(id)),
        });
        this.isDataLoaded.set(true);
        this.isLoadingRfq.set(false);
      },
      error: () => {
        // The split is only a starting point: an empty RFQ form is still useful.
        this.isLoadingRfq.set(false);
        this.errorMessage.set(this.translate.instant('rfq.create.splitLoadError'));
        this.loadCreateModeData();
      },
    });
  }

  private loadDuplicateData(fromId: string): void {
    this.isLoadingRfq.set(true);
    this.errorMessage.set(null);
    this.initialLoadError.set(null);

    forkJoin({
      products: this.loadAllActiveProducts(),
      suppliers: this.loadAllActiveSuppliers(),
      detail: this.rfqApi.getRfq(fromId),
    }).subscribe({
      next: ({ products, suppliers, detail }) => {
        this.products.set(products);
        this.allLoadedSuppliers.set(suppliers);
        this.excludedSupplierCount.set(suppliers.filter((s) => !s.contact_email).length);
        this.applyDuplicateDetail(detail, suppliers);
        this.isDataLoaded.set(true);
        this.isLoadingRfq.set(false);
      },
      error: (err: unknown) => {
        this.isLoadingRfq.set(false);
        this.isDataLoaded.set(false);
        this.initialLoadError.set(this.translate.instant('rfq.create.initialLoadError'));
        this.errorMessage.set(
          err instanceof HttpErrorResponse && err.status === 403
            ? this.translate.instant('rfq.creatorOnly')
            : this.getErrorMessage(err, 'rfq.create.saveError'),
        );
      },
    });
  }

  private applyDuplicateDetail(detail: RfqDetail, allActiveSuppliers: Supplier[]): void {
    this.isDuplicated.set(true);
    this.isEditMode.set(false);
    this.rfqId.set(null);
    this.rfqStatus.set(null);
    this.isNotDraft.set(false);

    this.linesFormArray.clear();
    const linesToLoad =
      detail.lines.length > 0
        ? detail.lines
        : [{ workspace_product_id: '', quantity: '' }];
    for (const line of linesToLoad) {
      const lineGroup = this.fb.nonNullable.group({
        workspace_product_id: [line.workspace_product_id, [Validators.required, this.productValidator]],
        quantity: [trimDecimal(String(line.quantity)), [Validators.required, Validators.min(0.01)]],
      });
      if (line.workspace_product_id && !this.products().some((p) => p.id === line.workspace_product_id)) {
        lineGroup.get('workspace_product_id')?.markAsTouched();
      }
      this.linesFormArray.push(lineGroup);
    }

    const validSuppliers = allActiveSuppliers.filter((s) => !!s.contact_email);
    this.suppliers.set(validSuppliers);

    const activeSupplierIds = new Set(validSuppliers.map((s) => s.id));
    const prefilledSuppliers = detail.recipients
      .map((r) => r.supplier_id)
      .filter((id) => activeSupplierIds.has(id));

    this.form.patchValue({
      supplierIds: prefilledSuppliers,
      neededByDate: null,
      tenantTerms: detail.rfq.tenant_terms ?? '',
    });
  }

  private loadEditModeData(rfqId: string): void {
    this.isLoadingRfq.set(true);
    this.errorMessage.set(null);
    this.initialLoadError.set(null);

    forkJoin({
      products: this.loadAllActiveProducts(),
      suppliers: this.loadAllActiveSuppliers(),
      detail: this.rfqApi.getRfq(rfqId),
    }).subscribe({
      next: ({ products, suppliers, detail }) => {
        this.products.set(products);
        this.allLoadedSuppliers.set(suppliers);
        this.excludedSupplierCount.set(suppliers.filter((s) => !s.contact_email).length);
        this.applyRfqDetail(detail, suppliers);
        this.isDataLoaded.set(true);
        this.isLoadingRfq.set(false);
      },
      error: (err: unknown) => {
        this.isLoadingRfq.set(false);
        this.isDataLoaded.set(false);
        this.initialLoadError.set(this.translate.instant('rfq.create.initialLoadError'));
        this.errorMessage.set(
          err instanceof HttpErrorResponse && err.status === 403
            ? this.translate.instant('rfq.creatorOnly')
            : this.getErrorMessage(err, 'rfq.create.saveError'),
        );
      },
    });
  }

  private applyRfqDetail(detail: RfqDetail, allActiveSuppliers: Supplier[]): void {
    this.rfqId.set(detail.rfq.id);
    this.rfqStatus.set(detail.rfq.status);

    if (detail.rfq.status !== 'draft') {
      this.isNotDraft.set(true);
      return;
    }

    this.isNotDraft.set(false);
    this.linesFormArray.clear();
    const linesToLoad =
      detail.lines.length > 0
        ? detail.lines
        : [{ workspace_product_id: '', quantity: '' }];
    for (const line of linesToLoad) {
      const lineGroup = this.fb.nonNullable.group({
        workspace_product_id: [line.workspace_product_id, [Validators.required, this.productValidator]],
        // numeric(18,6) comes back as '120.000000'; the narrow field would show only its tail.
        quantity: [trimDecimal(String(line.quantity)), [Validators.required, Validators.min(0.01)]],
      });
      if (line.workspace_product_id && !this.products().some((p) => p.id === line.workspace_product_id)) {
        lineGroup.get('workspace_product_id')?.markAsTouched();
      }
      this.linesFormArray.push(lineGroup);
    }

    const validSuppliers = allActiveSuppliers.filter((s) => !!s.contact_email);
    const validSupplierIds = new Set(validSuppliers.map((s) => s.id));
    const extraSuppliers: Supplier[] = [];

    for (const recipient of detail.recipients) {
      if (!validSupplierIds.has(recipient.supplier_id)) {
        const existingInActive = allActiveSuppliers.find((s) => s.id === recipient.supplier_id);
        if (existingInActive) {
          extraSuppliers.push(existingInActive);
        } else {
          extraSuppliers.push({
            id: recipient.supplier_id,
            name: recipient.supplier_name || recipient.supplier_id,
            contact_email: recipient.supplier_contact_email ?? null,
            status: 'archived',
            created_at: recipient.created_at || '',
          });
        }
        validSupplierIds.add(recipient.supplier_id);
      }
    }

    this.suppliers.set([...validSuppliers, ...extraSuppliers]);

    this.form.patchValue({
      supplierIds: detail.recipients.map((r) => r.supplier_id),
      neededByDate: parseIsoDateLocal(detail.rfq.needed_by_date),
      tenantTerms: detail.rfq.tenant_terms ?? '',
    });
  }

  get linesFormArray(): FormArray {
    return this.form.get('lines') as FormArray;
  }

  addLine(): void {
    this.linesFormArray.push(
      this.fb.nonNullable.group({
        workspace_product_id: ['', [Validators.required, this.productValidator]],
        quantity: ['', [Validators.required, Validators.min(0.01)]],
      }),
    );
    const newIndex = this.linesFormArray.length - 1;
    setTimeout(() => {
      const inputs = this.productInputs();
      const target = inputs[newIndex]?.nativeElement;
      if (target) {
        target.focus();
      }
    }, 0);
  }

  removeLine(index: number): void {
    if (this.linesFormArray.length > 1) {
      this.linesFormArray.removeAt(index);
      this.linesFormArray.updateValueAndValidity();
    }
  }

  private buildSavePayload() {
    const val = this.form.getRawValue();
    return {
      lines: val.lines.map((line) => ({
        workspace_product_id: line.workspace_product_id,
        quantity: String(line.quantity),
      })),
      recipient_supplier_ids: val.supplierIds,
      needed_by_date: toIsoDateOrNull(val.neededByDate)!,
      tenant_terms: val.tenantTerms || undefined,
    };
  }

  onSave(): void {
    if (this.isSaving() || this.isSending()) return;
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      this.focusFirstInvalidControl();
      return;
    }

    this.isSaving.set(true);
    this.form.disable({ emitEvent: false });
    this.errorMessage.set(null);
    this.rejectedSuppliers.set([]);

    const payload = this.buildSavePayload();
    const existingId = this.rfqId();
    const action = existingId ? `update:${existingId}` : 'create:new';
    const key = this.actionKeys.get(action, JSON.stringify(payload));
    const request$ = existingId
      ? this.rfqApi.updateRfq(existingId, payload, key)
      : this.rfqApi.createRfq(payload, key);

    request$.subscribe({
      next: (res) => {
        this.actionKeys.clear(action);
        const wasCreate = existingId === null;
        this.form.markAsPristine();
        this.rfqId.set(res.rfq.id);
        this.rfqStatus.set(res.rfq.status);
        this.rejectedSuppliers.set(res.rejected_recipients ?? []);
        this.isSaving.set(false);
        this.form.enable({ emitEvent: false });
        this.isEditMode.set(true);
        this.snackBar.open(
          this.translate.instant('rfq.create.draftSaved'),
          this.translate.instant('rfq.history.dismiss'),
          { duration: 4000 },
        );
        if (wasCreate && this.router) {
          void this.router
            .navigate(['/rfq', res.rfq.id, 'edit'], { replaceUrl: true })
            ?.catch(() => undefined);
        }
      },
      error: (err: unknown) => {
        this.actionKeys.onError(action, err);
        this.isSaving.set(false);
        this.form.enable({ emitEvent: false });
        if (err instanceof HttpErrorResponse && err.status === 403) {
          this.errorMessage.set(this.translate.instant('rfq.creatorOnly'));
          return;
        }
        this.errorMessage.set(this.getErrorMessage(err, 'rfq.create.saveError'));
      },
    });
  }

  private getConfirmSendMessageKey(count: number): string {
    const locale = this.translate.getCurrentLang() || this.translate.getFallbackLang() || 'en';
    const category = new Intl.PluralRules(locale).select(count);
    const specificKey = `rfq.create.confirmSendMessage.${category}`;
    return this.translate.instant(specificKey) !== specificKey
      ? specificKey
      : 'rfq.create.confirmSendMessage.other';
  }

  onSend(): void {
    if (this.isSaving() || this.isSending()) return;
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      this.focusFirstInvalidControl();
      return;
    }

    const id = this.rfqId();
    if (!id) return;

    const val = this.form.getRawValue();
    const supplierNames = this.selectedSupplierNames();
    const formattedDate = this.formatService.formatDate(val.neededByDate);
    const itemCount = this.linesFormArray.length;

    if (this.openingSendConfirm) return;
    this.openingSendConfirm = true;
    this.replyCapture
      .isOff()
      .pipe(finalize(() => (this.openingSendConfirm = false)))
      .subscribe((replyCaptureOff) => {
        const dialogRef = this.dialog.open(CatalogueConfirmDialogComponent, {
          width: '440px',
          data: {
            titleKey: 'rfq.history.confirmSendTitle',
            messageKey: this.getConfirmSendMessageKey(itemCount),
            messageParams: {
              suppliers: supplierNames,
              itemCount,
              count: itemCount,
              date: formattedDate,
            },
            suppliers: supplierNames,
            date: formattedDate,
            itemCount,
            confirmKey: 'rfq.history.confirmSendButton',
            cancelKey: 'rfq.history.cancelSendButton',
            isDestructive: false,
            warningKey: replyCaptureOff ? REPLY_CAPTURE_OFF_WARNING : undefined,
          },
        });

        dialogRef.afterClosed().subscribe((confirmed) => {
          if (!confirmed || this.isSaving() || this.isSending()) return;

          if (this.form.dirty) {
            this.saveDraftAndSend(id);
          } else {
            this.executeSend(id);
          }
        });
      });
  }

  private saveDraftAndSend(id: string): void {
    if (this.isSaving() || this.isSending()) return;
    const action = `update:${id}`;
    this.isSaving.set(true);
    this.form.disable({ emitEvent: false });
    this.errorMessage.set(null);
    this.rejectedSuppliers.set([]);

    const payload = this.buildSavePayload();
    this.rfqApi.updateRfq(id, payload, this.actionKeys.get(action, JSON.stringify(payload))).subscribe({
      next: (res) => {
        this.actionKeys.clear(action);
        this.isSaving.set(false);
        this.form.markAsPristine();
        this.rfqStatus.set(res.rfq.status);
        this.rejectedSuppliers.set(res.rejected_recipients ?? []);
        this.executeSend(id);
      },
      error: (err: unknown) => {
        this.actionKeys.onError(action, err);
        this.isSaving.set(false);
        this.form.enable({ emitEvent: false });
        if (err instanceof HttpErrorResponse && err.status === 403) {
          this.errorMessage.set(this.translate.instant('rfq.creatorOnly'));
          return;
        }
        this.errorMessage.set(this.getErrorMessage(err, 'rfq.create.saveError'));
      },
    });
  }

  private executeSend(id: string): void {
    if (this.isSaving() || this.isSending()) return;
    const action = `send:${id}`;
    this.isSending.set(true);
    this.form.disable({ emitEvent: false });
    this.errorMessage.set(null);
    this.rfqApi.sendRfq(id, this.actionKeys.get(action)).subscribe({
      next: (res) => {
        this.actionKeys.clear(action);
        this.form.markAsPristine();
        this.rfqStatus.set(res.rfq.status);
        this.isSending.set(false);
        this.form.enable({ emitEvent: false });
        const total = res.recipients.length;
        const sent = res.recipients.filter((recipient) => recipient.status === 'sent').length;
        const key =
          sent === total && total > 0
            ? 'rfq.create.sentSuccess'
            : sent > 0
              ? 'rfq.create.sentPartial'
              : 'rfq.create.sentNone';
        const params =
          sent === total && total > 0
            ? { count: sent }
            : { sent, total, failed: total - sent };
        this.snackBar.open(
          this.translate.instant(key, params),
          this.translate.instant('rfq.history.dismiss'),
          { duration: 5000 },
        );
        if (sent === total && total > 0 && this.router) {
          void this.router.navigate(['/rfq/history'])?.catch(() => undefined);
        }
      },
      error: (err: unknown) => {
        this.actionKeys.onError(action, err);
        this.isSending.set(false);
        this.form.enable({ emitEvent: false });
        if (err instanceof HttpErrorResponse && err.status === 403) {
          this.errorMessage.set(this.translate.instant('rfq.creatorOnly'));
          return;
        }
        this.errorMessage.set(this.getErrorMessage(err, 'rfq.create.sendError'));
      },
    });
  }

  canDeactivate(): Observable<boolean> | boolean {
    if (!this.form.dirty || this.isSaving() || this.isSending()) {
      return true;
    }
    const dialogRef = this.dialog.open(CatalogueConfirmDialogComponent, {
      width: '440px',
      data: {
        titleKey: 'rfq.create.discardChangesTitle',
        messageKey: 'rfq.create.discardChangesMessage',
        confirmKey: 'rfq.create.discardChangesConfirm',
        cancelKey: 'rfq.create.discardChangesCancel',
        isDestructive: true,
      },
    });
    return dialogRef.afterClosed().pipe(map((res) => !!res));
  }

  private focusFirstInvalidControl(): void {
    setTimeout(() => {
      const el = this.elementRef.nativeElement.querySelector(
        'mat-form-field.ng-invalid, mat-form-field .ng-invalid',
      ) as HTMLElement | null;
      if (!el) return;

      const control = el.matches('input, textarea, mat-select')
        ? el
        : el.querySelector<HTMLElement>('input, textarea, mat-select');
      control?.focus();
    }, 0);
  }

  private getErrorMessage(err: unknown, fallbackKey: string): string {
    const fallback = this.translate.instant(fallbackKey);
    if (!(err instanceof HttpErrorResponse) || err.status >= 500) return fallback;

    const envelope = err.error as {
      code?: unknown;
      message?: unknown;
      reason?: string;
      details?: { loc?: unknown; reason?: string } | { loc?: unknown; reason?: string }[];
    } | null;

    const errReason =
      (envelope as { reason?: string })?.reason ??
      (Array.isArray(envelope?.details) ? undefined : (envelope?.details as { reason?: string })?.reason);

    if (errReason === 'needed_by_in_past') {
      return this.translate.instant('rfq.create.neededByPastError');
    }
    if (errReason === 'duplicate_product') {
      return this.translate.instant('rfq.create.productDuplicate');
    }

    if (envelope?.code === 'validation.invalid_request') {
      const detailsList = Array.isArray(envelope.details) ? envelope.details : [];
      const fieldKeys: Record<string, string> = {
        lines: 'rfq.create.itemsLabel',
        recipient_supplier_ids: 'rfq.create.suppliersLabel',
        needed_by_date: 'rfq.create.neededByDateLabel',
        tenant_terms: 'rfq.create.tenantTermsLabel',
      };
      const labels = [
        ...new Set(
          detailsList
            .map((detail) => (Array.isArray(detail?.loc) ? detail.loc.at(-1) : undefined))
            .filter((field): field is string => typeof field === 'string' && field in fieldKeys),
        ),
      ].map((field) => this.translate.instant(fieldKeys[field]));
      return labels.length
        ? `${this.translate.instant('rfq.create.validationError')} ${labels.join(', ')}`
        : this.translate.instant('rfq.create.validationError');
    }
    const errorKeys: Record<string, string> = {
      'auth.permission_denied': 'rfq.create.errors.permissionDenied',
      'auth.unauthenticated': 'rfq.create.errors.unauthenticated',
      not_found: 'rfq.create.errors.notFound',
      conflict: 'rfq.create.errors.conflict',
      'validation.invalid_value': 'rfq.create.errors.invalidValue',
      service_unavailable: 'rfq.create.errors.serviceUnavailable',
    };
    const key = typeof envelope?.code === 'string' ? errorKeys[envelope.code] : undefined;
    return key ? this.translate.instant(key) : fallback;
  }

  getSupplierName(supplierId: string): string {
    const inAll = this.allLoadedSuppliers().find((s) => s.id === supplierId);
    if (inAll) return inAll.name;
    const inSuppliers = this.suppliers().find((s) => s.id === supplierId);
    if (inSuppliers) return inSuppliers.name;
    return supplierId;
  }

  getRejectedReasonText(reason: string): string {
    const reasonKeys: Record<string, string> = {
      missing_contact_email: 'rfq.create.rejectedReasons.missing_contact_email',
      not_found: 'rfq.create.rejectedReasons.not_found',
    };
    const key = reasonKeys[reason] ?? 'rfq.create.rejectedReasons.generic';
    return this.translate.instant(key);
  }

  rejectedSupplierLabel(rej: { supplier_id: string; reason: string }): string {
    const name = this.getSupplierName(rej.supplier_id);
    const reasonText = this.getRejectedReasonText(rej.reason);
    return `${name} — ${reasonText}`;
  }
}
