import { inject, Injectable } from '@angular/core';
import { HttpClient, HttpHeaders, HttpParams, HttpErrorResponse } from '@angular/common/http';
import { Observable } from 'rxjs';

import type { QuotationStatus, BasketSplitJob } from '../../core/api/models';
import { environment } from '../../../environments/environment';

export interface Rfq {
  reference_number?: number;
  id: string;
  tenant_id: string;
  created_by_membership_id: string;
  status: 'draft' | 'sent' | 'responded' | 'expired' | 'converted' | 'cancelled';
  needed_by_date: string;
  tenant_terms: string | null;
  idempotency_key: string;
  created_at: string;
  sent_at?: string | null;
  cancelled_at?: string | null;
}

export interface RfqLine {
  id: string;
  tenant_id: string;
  rfq_id: string;
  workspace_product_id: string;
  quantity: number | string;
  created_at: string;
  position?: number;
  product_name?: string | null;
  product_variant?: string | null;
}

export interface RfqRecipient {
  failure_reason?: 'delivery_error' | 'missing_contact_email' | null;
  send_attempts?: number;
  last_attempt_at?: string | null;
  id: string;
  tenant_id: string;
  rfq_id: string;
  supplier_id: string;
  /** manual: added by linking their quote to the RFQ (spec 026); never emailed or reminded. */
  status: 'draft' | 'sent' | 'failed' | 'manual';
  outbound_message_id: string | null;
  sent_at: string | null;
  created_at: string;
  supplier_name?: string | null;
  supplier_contact_email?: string | null;
  response_count?: number;
  reminder_count?: number;
  last_reminder_at?: string | null;
  can_remind?: boolean;
  remind_blocked_reason?: string | null;
  /** PPS-242: what the mail provider reported for the email last sent; a bounce outranks a delivery. */
  delivery_status?: 'delivered' | 'bounced' | null;
  delivery_status_at?: string | null;
}

/** A recipient's status as shown: a sent email shows Delivered or Bounced once Mailgun reports it. */
export function recipientDisplayStatus(recipient: RfqRecipient): RfqRecipient['status'] | 'delivered' | 'bounced' {
  return recipient.status === 'sent' && recipient.delivery_status ? recipient.delivery_status : recipient.status;
}

export interface RfqReminderPreview {
  subject: string;
  body_text: string;
  locale: string;
  allowed: boolean;
  blocked_reason: string | null;
}

export interface RfqDetail {
  rfq: Rfq;
  lines: RfqLine[];
  recipients: RfqRecipient[];
  converted_purchase_request_ids?: string[];
  request_group_id?: string | null;
  request_withdrawn?: boolean | null;
}

export interface RfqCreatePayload {
  lines: { workspace_product_id: string; quantity: string }[];
  recipient_supplier_ids: string[];
  needed_by_date: string;
  tenant_terms?: string;
}

export interface RfqCreateResponse {
  rfq: Rfq;
  lines: RfqLine[];
  recipients: RfqRecipient[];
  rejected_recipients: { supplier_id: string; reason: string }[];
}

export interface RfqSendResponse {
  rfq: Rfq;
  recipients: RfqRecipient[];
}

export interface RfqResponseLineComparison {
  product_name?: string | null;
  product_variant?: string | null;
  workspace_product_id: string | null;
  original_text: string;
  quoted_quantity: string;
  quoted_unit_price_amount: string;
  quoted_unit_price_currency: string;
  pending_match: boolean;
}

export interface RfqLandedCost {
  product_name?: string | null;
  product_variant?: string | null;
  workspace_product_id: string;
  total_amount: string;
  total_currency: string;
}

export interface RfqResponseComparison {
  supplier_name?: string | null;
  id: string;
  rfq_id: string;
  supplier_id: string;
  quotation_id: string;
  submitted_at: string;
  quotation_status: QuotationStatus;
  /** Spec 026: by email (the RFQ thread) or linked by a member from an upload. */
  source?: 'email_thread' | 'member_link';
  /** The member who linked it: display name, else their email's local part. */
  linked_by_name?: string | null;
  lines: RfqResponseLineComparison[];
  guardrail_evaluations?: RfqGuardrailEvaluation[];
  /** Landed cost for the RFQ's requested quantity of each priced product. */
  rfq_landed_costs?: RfqLandedCost[];
  /** Supplier has delivery-fee / minimum-order / tier terms in force. */
  supplier_terms_apply?: boolean;
  /** The expiry date printed on the supplier's quotation (YYYY-MM-DD). */
  quote_expiry_date?: string | null;
  /** A landed cost for an RFQ product has expired, so it is left out of the comparison. */
  quote_expired?: boolean;
}

export interface RfqGuardrailEvaluation {
  guardrail_id: string;
  fired: boolean;
  reason: string;
  purchase_request_id?: string | null;
  /** PPS-244: with reason «awaiting_replies», suppliers yet to reply, of those who can. */
  awaiting_reply_count?: number | null;
  recipient_count?: number | null;
  /** PPS-148: with reason «split_cheaper», what a split saves over this reply, and its share. */
  split_saving_amount?: string | null;
  split_saving_currency?: string | null;
  split_saving_pct?: string | null;
}

export interface RfqGuardrail {
  id: string;
  tenant_id: string;
  created_by_membership_id: string;
  max_order_value_amount: string;
  max_order_value_currency: string;
  supplier_allowlist: string[] | null;
  category_allowlist: string[] | null;
  min_response_count: number;
  max_price_variance_pct: string;
  /** PPS-148: hold instead of firing when a split saves more than this share; null is off. */
  split_hold_threshold_pct?: string | null;
  enabled: boolean;
  default_branch_id: string;
  default_cost_centre_id?: string | null;
  created_at: string;
}

export interface RfqGuardrailPayload {
  max_order_value_amount: string;
  max_order_value_currency: string;
  supplier_allowlist: string[];
  min_response_count: number;
  max_price_variance_pct: string;
  split_hold_threshold_pct: string | null;
  default_branch_id: string;
  default_cost_centre_id: string | null;
  enabled: boolean;
}

export interface RfqResponseComparisonList {
  items: RfqResponseComparison[];
}

export interface RfqSummary {
  reference_number?: number;
  id: string;
  created_by_membership_id: string;
  status: 'draft' | 'sent' | 'responded' | 'expired' | 'converted' | 'cancelled';
  needed_by_date: string;
  created_at: string;
  sent_at: string | null;
  cancelled_at?: string | null;
  recipient_count: number;
  response_count: number;
  converted_purchase_request_id: string | null;
  converted_purchase_request_ids?: string[];
  request_group_id?: string | null;
  /** PPS-248: the first line's product, in RFQ line order, and the number of lines. */
  item_summary?: RfqItemSummary;
  /** PPS-249: converted, and every request it became has since been withdrawn. */
  request_withdrawn?: boolean | null;
}

export interface RfqItemSummary {
  first_items: string[];
  item_count: number;
}

export interface RfqList {
  items: RfqSummary[];
  next_cursor: string | null;
  readonly total?: number | null;
}

export interface PrepareRequestPayload {
  rfq_response_id: string;
  branch_id: string;
  cost_centre_id?: string;
  required_by_date: string;
}

export interface PrepareRequestResponse {
  purchase_request_id: string;
}

/** Spec 026: an RFQ a quote from one supplier can be linked to. */
export interface LinkableRfq {
  rfq_id: string;
  reference_number: number;
  sent_at: string | null;
  needed_by_date: string;
  effective_status: 'sent' | 'responded' | 'expired';
  item_summary: RfqItemSummary;
  supplier_is_recipient: boolean;
  supplier_has_reply: boolean;
  /** At most one per list: the only RFQ where the supplier is a recipient with no reply yet. */
  suggested: boolean;
}

/** Spec 026: the RFQ a quotation answers. */
export interface RfqLink {
  rfq_id: string;
  reference_number: number;
  sent_at: string | null;
  source: 'email_thread' | 'member_link';
  /** A member link on a quotation not yet authorized. */
  editable: boolean;
  /** This request added the supplier to the RFQ as a manual recipient. */
  recipient_added: boolean;
}

export type RfqLinkErrorReason =
  | 'rfq_not_linkable'
  | 'quotation_not_editable'
  | 'link_from_email_thread'
  | 'link_in_use'
  | 'supplier_required'
  | 'not_found'
  | 'generic';

/** The i18n key under `quotations.rfqLink.errors` for a failed link or unlink. */
export function rfqLinkErrorReason(error: unknown): RfqLinkErrorReason {
  if (error instanceof HttpErrorResponse) {
    if (error.status === 404) return 'not_found';
    const reason = (error.error as { details?: { reason?: string } } | null)?.details?.reason;
    const known: RfqLinkErrorReason[] = [
      'rfq_not_linkable',
      'quotation_not_editable',
      'link_from_email_thread',
      'link_in_use',
      'supplier_required',
    ];
    if (reason && (known as string[]).includes(reason)) return reason as RfqLinkErrorReason;
  }
  return 'generic';
}

@Injectable({
  providedIn: 'root',
})
export class RfqApi {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = `${environment.apiBaseUrl}/rfq`;

  cancelRfq(rfqId: string, idempotencyKey?: string): Observable<Rfq> {
    const headers = new HttpHeaders({
      'Idempotency-Key': idempotencyKey ?? crypto.randomUUID(),
    });
    return this.http.post<Rfq>(`${this.baseUrl}/${rfqId}/cancel`, null, { headers });
  }

  createRfq(payload: RfqCreatePayload, idempotencyKey?: string): Observable<RfqCreateResponse> {
    const headers = new HttpHeaders({
      'Idempotency-Key': idempotencyKey ?? crypto.randomUUID(),
    });
    return this.http.post<RfqCreateResponse>(this.baseUrl, payload, { headers });
  }

  getRfq(rfqId: string): Observable<RfqDetail> {
    return this.http.get<RfqDetail>(`${this.baseUrl}/${rfqId}`);
  }

  updateRfq(rfqId: string, payload: RfqCreatePayload, idempotencyKey?: string): Observable<RfqCreateResponse> {
    const headers = new HttpHeaders({
      'Idempotency-Key': idempotencyKey ?? crypto.randomUUID(),
    });
    return this.http.put<RfqCreateResponse>(`${this.baseUrl}/${rfqId}`, payload, { headers });
  }

  sendRfq(rfqId: string, idempotencyKey?: string): Observable<RfqSendResponse> {
    const headers = new HttpHeaders({
      'Idempotency-Key': idempotencyKey ?? crypto.randomUUID(),
    });
    return this.http.post<RfqSendResponse>(`${this.baseUrl}/${rfqId}/send`, {}, { headers });
  }

  listResponses(rfqId: string): Observable<RfqResponseComparisonList> {
    return this.http.get<RfqResponseComparisonList>(`${this.baseUrl}/${rfqId}/responses`);
  }

  previewReminder(rfqId: string, recipientId: string): Observable<RfqReminderPreview> {
    return this.http.get<RfqReminderPreview>(
      `${this.baseUrl}/${rfqId}/recipients/${recipientId}/reminder-preview`,
    );
  }

  sendReminder(rfqId: string, recipientId: string, idempotencyKey?: string): Observable<RfqRecipient> {
    const headers = new HttpHeaders({
      'Idempotency-Key': idempotencyKey ?? crypto.randomUUID(),
    });
    return this.http.post<RfqRecipient>(
      `${this.baseUrl}/${rfqId}/recipients/${recipientId}/reminder`, null, { headers },
    );
  }

  prepareRequest(rfqId: string, payload: PrepareRequestPayload, idempotencyKey?: string): Observable<PrepareRequestResponse> {
    const headers = new HttpHeaders({ 'Idempotency-Key': idempotencyKey ?? crypto.randomUUID() });
    return this.http.post<PrepareRequestResponse>(
      `${this.baseUrl}/${rfqId}/prepare-request`, payload, { headers },
    );
  }

  splitRfq(rfqId: string, idempotencyKey?: string): Observable<BasketSplitJob> {
    const headers = new HttpHeaders({
      'Idempotency-Key': idempotencyKey || crypto.randomUUID(),
    });
    return this.http.post<BasketSplitJob>(`${this.baseUrl}/${rfqId}/split`, {}, { headers });
  }

  listRfqs(status?: string, cursor?: string, limit?: number, q?: string, sort?: string): Observable<RfqList> {
    let params = new HttpParams();
    if (q?.trim()) params = params.set('q', q.trim());
    if (sort && sort !== 'created_desc') params = params.set('sort', sort);
    if (status) params = params.set('status', status);
    if (cursor) params = params.set('cursor', cursor);
    if (limit) params = params.set('limit', limit.toString());

    return this.http.get<RfqList>(this.baseUrl, { params });
  }

  listGuardrails(): Observable<RfqGuardrail[]> {
    return this.http.get<RfqGuardrail[]>(`${this.baseUrl}/guardrails`);
  }

  createGuardrail(payload: RfqGuardrailPayload): Observable<RfqGuardrail> {
    return this.http.post<RfqGuardrail>(`${this.baseUrl}/guardrails`, payload);
  }

  updateGuardrail(id: string, payload: Partial<RfqGuardrailPayload>): Observable<RfqGuardrail> {
    return this.http.patch<RfqGuardrail>(`${this.baseUrl}/guardrails/${id}`, payload);
  }

  /** Spec 026: RFQs a quote from this supplier can be linked to. */
  listLinkable(supplierId: string): Observable<{ items: LinkableRfq[] }> {
    const params = new HttpParams().set('supplier_id', supplierId);
    return this.http.get<{ items: LinkableRfq[] }>(`${this.baseUrl}/linkable`, { params });
  }

  /** Spec 026: link a quotation to an RFQ, or move its link. Linking twice changes nothing. */
  linkQuotation(quotationId: string, rfqId: string, idempotencyKey?: string): Observable<RfqLink> {
    const headers = new HttpHeaders({ 'Idempotency-Key': idempotencyKey ?? crypto.randomUUID() });
    return this.http.put<RfqLink>(
      `${environment.apiBaseUrl}/quotations/${quotationId}/rfq-link`,
      { rfq_id: rfqId },
      { headers },
    );
  }

  /** Spec 026: remove a quotation's member link before it is authorized. */
  unlinkQuotation(quotationId: string, idempotencyKey?: string): Observable<void> {
    const headers = new HttpHeaders({ 'Idempotency-Key': idempotencyKey ?? crypto.randomUUID() });
    return this.http.delete<void>(`${environment.apiBaseUrl}/quotations/${quotationId}/rfq-link`, {
      headers,
    });
  }
}

/**
 * Component-local keys survive ambiguous failures until the logical action resolves.
 *
 * A key is only reused for the payload it was created for: the server answers a repeated key with
 * the result it stored the first time and ignores a changed body, so an edited payload must start a
 * new operation. Pass a fingerprint of the request body (e.g. its JSON) for actions that have one.
 */
export class RfqActionKeys {
  private readonly keys = new Map<string, { key: string; fingerprint: string | undefined }>();

  get(action: string, fingerprint?: string): string {
    const current = this.keys.get(action);
    if (current && (fingerprint === undefined || current.fingerprint === fingerprint)) {
      return current.key;
    }
    const key = crypto.randomUUID();
    this.keys.set(action, { key, fingerprint });
    return key;
  }

  clear(action: string): void { this.keys.delete(action); }

  onError(action: string, error: unknown): void {
    // Timeouts and rate limits are retryable, like network and server failures.
    if (error instanceof HttpErrorResponse && error.status >= 400 && error.status < 500
      && error.status !== 408 && error.status !== 429) {
      this.clear(action);
    }
  }
}

/** Stable display identifier; older API deployments may omit the number. */
export function formatRfqReference(n: number | null | undefined): string {
  return n == null ? '' : `RFQ-${String(n).padStart(6, '0')}`;
}
