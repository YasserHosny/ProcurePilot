import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, OnInit, computed, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { concatMap, defer, from, tap, throwError, toArray } from 'rxjs';

import type { ApiError } from '../../../core/api/models';
import { SessionService, tokenOwner } from '../../../core/auth/session.service';
import { FormatService } from '../../../core/format/format.service';
import { FormatMoneyPipe } from '../../../core/format/money.pipe';
import { CurrencySymbolPipe } from '../../../core/format/currency-symbol.pipe';
import { toLocalMidnightIsoOrNull } from '../../../core/format/iso-date';
import { sameDecimal, trimDecimal } from '../../../core/format/trim-decimal';
import { lineDescription, packLabel } from '../../orders/pack-label';
import {
  type PurchaseDeliveryResult,
  type PurchaseOutcomeCreate,
  type PurchaseOutcomeCreated,
  type PurchaseOutcomePrefill,
  type PurchaseOutcomePrefillLine,
  SavingsApiService,
} from '../savings-api';

const QUANTITY_PATTERN = /^\d+(\.\d{1,6})?$/;
const AMOUNT_PATTERN = /^\d+(\.\d{1,4})?$/;

/** The session changed under a save: the lines still queued were not sent (PPS-268). */
class SessionChangedError extends Error {}

export interface EditableOutcomeLine {
  readonly line: PurchaseOutcomePrefillLine;
  readonly include: boolean;
  readonly quantity: string;
  readonly total: string;
}

/**
 * Records purchase outcomes from a purchase order (demo finding 22): one line per PO line,
 * pre-filled in base units by the API (ADR-020) and editable before saving. Each line is sent to
 * POST /purchases linked to its PO line, so the savings baseline excludes this order. A line whose
 * saving was recorded automatically on submit and is still pending starts unticked: ticking it
 * replaces that saving with the figures entered (PPS-250).
 */
@Component({
  selector: 'app-outcome-from-order',
  standalone: true,
  imports: [
    FormsModule,
    RouterLink,
    MatButtonModule,
    MatCardModule,
    MatCheckboxModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressSpinnerModule,
    MatSelectModule,
    MatSnackBarModule,
    TranslatePipe,
    FormatMoneyPipe,
    CurrencySymbolPipe,
  ],
  templateUrl: './outcome-from-order.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './outcome-from-order.component.scss',
})
export class OutcomeFromOrderComponent implements OnInit {
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly savingsApi = inject(SavingsApiService);
  private readonly translate = inject(TranslateService);
  private readonly format = inject(FormatService);
  private readonly snackBar = inject(MatSnackBar);
  private readonly session = inject(SessionService);
  // Set when the buyer leaves the form: a save still running finishes every line, but doesn't
  // navigate or toast afterwards.
  private left = false;

  readonly prefill = signal<PurchaseOutcomePrefill | null>(null);
  readonly lines = signal<readonly EditableOutcomeLine[]>([]);
  readonly deliveryResult = signal<PurchaseDeliveryResult>('ordered');
  readonly isLoading = signal(true);
  readonly isSubmitting = signal(false);
  readonly errorMessage = signal<string | null>(null);
  // Set when a save fails: some lines may have been stored anyway (a lost response), and a retry
  // reuses their keys, so the API would answer with what was stored before, not what is on screen.
  // Saving waits until a reload shows the order as it is.
  readonly reloadRequired = signal(false);
  // That reload failed for a reason a retry may fix: the banner offers Retry.
  readonly reloadFailed = signal(false);
  // Lines whose save was answered with figures stored earlier (a replayed key), not the ones sent,
  // and the saving that answer named. Kept for the life of the page, across retries.
  readonly recordedDifferently = signal<ReadonlyMap<string, string | null>>(new Map());
  // Lines a save stopped before sending because the session changed under it.
  readonly notSent = signal<ReadonlySet<string>>(new Set());
  // Who the form was loaded as (the token's person and workspace): a save sends nothing once the
  // sign-in on this browser differs.
  private draftOwner: string | null = null;
  // Why the last save stopped (a saving that no longer counts, or other figures): kept in the
  // banner even if the reload that follows is refused.
  private explanation: string | null = null;

  readonly deliveryResults: readonly PurchaseDeliveryResult[] = [
    'ordered',
    'partially_delivered',
    'delivered',
    'cancelled',
    'disputed',
  ];

  readonly selectedCount = computed(() => this.lines().filter((l) => l.include).length);
  readonly canSubmit = computed(
    () =>
      !this.isSubmitting() &&
      !this.reloadRequired() &&
      this.selectedCount() > 0 &&
      this.lines().every((l) => !l.include || this.lineValid(l)),
  );

  orderId = '';
  // One Idempotency-Key per PO line for the life of the page, so a retry after a partial failure
  // replays the lines that were already saved instead of creating duplicates.
  private readonly keys = new Map<string, string>();

  constructor() {
    inject(DestroyRef).onDestroy(() => (this.left = true));
  }

  ngOnInit(): void {
    this.orderId = this.route.snapshot.paramMap.get('id') ?? '';
    this.load();
  }

  /** `keepEdits`: the reload after a failed save, which keeps what was entered (see below). */
  load(keepEdits = false): void {
    if (!this.orderId) return;
    const owner = tokenOwner(this.session.accessToken);
    // Kept edits belong to the person who made them: not reloaded as someone else.
    if (keepEdits && this.draftOwner !== null && owner !== this.draftOwner) {
      this.stopForSessionChange();
      return;
    }
    this.isLoading.set(true);
    this.savingsApi.getPurchasePrefill(this.orderId).subscribe({
      next: (value) => {
        this.prefill.set(value);
        if (!keepEdits) this.deliveryResult.set(value.delivery_result);
        // A reload after a failed save keeps what was entered on a line that is still recordable
        // against the same saving; a line saved meanwhile, or whose saving changed, starts afresh.
        const previous = new Map(
          keepEdits ? this.lines().map((edit) => [edit.line.purchase_order_line_id, edit]) : [],
        );
        this.lines.set(
          value.lines.map((line) => {
            const kept = previous.get(line.purchase_order_line_id);
            if (
              kept &&
              line.recordable &&
              kept.line.recordable &&
              kept.line.recorded_saving_id === line.recorded_saving_id
            ) {
              return { ...kept, line };
            }
            return {
              line,
              include: line.recordable && !line.correction,
              quantity: trimDecimal(line.quantity),
              total: trimDecimal(line.total_paid.amount),
            };
          }),
        );
        if (this.reloadFailed()) this.errorMessage.set(this.explanation);
        this.explanation = null;
        this.reloadFailed.set(false);
        this.reloadRequired.set(false);
        this.draftOwner = owner;
        this.isLoading.set(false);
      },
      error: (err: unknown) => {
        const reason = this.reasonMessage(err);
        if (this.reloadRequired()) {
          // An order that can no longer be recorded won't reload by retrying; saving stays off.
          this.reloadFailed.set(reason === null);
          const failure = reason ?? this.translate.instant('savings.fromOrder.reloadRequired');
          this.errorMessage.set(this.explanation ? `${this.explanation} ${failure}` : failure);
        } else {
          this.errorMessage.set(reason ?? this.translate.instant('savings.fromOrder.loadError'));
        }
        this.isLoading.set(false);
      },
    });
  }

  update(index: number, patch: Partial<Pick<EditableOutcomeLine, 'include' | 'quantity' | 'total'>>): void {
    this.lines.set(this.lines().map((line, i) => (i === index ? { ...line, ...patch } : line)));
  }

  hasTax(line: PurchaseOutcomePrefillLine): boolean {
    return Number(line.tax.amount) > 0;
  }

  lineValid(line: EditableOutcomeLine): boolean {
    return (
      QUANTITY_PATTERN.test(line.quantity.trim()) &&
      parseFloat(line.quantity) > 0 &&
      AMOUNT_PATTERN.test(line.total.trim())
    );
  }

  description(line: PurchaseOutcomePrefillLine): string {
    return lineDescription(line);
  }

  unitLabel(line: PurchaseOutcomePrefillLine): string {
    return packLabel(null, line.base_unit, this.translate, this.format).unit;
  }

  conversionLabel(line: PurchaseOutcomePrefillLine): string {
    const { unit, label } = packLabel(line.pack_base_quantity, line.base_unit, this.translate, this.format);
    return this.translate.instant('savings.fromOrder.conversion', {
      packs: this.format.formatExactQuantity(line.ordered_packs),
      pack: label ?? unit,
      quantity: this.format.formatExactQuantity(line.quantity),
      unit,
    });
  }

  unitPrice(line: EditableOutcomeLine): string | null {
    if (!this.lineValid(line)) return null;
    return (parseFloat(line.total) / parseFloat(line.quantity)).toFixed(4);
  }

  submit(): void {
    const order = this.prefill();
    if (!order || !this.canSubmit()) return;
    this.isSubmitting.set(true);
    this.errorMessage.set(null);
    const selected = this.lines().filter((l) => l.include);
    // One delivery result for the whole submission, whatever the selector shows meanwhile.
    const deliveryResult = this.deliveryResult();
    // This submission's lines answered with other figures, noted as each answer arrives so a later
    // line's failure can't hide them.
    const differing = new Set<string>();
    // Lines answered with a saving that no longer counts: the order was cancelled meanwhile.
    let reversedSince = false;
    // Each request carries the token stored when it is sent. Another sign-in on this browser, or a
    // workspace switch, changes it: the lines still queued then stop rather than be recorded as
    // someone else. A refresh for the same person keeps the same owner.
    const owner = this.draftOwner;
    const confirmed = new Set<string>();
    this.notSent.set(new Set());
    from(selected)
      .pipe(
        concatMap((line) =>
          defer(() => {
            if (tokenOwner(this.session.accessToken) !== owner) {
              return throwError(() => new SessionChangedError());
            }
            return this.savingsApi.recordPurchase(
              this.payload(order, line, deliveryResult),
              this.keyFor(line.line),
            );
          }).pipe(
            tap((created) => {
              confirmed.add(line.line.purchase_order_line_id);
              if (created.saving_current === false) reversedSince = true;
              if (!this.recordedAsSent(line, created, deliveryResult)) {
                const id = line.line.purchase_order_line_id;
                differing.add(id);
                this.recordedDifferently.set(
                  new Map(this.recordedDifferently()).set(id, created.saving_record?.id ?? null),
                );
              }
            }),
          ),
        ),
        toArray(),
      )
      .subscribe({
        next: () => {
          if (this.left) return;
          this.isSubmitting.set(false);
          // A line answered with a saving that no longer counts, or with figures stored earlier
          // than these: say so, don't confirm.
          this.explanation = this.saveExplanation(reversedSince, differing.size > 0);
          if (this.explanation) {
            this.errorMessage.set(this.explanation);
            this.reloadRequired.set(true);
            this.load(true);
            return;
          }
          this.snackBar.open(
            this.translate.instant(
              selected.length === 1 ? 'savings.fromOrder.successOne' : 'savings.fromOrder.success',
              { count: selected.length },
            ),
            undefined,
            { duration: 4000 },
          );
          void this.router.navigate(['/savings']);
        },
        error: (err: unknown) => {
          if (this.left) return;
          this.isSubmitting.set(false);
          // Also when a line failed after the sign-in changed: reloading would run as the new
          // session and could let it save this form.
          if (err instanceof SessionChangedError || tokenOwner(this.session.accessToken) !== owner) {
            // Not reloaded: that would run as whoever is signed in now. Saving stays off.
            this.notSent.set(
              new Set(
                selected
                  .map((edit) => edit.line.purchase_order_line_id)
                  .filter((id) => !confirmed.has(id)),
              ),
            );
            const warnings = this.saveExplanation(reversedSince, differing.size > 0);
            const changed = this.translate.instant('savings.fromOrder.sessionChanged');
            this.errorMessage.set(warnings ? `${warnings} ${changed}` : changed);
            this.reloadRequired.set(true);
            return;
          }
          const saveError = this.messageFor(err, 'savings.fromOrder.saveError');
          const warnings = this.saveExplanation(reversedSince, differing.size > 0);
          // Kept whole, so a failed reload adds to it rather than replacing the reason.
          this.explanation = warnings ? `${warnings} ${saveError}` : saveError;
          this.errorMessage.set(this.explanation);
          this.reloadRequired.set(true);
          this.load(true);
        },
      });
  }

  private payload(
    order: PurchaseOutcomePrefill,
    edit: EditableOutcomeLine,
    deliveryResult: PurchaseDeliveryResult,
  ): PurchaseOutcomeCreate {
    const currency = edit.line.total_paid.currency;
    return {
      workspace_product_id: edit.line.workspace_product_id ?? '',
      supplier_id: order.supplier_id,
      purchase_order_line_id: edit.line.purchase_order_line_id,
      quantity: edit.quantity.trim(),
      base_unit: edit.line.base_unit,
      unit_price: { amount: this.unitPrice(edit) ?? '0', currency },
      total_paid: { amount: edit.total.trim(), currency },
      delivery_result: deliveryResult,
      ordered_at: toLocalMidnightIsoOrNull(order.order_date),
      notes: null,
      ...(edit.line.correction ? { corrects_saving_id: edit.line.recorded_saving_id } : {}),
    };
  }

  private keyFor(line: PurchaseOutcomePrefillLine): string {
    let key = this.keys.get(line.purchase_order_line_id);
    if (!key) {
      key = crypto.randomUUID();
      this.keys.set(line.purchase_order_line_id, key);
    }
    return key;
  }

  /** Whether the API stored the figures this line was sent with (a replay returns earlier ones). */
  private recordedAsSent(
    edit: EditableOutcomeLine,
    created: PurchaseOutcomeCreated,
    deliveryResult: PurchaseDeliveryResult,
  ): boolean {
    const record = created.purchase_record;
    return (
      sameDecimal(record.quantity, edit.quantity) &&
      sameDecimal(record.total_paid.amount, edit.total) &&
      record.delivery_result === deliveryResult
    );
  }

  private stopForSessionChange(): void {
    this.reloadFailed.set(false);
    this.reloadRequired.set(true);
    this.isLoading.set(false);
    this.errorMessage.set(this.translate.instant('savings.fromOrder.sessionChanged'));
  }

  private saveExplanation(reversedSince: boolean, differs: boolean): string | null {
    const parts = [
      reversedSince ? this.translate.instant('savings.fromOrder.reversedSince') : null,
      differs ? this.translate.instant('savings.fromOrder.recordedDiffers') : null,
    ].filter((part): part is string => part !== null);
    return parts.length > 0 ? parts.join(' ') : null;
  }

  private messageFor(err: unknown, fallbackKey: string): string {
    return this.reasonMessage(err) ?? this.translate.instant(fallbackKey);
  }

  private reasonMessage(err: unknown): string | null {
    if (err instanceof HttpErrorResponse) {
      const apiError = err.error as ApiError | undefined;
      const reason = apiError?.details?.['reason'];
      if (reason === 'purchase_order_not_recordable') {
        return this.translate.instant('savings.fromOrder.notRecordable');
      }
      if (reason === 'purchase_order_line_already_recorded') {
        return this.translate.instant('savings.fromOrder.alreadyRecorded');
      }
      if (reason === 'saving_changed') {
        return this.translate.instant('savings.fromOrder.savingChanged');
      }
    }
    return null;
  }
}
