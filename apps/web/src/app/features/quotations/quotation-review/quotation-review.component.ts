import { HttpErrorResponse } from '@angular/common/http';
import { Component, ElementRef, Injector, afterNextRender, viewChild, DestroyRef, HostListener, OnDestroy, OnInit, computed, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Observable, Subject, Subscription, map, of, switchMap, take, takeUntil, timer } from 'rxjs';
import { DomSanitizer, type SafeResourceUrl } from '@angular/platform-browser';
import { FormsModule, ReactiveFormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatChipsModule } from '@angular/material/chips';
import { MatDatepickerModule } from '@angular/material/datepicker';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { MatDividerModule } from '@angular/material/divider';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTableModule } from '@angular/material/table';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { ApiService } from '../../../core/api/api.service';
import { toIsoDate as formatIsoDate } from '../../../core/format/iso-date';
import type {
  AuditTrailEntry,
  ApiError,
  FieldCorrection,
  FieldExtraction,
  Money,
  NewQuotationLine,
  QuotationDetail,
  QuotationRfqLink,
  QuotationReviewPatch,
  Supplier,
} from '../../../core/api/models';
import { SessionService } from '../../../core/auth/session.service';
import { FormatDatePipe } from '../../../core/format/date.pipe';
import { FormatMoneyPipe } from '../../../core/format/money.pipe';
import { CurrencySymbolPipe } from '../../../core/format/currency-symbol.pipe';
import { FormatExtractionPipe } from '../../../core/format/extraction-value.pipe';
import { parseMoneyInput } from '../../../core/format/money-input';
import { QuotationReviewBannersComponent } from './quotation-review-banners.component';
import { QuotationDocPreviewComponent, isDocumentPreviewable } from './quotation-doc-preview.component';
import { QuotationLinesComponent } from './quotation-lines.component';
import { QuotationAuditTrailComponent } from './quotation-audit-trail.component';
import { QuotationRfqLinkComponent } from './quotation-rfq-link.component';
import { sameReviewedValue } from './reviewed-value';
import { provideAppDateAdapter } from '../../../core/i18n/date-adapter';
import { CatalogueConfirmDialogComponent } from '../../catalogue/confirm-dialog/confirm-dialog.component';
import type { CanComponentDeactivate } from './quotation-review.guard';

const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
function isUuid(val: unknown): val is string {
  return typeof val === 'string' && UUID_REGEX.test(val.trim());
}

interface FlaggedField {
  readonly id: string;
  readonly entityType: 'quotation' | 'quotation_line';
  readonly entityId: string;
  readonly fieldName: string;
  readonly label: string;
  readonly confidence: number;
  readonly extraction: FieldExtraction;
}

interface ExpiryBadge {
  readonly kind: 'expired' | 'warning' | 'valid';
  readonly labelKey: 'quotations.review.expired' | 'quotations.review.expiresIn' | 'quotations.review.validFor';
  readonly count?: number;
}

interface EffectiveLineAmounts {
  readonly quantity: number | null;
  readonly unitPrice: number | null;
  readonly deliveryFee: number;
  readonly discount: number;
  readonly vatRate: number;
}

interface SupplierSuggestion {
  readonly id: string;
  readonly name: string;
  readonly confidencePct: number;
  readonly tier: 'high' | 'medium';
}

type QuotationTimestampFields = QuotationDetail & {
  readonly extracted_at?: string | null;
  readonly updated_at?: string | null;
};

@Component({
  providers: [provideAppDateAdapter()],
  selector: 'app-quotation-review',
  standalone: true,
  imports: [
    FormsModule,
    ReactiveFormsModule,
    RouterLink,
    MatCardModule,
    MatButtonModule,
    MatIconModule,
    MatChipsModule,
    MatDividerModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    MatCheckboxModule,
    MatDatepickerModule,
    MatExpansionModule,
    MatTableModule,
    MatProgressSpinnerModule,
    MatSnackBarModule,
    MatDialogModule,
    MatTooltipModule,
    TranslatePipe,
    FormatDatePipe,
    FormatMoneyPipe,
    CurrencySymbolPipe,
    FormatExtractionPipe,
    QuotationReviewBannersComponent,
    QuotationDocPreviewComponent,
    QuotationLinesComponent,
    QuotationAuditTrailComponent,
    QuotationRfqLinkComponent,
  ],
  templateUrl: './quotation-review.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './quotation-review.component.scss',
})
export class QuotationReviewComponent implements OnInit, OnDestroy, CanComponentDeactivate {
  private readonly conflictReasonKeys: Record<string, string> = {
    quotation_not_confirmable: 'quotation_not_confirmable', supplier_not_confirmed: 'supplier_not_confirmed',
    arithmetic_mismatch_unresolved: 'arithmetic_mismatch_unresolved', low_confidence_unresolved: 'low_confidence_unresolved',
    currency_unresolved: 'currency_unresolved', previous_quotation_self_reference: 'previous_quotation_self_reference',
    quotation_not_editable: 'quotation_not_editable', invalid_date_correction: 'invalid_date_correction',
    quotation_not_refusable: 'quotation_not_refusable', quotation_already_archived: 'quotation_already_archived',
    quotation_extraction_already_active: 'quotation_extraction_already_active', extraction_already_running: 'extraction_already_running',
    // Spec 026: a supplier change on an RFQ-linked quote.
    supplier_fixed_by_rfq_reply: 'supplier_fixed_by_rfq_reply', link_in_use: 'link_in_use', link_not_yours: 'link_not_yours',
  };
  private conflictKey(reason: unknown, namespace: 'confirmBlocked' | 'conflict' = 'confirmBlocked'): string {
    const key = typeof reason === 'string' && Object.hasOwn(this.conflictReasonKeys, reason) ? reason : 'unknown';
    return `quotations.review.${namespace}.${key}`;
  }
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly api = inject(ApiService);
  private readonly session = inject(SessionService);
  private readonly snackBar = inject(MatSnackBar);
  private readonly translate = inject(TranslateService);
  private readonly sanitizer = inject(DomSanitizer);
  private readonly destroyRef = inject(DestroyRef);
  private readonly dialog = inject(MatDialog);
  private readonly injector = inject(Injector);
  private readonly nextStepCard = viewChild<unknown, ElementRef<HTMLElement>>('nextStepCard', { read: ElementRef });
  private readonly nextStepMatchLines = viewChild<unknown, ElementRef<HTMLButtonElement>>('nextStepMatchLines', { read: ElementRef });
  private readonly cancelLoads$ = new Subject<void>();
  private priorQuotationsSub: Subscription | null = null;
  private extractionPollSub: Subscription | null = null;
  private pollAttemptCount = 0;
  private consecutivePollErrors = 0;
  private readonly MAX_POLL_ATTEMPTS = 30;
  private readonly MAX_CONSECUTIVE_ERRORS = 3;
  private readonly POLL_INTERVAL_MS = 2000;
  private leavingAfterArchive = false;

  readonly isPollingExtraction = signal<boolean>(false);
  readonly extractionPollTimedOut = signal<boolean>(false);
  readonly isLoading = signal<boolean>(true);
  readonly loadFailed = signal<boolean>(false);
  readonly isNotFound = signal<boolean>(false);
  readonly isSaving = signal<boolean>(false);
  readonly isConfirming = signal<boolean>(false);
  readonly showNextStep = signal<boolean>(false);
  readonly isRefusing = signal<boolean>(false);
  readonly isArchiving = signal<boolean>(false);
  readonly isRetryingExtraction = signal<boolean>(false);
  readonly isReplacingDocument = signal<boolean>(false);
  readonly isExporting = signal<boolean>(false);
  readonly mismatchAcknowledged = signal<boolean>(false);
  readonly confirmDialogVisible = signal<boolean>(false);
  readonly quotationId = signal<string>('');
  readonly quotation = signal<QuotationDetail | null>(null);

  /** Spec 026: keep the page's quote in step with a link set, moved or removed in its section. */
  onRfqLinkChange(link: QuotationRfqLink | null): void {
    this.quotation.update((q) => (q ? { ...q, rfq_link: link } : q));
  }
  readonly auditTrail = signal<AuditTrailEntry[]>([]);
  readonly isLoadingAudit = signal<boolean>(false);
  readonly suppliers = signal<Supplier[]>([]);
  readonly suppliersLoadError = signal<boolean>(false);
  readonly isLoadingSuppliers = signal<boolean>(false);
  readonly supplierSearchQuery = signal<string>('');
  private suppliersSub: Subscription | null = null;
  readonly priorQuotations = signal<{ id: string; created_at: string; supplier_name: string | null }[]>([]);

  readonly selectedSupplierId = signal<string | null>(null);

  setSupplierSearch(term: string): void {
    this.supplierSearchQuery.set(term);
  }

  readonly filteredSuppliers = computed<Supplier[]>(() => {
    const query = this.supplierSearchQuery().trim().toLowerCase();
    const all = this.suppliers();
    if (!query) return all;
    return all.filter((s) => s.name.toLowerCase().includes(query));
  });
  readonly pendingQuotationCurrency = signal<string | undefined>(undefined);
  readonly pendingPricesIncludeVat = signal<boolean | undefined>(undefined);
  readonly pendingVatRate = signal<string | null | undefined>(undefined);
  readonly effectiveQuotationCurrency = computed(() => {
    const q = this.quotation();
    return this.pendingQuotationCurrency() ?? (q?.currency || q?.lines[0]?.unit_price?.currency ||
      this.pendingNewLines()[0]?.unit_price_currency || this.session.homeCurrency() || 'USD');
  });
  readonly reviewerNotes = signal<string>('');
  readonly isRequote = signal<boolean>(false);
  readonly selectedPreviousQuotationId = signal<string | null>(null);
  readonly isCreatingSupplierFromExtraction = signal<boolean>(false);

  // Field corrections map: field_extraction_id -> corrected value
  readonly pendingCorrections = signal<Map<string, unknown>>(new Map());

  // Line add/remove staging
  readonly pendingNewLines = signal<NewQuotationLine[]>([]);
  readonly pendingRemoveLineIds = signal<Set<string>>(new Set());
  readonly isAddingLine = signal<boolean>(false);
  readonly newLineText = signal<string>('');
  readonly newLineQuantity = signal<string>('');
  readonly newLinePriceAmount = signal<string>('');

  // Currently active/highlighted field extraction
  readonly activeExtraction = signal<FieldExtraction | null>(null);

  // PDF preview URL (signed)
  readonly documentPreviewError = signal(false);
  readonly documentPreviewUrl = signal<string | null>(null);
  private previewDocumentId: string | null = null;
  readonly previewUrl = computed<string | null>(() => {
    const url = this.documentPreviewUrl();
    if (!url) return null;
    const base = url.split('#')[0];
    const page = this.activeExtraction()?.source_page;
    const fragment = this.quotation()?.document.mime_type === 'application/pdf' && page && page >= 1
      ? `#page=${page}` : '';
    return base + fragment;
  });
  readonly safePreviewUrl = computed<SafeResourceUrl | null>(() => {
    const url = this.previewUrl();
    return url ? this.sanitizer.bypassSecurityTrustResourceUrl(url) : null;
  });

  // Keyboard navigation through flagged items
  readonly currentFlaggedIndex = signal<number>(0);

  readonly errorMessage = signal<string | null>(null);
  readonly errorTraceId = signal<string | null>(null);
  readonly confirmBlockedReason = signal<string | null>(null);
  readonly matchingSetupStatus = signal<'idle' | 'loading' | 'error'>('idle');
  readonly matchingSetupError = signal<string | null>(null);

  readonly isWriter = computed<boolean>(() => this.session.hasRole('owner', 'buyer'));

  readonly supplierSuggestion = computed<SupplierSuggestion | null>(() => {
    const q = this.quotation();
    if (!q || q.supplier_id || !q.suggested_supplier_id) return null;
    const confidence = parseFloat(q.supplier_match_confidence ?? '0');
    const confidencePct = Number.isFinite(confidence) ? Math.round(confidence * 100) : 0;
    const fallbackName = this.suppliers().find((s) => s.id === q.suggested_supplier_id)?.name;
    const name = q.suggested_supplier_name || fallbackName;
    if (!name) return null;
    return {
      id: q.suggested_supplier_id,
      name,
      confidencePct,
      tier: confidence >= 0.6 ? 'high' : 'medium',
    };
  });

  readonly canCreateSupplierFromExtraction = computed<boolean>(() => {
    const q = this.quotation();
    return Boolean(
      q &&
        this.isWriter() &&
        q.status !== 'reviewed' &&
        q.status !== 'refused' &&
        !this.selectedSupplierId() &&
        !this.supplierSuggestion() &&
        this.extractedSupplierName(),
    );
  });

  readonly currencyOptions: readonly string[] = [
    'USD', 'EUR', 'GBP', 'AED', 'SAR', 'EGP', 'QAR', 'KWD', 'BHD',
    'OMR', 'JOD', 'CHF', 'JPY', 'CNY', 'INR', 'AUD', 'CAD',
  ];

  readonly displayedLineColumns: readonly string[] = [
    'line_number',
    'original_text',
    'quantity',
    'pack',
    'unit_price',
    'delivery_fee',
    'discount',
    'vat_rate',
    'line_total',
    'confidence',
    'actions',
  ];
  readonly dateTimeOptions: Intl.DateTimeFormatOptions = {
    dateStyle: 'medium',
    timeStyle: 'short',
  };

  truncateId(id: string): string {
    return id.slice(0, 8);
  }

  // List of all low confidence (<0.85) extractions needing attention
  readonly flaggedFields = computed<FlaggedField[]>(() => {
    const q = this.quotation();
    if (!q || q.status === 'reviewed' || q.status === 'refused') return [];
    const flagged: FlaggedField[] = [];

    for (const fe of q.field_extractions) {
      const conf = parseFloat(fe.confidence);
      const resolved = this.pendingCorrections().has(fe.id) || fe.corrected_by !== null && fe.corrected_by !== undefined;
      if (conf < 0.85 && !resolved && fe.field_name !== 'suggested_currency' &&
          !(fe.field_name === 'supplier_name' && this.selectedSupplierId())) {
        flagged.push({
          id: fe.id,
          entityType: fe.entity_type,
          entityId: fe.entity_id,
          fieldName: fe.field_name,
          label: `${fe.entity_type === 'quotation' ? 'Header' : 'Line'} - ${fe.field_name}`,
          confidence: conf,
          extraction: fe,
        });
      }
    }
    return flagged;
  });

  // Computed line total sum
  readonly computedLinesTotal = computed<{ amount: string; currency: string } | null>(() => {
    const q = this.quotation();
    if (!q) return null;
    const pendingNewLines = this.pendingNewLines();
    if (q.lines.length === 0 && pendingNewLines.length === 0) return null;

    let total = 0;
    let hasLineTotal = false;
    const currency = this.effectiveQuotationCurrency();

    for (const line of q.lines) {
      if (this.pendingRemoveLineIds().has(line.id)) continue;
      const amounts = this.effectiveLineAmounts(line);
      if (amounts.quantity === null || amounts.unitPrice === null) continue;

      hasLineTotal = true;
      total += this.calculateLineTotal({
        ...amounts,
        quantity: amounts.quantity,
        unitPrice: amounts.unitPrice,
      });
    }

    for (const line of pendingNewLines) {
      const parsedQty = parseMoneyInput(line.quantity);
      const parsedPrice = parseMoneyInput(line.unit_price_amount);
      if (parsedQty === null || parsedPrice === null) continue;
      hasLineTotal = true;
      total += Number(parsedQty) * Number(parsedPrice);
    }

    if (!hasLineTotal) return null;

    return {
      amount: total.toFixed(2),
      currency,
    };
  });

  readonly lineTotals = computed<Record<string, string | null>>(() => {
    const q = this.quotation();
    if (!q) return {};
    const totals: Record<string, string | null> = {};
    for (const line of q.lines) {
      totals[line.id] = this.computeLineTotal(line);
    }
    return totals;
  });

  readonly effectiveStatedTotal = computed<Money | null>(() => {
    const q = this.quotation();
    if (!q) return null;
    const fe = this.getFieldExtraction('quotation', q.id, 'stated_total');
    if (fe && this.pendingCorrections().has(fe.id)) {
      const correction = this.pendingCorrections().get(fe.id);
      if (correction && typeof correction === 'object' && 'amount' in correction) {
        const parsed = parseMoneyInput((correction as { amount: unknown }).amount);
        if (parsed !== null) {
          return {
            amount: parsed,
            currency:
              (correction as { currency?: string }).currency ||
              this.effectiveQuotationCurrency(),
          };
        }
      }
    }
    return q.stated_total ?? null;
  });

  // Whether there is an arithmetic mismatch (client-side authoritative)
  readonly hasArithmeticMismatch = computed<boolean>(() => {
    const q = this.quotation();
    if (!q) return false;

    const computedTotal = this.computedLinesTotal();
    const statedTotal = this.effectiveStatedTotal();
    if (!statedTotal?.amount || !computedTotal) return false;

    const stated = parseFloat(statedTotal.amount);
    const computed = parseFloat(computedTotal.amount);
    if (Math.abs(stated - computed) <= 0.01) return false;

    // If gap is explainable by document-level VAT, not a mismatch. A VAT-inclusive quote's
    // prices already contain VAT, so a gap there stays a mismatch (as on the server).
    const hasLineVat = this.hasEffectiveLineVat();
    if (!hasLineVat && !this.effectivePricesIncludeVat(q) && computed > 0 && stated > computed) {
      const inferredPct = Math.round(((stated - computed) / computed) * 100);
      if (inferredPct > 0 && inferredPct <= 30) {
        const recomputed = computed * (1 + inferredPct / 100);
        if (Math.abs(recomputed - stated) <= 0.01) return false;
      }
    }
    return true;
  });

  readonly isArithmeticReconciled = computed<boolean>(() => {
    const q = this.quotation();
    if (!q) return false;
    const computedTotal = this.computedLinesTotal();
    const statedTotal = this.effectiveStatedTotal();
    if (!statedTotal?.amount || !computedTotal) return false;
    return !this.hasArithmeticMismatch();
  });

  readonly inferredVatPct = computed<number | null>(() => {
    const q = this.quotation();
    if (!q) return null;
    const computedTotal = this.computedLinesTotal();
    const statedTotal = this.effectiveStatedTotal();
    if (!statedTotal?.amount || !computedTotal) return null;
    const stated = parseFloat(statedTotal.amount);
    const computed = parseFloat(computedTotal.amount);
    if (Math.abs(stated - computed) <= 0.01) return null;
    const hasLineVat = this.hasEffectiveLineVat();
    if (!hasLineVat && !this.effectivePricesIncludeVat(q) && computed > 0 && stated > computed) {
      const pct = Math.round(((stated - computed) / computed) * 100);
      if (pct > 0 && pct <= 30) {
        const recomputed = computed * (1 + pct / 100);
        if (Math.abs(recomputed - stated) <= 0.01) return pct;
      }
    }
    return null;
  });

  readonly arithmeticDifference = computed<string | null>(() => {
    const q = this.quotation();
    const computedTotal = this.computedLinesTotal();
    const statedTotal = this.effectiveStatedTotal();
    if (!q || !statedTotal?.amount || !computedTotal) return null;

    const diff = parseFloat(computedTotal.amount) - parseFloat(statedTotal.amount);
    const normalizedDiff = Math.abs(diff) < 0.0001 ? 0 : diff;
    return normalizedDiff.toFixed(2);
  });

  readonly hasPendingReviewChanges = computed<boolean>(() => {
    const q = this.quotation();
    if (!q || q.status === 'reviewed' || q.status === 'refused') return false;
    const supplierChanged = (this.selectedSupplierId() ?? null) !== (q.supplier_id ?? null);
    const notesChanged = this.reviewerNotes() !== (q.reviewer_notes || '');
    return (
      supplierChanged ||
      notesChanged ||
      this.pendingCorrections().size > 0 ||
      this.pendingQuotationCurrency() !== undefined ||
      this.pendingPricesIncludeVat() !== undefined ||
      this.pendingVatRate() !== undefined ||
      this.pendingNewLines().length > 0 ||
      this.pendingRemoveLineIds().size > 0
    );
  });

  private readonly onKeyDownCapture = (event: KeyboardEvent): void => {
    this.handleKeyboardEvent(event);
  };

  private resetPerQuotationState(): void {
    this.stopExtractionPolling();
    this.extractionPollTimedOut.set(false);
    this.leavingAfterArchive = false;
    this.cancelLoads$.next();
    this.quotation.set(null);
    this.loadFailed.set(false);
    this.isNotFound.set(false);

    this.pendingCorrections.set(new Map());
    this.pendingNewLines.set([]);
    this.pendingRemoveLineIds.set(new Set());
    this.isAddingLine.set(false);
    this.newLineText.set('');
    this.newLineQuantity.set('');
    this.newLinePriceAmount.set('');

    this.pendingQuotationCurrency.set(undefined);
    this.pendingPricesIncludeVat.set(undefined);
    this.pendingVatRate.set(undefined);

    this.reviewerNotes.set('');
    this.selectedSupplierId.set(null);
    this.isRequote.set(false);
    this.selectedPreviousQuotationId.set(null);
    this.priorQuotationsSub?.unsubscribe();
    this.priorQuotationsSub = null;
    this.priorQuotations.set([]);
    this.isCreatingSupplierFromExtraction.set(false);

    this.activeExtraction.set(null);
    this.previewDocumentId = null;
    this.documentPreviewUrl.set(null);
    this.documentPreviewError.set(false);
    this.currentFlaggedIndex.set(0);

    this.auditTrail.set([]);
    this.isLoadingAudit.set(false);

    this.matchingSetupStatus.set('idle');
    this.matchingSetupError.set(null);

    this.errorMessage.set(null);
    this.errorTraceId.set(null);
    this.confirmBlockedReason.set(null);

    this.isSaving.set(false);
    this.isConfirming.set(false);
    this.showNextStep.set(false);
    this.isRefusing.set(false);
    this.isArchiving.set(false);
    this.isRetryingExtraction.set(false);
    this.isReplacingDocument.set(false);
    this.isExporting.set(false);
    this.mismatchAcknowledged.set(false);
    this.confirmDialogVisible.set(false);
  }

  ngOnInit(): void {
    window.addEventListener('keydown', this.onKeyDownCapture, { capture: true });
    this.route.paramMap.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((params) => {
      const id = params.get('id');
      if (id) {
        this.quotationId.set(id);
        this.resetPerQuotationState();
        this.loadQuotation(id);
        if (this.suppliers().length === 0) {
          this.loadSuppliers();
        }
        this.loadPriorQuotations();
      }
    });
    this.route.queryParamMap.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
      this.applyRequoteFromParam();
    });
  }

  ngOnDestroy(): void {
    window.removeEventListener('keydown', this.onKeyDownCapture, { capture: true });
    this.stopExtractionPolling();
    this.priorQuotationsSub?.unsubscribe();
    this.cancelLoads$.next();
    this.cancelLoads$.complete();
  }

  loadQuotation(id: string, options?: { silent?: boolean }): void {
    const silent = options?.silent ?? false;
    if (!silent) {
      this.isLoading.set(true);
      this.loadFailed.set(false);
      this.isNotFound.set(false);
    }
    this.errorMessage.set(null);
    this.errorTraceId.set(null);

    this.api
      .getQuotation(id)
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
      next: (q) => {
        const prevQ = this.quotation();
        this.quotation.set(q);
        this.loadFailed.set(false);
        this.isNotFound.set(false);

        if (silent) {
          const notesEdited = prevQ ? this.reviewerNotes() !== (prevQ.reviewer_notes || '') : Boolean(this.reviewerNotes());
          if (!notesEdited) {
            this.reviewerNotes.set(q.reviewer_notes || '');
          }

          const supplierEdited = prevQ ? this.selectedSupplierId() !== (prevQ.supplier_id || null) : this.selectedSupplierId() !== null;
          if (!supplierEdited) {
            this.selectedSupplierId.set(q.supplier_id || null);
          }
        } else {
          this.reviewerNotes.set(q.reviewer_notes || '');
          this.selectedSupplierId.set(q.supplier_id || null);
          this.pendingQuotationCurrency.set(undefined);
        }

        if (q.previous_quotation_id) {
          this.isRequote.set(true);
          this.selectedPreviousQuotationId.set(q.previous_quotation_id);
        } else {
          this.applyRequoteFromParam(q);
        }
        this.loadPriorQuotations();

        if (!silent) {
          // Set default active extraction if any flagged field exists
          const flagged = this.flaggedFields();
          if (flagged.length > 0) {
            this.activeExtraction.set(flagged[0].extraction);
          } else {
            const defaultExtraction = this.defaultExtraction(q);
            if (defaultExtraction) this.activeExtraction.set(defaultExtraction);
          }

          this.isLoading.set(false);
        }
        this.loadDocumentPreview(q.document.id);
        this.loadAuditTrail(q.id);
        if (q.status === 'pending' || q.status === 'extracting') {
          if (!this.isPollingExtraction()) {
            this.startExtractionPolling(q.id);
          }
        } else {
          this.extractionPollTimedOut.set(false);
        }
      },
      error: (err: unknown) => {
        if (!silent) {
          this.isLoading.set(false);
          this.loadFailed.set(true);
          if (err instanceof HttpErrorResponse && err.status === 404) {
            this.isNotFound.set(true);
          }
        }
        this.handleError(err);
        if (!silent) {
          if (err instanceof HttpErrorResponse && err.status === 404) {
            this.errorMessage.set(this.translate.instant('quotations.review.loadError.notFound'));
          } else {
            const apiError = err instanceof HttpErrorResponse ? (err.error as ApiError | undefined) : null;
            if (!apiError?.message) {
              this.errorMessage.set(this.translate.instant('quotations.review.actions.genericError'));
            }
          }
        }
      },
    });
  }

  loadDocumentPreview(documentId: string): void {
    this.documentPreviewError.set(false);
    if (this.previewDocumentId !== documentId) {
      this.previewDocumentId = documentId;
      this.documentPreviewUrl.set(null);
    }
    if (!isDocumentPreviewable(this.quotation()?.document.mime_type ?? '')) return;
    this.api
      .getDocumentDownloadUrl(documentId)
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
      next: ({ download_url }) => {
        if (this.previewDocumentId !== documentId) return;
        this.documentPreviewError.set(false);
        this.documentPreviewUrl.set(download_url);
      },
      error: () => {
        if (this.previewDocumentId !== documentId) return;
        this.documentPreviewError.set(!this.documentPreviewUrl());
      },
    });
  }

  private applyRequoteFromParam(q = this.quotation()): void {
    if (!q || q.previous_quotation_id || q.status === 'reviewed') {
      return;
    }
    const requoteFrom = this.route.snapshot.queryParamMap.get('requote_from');
    if (requoteFrom && isUuid(requoteFrom) && requoteFrom !== q.id) {
      this.isRequote.set(true);
      this.selectedPreviousQuotationId.set(requoteFrom);
    } else {
      this.isRequote.set(false);
      this.selectedPreviousQuotationId.set(null);
    }
  }

  getCurrentSupplierName(): string | null {
    const supplierId = this.selectedSupplierId() ?? this.quotation()?.supplier_id;
    if (supplierId) {
      const match = this.suppliers().find((s) => s.id === supplierId);
      if (match?.name) return match.name;
    }
    const q = this.quotation();
    if (q?.review_task?.supplier_name) {
      return q.review_task.supplier_name;
    }
    return null;
  }

  onSupplierSearchInput(event: Event): void {
    const target = event.target as HTMLInputElement | null;
    this.supplierSearchQuery.set(target?.value || '');
  }

  clearSupplierSearch(event: Event): void {
    event.stopPropagation();
    this.supplierSearchQuery.set('');
  }

  onSupplierSelectOpened(opened: boolean): void {
    if (!opened) {
      this.supplierSearchQuery.set('');
    }
  }

  loadSuppliers(): void {
    this.isLoadingSuppliers.set(true);
    this.suppliersLoadError.set(false);
    this.suppliersSub?.unsubscribe();

    const fetchPage = (cursor?: string, accumulated: Supplier[] = []): Observable<Supplier[]> => {
      const params: { limit: number; cursor?: string } = { limit: 100 };
      if (cursor) params.cursor = cursor;
      return this.api.suppliers(params).pipe(
        switchMap((res) => {
          const next = [...accumulated, ...res.items];
          if (res.next_cursor) {
            return fetchPage(res.next_cursor, next);
          }
          return of(next);
        }),
      );
    };

    this.suppliersSub = fetchPage()
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
        next: (allSuppliers) => {
          this.suppliers.set(allSuppliers);
          this.isLoadingSuppliers.set(false);
          this.suppliersLoadError.set(false);
          if (this.getCurrentSupplierName()) {
            this.loadPriorQuotations();
          }
        },
        error: () => {
          this.isLoadingSuppliers.set(false);
          this.suppliersLoadError.set(true);
        },
      });
  }

  loadPriorQuotations(): void {
    this.priorQuotationsSub?.unsubscribe();
    this.priorQuotationsSub = null;

    const supplierName = this.getCurrentSupplierName();
    if (!supplierName) {
      this.priorQuotations.set([]);
      return;
    }
    this.priorQuotationsSub = this.api
      .getReviewTasks({ status: 'all', limit: 100, search: supplierName })
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
        next: (res) => {
          if (this.getCurrentSupplierName() !== supplierName) {
            return;
          }
          const currentId = this.quotationId();
          const seen = new Set<string>();
          const items: { id: string; created_at: string; supplier_name: string | null }[] = [];
          for (const task of res.items) {
            if (
              task.quotation_id !== currentId &&
              task.supplier_name === supplierName &&
              !seen.has(task.quotation_id)
            ) {
              seen.add(task.quotation_id);
              items.push({
                id: task.quotation_id,
                created_at: task.created_at,
                supplier_name: task.supplier_name,
              });
            }
          }
          items.sort(
            (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
          );
          this.priorQuotations.set(items.slice(0, 100));
        },
        error: () => {
          if (this.getCurrentSupplierName() !== supplierName) {
            return;
          }
          this.priorQuotations.set([]);
        },
      });
  }

  loadAuditTrail(quotationId = this.quotationId()): void {
    if (!quotationId) return;
    this.isLoadingAudit.set(true);

    this.api
      .getAuditTrail(quotationId)
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
      next: (res) => {
        this.auditTrail.set(res.items);
        this.isLoadingAudit.set(false);
      },
      error: (err: unknown) => {
        this.isLoadingAudit.set(false);
        this.handleError(err);
      },
    });
  }

  auditActionLabel(action: string): string {
    const actionKeys: Record<string, string> = {
      'quotation.archived': 'quotations.audit.actions.archived',
      'quotation.restored': 'quotations.audit.actions.restored',
      'quotation.extraction_retried': 'quotations.audit.actions.extraction_retried',
      'quotation.exported': 'quotations.audit.actions.exported',
      'quotation.confirmed': 'quotations.audit.actions.confirmed',
      'matching.task_routed': 'quotations.audit.actions.matchingTaskRouted',
      'matching.auto_accepted': 'quotations.audit.actions.matchingAutoAccepted',
      'matching.resolved': 'quotations.audit.actions.matchingResolved',
      'quotation.refused': 'quotations.audit.actions.refused',
      'quotation.reviewed': 'quotations.audit.actions.reviewed',
    };
    return this.translate.instant(actionKeys[action] ?? 'quotations.audit.actions.unknown');
  }

  getFieldExtraction(entityType: 'quotation' | 'quotation_line', entityId: string, fieldName: string): FieldExtraction | undefined {
    const q = this.quotation();
    if (!q) return undefined;
    return q.field_extractions.find(
      (fe) => fe.entity_type === entityType && fe.entity_id === entityId && fe.field_name === fieldName,
    );
  }

  extractedSupplierName(): string | null {
    const q = this.quotation();
    if (!q) return null;
    const extracted = this.getFieldExtraction('quotation', q.id, 'supplier_name')?.extracted_value;
    if (typeof extracted === 'string' && extracted.trim()) {
      return extracted.trim();
    }
    return this.supplierSuggestion()?.name ?? null;
  }

  acceptSupplierSuggestion(): void {
    const suggestion = this.supplierSuggestion();
    if (!suggestion) return;
    this.selectedSupplierId.set(suggestion.id);
    this.loadPriorQuotations();
  }

  createSupplierFromExtraction(): void {
    const name = this.extractedSupplierName();
    if (!name) return;
    this.isCreatingSupplierFromExtraction.set(true);
    this.errorMessage.set(null);
    this.api
      .createSupplier({ name })
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
      next: (supplier) => {
        this.suppliers.update((items) => [...items, supplier]);
        this.selectedSupplierId.set(supplier.id);
        this.loadPriorQuotations();
        this.isCreatingSupplierFromExtraction.set(false);
        this.snackBar.open(
          this.translate.instant('quotations.review.supplierMatch.createSuccess'),
          undefined,
          { duration: 3000 },
        );
      },
      error: (err: unknown) => {
        this.isCreatingSupplierFromExtraction.set(false);
        this.handleError(err);
      },
    });
  }

  documentFileName(): string {
    const document = this.quotation()?.document;
    if (document?.original_filename) return document.original_filename;
    const path = document?.storage_path || '';
    const parts = path.split('/');
    return parts[parts.length - 1] || path;
  }

  extractedAt(q: QuotationDetail): string {
    const timestampFields = q as QuotationTimestampFields;
    return timestampFields.extracted_at ?? q.created_at;
  }

  lastModifiedAt(q: QuotationDetail): string | null {
    const timestampFields = q as QuotationTimestampFields;
    return timestampFields.updated_at ?? null;
  }

  fieldLabel(fieldName: string): string {
    const labels: Record<string, string> = {
      currency: 'Currency',
      issue_date: 'Issue Date',
      expiry_date: 'Expiry Date',
      stated_total: 'Stated Total',
      prices_include_vat: this.translate.instant('quotations.review.header.pricesIncludeVatLabel'),
      quantity: 'Quantity',
      unit_price: 'Unit Price',
      discount: 'Discount',
      delivery_fee: 'Delivery Fee',
      vat_rate: 'VAT Rate',
      original_text: 'Description',
      pack_details: 'Pack Details',
      supplier_name: 'Supplier',
      suggested_currency: 'Suggested Currency',
      pack_unit: 'Pack Unit',
      line_total: 'Line Total',
      pack_count: 'Pack Count',
      unit_size: 'Unit Size',
    };
    return labels[fieldName] || fieldName.replace(/_/g, ' ');
  }

  getEffectiveValue(entityType: 'quotation' | 'quotation_line', entityId: string, fieldName: string, defaultValue: unknown): unknown {
    const fe = this.getFieldExtraction(entityType, entityId, fieldName);
    if (!fe) return defaultValue;

    if (this.pendingCorrections().has(fe.id)) {
      return this.pendingCorrections().get(fe.id);
    }
    if (fe.corrected_value !== null && fe.corrected_value !== undefined) {
      return fe.corrected_value;
    }
    return fe.extracted_value ?? defaultValue;
  }

  expiryBadge(q: QuotationDetail): ExpiryBadge | null {
    const expiryValue = this.canonicalDateValue(q, 'expiry_date');
    if (!expiryValue || typeof expiryValue !== 'string') return null;

    const expiryDate = new Date(`${expiryValue}T00:00:00`);
    if (isNaN(expiryDate.getTime())) return null;

    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const diffDays = Math.ceil((expiryDate.getTime() - today.getTime()) / 86_400_000);

    if (diffDays < 0) {
      return { kind: 'expired', labelKey: 'quotations.review.expired' };
    }
    if (diffDays <= 7) {
      return { kind: 'warning', labelKey: 'quotations.review.expiresIn', count: diffDays };
    }
    return { kind: 'valid', labelKey: 'quotations.review.validFor', count: diffDays };
  }

  isFieldCorrected(entityType: 'quotation' | 'quotation_line', entityId: string, fieldName: string): boolean {
    const fe = this.getFieldExtraction(entityType, entityId, fieldName);
    if (!fe) return false;
    return this.pendingCorrections().has(fe.id) || fe.corrected_value !== null && fe.corrected_value !== undefined;
  }

  isFieldChanged(entityType: 'quotation' | 'quotation_line', entityId: string, fieldName: string): boolean {
    const fe = this.getFieldExtraction(entityType, entityId, fieldName);
    if (!fe) return false;
    const effective = this.pendingCorrections().has(fe.id)
      ? this.pendingCorrections().get(fe.id)
      : fe.corrected_value;
    if (effective === null || effective === undefined) return false;
    return !sameReviewedValue(effective, fe.extracted_value);
  }

  isFieldConfirmedAsIs(entityType: 'quotation' | 'quotation_line', entityId: string, fieldName: string): boolean {
    const fe = this.getFieldExtraction(entityType, entityId, fieldName);
    if (!fe) return false;
    const hasCorrection =
      this.pendingCorrections().has(fe.id) ||
      (fe.corrected_value !== null && fe.corrected_value !== undefined);
    if (!hasCorrection) return false;
    const effective = this.pendingCorrections().has(fe.id)
      ? this.pendingCorrections().get(fe.id)
      : fe.corrected_value;
    return sameReviewedValue(effective, fe.extracted_value);
  }

  getFieldConfidence(entityType: 'quotation' | 'quotation_line', entityId: string, fieldName: string): number {
    const fe = this.getFieldExtraction(entityType, entityId, fieldName);
    if (!fe) return 1.0;
    return parseFloat(fe.confidence);
  }

  isCurrencyFallback(fe: FieldExtraction | undefined): boolean {
    return !!fe && fe.field_name === 'currency' && parseFloat(fe.confidence) < 0.85;
  }

  onStatedTotalInput(q: QuotationDetail, rawValue: unknown, commit = false): void {
    const parsed = parseMoneyInput(rawValue);
    const fe = this.getFieldExtraction('quotation', q.id, 'stated_total');
    if (parsed === null) {
      if (fe && this.pendingCorrections().has(fe.id)) {
        this.revertToAiValue(fe.id);
      }
      return;
    }
    if (!fe) return;
    const value: Money = {
      amount: parsed,
      currency: this.effectiveQuotationCurrency(),
    };
    if (commit) {
      this.reviewFieldValue('quotation', q.id, 'stated_total', value);
      return;
    }
    const currentCorrection = this.pendingCorrections().get(fe.id);
    if (
      currentCorrection &&
      typeof currentCorrection === 'object' &&
      'amount' in currentCorrection &&
      (currentCorrection as { amount: unknown }).amount === value.amount &&
      'currency' in currentCorrection &&
      (currentCorrection as { currency: unknown }).currency === value.currency
    ) {
      return;
    }
    this.updateCorrection(fe.id, value);
  }

  selectField(entityType: 'quotation' | 'quotation_line', entityId: string, fieldName: string): void {
    const fe = this.getFieldExtraction(entityType, entityId, fieldName);
    if (fe) {
      this.activeExtraction.set(fe);
    }
  }

  private defaultExtraction(q: QuotationDetail): FieldExtraction | undefined {
    return q.field_extractions.find((extraction) => extraction.field_name === 'supplier_name')
      ?? q.field_extractions[0];
  }

  updateCorrection(feId: string, newValue: unknown): void {
    const current = new Map(this.pendingCorrections());
    current.set(feId, newValue);
    this.pendingCorrections.set(current);
  }

  currencySelectionChanged(currency: string): void {
    const q = this.quotation();
    if (!q) return;
    const field = this.getFieldExtraction('quotation', q.id, 'currency');
    if (field) this.updateCorrection(field.id, currency);
    else this.pendingQuotationCurrency.set(currency);
  }

  effectivePricesIncludeVat(q: QuotationDetail | null): boolean {
    if (!q) return false;
    if (this.pendingPricesIncludeVat() !== undefined) {
      return this.pendingPricesIncludeVat()!;
    }
    const fe = this.getFieldExtraction('quotation', q.id, 'prices_include_vat');
    if (fe) {
      if (this.pendingCorrections().has(fe.id)) {
        return Boolean(this.pendingCorrections().get(fe.id));
      }
    }
    // The quote holds the latest saved basis; a header field keeps only its first correction.
    return Boolean(q.prices_include_vat);
  }

  effectiveVatRate(q: QuotationDetail | null): string | null {
    if (!q) return null;
    if (this.pendingVatRate() !== undefined) {
      return this.pendingVatRate()!;
    }
    const fe = this.getFieldExtraction('quotation', q.id, 'vat_rate');
    if (fe) {
      if (this.pendingCorrections().has(fe.id)) {
        const val = this.pendingCorrections().get(fe.id);
        return val !== null && val !== undefined ? String(val) : null;
      }
    }
    return q.vat_rate ?? null;
  }

  formatVatRatePercent(rateFraction: string | null): string {
    if (!rateFraction) return '';
    const num = parseFloat(rateFraction);
    if (isNaN(num)) return '';
    return String(Math.round(num * 10000) / 100);
  }

  pricesIncludeVatToggled(checked: boolean): void {
    const q = this.quotation();
    this.pendingPricesIncludeVat.set(checked);
    if (q) {
      const fe = this.getFieldExtraction('quotation', q.id, 'prices_include_vat');
      if (fe) {
        this.updateCorrection(fe.id, checked);
      }
    }
  }

  vatRateInputChanged(val: string): void {
    const q = this.quotation();
    const trimmed = val.trim();
    let fraction: string | null = null;
    if (trimmed !== '') {
      const num = Number(trimmed);
      if (Number.isFinite(num) && num >= 0 && num <= 100) {
        fraction = (num / 100).toString();
      }
    }
    this.pendingVatRate.set(fraction);
    if (q) {
      const fe = this.getFieldExtraction('quotation', q.id, 'vat_rate');
      if (fe && fraction !== null) {
        this.updateCorrection(fe.id, fraction);
      }
    }
  }

  readonly invalidVatRate = computed(() => this.pendingVatRate() === null);

  reviewFieldValue(
    entityType: 'quotation' | 'quotation_line',
    entityId: string,
    fieldName: string,
    reviewedValue: unknown,
  ): void {
    if (
      entityType === 'quotation' &&
      (fieldName === 'issue_date' || fieldName === 'expiry_date') &&
      typeof reviewedValue === 'string' &&
      !/^\d{4}-\d{2}-\d{2}$/.test(reviewedValue)
    ) return;
    if (entityType === 'quotation_line') {
      if (fieldName === 'quantity') {
        const canonical = parseMoneyInput(reviewedValue);
        if (canonical === null) return;
        reviewedValue = canonical;
      } else if (fieldName === 'unit_price') {
        const amount = this.moneyAmount(reviewedValue);
        const canonical = parseMoneyInput(amount);
        if (canonical === null) return;
        const currency =
          this.isMoney(reviewedValue) && reviewedValue.currency
            ? reviewedValue.currency
            : this.effectiveQuotationCurrency();
        reviewedValue = { amount: canonical, currency };
      } else if (fieldName === 'delivery_fee' || fieldName === 'discount') {
        const amount = this.moneyAmount(reviewedValue);
        const canonical = parseMoneyInput(amount);
        if (canonical === null) return;
        const currency =
          this.isMoney(reviewedValue) && reviewedValue.currency
            ? reviewedValue.currency
            : this.effectiveQuotationCurrency();
        reviewedValue = { amount: canonical, currency };
      } else if (fieldName === 'vat_rate') {
        const canonical = parseMoneyInput(reviewedValue);
        if (canonical === null) return;
        reviewedValue = canonical;
      }
    }
    const fe = this.getFieldExtraction(entityType, entityId, fieldName);
    if (!fe || fe.corrected_by || parseFloat(fe.confidence) >= 0.85) return;
    if (this.pendingCorrections().has(fe.id)) return;
    this.updateCorrection(fe.id, reviewedValue);
  }

  confirmFieldAsIs(entityType: 'quotation' | 'quotation_line', entityId: string, fieldName: string): void {
    const fe = this.getFieldExtraction(entityType, entityId, fieldName);
    if (!fe) return;
    if (entityType === 'quotation' && (fieldName === 'issue_date' || fieldName === 'expiry_date')) {
      const quotation = this.quotation();
      const canonical = quotation ? this.canonicalDateValue(quotation, fieldName) : null;
      if (canonical) this.updateCorrection(fe.id, canonical);
      return;
    }
    const current = this.pendingCorrections().has(fe.id)
      ? this.pendingCorrections().get(fe.id)
      : fe.extracted_value;
    if (entityType === 'quotation_line') {
      if (fieldName === 'quantity') {
        const canonical = parseMoneyInput(current);
        if (canonical !== null) {
          this.updateCorrection(fe.id, canonical);
          return;
        }
      } else if (fieldName === 'unit_price') {
        const amount = this.moneyAmount(current);
        const canonical = parseMoneyInput(amount);
        if (canonical !== null) {
          const currency =
            this.isMoney(current) && current.currency
              ? current.currency
              : this.effectiveQuotationCurrency();
          this.updateCorrection(fe.id, { amount: canonical, currency });
          return;
        }
      } else if (fieldName === 'delivery_fee' || fieldName === 'discount') {
        const amount = this.moneyAmount(current);
        const canonical = parseMoneyInput(amount);
        if (canonical !== null) {
          const currency =
            this.isMoney(current) && current.currency
              ? current.currency
              : this.effectiveQuotationCurrency();
          this.updateCorrection(fe.id, { amount: canonical, currency });
          return;
        }
      } else if (fieldName === 'vat_rate') {
        const canonical = parseMoneyInput(current);
        if (canonical !== null) {
          this.updateCorrection(fe.id, canonical);
          return;
        }
      }
    }
    this.updateCorrection(fe.id, current);
  }

  goToFlaggedField(field: FlaggedField): void {
    this.selectField(field.entityType, field.entityId, field.fieldName);
    const targetId = field.fieldName === 'supplier_name' ? 'supplier-select' : `field-${field.id}`;
    const target = document.getElementById(targetId);
    target?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    if (field.fieldName === 'supplier_name') target?.focus();
  }

  canonicalDateValue(q: QuotationDetail, fieldName: 'issue_date' | 'expiry_date'): string | null {
    const fe = this.getFieldExtraction('quotation', q.id, fieldName);
    if (fe && this.pendingCorrections().has(fe.id)) {
      const pending = this.pendingCorrections().get(fe.id);
      if (typeof pending === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(pending)) return pending;
    }
    if (fe?.corrected_value && typeof fe.corrected_value === 'string') return fe.corrected_value;
    return q[fieldName] || null;
  }

  dateEvidence(entityId: string, fieldName: 'issue_date' | 'expiry_date', canonical: string | null): string | null {
    const raw = this.getFieldExtraction('quotation', entityId, fieldName)?.extracted_value;
    return typeof raw === 'string' && raw && raw !== canonical ? raw : null;
  }

  // FR-014: Keyboard Navigation through flagged fields
  handleKeyboardEvent(event: KeyboardEvent): void {
    const isNext =
      event.altKey &&
      (event.key === 'n' ||
        event.key === 'N' ||
        event.key === 'KeyN' ||
        event.code === 'KeyN');
    const isPrev =
      event.altKey &&
      (event.key === 'p' ||
        event.key === 'P' ||
        event.key === 'KeyP' ||
        event.code === 'KeyP');

    if (isNext) {
      event.preventDefault();
      event.stopPropagation();
      (document.activeElement as HTMLElement)?.blur?.();
      this.nextFlaggedField();
    } else if (isPrev) {
      event.preventDefault();
      event.stopPropagation();
      (document.activeElement as HTMLElement)?.blur?.();
      this.prevFlaggedField();
    }
  }

  nextFlaggedField(): void {
    const flagged = this.flaggedFields();
    if (flagged.length === 0) return;

    const nextIdx = (this.currentFlaggedIndex() + 1) % flagged.length;
    this.currentFlaggedIndex.set(nextIdx);
    const target = flagged[nextIdx];
    this.activeExtraction.set(target.extraction);
    this.scrollToField(target.id);
  }

  prevFlaggedField(): void {
    const flagged = this.flaggedFields();
    if (flagged.length === 0) return;

    const prevIdx = (this.currentFlaggedIndex() - 1 + flagged.length) % flagged.length;
    this.currentFlaggedIndex.set(prevIdx);
    const target = flagged[prevIdx];
    this.activeExtraction.set(target.extraction);
    this.scrollToField(target.id);
  }

  private scrollToField(extractionId: string): void {
    setTimeout(() => {
      const el = document.getElementById(`field-${extractionId}`);
      if (!el) return;
      el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      el.focus();
      const ff = el.querySelector('mat-form-field') as HTMLElement | null;
      const target = ff ?? el;
      target.classList.add('flagged-highlight');
      setTimeout(() => target.classList.remove('flagged-highlight'), 2000);
    }, 300);
  }

  downloadDocument(): void {
    const documentId = this.quotation()?.document.id;
    if (!documentId) return;

    const downloadWindow = window.open('about:blank', '_blank');
    if (downloadWindow) {
      downloadWindow.opener = null;
    }

    this.api.getDocumentDownloadUrl(documentId, 'attachment').subscribe({
      next: ({ download_url }) => {
        if (downloadWindow) {
          downloadWindow.location.href = download_url;
        } else {
          window.location.href = download_url;
        }
      },
      error: (err: unknown) => {
        downloadWindow?.close();
        this.handleError(err);
      },
    });
  }

  onNotesChange(value: string): void {
    this.reviewerNotes.set(value);
  }

  private buildReviewPatch(corrections: FieldCorrection[]): QuotationReviewPatch {
    const q = this.quotation();
    const patch: Record<string, unknown> = {
      supplier_id: this.selectedSupplierId(),
      reviewer_notes: this.reviewerNotes() || null,
      corrections,
      add_lines: this.pendingNewLines(),
      remove_line_ids: Array.from(this.pendingRemoveLineIds()),
    };
    if (this.pendingQuotationCurrency() !== undefined) {
      patch['currency'] = this.pendingQuotationCurrency();
    }
    if (this.pendingPricesIncludeVat() !== undefined) {
      patch['prices_include_vat'] = this.pendingPricesIncludeVat();
    } else {
      const fe = q ? this.getFieldExtraction('quotation', q.id, 'prices_include_vat') : null;
      if (fe && this.pendingCorrections().has(fe.id)) {
        patch['prices_include_vat'] = Boolean(this.pendingCorrections().get(fe.id));
      }
    }
    if (this.pendingVatRate() !== undefined && this.pendingVatRate() !== null) {
      patch['vat_rate'] = this.pendingVatRate();
    } else {
      const fe = q ? this.getFieldExtraction('quotation', q.id, 'vat_rate') : null;
      if (fe && this.pendingCorrections().has(fe.id)) {
        const value = this.pendingCorrections().get(fe.id);
        if (typeof value === 'string') patch['vat_rate'] = value;
      }
    }
    return patch as QuotationReviewPatch;
  }

  saveCorrections(): void {
    const q = this.quotation();
    if (!q || this.invalidVatRate()) return;

    this.isSaving.set(true);
    this.errorMessage.set(null);
    this.confirmBlockedReason.set(null);

    const corrections: FieldCorrection[] = [];
    for (const [field_extraction_id, corrected_value] of this.pendingCorrections().entries()) {
      corrections.push({ field_extraction_id, corrected_value });
    }

    this.api
      .patchQuotation(q.id, this.buildReviewPatch(corrections))
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
        next: (updated) => {
          this.quotation.set(updated);
          this.selectedSupplierId.set(updated.supplier_id || null);
          this.pendingCorrections.set(new Map());
          this.pendingQuotationCurrency.set(undefined);
          this.pendingPricesIncludeVat.set(undefined);
          this.pendingVatRate.set(undefined);
          this.pendingNewLines.set([]);
          this.pendingRemoveLineIds.set(new Set());
          this.isSaving.set(false);
          this.loadAuditTrail(updated.id);
          this.snackBar.open(
            this.translate.instant('quotations.review.actions.saveSuccess'),
            undefined,
            { duration: 3000 },
          );
        },
        error: (err: unknown) => {
          this.isSaving.set(false);
          this.handleError(err);
        },
      });
  }

  requestConfirm(): void {
    if (this.invalidVatRate()) return;
    if (!this.selectedSupplierId()) {
      this.confirmBlockedReason.set(
        this.translate.instant('quotations.review.actions.confirmBlockedMissingSupplier'),
      );
      return;
    }
    this.confirmDialogVisible.set(true);
  }

  cancelConfirm(): void {
    this.confirmDialogVisible.set(false);
  }

  confirmQuotation(): void {
    const q = this.quotation();
    if (!q || this.invalidVatRate()) return;

    this.confirmDialogVisible.set(false);
    this.isConfirming.set(true);
    this.errorMessage.set(null);
    this.confirmBlockedReason.set(null);

    const supplierNeedsSaving = q.supplier_id !== this.selectedSupplierId();
    const notesNeedSaving = this.reviewerNotes() !== (q.reviewer_notes || '');
    const lineChangesNeedSaving =
      this.pendingNewLines().length > 0 || this.pendingRemoveLineIds().size > 0;
    const currencyNeedsSaving = this.pendingQuotationCurrency() !== undefined;
    const vatInclusiveNeedsSaving = this.pendingPricesIncludeVat() !== undefined;
    const vatRateNeedsSaving = this.pendingVatRate() !== undefined;
    if (
      this.pendingCorrections().size > 0 ||
      currencyNeedsSaving ||
      supplierNeedsSaving ||
      notesNeedSaving ||
      lineChangesNeedSaving ||
      vatInclusiveNeedsSaving ||
      vatRateNeedsSaving
    ) {
      const corrections: FieldCorrection[] = [];
      for (const [field_extraction_id, corrected_value] of this.pendingCorrections().entries()) {
        corrections.push({ field_extraction_id, corrected_value });
      }

      this.api
        .patchQuotation(q.id, this.buildReviewPatch(corrections))
        .pipe(takeUntil(this.cancelLoads$))
        .subscribe({
          next: (updated) => {
            this.quotation.set(updated);
            this.pendingCorrections.set(new Map());
            this.pendingQuotationCurrency.set(undefined);
            this.pendingPricesIncludeVat.set(undefined);
            this.pendingVatRate.set(undefined);
            this.pendingNewLines.set([]);
            this.pendingRemoveLineIds.set(new Set());
            this.executeConfirm(q.id);
          },
          error: (err: unknown) => {
            this.isConfirming.set(false);
            this.handleError(err);
          },
        });
    } else {
      this.executeConfirm(q.id);
    }
  }

  refuseQuotation(): void {
    const q = this.quotation();
    if (!q) return;

    const dialogRef = this.dialog.open(CatalogueConfirmDialogComponent, {
      width: '440px',
      data: {
        titleKey: 'quotations.review.refuseConfirm.title',
        messageKey: 'quotations.review.refuseConfirm.message',
        confirmKey: 'quotations.review.refuseConfirm.confirm',
        cancelKey: 'quotations.review.refuseConfirm.cancel',
        isDestructive: true,
      },
    });

    dialogRef.afterClosed().subscribe((confirmed) => {
      if (!confirmed) return;
      this.executeRefuseQuotation(q.id);
    });
  }

  private executeRefuseQuotation(quotationId: string): void {
    this.isRefusing.set(true);
    this.errorMessage.set(null);

    this.api
      .refuseQuotation(quotationId)
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
        next: () => {
          this.isRefusing.set(false);
          this.loadQuotation(quotationId);
          this.snackBar.open(
            this.translate.instant('quotations.review.actions.refuseSuccess'),
            undefined,
            { duration: 4000 },
          );
        },
        error: (err: unknown) => {
          this.isRefusing.set(false);
          this.handleError(err);
        },
      });
  }

  archiveQuotation(): void {
    const q = this.quotation();
    if (!q) return;

    if (this.hasPendingReviewChanges()) {
      const dialogRef = this.dialog.open(CatalogueConfirmDialogComponent, {
        width: '440px',
        data: {
          titleKey: 'quotations.review.unsavedChanges.title',
          messageKey: 'quotations.review.unsavedChanges.message',
          confirmKey: 'quotations.review.unsavedChanges.confirm',
          cancelKey: 'quotations.review.unsavedChanges.cancel',
          isDestructive: true,
        },
      });
      dialogRef.afterClosed().subscribe((discardConfirmed) => {
        if (!discardConfirmed) return;
        this.proceedWithArchive(q);
      });
      return;
    }

    this.proceedWithArchive(q);
  }

  private proceedWithArchive(q: QuotationDetail): void {
    this.confirmWithDialog('quotations.review.archiveDialog').subscribe((confirmed) => {
      if (!confirmed) return;
      this.executeArchive(q);
    });
  }

  private executeArchive(q: QuotationDetail): void {
    this.isArchiving.set(true);
    this.errorMessage.set(null);

    this.api
      .archiveQuotation(q.id)
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
        next: () => {
          this.isArchiving.set(false);
          this.leavingAfterArchive = true;
          // Undo belongs to the snackbar and must survive navigation destroying this component.
          this.snackBar.open(
            this.translate.instant('quotations.review.archived'),
            this.translate.instant('quotations.review.undo'),
            { duration: 8000 },
          ).onAction().pipe(take(1)).subscribe(() => {
            this.api.restoreQuotation(q.id).subscribe({
              next: () => {
                this.router.navigate(['/quotations', q.id, 'review']);
                this.snackBar.open(this.translate.instant('quotations.review.restored'), undefined, {
                  duration: 3000,
                });
              },
              error: () => {
                this.snackBar.open(this.translate.instant('quotations.review.restoreFailed'), undefined, {
                  duration: 3000,
                });
              },
            });
          });
          this.router.navigate(['/quotations']);
        },
        error: (err: unknown) => {
          this.isArchiving.set(false);
          this.leavingAfterArchive = false;
          this.handleError(err);
        },
      });
  }

  retryExtraction(): void {
    const q = this.quotation();
    if (!q) return;
    this.confirmWithDialog('quotations.review.retryDialog').subscribe((confirmed) => {
      if (!confirmed) return;
      this.executeRetryExtraction(q);
    });
  }

  private confirmWithDialog(keyPrefix: string): Observable<boolean> {
    return this.dialog
      .open(CatalogueConfirmDialogComponent, {
        width: '440px',
        data: {
          titleKey: `${keyPrefix}.title`,
          messageKey: `${keyPrefix}.message`,
          confirmKey: `${keyPrefix}.confirm`,
          cancelKey: `${keyPrefix}.cancel`,
        },
      })
      .afterClosed();
  }

  private executeRetryExtraction(q: QuotationDetail): void {
    this.isRetryingExtraction.set(true);
    this.errorMessage.set(null);

    this.api
      .retryExtraction(q.id)
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
      next: (updated) => {
        this.isRetryingExtraction.set(false);
        this.quotation.update((curr) => (curr ? { ...curr, status: updated.status } : null));
        this.startExtractionPolling(updated.id);
      },
      error: (err: unknown) => {
        this.isRetryingExtraction.set(false);
        this.handleError(err);
      },
    });
  }

  onReplaceDocumentSelected(event: Event): void {
    if (this.isConfirming()) return;
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;

    const q = this.quotation();
    if (!q) return;

    const mimeType = file.type as import('../../../core/api/models').PresignMimeType;
    if (!mimeType) {
      this.errorMessage.set(this.translate.instant('quotations.review.replaceDocument.unsupportedType'));
      return;
    }

    this.isReplacingDocument.set(true);
    this.errorMessage.set(null);

    this.api
      .presignDocument({ filename: file.name, mime_type: mimeType, size_bytes: file.size })
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
      next: (presign) => {
        this.api
          .uploadFileToStorage(presign.upload_url, file, presign.upload_fields)
          .pipe(takeUntil(this.cancelLoads$))
          .subscribe({
          next: () => {
            this.api
              .replaceDocument(q.id, presign.document_id)
              .pipe(takeUntil(this.cancelLoads$))
              .subscribe({
              next: (updated) => {
                this.isReplacingDocument.set(false);
                this.quotation.update((curr) => (curr ? { ...curr, status: updated.status } : null));
                this.startExtractionPolling(q.id);
                this.snackBar.open(
                  this.translate.instant('quotations.review.replaceDocument.success'),
                  undefined,
                  { duration: 3000 },
                );
              },
              error: (err: unknown) => {
                this.isReplacingDocument.set(false);
                this.handleError(err);
              },
            });
          },
          error: (err: unknown) => {
            this.isReplacingDocument.set(false);
            this.handleError(err);
          },
        });
      },
      error: (err: unknown) => {
        this.isReplacingDocument.set(false);
        this.handleError(err);
      },
    });
  }

  exportQuotation(): void {
    const q = this.quotation();
    if (!q) return;

    this.isExporting.set(true);
    this.errorMessage.set(null);

    this.api
      .exportQuotation(q.id)
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
      next: (blob) => {
        const url = window.URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `quotation-${q.id}.csv`;
        link.click();
        window.URL.revokeObjectURL(url);
        this.isExporting.set(false);
        this.loadAuditTrail(q.id);
      },
      error: (err: unknown) => {
        this.isExporting.set(false);
        this.handleError(err);
      },
    });
  }

  canRetryExtraction(q: QuotationDetail): boolean {
    return q.status === 'extracted' || q.status === 'in_review';
  }

  computeLineTotal(line: QuotationDetail['lines'][number]): string | null {
    const amounts = this.effectiveLineAmounts(line);
    if (amounts.quantity === null || amounts.unitPrice === null) return null;
    return this.calculateLineTotal({
      ...amounts,
      quantity: amounts.quantity,
      unitPrice: amounts.unitPrice,
    }).toFixed(2);
  }

  private hasEffectiveLineVat(): boolean {
    const q = this.quotation();
    if (!q) return false;
    return q.lines.some((line) => {
      if (this.pendingRemoveLineIds().has(line.id)) return false;
      return this.effectiveLineAmounts(line).vatRate > 0;
    });
  }

  private effectiveLineAmounts(line: QuotationDetail['lines'][number]): EffectiveLineAmounts {
    return {
      quantity: this.effectiveNumericLineValue(line, 'quantity', line.quantity, null),
      unitPrice: this.effectiveNumericLineValue(line, ['unit_price_amount', 'unit_price'], line.unit_price, null),
      deliveryFee: this.effectiveNumericLineValue(line, ['delivery_fee_amount', 'delivery_fee'], line.delivery_fee, 0) ?? 0,
      discount: this.effectiveNumericLineValue(line, ['discount_amount', 'discount'], line.discount, 0) ?? 0,
      vatRate: this.effectiveNumericLineValue(line, 'vat_rate', line.vat_rate, 0) ?? 0,
    };
  }

  private effectiveNumericLineValue(
    line: QuotationDetail['lines'][number],
    fieldNames: string | readonly string[],
    defaultValue: unknown,
    fallback: number | null,
  ): number | null {
    const names = typeof fieldNames === 'string' ? [fieldNames] : fieldNames;
    for (const fieldName of names) {
      const extraction = this.getFieldExtraction('quotation_line', line.id, fieldName);
      if (extraction && this.pendingCorrections().has(extraction.id)) {
        return this.parseNumericInput(this.pendingCorrections().get(extraction.id), fallback);
      }
      if (extraction && extraction.corrected_value !== null && extraction.corrected_value !== undefined) {
        return this.parseNumericInput(extraction.corrected_value, fallback);
      }
    }
    return this.parseNumericInput(defaultValue, fallback);
  }

  private parseNumericInput(value: unknown, fallback: number | null): number | null {
    const parsed = parseMoneyInput(this.moneyAmount(value));
    return parsed !== null ? Number(parsed) : fallback;
  }

  private moneyAmount(value: unknown): string | number | null {
    if (this.isMoney(value)) return value.amount;
    return typeof value === 'string' || typeof value === 'number' ? value : null;
  }

  private isMoney(value: unknown): value is Money {
    return (
      typeof value === 'object' &&
      value !== null &&
      'amount' in value &&
      typeof value.amount === 'string'
    );
  }

  private calculateLineTotal(amounts: EffectiveLineAmounts & { quantity: number; unitPrice: number }): number {
    const lineNet = amounts.quantity * amounts.unitPrice + amounts.deliveryFee - amounts.discount;
    // A VAT-inclusive quote's prices already contain the rate (ADR-021): mirror the server.
    if (this.effectivePricesIncludeVat(this.quotation())) return lineNet;
    return lineNet * (1 + amounts.vatRate);
  }

  revertToAiValue(feId: string): void {
    const current = new Map(this.pendingCorrections());
    current.delete(feId);
    this.pendingCorrections.set(current);
  }

  toDate(value: unknown): Date | null {
    if (typeof value !== 'string') return null;
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
    if (!match) return null;
    const [, year, month, day] = match;
    const date = new Date(Number(year), Number(month) - 1, Number(day));
    return date.getFullYear() === Number(year) && date.getMonth() === Number(month) - 1 && date.getDate() === Number(day)
      ? date
      : null;
  }

  isRawDateEvidence(value: unknown): value is string {
    return typeof value === 'string' && value.length > 0 && this.toDate(value) === null;
  }

  rawDateEvidence(value: unknown): string | null {
    return this.isRawDateEvidence(value) ? value : null;
  }

  toIsoDate(date: Date | null): string {
    return date ? formatIsoDate(date) : '';
  }

  private executeConfirm(quotationId: string): void {
    const previousQuotationId = this.isRequote() ? this.selectedPreviousQuotationId() : null;

    this.api
      .confirmQuotation(quotationId, {
        previous_quotation_id: previousQuotationId,
        acknowledge_mismatch: this.mismatchAcknowledged() || undefined,
      })
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
        next: (confirmed) => {
          this.isConfirming.set(false);
          this.showNextStep.set(true);
          afterNextRender(() => {
            this.nextStepCard()?.nativeElement.scrollIntoView?.({
              block: 'center',
              behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
            });
            this.nextStepMatchLines()?.nativeElement.focus({ preventScroll: true });
          }, { injector: this.injector });
          this.quotation.update((current) =>
            current
              ? {
                  ...current,
                  status: confirmed.status,
                  reviewed_by: confirmed.reviewed_by,
                  reviewed_at: confirmed.reviewed_at,
                }
              : null,
          );
          this.loadQuotation(confirmed.id, { silent: true });
          this.api.getQuotationMatches(confirmed.id)
            .pipe(takeUntil(this.cancelLoads$))
            .subscribe({ error: (err: unknown) => this.setMatchingSetupError(err) });
          this.snackBar.open(
            this.translate.instant('quotations.review.actions.confirmSuccess'),
            undefined,
            { duration: 4000 },
          );
        },
        error: (err: unknown) => {
          this.isConfirming.set(false);
          if (err instanceof HttpErrorResponse && err.status === 409) {
            const apiError = err.error as ApiError | undefined;
            const reason = String(apiError?.details?.['reason'] ?? 'unknown');
            this.confirmBlockedReason.set(this.translate.instant(this.conflictKey(reason)));
            if (reason === 'low_confidence_unresolved') {
              const fields = apiError?.details?.['fields'];
              const first = Array.isArray(fields) ? fields[0] as { id?: string } | undefined : undefined;
              if (first?.id) {
                this.activeExtraction.set(this.quotation()?.field_extractions.find((field) => field.id === first.id) ?? null);
                setTimeout(() => document.getElementById(`flagged-${first.id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 0);
              }
            }
          } else {
            this.handleError(err);
          }
        },
      });
  }

  initializeMatching(quotationId = this.quotationId()): void {
    if (!quotationId || this.matchingSetupStatus() === 'loading') return;
    this.matchingSetupStatus.set('loading');
    this.matchingSetupError.set(null);
    this.api
      .getQuotationMatches(quotationId)
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
      next: () => {
        this.matchingSetupStatus.set('idle');
        void this.router.navigate(['/matching'], { queryParams: { quotation_id: quotationId } });
      },
      error: (err: unknown) => {
        this.setMatchingSetupError(err);
      },
    });
  }

  private setMatchingSetupError(err: unknown): void {
    this.matchingSetupStatus.set('error');
    const apiError = err instanceof HttpErrorResponse ? (err.error as ApiError | undefined) : null;
    this.matchingSetupError.set(
      apiError?.message ?? this.translate.instant('quotations.review.matchingSetup.error'),
    );
  }

  showAddLineForm(): void {
    this.isAddingLine.set(true);
    this.newLineText.set('');
    this.newLineQuantity.set('');
    this.newLinePriceAmount.set('');
  }

  cancelAddLine(): void {
    this.isAddingLine.set(false);
  }

  addNewLine(): void {
    const text = this.newLineText().trim();
    if (!text) return;
    const currency = this.effectiveQuotationCurrency();
    const quantity = parseMoneyInput(this.newLineQuantity());
    const unitPriceAmount = parseMoneyInput(this.newLinePriceAmount());
    const newLine: NewQuotationLine = {
      original_text: text,
      quantity,
      unit_price_amount: unitPriceAmount,
      unit_price_currency: unitPriceAmount ? currency : null,
    };
    this.pendingNewLines.update(lines => [...lines, newLine]);
    this.isAddingLine.set(false);
  }

  markLineForRemoval(lineId: string): void {
    this.pendingRemoveLineIds.update(ids => {
      const next = new Set(ids);
      next.add(lineId);
      return next;
    });
  }

  unmarkLineForRemoval(lineId: string): void {
    this.pendingRemoveLineIds.update(ids => {
      const next = new Set(ids);
      next.delete(lineId);
      return next;
    });
  }

  createRequote(): void {
    const id = this.quotationId();
    this.router.navigate(['/quotations/upload'], {
      queryParams: { requote_from: id },
    });
  }

  formatConfidence(score: string | number): number {
    const num = typeof score === 'string' ? parseFloat(score) : score;
    return Math.round(num * 100);
  }

  startExtractionPolling(quotationId = this.quotationId()): void {
    this.stopExtractionPolling();
    this.isPollingExtraction.set(true);
    this.extractionPollTimedOut.set(false);
    this.pollAttemptCount = 0;
    this.consecutivePollErrors = 0;

    this.pollForExtraction(quotationId);
  }

  private pollForExtraction(quotationId: string): void {
    this.pollAttemptCount++;
    if (this.pollAttemptCount > this.MAX_POLL_ATTEMPTS) {
      this.stopExtractionPolling();
      this.extractionPollTimedOut.set(true);
      return;
    }

    this.extractionPollSub = this.api
      .getQuotation(quotationId)
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe({
        next: (q) => {
          this.consecutivePollErrors = 0;
          if (q.status !== 'pending' && q.status !== 'extracting') {
            this.stopExtractionPolling();
            this.extractionPollTimedOut.set(false);
            this.loadQuotation(q.id, { silent: true });
            return;
          }
          const previousDocumentId = this.quotation()?.document.id;
          this.quotation.set(q);
          if (q.document.id !== previousDocumentId) {
            this.loadDocumentPreview(q.document.id);
          }
          this.scheduleNextPoll(quotationId);
        },
        error: (err: unknown) => {
          this.consecutivePollErrors++;
          if (this.consecutivePollErrors >= this.MAX_CONSECUTIVE_ERRORS) {
            this.stopExtractionPolling();
            this.handleError(err);
            return;
          }
          this.scheduleNextPoll(quotationId);
        },
      });
  }

  private scheduleNextPoll(quotationId: string): void {
    this.extractionPollSub = timer(this.POLL_INTERVAL_MS)
      .pipe(takeUntil(this.cancelLoads$))
      .subscribe(() => {
        this.pollForExtraction(quotationId);
      });
  }

  stopExtractionPolling(): void {
    this.extractionPollSub?.unsubscribe();
    this.extractionPollSub = null;
    this.isPollingExtraction.set(false);
  }

  canDeactivate(): Observable<boolean> | boolean {
    if (this.leavingAfterArchive) {
      return true;
    }
    const isMutationInFlight = this.isSaving() || this.isConfirming();
    if (!this.hasPendingReviewChanges() && !isMutationInFlight) {
      return true;
    }
    const dialogRef = this.dialog.open(CatalogueConfirmDialogComponent, {
      width: '440px',
      data: {
        titleKey: 'quotations.review.unsavedChanges.title',
        messageKey: 'quotations.review.unsavedChanges.message',
        confirmKey: 'quotations.review.unsavedChanges.confirm',
        cancelKey: 'quotations.review.unsavedChanges.cancel',
        isDestructive: true,
      },
    });
    return dialogRef.afterClosed().pipe(map((res) => !!res));
  }

  @HostListener('window:beforeunload', ['$event'])
  onBeforeUnload(event: BeforeUnloadEvent): void {
    if (this.hasPendingReviewChanges() || this.isSaving() || this.isConfirming()) {
      event.preventDefault();
      event.returnValue = '';
    }
  }

  private handleError(err: unknown): void {
    if (err instanceof HttpErrorResponse) {
      const apiError = err.error as ApiError | undefined;
      this.errorTraceId.set(apiError?.trace_id ?? null);
      if (err.status === 409) {
        this.errorMessage.set(this.translate.instant(this.conflictKey(apiError?.details?.['reason'], 'conflict')));
        return;
      }
      this.errorMessage.set(
        apiError?.message ??
          err.message ??
          this.translate.instant('quotations.review.actions.genericError'),
      );
      return;
    }
    this.errorMessage.set(this.translate.instant('quotations.review.actions.genericError'));
  }
}
