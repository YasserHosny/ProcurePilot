import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import type { QuotationRfqLink } from '../../../core/api/models';
import { RfqActionKeys, RfqApi, formatRfqReference, rfqLinkErrorReason } from '../../rfq/rfq-api';
import { RfqLinkPickerComponent } from '../shared/rfq-link-picker.component';

/**
 * Spec 026 US4: the RFQ a quote answers, in quotation review.
 *
 * A member link can be set, moved or removed until the quote is authorized; an emailed reply's RFQ
 * and an authorized quote's link are shown read-only. The parent passes the saved supplier: the
 * link is made for the supplier on the quotation, not one picked but not yet saved.
 */
@Component({
  selector: 'app-quotation-rfq-link',
  standalone: true,
  imports: [MatButtonModule, MatIconModule, RfqLinkPickerComponent, TranslatePipe],
  templateUrl: './quotation-rfq-link.component.html',
  styleUrl: './quotation-rfq-link.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class QuotationRfqLinkComponent {
  private readonly api = inject(RfqApi);
  private readonly translate = inject(TranslateService);

  readonly quotationId = input.required<string>();
  readonly supplierId = input<string | null>(null);
  readonly link = input<QuotationRfqLink | null>(null);
  /** A writer, on a quote still in review. */
  readonly canEdit = input(false);
  readonly linkChange = output<QuotationRfqLink | null>();

  readonly choice = signal<string | null>(null);
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly formatRfqReference = formatRfqReference;
  /** A retry of the same change reuses its Idempotency-Key, so it can't undo a newer change. */
  private readonly keys = new RfqActionKeys();

  readonly readOnly = computed(() => {
    const current = this.link();
    return current !== null && (!current.editable || !this.canEdit());
  });
  readonly canSave = computed(
    () => !this.busy() && this.choice() !== null && this.choice() !== this.link()?.rfq_id,
  );

  constructor() {
    effect(() => {
      const current = this.link();
      untracked(() => this.choice.set(current?.rfq_id ?? null));
    });
  }

  save(): void {
    const rfqId = this.choice();
    if (!rfqId || !this.canSave()) return;
    this.busy.set(true);
    this.error.set(null);
    const action = `link:${this.quotationId()}`;
    this.api.linkQuotation(this.quotationId(), rfqId, this.keys.get(action, rfqId)).subscribe({
      next: (link) => {
        this.keys.clear(action);
        this.busy.set(false);
        this.linkChange.emit(link);
      },
      error: (err: unknown) => {
        this.keys.onError(action, err);
        this.fail(err);
      },
    });
  }

  remove(): void {
    if (this.busy() || !this.link()) return;
    this.busy.set(true);
    this.error.set(null);
    const action = `unlink:${this.quotationId()}`;
    this.api.unlinkQuotation(this.quotationId(), this.keys.get(action)).subscribe({
      next: () => {
        this.keys.clear(action);
        this.busy.set(false);
        this.linkChange.emit(null);
      },
      error: (err: unknown) => {
        this.keys.onError(action, err);
        this.fail(err);
      },
    });
  }

  sourceLabel(link: QuotationRfqLink): string {
    return this.translate.instant(
      link.source === 'email_thread' ? 'rfq.compare.sourceEmail' : 'rfq.compare.sourceUploadedUnnamed',
    );
  }

  private fail(err: unknown): void {
    this.busy.set(false);
    this.error.set(this.translate.instant(`quotations.rfqLink.errors.${rfqLinkErrorReason(err)}`));
  }
}
