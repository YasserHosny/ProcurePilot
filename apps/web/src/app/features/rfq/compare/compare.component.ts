import { Component, OnInit, OnChanges, SimpleChanges, DestroyRef, Output, EventEmitter, inject, signal, computed, input, model, ChangeDetectionStrategy } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Subject, forkJoin, of, catchError, tap, switchMap, take, takeUntil } from 'rxjs';

import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { HttpErrorResponse } from '@angular/common/http';
import { MatCardModule } from '@angular/material/card';
import { MatButtonModule } from '@angular/material/button';
import { MatChipsModule } from '@angular/material/chips';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { MatTableModule } from '@angular/material/table';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatIconModule } from '@angular/material/icon';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { ApiService } from '../../../core/api/api.service';
import { RfqActionKeys, RfqApi, RfqDetail, RfqGuardrail, RfqGuardrailEvaluation, RfqResponseComparison, RfqResponseLineComparison } from '../rfq-api';
import { FormatService } from '../../../core/format/format.service';
import { FormatMoneyPipe } from '../../../core/format/money.pipe';
import { FormatDatePipe } from '../../../core/format/date.pipe';
import type { ApiError, Branch } from '../../../core/api/models';
import { SessionService } from '../../../core/auth/session.service';
import { parseIsoDateLocal, toIsoDate } from '../../../core/format/iso-date';
import { CatalogueConfirmDialogComponent } from '../../catalogue/confirm-dialog/confirm-dialog.component';

const LAST_BRANCH_STORAGE_PREFIX = 'pp.rfq.lastBranchId.';
// Money is compared in 1/10 000ths so totals like 4,830 − 4,770 come out exact.
const MINOR_UNITS = 10_000;

@Component({
  selector: 'app-rfq-compare',
  standalone: true,
  imports: [
    FormsModule,
    RouterModule,
    MatCardModule,
    MatButtonModule,
    MatChipsModule,
    MatDialogModule,
    MatTableModule,
    MatSnackBarModule,
    MatSelectModule,
    MatFormFieldModule,
    MatProgressSpinnerModule,
    MatIconModule,
    TranslatePipe,
    FormatMoneyPipe,
    FormatDatePipe
],
  templateUrl: './compare.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './compare.component.scss',
})
export class CompareComponent implements OnInit, OnChanges {
  private readonly actionKeys = new RfqActionKeys();
  readonly embedded = input<boolean>(false);
  readonly rfqId = model<string>('');

  @Output() readonly responseCountChange = new EventEmitter<number | null>();

  private readonly destroyRef = inject(DestroyRef);
  private readonly loadTrigger$ = new Subject<string>();

  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly api = inject(ApiService);
  private readonly rfqApi = inject(RfqApi);
  private readonly session = inject(SessionService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly translate = inject(TranslateService);
  private readonly formatService = inject(FormatService);

  readonly rfqDetail = signal<RfqDetail | null>(null);
  readonly isLoading = signal<boolean>(false);
  readonly responses = signal<RfqResponseComparison[]>([]);
  readonly branches = signal<readonly Branch[]>([]);
  readonly selectedBranchId = signal<string>('');
  readonly requiredByDate = signal<Date | null>(null);
  readonly supplierNames = signal<Record<string, string>>({});
  readonly productNames = signal<Record<string, string>>({});
  readonly errorMessage = signal<string | null>(null);
  readonly guardrails = signal<readonly RfqGuardrail[]>([]);
  readonly currentMembershipId = signal<string | null>(null);
  readonly isSplitting = signal<boolean>(false);
  readonly preparing = signal<string | null>(null);
  readonly sending = signal<boolean>(false);
  readonly branchesError = signal<boolean>(false);
  readonly rfqDetailError = signal<boolean>(false);
  private splitIdempotencyKey: string | null = null;
  private readonly supplierLookups = new Set<string>();
  private readonly productLookups = new Set<string>();

  readonly isWriter = computed<boolean>(() => this.session.hasRole('owner', 'buyer'));
  readonly isConverted = computed<boolean>(() => this.rfqDetail()?.rfq.status === 'converted');
  readonly isCancelled = computed<boolean>(() => this.rfqDetail()?.rfq.status === 'cancelled');
  readonly isExpired = computed<boolean>(() => this.rfqDetail()?.rfq.status === 'expired');

  /**
   * How the split saving is worded: an offer while a split is still possible, a record of what
   * was missed once it is not, and nothing when the split itself converted the RFQ (it was taken).
   */
  readonly splitSavingMode = computed<'offer' | 'missed' | null>(() => {
    const detail = this.rfqDetail();
    if (this.isConverted() && detail?.request_group_id) return null;
    return this.isConverted() || this.isCancelled() || this.isExpired() ? 'missed' : 'offer';
  });

  readonly splitEligibility = computed<{
    canSplit: boolean;
    reason: 'rfq_cancelled' | 'rfq_expired' | 'needs_two_matched' | 'mixed_currency' | 'reply_mixed_currency' | null;
    unmatchedCount: number;
    unmatchedQuotationIds: string[];
  }>(() => {
    if (this.isCancelled() || this.isExpired() || this.isConverted()) {
      return {
        canSplit: false,
        reason: this.isCancelled() ? 'rfq_cancelled' : this.isExpired() ? 'rfq_expired' : null,
        unmatchedCount: 0,
        unmatchedQuotationIds: [],
      };
    }
    const responses = this.responses();
    const nonRefused = responses.filter((r) => r.quotation_status !== 'refused');
    const eligibleReplies = nonRefused.filter(
      (r) => r.quotation_status === 'reviewed' && r.lines.length > 0 && r.lines.every((l) => !l.pending_match),
    );
    const eligibleSuppliers = new Set(eligibleReplies.map((r) => r.supplier_id));

    let totalUnmatched = 0;
    const unmatchedQuoteIds: string[] = [];
    for (const r of nonRefused) {
      const pendingLines = r.lines.filter((l) => l.pending_match);
      if (pendingLines.length > 0) {
        totalUnmatched += pendingLines.length;
        if (!unmatchedQuoteIds.includes(r.quotation_id)) {
          unmatchedQuoteIds.push(r.quotation_id);
        }
      }
    }

    if (eligibleSuppliers.size < 2) {
      return {
        canSplit: false,
        reason: 'needs_two_matched',
        unmatchedCount: totalUnmatched,
        unmatchedQuotationIds: unmatchedQuoteIds,
      };
    }

    if (eligibleReplies.some((r) => this.hasMixedCurrencies(r))) {
      return {
        canSplit: false,
        reason: 'reply_mixed_currency',
        unmatchedCount: 0,
        unmatchedQuotationIds: [],
      };
    }

    const currencies = new Set(eligibleReplies.map((r) => this.responseCurrency(r)).filter(Boolean));
    if (currencies.size > 1) {
      return {
        canSplit: false,
        reason: 'mixed_currency',
        unmatchedCount: 0,
        unmatchedQuotationIds: [],
      };
    }

    return {
      canSplit: true,
      reason: null,
      unmatchedCount: 0,
      unmatchedQuotationIds: [],
    };
  });

  constructor() {
    this.loadTrigger$.pipe(
      takeUntilDestroyed(this.destroyRef),
      tap(() => {
        this.isLoading.set(true);
        this.errorMessage.set(null);
        this.rfqDetailError.set(false);
        this.responses.set([]);
        this.rfqDetail.set(null);
        this.responseCountChange.emit(null);
      }),
      switchMap((id) =>
        forkJoin({
          detail: this.rfqApi.getRfq(id).pipe(
            catchError((err: unknown) => of({ __error: true, err })),
          ),
          responses: this.rfqApi.listResponses(id).pipe(
            catchError((err: unknown) => of({ __error: true, err })),
          ),
        }),
      ),
    ).subscribe(({ detail, responses }) => {
      this.isLoading.set(false);

      if (detail && '__error' in detail) {
        this.rfqDetail.set(null);
        this.rfqDetailError.set(true);
      } else if (detail) {
        this.rfqDetail.set(detail);
        this.rfqDetailError.set(false);
        const parsedNeededBy = parseIsoDateLocal(detail.rfq.needed_by_date);
        if (parsedNeededBy) {
          this.requiredByDate.set(parsedNeededBy);
        }
        this.applyBranchPreselection();
      }

      if ('__error' in responses) {
        this.responses.set([]);
        this.responseCountChange.emit(null);
        const err = responses.err;
        if (err instanceof HttpErrorResponse) {
          const apiError = err.error as ApiError | undefined;
          this.errorMessage.set(apiError?.message ?? err.message);
        } else {
          this.errorMessage.set(this.translate.instant('rfq.compare.loadError'));
        }
      } else {
        this.responses.set(responses.items);
        this.responseCountChange.emit(responses.items.length);
        if (this.session.hasRole('owner')) {
          this.rfqApi.listGuardrails().subscribe({
            next: (guardrails) => this.guardrails.set(guardrails),
          });
        }
        this.resolveSuppliers();
        this.resolveProducts();
      }
    });
  }

  supplierName(response: RfqResponseComparison): string {
    return response.supplier_name?.trim() || this.supplierNames()[response.supplier_id]
      || this.translate.instant('rfq.compare.unknownSupplier');
  }

  productName(response: RfqResponseComparison, line: RfqResponseLineComparison): string {
    const cost = response.rfq_landed_costs?.find((item) => item.workspace_product_id === line.workspace_product_id);
    const name = line.product_name?.trim() || cost?.product_name?.trim()
      || (line.workspace_product_id && this.productNames()[line.workspace_product_id]);
    const variant = line.product_variant?.trim() || cost?.product_variant?.trim();
    if (name) return variant ? `${name} (${variant})` : name;
    return this.translate.instant('rfq.compare.unknownProduct');
  }

  formatQuantity(value: string | number): string { return this.formatService.formatExactQuantity(value); }

  /** «Waiting for 1 of 2 suppliers to reply (needed by …)» (PPS-244); other reasons take no values. */
  /** PPS-148: the first guardrail held because a split saves more than its threshold. */
  readonly splitHold = computed(() => this.responses()
    .flatMap((response) => response.guardrail_evaluations ?? [])
    .find((evaluation) => evaluation.reason === 'split_cheaper' && evaluation.split_saving_amount) ?? null);

  guardrailReasonParams(evaluation: RfqGuardrailEvaluation): Record<string, string> {
    if (evaluation.reason === 'split_cheaper') {
      return {
        saving: this.formatService.formatMoney({
          amount: evaluation.split_saving_amount ?? '0',
          currency: evaluation.split_saving_currency ?? '',
        }),
        percent: this.formatService.formatNumber(Number(evaluation.split_saving_pct ?? 0) * 100, {
          maximumFractionDigits: 1,
        }),
      };
    }
    if (evaluation.reason !== 'awaiting_replies') return {};
    const neededBy = this.rfqDetail()?.rfq.needed_by_date;
    return {
      awaiting: this.formatService.formatNumber(evaluation.awaiting_reply_count ?? 0),
      total: this.formatService.formatNumber(evaluation.recipient_count ?? 0),
      date: neededBy ? this.formatService.formatDate(neededBy) : '',
    };
  }

  hasMixedCurrencies(response: RfqResponseComparison): boolean {
    const currencies = new Set(
      response.lines
        .map((line) => line.quoted_unit_price_currency?.trim().toUpperCase())
        .filter((c): c is string => Boolean(c)),
    );
    return currencies.size > 1;
  }

  responseTotal(response: RfqResponseComparison): number | null {
    if (this.hasMixedCurrencies(response)) {
      return null;
    }
    return response.lines.reduce((sum, line) => {
      const qty = Number(line.quoted_quantity) || 0;
      const price = Number(line.quoted_unit_price_amount) || 0;
      return sum + (qty * price);
    }, 0);
  }

  responseCurrency(response: RfqResponseComparison): string | null {
    if (this.hasMixedCurrencies(response)) {
      return null;
    }
    return response.lines[0]?.quoted_unit_price_currency || '';
  }

  readonly convertedPurchaseRequestId = computed<string | null>(() => {
    const ids = this.rfqDetail()?.converted_purchase_request_ids;
    return ids && ids.length === 1 ? ids[0] : null;
  });

  // Replies whose quoted totals can be compared for «Lowest total»: fully matched, one
  // currency, the same products in the same quantities.
  private readonly comparableResponses = computed<RfqResponseComparison[] | null>(() => {
    const all = this.responses();
    const eligible = all.filter(
      (r) =>
        r.quotation_status !== 'refused' &&
        r.lines.length > 0 &&
        r.lines.every((l) => !l.pending_match) &&
        !this.hasMixedCurrencies(r),
    );
    if (eligible.length < 2) {
      return null;
    }
    const currencies = new Set(eligible.map((r) => this.responseCurrency(r)).filter(Boolean));
    if (currencies.size !== 1) {
      return null;
    }

    const getProductQuantities = (response: RfqResponseComparison): Map<string, number> | null => {
      const map = new Map<string, number>();
      for (const line of response.lines) {
        if (!line.workspace_product_id) {
          return null;
        }
        const qty = Number(line.quoted_quantity);
        if (Number.isNaN(qty)) {
          return null;
        }
        map.set(line.workspace_product_id, (map.get(line.workspace_product_id) ?? 0) + qty);
      }
      return map;
    };

    const baselineMap = getProductQuantities(eligible[0]);
    if (!baselineMap || baselineMap.size === 0) {
      return null;
    }

    for (let i = 1; i < eligible.length; i++) {
      const currentMap = getProductQuantities(eligible[i]);
      if (!currentMap || currentMap.size !== baselineMap.size) {
        return null;
      }
      for (const [productId, baselineQty] of baselineMap.entries()) {
        const currentQty = currentMap.get(productId);
        if (currentQty === undefined || Math.abs(currentQty - baselineQty) > 1e-9) {
          return null;
        }
      }
    }

    return eligible;
  });

  private readonly rfqProductIds = computed(() =>
    new Set((this.rfqDetail()?.lines ?? []).map((line) => line.workspace_product_id)),
  );

  landedTotal(response: RfqResponseComparison): { amount: number; currency: string } | null {
    const products = this.rfqProductIds();
    if (products.size === 0) return null;
    const costs = new Map(
      (response.rfq_landed_costs ?? [])
        .filter((cost) => products.has(cost.workspace_product_id))
        .map((cost) => [cost.workspace_product_id, cost]),
    );
    if (costs.size !== products.size) return null;
    const currencies = new Set([...costs.values()].map((cost) => cost.total_currency));
    if (currencies.size !== 1) return null;
    let total = 0;
    for (const cost of costs.values()) {
      const amount = Number(cost.total_amount);
      if (!Number.isFinite(amount)) return null;
      total += Math.round(amount * MINOR_UNITS);
    }
    return { amount: total / MINOR_UNITS, currency: [...currencies][0] };
  }

  coverageLabel(response: RfqResponseComparison): string | null {
    const products = this.rfqProductIds();
    // A reply still being read, or with lines not matched yet, has unknown coverage, not a gap.
    if (
      response.quotation_status === 'refused' ||
      products.size === 0 ||
      response.lines.length === 0 ||
      response.lines.some((line) => line.pending_match)
    ) {
      return null;
    }
    const covered = new Set(response.lines
      .filter((line) => !line.pending_match && line.workspace_product_id && products.has(line.workspace_product_id))
      .map((line) => line.workspace_product_id)).size;
    return covered < products.size ? this.translate.instant('rfq.compare.coverage', {
      covered: this.formatService.formatNumber(covered),
      total: this.formatService.formatNumber(products.size),
    }) : null;
  }

  /** Spec 026: how the reply arrived — by email, or uploaded and linked by a member. */
  responseSource(response: RfqResponseComparison): string {
    if (response.source !== 'member_link') {
      return this.translate.instant('rfq.compare.sourceEmail');
    }
    return response.linked_by_name
      ? this.translate.instant('rfq.compare.sourceUploaded', { name: response.linked_by_name })
      : this.translate.instant('rfq.compare.sourceUploadedUnnamed');
  }

  /** Why an expired reply has no landed-cost marks: its quote lapsed, so its costs are left out (PPS-241). */
  quoteExpiredNote(response: RfqResponseComparison): string | null {
    if (!response.quote_expired || response.quotation_status === 'refused') {
      return null;
    }
    const note = response.quote_expiry_date
      ? this.translate.instant('rfq.compare.quoteExpired', {
        date: this.formatService.formatDate(response.quote_expiry_date),
      })
      : this.translate.instant('rfq.compare.quoteExpiredUndated');
    // One unpriced reply hides the Lowest landed cost marks on every card; say so where it happens.
    return this.lowestLinePriceKeys().size === 0
      ? `${note} ${this.translate.instant('rfq.compare.quoteExpiredNoMarks')}`
      : note;
  }

  /** Which replies are cheapest, and on which figure: landed totals, or the printed ones as a fallback. */
  private readonly lowestTotal = computed<{ ids: Set<string>; basis: 'landed' | 'printed' | null }>(() => {
    const replies = this.responses().filter(
      (r) => r.quotation_status !== 'refused' && r.lines.length > 0 && r.lines.every((l) => !l.pending_match),
    );
    // A supplier's delivery fee or minimum order is not in a per-product total; only the split prices
    // it (as splitSaving does), so no reply can be called the cheapest while such terms apply.
    if (replies.some((reply) => reply.supplier_terms_apply)) {
      return { ids: new Set<string>(), basis: null };
    }
    const landed = replies.map((reply) => ({ id: reply.id, total: this.landedTotal(reply) }));
    if (landed.length >= 2 && landed.every((entry) => entry.total !== null)
      && new Set(landed.map((entry) => entry.total?.currency)).size === 1) {
      const minimum = Math.min(...landed.map((entry) => Math.round(entry.total!.amount * MINOR_UNITS)));
      return {
        ids: new Set(landed.filter((entry) => Math.round(entry.total!.amount * MINOR_UNITS) === minimum)
          .map((entry) => entry.id)),
        basis: 'landed',
      };
    }
    // Some replies have landed costs and some do not: printed totals would mix VAT bases, so no chip.
    if (replies.some((reply) => (reply.rfq_landed_costs ?? []).length > 0)) {
      return { ids: new Set<string>(), basis: null };
    }

    const eligible = this.comparableResponses();
    if (!eligible) {
      return { ids: new Set<string>(), basis: null };
    }

    const totals = eligible
      .map((r) => {
        const total = this.responseTotal(r);
        return total !== null ? { id: r.id, total } : null;
      })
      .filter((t): t is { id: string; total: number } => t !== null);
    if (totals.length === 0) {
      return { ids: new Set<string>(), basis: null };
    }
    const minTotal = Math.min(...totals.map((t) => t.total));
    const ids = new Set<string>();
    for (const t of totals) {
      if (Math.abs(t.total - minTotal) < 1e-9) {
        ids.add(t.id);
      }
    }
    return { ids, basis: 'printed' };
  });

  readonly lowestTotalResponseIds = computed<Set<string>>(() => this.lowestTotal().ids);
  readonly lowestTotalBasis = computed<'landed' | 'printed' | null>(() => this.lowestTotal().basis);

  hasLowestTotal(response: RfqResponseComparison): boolean {
    return this.lowestTotalResponseIds().has(response.id);
  }

  // Each eligible reply's landed cost for the RFQ's quantity of every RFQ product, in
  // 1/10 000ths of the currency: the figures the RFQ split prices from (rfq_landed_costs).
  // Null unless at least two fully matched replies price every RFQ product in one currency.
  private readonly landedCostGrid = computed<{
    replies: RfqResponseComparison[];
    costs: Map<string, Map<string, number>>;
    productIds: string[];
    currency: string;
  } | null>(() => {
    const productIds = [...new Set((this.rfqDetail()?.lines ?? []).map((l) => l.workspace_product_id))];
    if (productIds.length === 0) {
      return null;
    }
    const replies = this.responses().filter(
      (r) => r.quotation_status !== 'refused' && r.lines.length > 0 && r.lines.every((l) => !l.pending_match),
    );
    if (replies.length < 2) {
      return null;
    }

    const currencies = new Set<string>();
    const costs = new Map<string, Map<string, number>>();
    for (const reply of replies) {
      const byProduct = new Map<string, number>();
      for (const cost of reply.rfq_landed_costs ?? []) {
        const amount = Number(cost.total_amount);
        if (Number.isNaN(amount)) {
          return null;
        }
        byProduct.set(cost.workspace_product_id, Math.round(amount * MINOR_UNITS));
        currencies.add(cost.total_currency);
      }
      if (productIds.some((id) => !byProduct.has(id))) {
        return null;
      }
      costs.set(reply.id, byProduct);
    }
    if (currencies.size !== 1) {
      return null;
    }
    return { replies, costs, productIds, currency: [...currencies][0] };
  });

  private landedCost(replyId: string, productId: string): number {
    return this.landedCostGrid()?.costs.get(replyId)?.get(productId) ?? 0;
  }

  readonly lowestLinePriceKeys = computed<Set<string>>(() => {
    const grid = this.landedCostGrid();
    const keys = new Set<string>();
    if (!grid) {
      return keys;
    }
    for (const productId of grid.productIds) {
      const amounts = grid.replies.map((r) => this.landedCost(r.id, productId));
      const min = Math.min(...amounts);
      if (amounts.every((amount) => amount === min)) {
        continue;
      }
      grid.replies.forEach((reply, i) => {
        if (amounts[i] === min) {
          keys.add(`${reply.id}:${productId}`);
        }
      });
    }
    return keys;
  });

  isLowestLinePrice(response: RfqResponseComparison, line: RfqResponseLineComparison): boolean {
    if (!line.workspace_product_id) {
      return false;
    }
    return this.lowestLinePriceKeys().has(`${response.id}:${line.workspace_product_id}`);
  }

  // The cheapest single supplier against the cheapest supplier per line, both from landed costs.
  // A supplier's delivery fee, minimum order or tiers can cancel that saving, and only the split
  // itself prices them, so the hint stays hidden when any eligible supplier has such terms.
  readonly splitSaving = computed<{ amount: number; currency: string } | null>(() => {
    const grid = this.landedCostGrid();
    if (!grid || grid.replies.some((r) => r.supplier_terms_apply)) {
      return null;
    }
    // The server prices the split from every eligible reply by recorded cost, so with more than one reply per supplier we cannot know which cost it will use.
    if (new Set(grid.replies.map((r) => r.supplier_id)).size !== grid.replies.length) {
      return null;
    }
    const singleTotals = grid.replies.map((r) =>
      grid.productIds.reduce((sum, productId) => sum + this.landedCost(r.id, productId), 0),
    );
    const splitTotal = grid.productIds.reduce(
      (sum, productId) => sum + Math.min(...grid.replies.map((r) => this.landedCost(r.id, productId))),
      0,
    );
    const saving = Math.min(...singleTotals) - splitTotal;
    return saving > 0 ? { amount: saving / MINOR_UNITS, currency: grid.currency } : null;
  });

  readonly splitSavingMoney = computed<string>(() => {
    const saving = this.splitSaving();
    return saving ? this.formatService.formatMoney(saving) : '';
  });

  unmatchedCount(response: RfqResponseComparison): number {
    return response.lines.filter((l) => l.pending_match).length;
  }

  matchLinesLabel(count: number): string {
    const locale = this.translate.getCurrentLang() || this.translate.getFallbackLang() || 'en';
    if (count === 1) {
      return this.translate.instant('rfq.compare.matchLine');
    }
    if (count === 2 && locale.startsWith('ar')) {
      return this.translate.instant('rfq.compare.matchLinesTwo');
    }
    return this.translate.instant('rfq.compare.matchLines', {
      count: this.formatService.formatNumber(count),
    });
  }

  readonly displayedColumns = ['product', 'quantity', 'unitPrice', 'totalValue'];

  /**
   * The viewer's own membership id comes from the session. The members list is owner-only (a buyer
   * gets 403), so it is only a fallback for a session without the id.
   */
  private resolveMembershipId(): void {
    const sessionMembershipId = this.session.currentMember()?.membership_id;
    if (sessionMembershipId) {
      this.currentMembershipId.set(sessionMembershipId);
      return;
    }
    this.api.members().subscribe({
      next: ({ items }) => {
        const email = this.session.currentMember()?.email;
        this.currentMembershipId.set(items.find((member) => member.email === email)?.id ?? null);
      },
      error: () => this.currentMembershipId.set(null),
    });
  }

  ngOnInit(): void {
    this.resolveMembershipId();
    if (!this.rfqId()) {
      this.route.paramMap.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((params) => {
        const id = params.get('id');
        if (id) {
          this.rfqId.set(id);
          this.loadData(id);
        }
      });
    }

    this.loadBranches();
  }

  ngOnChanges(changes?: SimpleChanges): void {
    const id = this.rfqId();
    if (id && (!changes || changes['rfqId'] || this.rfqDetail()?.rfq.id !== id)) {
      this.loadData(id);
    }
  }

  loadData(rfqId: string): void {
    if (!rfqId) return;
    this.rfqId.set(rfqId);
    this.loadTrigger$.next(rfqId);
  }

  reloadRfqDetail(): void {
    const id = this.rfqId();
    if (!id) return;
    this.rfqDetailError.set(false);
    this.rfqApi
      .getRfq(id)
      .pipe(
        take(1),
        takeUntil(this.loadTrigger$),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (detail) => {
          if (this.rfqId() !== id) return;
          this.rfqDetail.set(detail);
          this.rfqDetailError.set(false);
          const parsedNeededBy = parseIsoDateLocal(detail.rfq.needed_by_date);
          if (parsedNeededBy) {
            this.requiredByDate.set(parsedNeededBy);
          }
          this.applyBranchPreselection();
        },
        error: () => {
          if (this.rfqId() !== id) return;
          this.rfqDetail.set(null);
          this.rfqDetailError.set(true);
        },
      });
  }

  onEditDraft(): void {
    const id = this.rfqId();
    if (!id) return;
    if (!this.isCreator()) return;
    this.router.navigate(['/rfq', id, 'edit']);
  }

  isCreator(): boolean {
    return this.rfqDetail()?.rfq.created_by_membership_id === this.currentMembershipId();
  }

  onSendDraft(): void {
    if (this.sending()) return;
    if (!this.isCreator()) return;
    const detail = this.rfqDetail();
    const id = this.rfqId();
    if (!id) return;
    const recipientCount = detail?.recipients.length ?? 0;
    const formattedDate = this.formatService.formatDate(detail?.rfq.needed_by_date);

    const dialogRef = this.dialog.open(CatalogueConfirmDialogComponent, {
      width: '440px',
      data: {
        titleKey: 'rfq.history.confirmSendTitle',
        messageKey: 'rfq.history.confirmSendMessage',
        messageParams: { count: recipientCount, date: formattedDate },
        date: formattedDate,
        confirmKey: 'rfq.history.confirmSendButton',
        cancelKey: 'rfq.history.cancelSendButton',
        isDestructive: false,
      },
    });

    dialogRef.afterClosed().subscribe((confirmed: boolean | undefined) => {
      if (confirmed) {
        if (this.sending()) return;
        this.sending.set(true);
        this.rfqApi.sendRfq(id, this.actionKeys.get(`send:${id}`)).subscribe({
          next: (res) => {
            this.actionKeys.clear(`send:${id}`);
            this.sending.set(false);
            const total = res.recipients.length;
            const sent = res.recipients.filter((recipient) => recipient.status === 'sent').length;
            const key = sent === total && total > 0 ? 'rfq.history.sentSuccess' : sent > 0 ? 'rfq.create.sentPartial' : 'rfq.create.sentNone';
            const params = sent === total && total > 0 ? { count: sent } : { sent, total, failed: total - sent };
            this.snackBar.open(this.translate.instant(key, params), this.translate.instant('rfq.history.dismiss'), { duration: 5000 });
            if (sent === total && total > 0) this.router.navigate(['/rfq/history']);
            else this.loadData(id);
          },
          error: (err: unknown) => {
            this.actionKeys.onError(`send:${id}`, err);
            this.sending.set(false);
            const key = err instanceof HttpErrorResponse && err.status === 403 ? 'rfq.creatorOnly' : 'rfq.history.sendError';
            this.snackBar.open(
              this.translate.instant(key),
              this.translate.instant('rfq.history.dismiss'),
              { duration: 5000 },
            );
          },
        });
      }
    });
  }

  guardrailLabel(guardrailId: string): string {
    const guardrail = this.guardrails().find((item) => item.id === guardrailId);
    if (!guardrail) {
      return this.translate.instant('rfq.compare.guardrail');
    }
    return this.translate.instant('rfq.compare.guardrailLabel', {
      money: this.formatService.formatMoney({
        amount: guardrail.max_order_value_amount,
        currency: guardrail.max_order_value_currency,
      }),
    });
  }

  loadBranches(): void {
    this.branchesError.set(false);
    this.api
      .listBranches({ is_active: true, limit: 100 })
      .pipe(
        take(1),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (res) => {
          this.branches.set(res.items);
          this.branchesError.set(false);
          this.applyBranchPreselection();
        },
        error: () => {
          this.branches.set([]);
          this.branchesError.set(true);
        },
      });
  }

  onBranchChange(branchId: string): void {
    this.selectedBranchId.set(branchId);
    this.saveBranchId(branchId);
  }

  resolveSuppliers(): void {
    this.api.suppliers({ limit: 100 }).subscribe({
      next: (res) => {
        const names: Record<string, string> = { ...this.supplierNames() };
        for (const s of res.items) {
          names[s.id] = s.name;
        }
        this.supplierNames.set(names);
        this.fetchMissingSuppliers();
      },
      error: () => {
        this.fetchMissingSuppliers();
      },
    });
  }

  private fetchMissingSuppliers(): void {
    const names = this.supplierNames();
    for (const response of this.responses()) {
      const id = response.supplier_id;
      if (!id || names[id] || this.supplierLookups.has(id)) {
        continue;
      }
      this.supplierLookups.add(id);
      this.api.supplier(id).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
        next: (supplier) => {
          const current = { ...this.supplierNames() };
          current[supplier.id] = supplier.name;
          this.supplierNames.set(current);
        },
        error: () => {
          this.supplierLookups.delete(id);
        },
      });
    }
  }

  resolveProducts(): void {
    this.api.products({ limit: 100 }).subscribe({
      next: (res) => {
        const names: Record<string, string> = { ...this.productNames() };
        for (const p of res.items) {
          names[p.id] = p.tenant_name;
        }
        this.productNames.set(names);
        this.fetchMissingProducts();
      },
      error: () => {
        this.fetchMissingProducts();
      },
    });
  }

  private fetchMissingProducts(): void {
    const names = this.productNames();
    const missing = new Set<string>();
    for (const response of this.responses()) {
      for (const line of response.lines) {
        const id = line.workspace_product_id;
        if (id && !names[id]) {
          missing.add(id);
        }
      }
    }
    for (const id of missing) {
      if (this.productLookups.has(id)) {
        continue;
      }
      this.productLookups.add(id);
      this.api.product(id).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
        next: (product) => {
          const current = { ...this.productNames() };
          current[product.id] = product.tenant_name;
          this.productNames.set(current);
        },
        error: () => {
          this.productLookups.delete(id);
        },
      });
    }
  }

  isEligible(response: RfqResponseComparison): boolean {
    return (
      response.lines.length > 0 &&
      response.quotation_status === 'reviewed' &&
      response.lines.every((l) => !l.pending_match)
    );
  }

  ineligibilityReason(response: RfqResponseComparison): string | null {
    if (this.isEligible(response)) {
      return null;
    }
    if (response.quotation_status === 'refused') {
      return 'rfq.compare.refused';
    }
    if (response.lines.length === 0) {
      return 'rfq.compare.stillBeingRead';
    }
    if (response.quotation_status !== 'reviewed') {
      return 'rfq.compare.awaitingReview';
    }
    if (response.lines.some((l) => l.pending_match)) {
      return 'rfq.compare.pendingMatch';
    }
    return null;
  }

  isPreparing(responseId?: string): boolean {
    const cur = this.preparing();
    return responseId ? cur === responseId : Boolean(cur);
  }

  /**
   * A responded RFQ is not expired by the server, but its draft takes the RFQ's needed-by date and a past
   * date is refused, so nothing can be prepared from it any more.
   */
  readonly isNeededByPast = computed<boolean>(() => {
    const detail = this.rfqDetail();
    if (detail?.rfq.status !== 'responded') return false;
    const neededBy = parseIsoDateLocal(detail.rfq.needed_by_date);
    if (!neededBy) return false;
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    return neededBy.getTime() < today.getTime();
  });

  canPrepare(response: RfqResponseComparison): boolean {
    return (
      !this.isConverted() &&
      !this.isExpired() &&
      !this.isCancelled() &&
      !this.isNeededByPast() &&
      !this.branchesError() &&
      !this.rfqDetailError() &&
      this.isEligible(response) &&
      !this.hasMixedCurrencies(response) &&
      Boolean(this.selectedBranchId()) &&
      Boolean(this.requiredByDate()) &&
      !this.isPreparing(response.id)
    );
  }

  prepareRequest(response: RfqResponseComparison): void {
    if (this.isConverted() || this.isExpired() || this.isCancelled() || this.isNeededByPast()) return;
    if (response.quotation_status === 'refused') return;
    if (this.isPreparing(response.id)) return;
    if (!this.isEligible(response) || this.hasMixedCurrencies(response)) {
      const key = this.hasMixedCurrencies(response)
        ? 'rfq.compare.mixedCurrenciesNotice'
        : 'rfq.compare.cannotPreparePending';
      this.snackBar.open(
        this.translate.instant(key),
        this.translate.instant('rfq.history.dismiss'),
        { duration: 3000 },
      );
      return;
    }

    const branchId = this.selectedBranchId();
    if (!branchId) {
      this.snackBar.open(
        this.translate.instant('rfq.compare.branchRequired'),
        this.translate.instant('rfq.history.dismiss'),
        { duration: 3000 },
      );
      return;
    }

    this.saveBranchId(branchId);

    const reqDate = this.requiredByDate();
    const requiredBy =
      (reqDate ? toIsoDate(reqDate) : '') ||
      this.rfqDetail()?.rfq.needed_by_date ||
      toIsoDate(new Date());

    const payload = {
      rfq_response_id: response.id,
      branch_id: branchId,
      required_by_date: requiredBy,
    };

    this.preparing.set(response.id);

    this.rfqApi.prepareRequest(this.rfqId(), payload, this.actionKeys.get(`prepare:${response.id}`, JSON.stringify(payload))).subscribe({
      next: (res) => {
        this.actionKeys.clear(`prepare:${response.id}`);
        this.preparing.set(null);
        const snackRef = this.snackBar.open(
          this.translate.instant('rfq.compare.prepareSuccess'),
          this.translate.instant('rfq.compare.openDraft'),
          { duration: 5000 },
        );
        let navigated = false;
        const navigateToDraft = () => {
          if (!navigated && res?.purchase_request_id) {
            navigated = true;
            this.router.navigate(['/requests', res.purchase_request_id]);
          }
        };
        snackRef?.onAction?.().subscribe(() => {
          this.router.navigate(['/requests', res.purchase_request_id]);
        });
        navigateToDraft();
      },
      error: (err: unknown) => {
        this.actionKeys.onError(`prepare:${response.id}`, err);
        this.preparing.set(null);
        const reason =
          err instanceof HttpErrorResponse
            ? (err.error as ApiError | undefined)?.details?.['reason']
            : undefined;

        if (reason === 'rfq_already_converted') {
          this.snackBar.open(
            this.translate.instant('rfq.compare.alreadyConverted'),
            this.translate.instant('rfq.history.dismiss'),
            { duration: 5000 },
          );
          const id = this.rfqId();
          if (id) {
            this.loadData(id);
          }
          return;
        }

        if (reason === 'rfq_expired' || reason === 'rfq_cancelled') {
          this.snackBar.open(
            this.translate.instant(reason === 'rfq_cancelled' ? 'rfq.compare.rfqCancelled' : 'rfq.compare.prepareErrorRfqExpired'),
            this.translate.instant('rfq.history.dismiss'),
            { duration: 5000 },
          );
          const id = this.rfqId();
          if (id) {
            this.loadData(id);
          }
          return;
        }

        let message = this.translate.instant('rfq.compare.prepareError');
        if (reason === 'pending_matches') {
          message = this.translate.instant('rfq.compare.prepareErrorPendingMatches');
        } else if (reason === 'no_quotation_lines') {
          message = this.translate.instant('rfq.compare.prepareErrorNoQuotationLines');
        } else if (reason === 'no_matched_lines') {
          message = this.translate.instant('rfq.compare.prepareErrorNoMatchedLines');
        } else if (reason === 'no_pricing_for_rfq_products') {
          message = this.translate.instant('rfq.compare.prepareErrorNoPricingForRfqProducts');
        } else if (reason === 'quotation_archived') {
          message = this.translate.instant('rfq.compare.prepareErrorQuotationArchived');
        } else if (reason === 'quotation_refused') {
          message = this.translate.instant('rfq.compare.prepareErrorQuotationRefused');
        } else if (reason === 'mixed_currencies') {
          message = this.translate.instant('rfq.compare.prepareErrorMixedCurrencies');
        } else if (reason === 'required_by_in_the_past') {
          message = this.translate.instant('requests.errors.required_by_in_the_past');
        }

        this.snackBar.open(
          message,
          this.translate.instant('rfq.history.dismiss'),
          { duration: 5000 },
        );
      },
    });
  }

  splitRfq(): void {
    if (!this.splitEligibility().canSplit || !this.isWriter() || this.isSplitting() || this.isExpired() || this.isCancelled()) return;
    const id = this.rfqId();
    if (!id) return;

    this.isSplitting.set(true);
    if (!this.splitIdempotencyKey) {
      this.splitIdempotencyKey = crypto.randomUUID();
    }

    this.rfqApi.splitRfq(id, this.splitIdempotencyKey).subscribe({
      next: (job) => {
        this.isSplitting.set(false);
        this.splitIdempotencyKey = null;
        this.router.navigate(['/offers/basket-split', job.id]);
      },
      error: (err: unknown) => {
        this.isSplitting.set(false);
        const reason =
          err instanceof HttpErrorResponse
            ? (err.error as ApiError | undefined)?.details?.['reason']
            : undefined;

        if (reason === 'rfq_already_converted') {
          this.snackBar.open(
            this.translate.instant('rfq.compare.alreadyConverted'),
            this.translate.instant('rfq.history.dismiss'),
            { duration: 5000 },
          );
        } else if (reason === 'rfq_expired' || reason === 'rfq_cancelled') {
          this.snackBar.open(
            this.translate.instant(reason === 'rfq_cancelled' ? 'rfq.compare.rfqCancelled' : 'rfq.compare.prepareErrorRfqExpired'),
            this.translate.instant('rfq.history.dismiss'),
            { duration: 5000 },
          );
        } else if (reason === 'mixed_currency') {
          this.snackBar.open(
            this.translate.instant('rfq.compare.differentCurrencies'),
            this.translate.instant('rfq.history.dismiss'),
            { duration: 5000 },
          );
        } else if (reason === 'not_enough_replies') {
          this.snackBar.open(
            this.translate.instant('rfq.compare.needsTwoMatched'),
            this.translate.instant('rfq.history.dismiss'),
            { duration: 5000 },
          );
        } else {
          this.snackBar.open(
            (err instanceof HttpErrorResponse ? (err.error as ApiError | undefined)?.message : undefined) ||
              this.translate.instant('rfq.compare.splitError'),
            this.translate.instant('rfq.history.dismiss'),
            { duration: 5000 },
          );
        }
      },
    });
  }

  private getTenantStorageKey(): string {
    const tenantId =
      this.session.tenant?.()?.id ??
      this.rfqDetail()?.rfq.tenant_id ??
      'default';
    return `${LAST_BRANCH_STORAGE_PREFIX}${tenantId}`;
  }

  private readSavedBranchId(): string | null {
    try {
      return localStorage.getItem(this.getTenantStorageKey());
    } catch {
      return null;
    }
  }

  private saveBranchId(branchId: string): void {
    if (!branchId) {
      return;
    }
    try {
      localStorage.setItem(this.getTenantStorageKey(), branchId);
    } catch {
      // Ignore storage access errors
    }
  }

  private applyBranchPreselection(): void {
    const items = this.branches();
    if (items.length === 0) {
      this.selectedBranchId.set('');
      return;
    }
    if (items.length === 1) {
      this.selectedBranchId.set(items[0].id);
      return;
    }
    const saved = this.readSavedBranchId();
    if (saved && items.some((b) => b.id === saved)) {
      this.selectedBranchId.set(saved);
      return;
    }
    this.selectedBranchId.set('');
  }
}
