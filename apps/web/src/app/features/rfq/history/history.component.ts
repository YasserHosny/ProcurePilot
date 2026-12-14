import { Component, OnInit, inject, signal, computed, DestroyRef, ChangeDetectionStrategy } from '@angular/core';
import { BidiModule } from '@angular/cdk/bidi';
import { A11yModule } from '@angular/cdk/a11y';
import { OverlayModule, ConnectedPosition } from '@angular/cdk/overlay';
import { BreakpointObserver } from '@angular/cdk/layout';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { finalize, take, Subject, debounceTime, filter } from 'rxjs';
import { HttpErrorResponse } from '@angular/common/http';
import { CommonModule } from '@angular/common';
import { RouterModule, Router, ActivatedRoute } from '@angular/router';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatCardModule } from '@angular/material/card';
import { MatTableModule } from '@angular/material/table';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatIconModule } from '@angular/material/icon';
import { MatChipsModule } from '@angular/material/chips';
import { MatMenuModule } from '@angular/material/menu';
import { MatSnackBar } from '@angular/material/snack-bar';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { formatRfqReference, recipientDisplayStatus, RfqActionKeys, RfqApi, RfqRecipient, RfqSummary } from '../rfq-api';
import { FormatDatePipe } from '../../../core/format/date.pipe';
import { FormatService } from '../../../core/format/format.service';
import { parseIsoDateLocal } from '../../../core/format/iso-date';
import { RoleDirective } from '../../../core/auth/role.directive';
import { REPLY_CAPTURE_OFF_WARNING, RfqReplyCapture } from '../reply-capture';
import { rfqItemsLabel } from '../rfq-items';
import { CatalogueConfirmDialogComponent } from '../../catalogue/confirm-dialog/confirm-dialog.component';
import { ApiService } from '../../../core/api/api.service';
import { SessionService } from '../../../core/auth/session.service';
import { CursorPager } from '../../../layout/list-pager/cursor-pager';
import { ListPagerComponent } from '../../../layout/list-pager/list-pager.component';

export function isDateInPast(date: Date | string | null | undefined): boolean {
  if (!date) return false;
  const d = typeof date === 'string' ? parseIsoDateLocal(date) : date;
  if (!d || isNaN(d.getTime())) return false;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const target = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  return target.getTime() < today.getTime();
}

export interface RecipientsCacheEntry {
  loading: boolean;
  error: boolean;
  recipients?: RfqRecipient[];
  /** Reloading recipients already shown, so a delivery status that arrived since appears. */
  refreshing?: boolean;
}

export const RFQ_STATUS_FILTERS = [
  'draft',
  'sent',
  'responded',
  'expired',
  'converted',
  'cancelled',
] as const;

/** The status in the address, or null when it is missing or not a known status. */
export function parseStatusFilter(value: string | null | undefined): string | null {
  return value && (RFQ_STATUS_FILTERS as readonly string[]).includes(value) ? value : null;
}

export const RFQ_SORTS = ['created_desc', 'created_asc', 'needed_asc', 'needed_desc', 'reference_desc', 'reference_asc'] as const;
export type RfqSort = typeof RFQ_SORTS[number];
export function parseSort(value: string | null | undefined): RfqSort {
  return RFQ_SORTS.includes(value as RfqSort) ? value as RfqSort : 'created_desc';
}
export function parseSearch(value: string | null | undefined): string {
  return (value ?? '').trim().slice(0, 100);
}

@Component({
  selector: 'app-rfq-history',
  standalone: true,
  imports: [
    CommonModule,
    A11yModule,
    BidiModule,
    OverlayModule,
    RouterModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    MatTableModule,
    MatProgressSpinnerModule,
    MatIconModule,
    MatChipsModule,
    MatButtonModule,
    MatDialogModule,
    MatMenuModule,
    TranslatePipe,
    FormatDatePipe,
    RoleDirective,
    ListPagerComponent,
  ],
  templateUrl: './history.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './history.component.scss'
})
export class HistoryComponent implements OnInit {
  readonly formatRfqReference = formatRfqReference;
  readonly recipientDisplayStatus = recipientDisplayStatus;
  private readonly actionKeys = new RfqActionKeys();
  private readonly rfqApi = inject(RfqApi);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly dialog = inject(MatDialog);
  private readonly replyCapture = inject(RfqReplyCapture);
  // Set while the email-settings check runs, so a second click can't open a second send dialog.
  private openingSendConfirm = false;
  private readonly snackBar = inject(MatSnackBar);
  private readonly translate = inject(TranslateService);
  private readonly api = inject(ApiService);
  private readonly session = inject(SessionService);
  private readonly formatService = inject(FormatService);
  private readonly breakpoint = inject(BreakpointObserver);
  private readonly destroyRef = inject(DestroyRef);

  readonly currentMembershipId = signal<string | null>(null);
  readonly cancellingIds = signal<ReadonlySet<string>>(new Set());

  readonly isBelow1200 = signal(false);
  readonly isBelow768 = signal(false);

  readonly displayedColumns = computed(() => {
    if (this.isBelow768()) {
      return ['reference', 'status', 'neededBy', 'actions'];
    }
    if (this.isBelow1200()) {
      return ['reference', 'items', 'status', 'neededBy', 'sentAt', 'actions'];
    }
    return ['reference', 'items', 'status', 'neededBy', 'sentAt', 'recipients', 'responses', 'actions'];
  });

  readonly showCountsInMenu = computed(() => this.isBelow1200());

  readonly loading = signal<boolean>(true);
  readonly loadError = signal<boolean>(false);
  readonly statusFilters = RFQ_STATUS_FILTERS;
  readonly statusFilter = signal<string | null>(null);
  readonly draftActionsUnavailable = signal<boolean>(false);
  readonly rfqs = signal<RfqSummary[]>([]);
  readonly pager = new CursorPager('rfq-history');
  readonly searchText = signal('');
  readonly sort = signal<RfqSort>('created_desc');
  readonly sorts = RFQ_SORTS;
  private appliedQuery = '';
  private readonly searchChanges = new Subject<number>();
  private searchRevision = 0;
  readonly hasActiveFilters = computed(() => !!this.searchText().trim() || this.statusFilter() !== null);
  private listGeneration = 0;
  readonly recipientsCache = signal<Record<string, RecipientsCacheEntry>>({});
  // The latest recipients request per RFQ: an older reply (success or failure) is dropped.
  private recipientsRequest = 0;
  private readonly latestRecipientsRequest = new Map<string, number>();

  readonly openRecipientsId = signal<string | null>(null);
  private recipientsTrigger: HTMLButtonElement | null = null;
  readonly recipientsPositions: ConnectedPosition[] = [
    { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 8 },
    { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -8 },
  ];

  get recipientsDirection(): 'rtl' | 'ltr' {
    return (this.translate.getCurrentLang() || this.session.activeLocale()) === 'ar' ? 'rtl' : 'ltr';
  }

  toggleRecipients(rfq: RfqSummary, trigger: HTMLButtonElement): void {
    if (this.openRecipientsId() === rfq.id) {
      this.closeRecipients();
      return;
    }
    this.recipientsTrigger = trigger;
    trigger.focus();
    this.openRecipientsId.set(rfq.id);
    this.loadRecipients(rfq.id);
  }

  closeRecipients(rfqId = this.openRecipientsId()): void {
    // A previous row can detach after another disclosure has opened.
    if (rfqId !== this.openRecipientsId()) return;
    this.openRecipientsId.set(null);
    this.recipientsTrigger?.focus();
    this.recipientsTrigger = null;
  }

  onRecipientsKeydown(event: KeyboardEvent): void {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      this.closeRecipients();
    }
  }

  readonly timeFormatOptions: Intl.DateTimeFormatOptions = { timeStyle: 'short' };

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
      error: () => {
        this.currentMembershipId.set(null);
        this.draftActionsUnavailable.set(true);
      },
    });
  }

  ngOnInit(): void {
    this.breakpoint
      .observe('(max-width: 1199.98px)')
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((res) => {
        this.isBelow1200.set(res.matches);
      });

    this.breakpoint
      .observe('(max-width: 767.98px)')
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((res) => {
        this.isBelow768.set(res.matches);
      });

    this.statusFilter.set(parseStatusFilter(this.route.snapshot.queryParamMap.get('status')));
    this.searchText.set(parseSearch(this.route.snapshot.queryParamMap.get('q')));
    this.appliedQuery = this.searchText();
    this.sort.set(parseSort(this.route.snapshot.queryParamMap.get('sort')));
    this.searchChanges.pipe(
      debounceTime(300),
      filter(revision => revision === this.searchRevision),
      takeUntilDestroyed(this.destroyRef),
    ).subscribe(() => this.applyFilters());
    this.resolveMembershipId();
    this.loadRfqs();
  }

  /** Filter the list by status (null shows every RFQ) and keep the choice in the address. */
  setStatusFilter(status: string | null): void {
    if (this.statusFilter() === status) {
      return;
    }
    this.statusFilter.set(status);
    this.applyFilters();
  }

  onSearchInput(value: string): void {
    this.searchText.set(value.slice(0, 100));
    this.searchChanges.next(++this.searchRevision);
  }

  clearSearch(): void {
    this.searchText.set('');
    this.applyFilters();
  }

  setSort(value: string): void {
    this.sort.set(parseSort(value));
    this.applyFilters();
  }

  clearFilters(): void {
    this.searchText.set('');
    this.sort.set('created_desc');
    this.statusFilter.set(null);
    this.applyFilters();
  }

  applyFilters(): void {
    ++this.searchRevision;
    this.appliedQuery = parseSearch(this.searchText());
    this.searchText.set(this.appliedQuery);
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: {
        status: this.statusFilter(),
        q: this.appliedQuery || null,
        sort: this.sort() === 'created_desc' ? null : this.sort(),
      },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
    this.rfqs.set([]);
    this.pager.reset();
    this.loadRfqs();
  }

  loadRfqs(): void {
    const generation = ++this.listGeneration;
    this.recipientsCache.set({});
    this.loading.set(true);
    this.loadError.set(false);
    const { cursor, limit } = this.pager.params();
    this.rfqApi.listRfqs(this.statusFilter() ?? undefined, cursor, limit, this.appliedQuery || undefined, this.sort()).subscribe({
      next: (response) => {
        if (generation !== this.listGeneration) {
          return;
        }
        if (!this.pager.loaded(response)) {
          this.loadRfqs();
          return;
        }
        this.rfqs.set(response.items);
        this.loading.set(false);
      },
      error: () => {
        if (generation !== this.listGeneration) {
          return;
        }
        if (!this.pager.failed()) this.rfqs.set([]);
        this.loading.set(false);
        this.loadError.set(true);
      },
    });
  }

  showingRfqsText(): string {
    const count = this.rfqs().length;
    const locale = this.translate.getCurrentLang() || this.session.activeLocale?.() || this.translate.getFallbackLang() || 'en';
    const category = new Intl.PluralRules(locale).select(count);
    const key = `rfq.history.showingCount.${category}`;
    const formatted = this.formatService.formatNumber(count);
    const translated = this.translate.instant(key, { count: formatted });
    if (translated && translated !== key) {
      return translated;
    }
    return this.translate.instant('rfq.history.showingRfqs', { count: formatted });
  }

  /** «Basmati rice 10 kg +3 more», or empty when the list returned no summary. */
  itemsLabel(rfq: RfqSummary): string {
    const summary = rfq.item_summary;
    return summary
      ? rfqItemsLabel(summary.first_items[0], summary.item_count, this.translate, this.formatService)
      : '';
  }

  getRowAccessibleName(rfq: RfqSummary): string {
    const statusKey = `rfq.history.status_${rfq.status}`;
    let statusText = this.translate.instant(statusKey);
    if (rfq.request_withdrawn) {
      statusText = this.translate.instant('rfq.history.statusWithRequestWithdrawn', {
        status: statusText,
        withdrawn: this.translate.instant('rfq.history.requestWithdrawn'),
      });
    }
    const dateText = this.formatService.formatDate(rfq.needed_by_date);
    const items = this.itemsLabel(rfq);
    return this.translate.instant(
      items ? 'rfq.history.openRfqWithItemsAriaLabel' : 'rfq.history.openRfqAriaLabel',
      { items, status: statusText, date: dateText },
    );
  }

  getRecipientsAriaLabel(count: number): string {
    const locale = this.translate.getCurrentLang() || this.session.activeLocale?.() || this.translate.getFallbackLang() || 'en';
    const category = new Intl.PluralRules(locale).select(count);
    const key = `rfq.history.recipientsAriaLabel.${category}`;
    const rawCount = String(count);
    const translated = this.translate.instant(key, { count: rawCount });
    if (translated && translated !== key) {
      return translated;
    }
    return this.translate.instant('rfq.history.recipientsAriaLabelFallback', { count: rawCount });
  }

  getResponsesAriaLabel(count: number): string {
    const locale = this.translate.getCurrentLang() || this.session.activeLocale?.() || this.translate.getFallbackLang() || 'en';
    const category = new Intl.PluralRules(locale).select(count);
    const key = `rfq.history.responsesAriaLabel.${category}`;
    const rawCount = String(count);
    const translated = this.translate.instant(key, { count: rawCount });
    if (translated && translated !== key) {
      return translated;
    }
    return this.translate.instant('rfq.history.responsesAriaLabelFallback', { count: rawCount });
  }

  /** Loads an RFQ's recipients; reopening refreshes them while still showing the last list. */
  loadRecipients(rfqId: string): void {
    const existing = this.recipientsCache()[rfqId];
    if (existing?.loading || existing?.refreshing) {
      return;
    }
    const shown = existing?.recipients;
    const request = ++this.recipientsRequest;
    this.latestRecipientsRequest.set(rfqId, request);
    const isLatest = () => this.latestRecipientsRequest.get(rfqId) === request;

    this.recipientsCache.update((cache) => ({
      ...cache,
      [rfqId]: shown
        ? { loading: false, error: false, recipients: shown, refreshing: true }
        : { loading: true, error: false },
    }));

    this.rfqApi.getRfq(rfqId).subscribe({
      next: (detail) => {
        if (!isLatest()) return;
        this.recipientsCache.update((cache) => ({
          ...cache,
          [rfqId]: { loading: false, error: false, recipients: detail.recipients },
        }));
      },
      error: () => {
        if (!isLatest()) return;
        this.recipientsCache.update((cache) => ({
          ...cache,
          [rfqId]: shown ? { loading: false, error: false, recipients: shown } : { loading: false, error: true },
        }));
      },
    });
  }

  canCancel(rfq: RfqSummary): boolean {
    return Boolean(rfq && ['draft', 'sent', 'responded', 'expired'].includes(rfq.status) &&
      (this.session.hasRole('owner') || (this.session.hasRole('buyer') && this.isCreator(rfq))));
  }

  onCancelRfq(rfq: RfqSummary, event?: Event): void {
    event?.stopPropagation();
    const id = rfq.id;
    if (!this.canCancel(rfq) || this.cancellingIds().has(id)) return;
    this.cancellingIds.update((ids) => new Set([...ids, id]));
    const dialogRef = this.dialog.open(CatalogueConfirmDialogComponent, {
      width: '440px',
      data: {
        titleKey: 'rfq.cancel.title',
        messageKey: 'rfq.cancel.message',
        confirmKey: 'rfq.cancel.confirm',
        cancelKey: 'rfq.cancel.keep',
        isDestructive: true,
      },
    });
    dialogRef.afterClosed().pipe(take(1), takeUntilDestroyed(this.destroyRef)).subscribe((confirmed: boolean | undefined) => {
      if (!confirmed) {
        this.cancellingIds.update((ids) => new Set([...ids].filter((value) => value !== id)));
        return;
      }
      this.rfqApi.cancelRfq(id, this.actionKeys.get(`cancel:${id}`)).pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => { this.cancellingIds.update((ids) => new Set([...ids].filter((value) => value !== id))); }),
      ).subscribe({
        next: () => {
          this.actionKeys.clear(`cancel:${id}`);
          this.showCancelMessage('rfq.cancel.success');
          this.loadRfqs();
        },
        error: (err: unknown) => {
          this.actionKeys.onError(`cancel:${id}`, err);
          let key = 'rfq.cancel.error';
          if (err instanceof HttpErrorResponse) {
            if (err.status === 403 && err.error?.details?.reason === 'not_creator') {
              key = 'rfq.cancel.notCreator';
            } else if (err.status === 409) {
              key = 'rfq.cancel.notCancellable';
              this.loadRfqs();
            }
          }
          this.showCancelMessage(key);
        },
      });
    });
  }

  private showCancelMessage(key: string): void {
    this.snackBar.open(this.translate.instant(key), this.translate.instant('rfq.history.dismiss'), { duration: 5000 });
  }

  getStatusClass(status: string): string {
    switch (status) {
      case 'draft': return 'status-draft';
      case 'sent': return 'status-sent';
      case 'responded': return 'status-responded';
      case 'expired': return 'status-expired';
      case 'converted': return 'status-converted';
      case 'cancelled': return 'status-cancelled';
      default: return '';
    }
  }

  onRowClick(rfq: RfqSummary, event?: Event): void {
    event?.stopPropagation();
    // A converted row opens the RFQ too (PPS-249); RFQ Details links to its request(s).
    this.router.navigate(rfq.status === 'draft' && this.isCreator(rfq)
      ? ['/rfq', rfq.id, 'edit'] : ['/rfq', rfq.id]);
  }

  onEditDraft(rfq: RfqSummary, event?: Event): void {
    event?.stopPropagation();
    if (!this.isCreator(rfq)) return;
    this.router.navigate(['/rfq', rfq.id, 'edit']);
  }

  onSendDraft(rfq: RfqSummary, event?: Event): void {
    event?.stopPropagation();
    if (!this.canSend(rfq)) return;

    if (isDateInPast(rfq.needed_by_date)) {
      const dialogRef = this.dialog.open(CatalogueConfirmDialogComponent, {
        width: '440px',
        data: {
          titleKey: 'rfq.history.neededByPassedTitle',
          messageKey: 'rfq.history.neededByPassedMessage',
          confirmKey: 'rfq.history.neededByPassedConfirm',
          cancelKey: 'rfq.history.neededByPassedCancel',
          isDestructive: false,
        },
      });

      dialogRef.afterClosed().subscribe((confirmed: boolean | undefined) => {
        if (confirmed) {
          this.router.navigate(['/rfq', rfq.id, 'edit']);
        }
      });
      return;
    }

    const formattedDate = this.formatService.formatDate(rfq.needed_by_date);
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
            messageKey: 'rfq.history.confirmSendMessage',
            messageParams: { count: rfq.recipient_count, date: formattedDate },
            date: formattedDate,
            confirmKey: 'rfq.history.confirmSendButton',
            cancelKey: 'rfq.history.cancelSendButton',
            isDestructive: false,
            warningKey: replyCaptureOff ? REPLY_CAPTURE_OFF_WARNING : undefined,
          },
        });

        dialogRef.afterClosed().subscribe((confirmed: boolean | undefined) => {
          if (confirmed) {
            this.sendRfq(rfq);
          }
        });
      });
  }

  private readonly sendingIds = new Set<string>();

  private sendRfq(rfq: RfqSummary): void {
    if (this.sendingIds.has(rfq.id)) return;
    this.sendingIds.add(rfq.id);
    const action = `send:${rfq.id}`;
    this.rfqApi.sendRfq(rfq.id, this.actionKeys.get(action)).subscribe({
      next: (res) => {
        this.sendingIds.delete(rfq.id);
        this.actionKeys.clear(action);
        const total = res.recipients.length;
        const sent = res.recipients.filter((recipient) => recipient.status === 'sent').length;
        if (sent === total && total > 0) this.showSendMessage('rfq.history.sentSuccess', { count: sent });
        else if (sent > 0) this.showSendMessage('rfq.create.sentPartial', { sent, total, failed: total - sent });
        else this.showSendMessage('rfq.create.sentNone');
        this.loadRfqs();
      },
      error: (err: unknown) => {
        this.sendingIds.delete(rfq.id);
        this.actionKeys.onError(action, err);
        const key = err instanceof HttpErrorResponse && err.status === 403 ? 'rfq.creatorOnly' : 'rfq.history.sendError';
        this.showSendMessage(key);
      },
    });
  }

  canSend(rfq: RfqSummary): boolean { return this.isCreator(rfq) || this.session.hasRole('owner'); }

  isCreator(rfq: RfqSummary): boolean { return rfq.created_by_membership_id === this.currentMembershipId(); }

  private showSendMessage(key: string, params?: Record<string, number>): void {
    this.snackBar.open(this.translate.instant(key, params), this.translate.instant('rfq.history.dismiss'), { duration: 5000 });
  }
}
