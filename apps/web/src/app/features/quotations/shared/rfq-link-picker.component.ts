import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  model,
  signal,
  untracked,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Subscription } from 'rxjs';

import { FormatService } from '../../../core/format/format.service';
import { LinkableRfq, RfqApi, formatRfqReference } from '../../rfq/rfq-api';

type LoadState = 'idle' | 'loading' | 'loaded' | 'error';

/**
 * Spec 026: choose the RFQ a supplier's quote answers. Used on the upload page and in review.
 *
 * Lists the RFQs the member may link a quote from `supplierId` to, and preselects the only one
 * still waiting for that supplier's reply. Nothing is linked here: the parent does that when the
 * member uploads or saves.
 */
@Component({
  selector: 'app-rfq-link-picker',
  standalone: true,
  imports: [MatButtonModule, MatFormFieldModule, MatSelectModule, TranslatePipe],
  templateUrl: './rfq-link-picker.component.html',
  styleUrl: './rfq-link-picker.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RfqLinkPickerComponent {
  private readonly api = inject(RfqApi);
  private readonly translate = inject(TranslateService);
  private readonly format = inject(FormatService);

  readonly supplierId = input<string | null>(null);
  /** Preselect the suggested RFQ when nothing is chosen yet. */
  readonly preselect = input(true);
  readonly disabled = input(false);
  /** The RFQ the quote is already linked to: its reply there is this quote, not an earlier one. */
  readonly linkedRfqId = input<string | null>(null);
  readonly rfqId = model<string | null>(null);

  readonly items = signal<LinkableRfq[]>([]);
  readonly state = signal<LoadState>('idle');
  readonly selected = computed(
    () => this.items().find((item) => item.rfq_id === this.rfqId()) ?? null,
  );
  readonly formatRfqReference = formatRfqReference;

  private loading: Subscription | null = null;

  constructor() {
    effect(() => {
      const supplierId = this.supplierId();
      untracked(() => this.load(supplierId));
    });
    inject(DestroyRef).onDestroy(() => this.loading?.unsubscribe());
  }

  reload(): void {
    this.load(this.supplierId());
  }

  optionLabel(item: LinkableRfq): string {
    const reference = formatRfqReference(item.reference_number);
    const needed = this.format.formatDate(item.needed_by_date);
    return item.sent_at
      ? this.translate.instant('quotations.rfqLink.option', {
          reference,
          sent: this.format.formatDate(item.sent_at),
          needed,
        })
      : this.translate.instant('quotations.rfqLink.optionNotSent', { reference, needed });
  }

  itemsLabel(item: LinkableRfq): string {
    const arabic = (this.translate.getCurrentLang() ?? '').startsWith('ar');
    const items = item.item_summary.first_items.join(arabic ? '، ' : ', ');
    const more = item.item_summary.item_count - item.item_summary.first_items.length;
    return more > 0
      ? this.translate.instant('quotations.rfqLink.itemsMore', {
          items,
          count: this.format.formatNumber(more),
        })
      : items;
  }

  private load(supplierId: string | null): void {
    this.loading?.unsubscribe();
    this.loading = null;
    if (!supplierId) {
      this.items.set([]);
      this.state.set('idle');
      if (this.rfqId() !== null) this.rfqId.set(null);
      return;
    }
    this.state.set('loading');
    this.loading = this.api.listLinkable(supplierId).subscribe({
      next: ({ items }) => {
        this.items.set(items);
        this.state.set('loaded');
        const current = this.rfqId();
        if (current !== null && !items.some((item) => item.rfq_id === current)) {
          this.rfqId.set(null);
        }
        if (this.rfqId() === null && this.preselect()) {
          const suggested = items.find((item) => item.suggested);
          if (suggested) this.rfqId.set(suggested.rfq_id);
        }
      },
      error: () => {
        this.items.set([]);
        this.state.set('error');
      },
    });
  }
}
