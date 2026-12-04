import { HttpClient, HttpContext, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { environment } from '../../../environments/environment';
import { SEND_SESSION_TOKEN } from '../auth/http-context';
import type {
  Alert,
  AlertDismissal,
  AlertKind,
  Alias,
  ApprovalDecisionInput,
  BulkApprovalDecisionInput,
  BulkApprovalDecisionResponse,
  ApprovalDelegation,
  ApprovalDelegationCreate,
  ApprovalDelegationList,
  AuditTrailEntry,
  BaseUnit,
  BasketOptimiseRequest,
  BasketSplitJob,
  BasketSplitJobList,
  BillingAccount,
  Branch,
  BranchCreate,
  BranchList,
  BranchRoleAssignment,
  BranchRoleAssignmentCreate,
  BranchUpdate,
  BudgetCreate,
  BudgetCreated,
  BudgetList,
  BudgetScope,
  BulkConfirmResult,
  ConfigOptions,
  CatalogueRefreshReview,
  CatalogueRefreshReviewDecision,
  CostCentre,
  CostCentreCreate,
  CostCentreList,
  CostCentreUpdate,
  Document,
  DocumentDownloadResponse,
  ExportCreate,
  ExportJob,
  ImportPreview,
  ImportResult,
  Invitation,
  Job,
  LandedCost,
  LimitCheck,
  MatchCandidate,
  MatchDecision,
  MatchDecisionHistory,
  MatchResolutionRequest,
  MatchCorrectionRequest,
  MatchCorrectionResponse,
  MatchQueueItem,
  MatchTask,
  MatchTaskPriority,
  MatchTaskReason,
  MatchTaskStatus,
  Me,
  Member,
  MemberList,
  Offer,
  OfferComparison,
  PendingApprovalList,
  PendingApprovalSort,
  PresignRequest,
  PresignResponse,
  PriceHistoryResponse,
  Product,
  ProductCreate,
  ProductUpdate,
  RefreshSchedule,
  RefreshScheduleCreate,
  RefreshScheduleUpdate,
  PurchaseOutcomeCreate,
  PurchaseOutcomeCreated,
  PurchaseOutcomePrefill,
  PurchaseRequest,
  PurchaseRequestCreate,
  PurchaseRequestList,
  PurchaseRequestStatus,
  PurchaseRequestUpdate,
  Quotation,
  QuotationCreate,
  QuotationDetail,
  QuotationMatches,
  QuotationReviewPatch,
  ReviewTask,
  ReviewTaskFilters,
  ReviewTaskPriority,
  Role,
  SavingEvidence,
  SavingList,
  SavingRecord,
  SavingStatus,
  Session,
  SplitPrepareRequest,
  SplitPrepareResponse,
  Supplier,
  SupplierCommercialTerm,
  SupplierCommercialTermCreate,
  SupplierCreate,
  SupplierScorecard,
  SupplierUpdate,
  Tenant,
  ThresholdRule,
  ThresholdRuleCreate,
  ThresholdRuleList,
  ThresholdRuleUpdate,
  WorkspaceSummary,
} from './models';

/**
 * Typed client for the endpoints in contracts/auth-tenant.openapi.yaml.
 *
 * Tenancy is never sent by the client: the server resolves it from the verified token.
 * There is deliberately no tenant_id parameter anywhere in this class.
 */
@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);
  private readonly base = environment.apiBaseUrl;

  // --- auth ---------------------------------------------------------------

  signup(body: {
    invitation_token: string;
    email: string;
    password: string;
    business_name: string;
    region: string;
    currency: string;
    tax_model: string;
    default_locale?: 'en' | 'ar';
    display_name?: string;
  }): Observable<Session> {
    return this.http.post<Session>(`${this.base}/auth/signup`, body);
  }

  login(email: string, password: string): Observable<Session> {
    return this.http.post<Session>(`${this.base}/auth/login`, { email, password });
  }

  /** Renews an expired session. Needs no bearer token; the tenant claim comes from the server. */
  refreshSession(refreshToken: string): Observable<Session> {
    return this.http.post<Session>(`${this.base}/auth/refresh`, { refresh_token: refreshToken });
  }

  logout(): Observable<void> {
    return this.http.post<void>(`${this.base}/auth/logout`, {});
  }

  requestPasswordReset(email: string): Observable<void> {
    return this.http.post<void>(`${this.base}/auth/password-reset`, { email });
  }

  /** Sets a new password with the recovery session from the reset email's link (PP-28). */
  updatePassword(accessToken: string, refreshToken: string, password: string): Observable<void> {
    return this.http.post<void>(`${this.base}/auth/password-update`, {
      access_token: accessToken,
      refresh_token: refreshToken,
      password,
    });
  }

  // --- identity -----------------------------------------------------------

  me(): Observable<Me> {
    return this.http.get<Me>(`${this.base}/me`);
  }

  updateMe(body: { preferred_locale: 'en' | 'ar' }): Observable<Me> {
    return this.http.patch<Me>(`${this.base}/me`, body);
  }

  myWorkspaces(): Observable<{ items: WorkspaceSummary[] }> {
    return this.http.get<{ items: WorkspaceSummary[] }>(`${this.base}/me/workspaces`);
  }

  /**
   * Switching re-issues the session so the tenant_id claim follows (research R3).
   *
   * The refresh token is required: the claim is injected at token issuance, so a new access
   * token has to be minted, and that is only done in exchange for a refresh token. Omitting it
   * returns 422.
   */
  setActiveWorkspace(
    tenantId: string,
    refreshToken: string,
    context?: HttpContext,
  ): Observable<Session> {
    return this.http.put<Session>(
      `${this.base}/me/active-workspace`,
      { tenant_id: tenantId, refresh_token: refreshToken },
      { context },
    );
  }

  // --- workspace ----------------------------------------------------------

  tenant(): Observable<Tenant> {
    return this.http.get<Tenant>(`${this.base}/tenant`);
  }

  updateTenant(body: { name?: string; default_locale?: 'en' | 'ar'; currency?: string }): Observable<Tenant> {
    return this.http.patch<Tenant>(`${this.base}/tenant`, body);
  }

  // --- members and invitations --------------------------------------------

  members(cursor?: string, limit?: number): Observable<MemberList> {
    let params = new HttpParams();
    if (cursor) params = params.set('cursor', cursor);
    if (limit !== undefined) params = params.set('limit', limit);
    return this.http.get<MemberList>(`${this.base}/members`, { params });
  }

  changeMemberRole(memberId: string, role: Role): Observable<Member> {
    return this.http.patch<Member>(`${this.base}/members/${memberId}`, { role });
  }

  renameMember(memberId: string, displayName: string): Observable<Member> {
    return this.http.patch<Member>(`${this.base}/members/${memberId}`, {
      display_name: displayName,
    });
  }

  removeMember(memberId: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/members/${memberId}`);
  }

  invitations(): Observable<{ items: Invitation[] }> {
    return this.http.get<{ items: Invitation[] }>(`${this.base}/invitations`);
  }

  invite(email: string, role: Role, displayName?: string | null): Observable<Invitation> {
    const body: { email: string; role: Role; display_name?: string } = { email, role };
    const trimmed = displayName?.trim();
    if (trimmed) {
      body.display_name = trimmed;
    }
    return this.http.post<Invitation>(`${this.base}/invitations`, body);
  }

  resendInvitation(id: string): Observable<Invitation> {
    return this.http.post<Invitation>(`${this.base}/invitations/${id}/resend`, {});
  }

  revokeInvitation(invitationId: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/invitations/${invitationId}`);
  }

  /** Whom an invitation was sent to, shown before the invitee enters a password (public). */
  previewInvitation(token: string): Observable<{ email: string }> {
    return this.http.post<{ email: string }>(`${this.base}/invitations/preview`, { token });
  }

  acceptInvitation(token: string, password?: string): Observable<Session> {
    return this.http.post<Session>(`${this.base}/invitations/accept`, { token, password });
  }

  // --- reference ----------------------------------------------------------

  configOptions(): Observable<ConfigOptions> {
    return this.http.get<ConfigOptions>(`${this.base}/reference/config-options`);
  }

  baseUnits(): Observable<{ items: BaseUnit[] }> {
    return this.http.get<{ items: BaseUnit[] }>(`${this.base}/reference/base-units`);
  }

  // --- products -----------------------------------------------------------

  products(params?: {
    cursor?: string;
    limit?: number;
    status?: 'active' | 'archived' | 'all';
    q?: string;
  }): Observable<{ items: Product[]; next_cursor: string | null }> {
    const query = new URLSearchParams();
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit) query.set('limit', String(params.limit));
    if (params?.status) query.set('status', params.status);
    if (params?.q) query.set('q', params.q);
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<{ items: Product[]; next_cursor: string | null }>(
      `${this.base}/products${qs}`,
    );
  }

  product(productId: string): Observable<Product> {
    return this.http.get<Product>(`${this.base}/products/${productId}`);
  }

  createProduct(body: ProductCreate, idempotencyKey?: string): Observable<Product> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<Product>(`${this.base}/products`, body, { headers });
  }

  updateProduct(productId: string, body: ProductUpdate): Observable<Product> {
    return this.http.patch<Product>(`${this.base}/products/${productId}`, body);
  }

  archiveProduct(productId: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/products/${productId}`);
  }

  approveSubstitute(productId: string, substituteProductId: string): Observable<void> {
    return this.http.post<void>(`${this.base}/products/${productId}/substitutes`, {
      substitute_product_id: substituteProductId,
    });
  }

  // --- suppliers ----------------------------------------------------------

  suppliers(params?: {
    cursor?: string;
    limit?: number;
    status?: 'active' | 'preferred' | 'blocked' | 'archived' | 'all';
  }): Observable<{ items: Supplier[]; next_cursor: string | null }> {
    const query = new URLSearchParams();
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit) query.set('limit', String(params.limit));
    if (params?.status) query.set('status', params.status);
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<{ items: Supplier[]; next_cursor: string | null }>(
      `${this.base}/suppliers${qs}`,
    );
  }

  refreshSchedules(params?: { cursor?: string; limit?: number }): Observable<{
    items: RefreshSchedule[];
    next_cursor: string | null;
  }> {
    const query = new URLSearchParams();
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit) query.set('limit', String(params.limit));
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<{ items: RefreshSchedule[]; next_cursor: string | null }>(
      `${this.base}/refresh-schedules${qs}`,
    );
  }

  createRefreshSchedule(body: RefreshScheduleCreate, idempotencyKey?: string): Observable<RefreshSchedule> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<RefreshSchedule>(`${this.base}/refresh-schedules`, body, { headers });
  }

  updateRefreshSchedule(scheduleId: string, body: RefreshScheduleUpdate): Observable<RefreshSchedule> {
    return this.http.patch<RefreshSchedule>(`${this.base}/refresh-schedules/${scheduleId}`, body);
  }

  supplier(supplierId: string): Observable<Supplier> {
    return this.http.get<Supplier>(`${this.base}/suppliers/${supplierId}`);
  }

  createSupplier(body: SupplierCreate, idempotencyKey?: string): Observable<Supplier> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<Supplier>(`${this.base}/suppliers`, body, { headers });
  }

  updateSupplier(supplierId: string, body: SupplierUpdate): Observable<Supplier> {
    return this.http.patch<Supplier>(`${this.base}/suppliers/${supplierId}`, body);
  }

  archiveSupplier(supplierId: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/suppliers/${supplierId}`);
  }

  getSupplierScorecard(
    supplierId: string,
    params?: { window_months?: number },
  ): Observable<SupplierScorecard> {
    const query = new URLSearchParams();
    if (params?.window_months !== undefined) {
      query.set('window_months', String(params.window_months));
    }
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<SupplierScorecard>(
      `${this.base}/suppliers/${encodeURIComponent(supplierId)}/scorecard${qs}`,
    );
  }

  getSupplierCommercialTerms(
    supplierId: string,
  ): Observable<{ items: SupplierCommercialTerm[] }> {
    return this.http.get<{ items: SupplierCommercialTerm[] }>(
      `${this.base}/suppliers/${encodeURIComponent(supplierId)}/commercial-terms`,
    );
  }

  createSupplierCommercialTerm(
    supplierId: string,
    body: SupplierCommercialTermCreate,
    idempotencyKey?: string,
  ): Observable<SupplierCommercialTerm> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<SupplierCommercialTerm>(
      `${this.base}/suppliers/${encodeURIComponent(supplierId)}/commercial-terms`,
      body,
      { headers },
    );
  }

  // --- aliases ------------------------------------------------------------

  aliases(): Observable<{ items: Alias[] }> {
    return this.http.get<{ items: Alias[] }>(`${this.base}/aliases`);
  }

  createAlias(body: {
    workspace_product_id: string;
    supplier_id?: string | null;
    alias_text: string;
  }): Observable<Alias> {
    return this.http.post<Alias>(`${this.base}/aliases`, body);
  }

  deleteAlias(aliasId: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/aliases/${aliasId}`);
  }

  // --- imports ------------------------------------------------------------

  uploadImport(kind: 'products' | 'suppliers', file: File): Observable<ImportPreview> {
    const formData = new FormData();
    formData.append('kind', kind);
    formData.append('file', file);
    return this.http.post<ImportPreview>(`${this.base}/imports`, formData);
  }

  commitImport(
    importId: string,
    onDuplicate: 'skip' | 'update' = 'skip',
  ): Observable<ImportResult> {
    return this.http.post<ImportResult>(`${this.base}/imports/${importId}/commit`, {
      on_duplicate: onDuplicate,
    });
  }

  // --- documents & quotation inbox (Chunk 4.3) -----------------------------

  presignDocument(body: PresignRequest, idempotencyKey?: string): Observable<PresignResponse> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<PresignResponse>(`${this.base}/documents/presign`, body, { headers });
  }

  uploadFileToStorage(
    uploadUrl: string,
    file: File,
    uploadFields?: Record<string, string>,
  ): Observable<void> {
    if (uploadFields && Object.keys(uploadFields).length > 0) {
      const formData = new FormData();
      for (const [k, v] of Object.entries(uploadFields)) {
        formData.append(k, v);
      }
      formData.append('file', file);
      return this.http.post<void>(uploadUrl, formData, { context: storageContext() });
    }
    return this.http.put<void>(uploadUrl, file, {
      context: storageContext(),
      headers: {
        'Content-Type': file.type || 'application/octet-stream',
      },
    });
  }

  getDocument(documentId: string): Observable<Document> {
    return this.http.get<Document>(`${this.base}/documents/${documentId}`);
  }

  getDocumentDownloadUrl(
    documentId: string,
    disposition: 'inline' | 'attachment' = 'inline',
  ): Observable<DocumentDownloadResponse> {
    const query = disposition === 'attachment' ? '?disposition=attachment' : '';
    return this.http.get<DocumentDownloadResponse>(
      `${this.base}/documents/${documentId}/download${query}`,
    );
  }

  createQuotation(body: QuotationCreate, idempotencyKey?: string): Observable<Quotation> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<Quotation>(`${this.base}/quotations`, body, { headers });
  }

  getQuotation(quotationId: string): Observable<QuotationDetail> {
    return this.http.get<QuotationDetail>(`${this.base}/quotations/${quotationId}`);
  }

  patchQuotation(
    quotationId: string,
    body: QuotationReviewPatch,
    idempotencyKey?: string,
  ): Observable<QuotationDetail> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.patch<QuotationDetail>(`${this.base}/quotations/${quotationId}`, body, {
      headers,
    });
  }

  extractQuotation(quotationId: string, idempotencyKey?: string): Observable<Job> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<Job>(`${this.base}/quotations/${quotationId}/extract`, {}, { headers });
  }

  confirmQuotation(
    quotationId: string,
    body?: { previous_quotation_id?: string | null; acknowledge_mismatch?: boolean },
    idempotencyKey?: string,
  ): Observable<Quotation> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<Quotation>(
      `${this.base}/quotations/${quotationId}/confirm`,
      body ?? {},
      { headers },
    );
  }

  refuseQuotation(
    quotationId: string,
    body?: { reason?: string | null },
    idempotencyKey?: string,
  ): Observable<Quotation> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<Quotation>(
      `${this.base}/quotations/${quotationId}/refuse`,
      body ?? {},
      { headers },
    );
  }

  archiveQuotation(quotationId: string, idempotencyKey?: string): Observable<Quotation> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<Quotation>(
      `${this.base}/quotations/${quotationId}/archive`,
      {},
      { headers },
    );
  }

  restoreQuotation(quotationId: string, idempotencyKey?: string): Observable<Quotation> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<Quotation>(
      `${this.base}/quotations/${quotationId}/restore`,
      {},
      { headers },
    );
  }

  retryExtraction(quotationId: string, idempotencyKey?: string): Observable<Quotation> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<Quotation>(
      `${this.base}/quotations/${quotationId}/retry-extraction`,
      {},
      { headers },
    );
  }

  replaceDocument(
    quotationId: string,
    documentId: string,
    idempotencyKey?: string,
  ): Observable<Quotation> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<Quotation>(
      `${this.base}/quotations/${quotationId}/replace-document`,
      { document_id: documentId },
      { headers },
    );
  }

  exportQuotation(quotationId: string): Observable<Blob> {
    return this.http.get(`${this.base}/quotations/${quotationId}/export?format=csv`, {
      responseType: 'blob',
    });
  }

  getAuditTrail(quotationId: string): Observable<{ items: AuditTrailEntry[] }> {
    return this.http.get<{ items: AuditTrailEntry[] }>(
      `${this.base}/quotations/${quotationId}/audit-trail`,
    );
  }

  getJob(jobId: string): Observable<Job> {
    return this.http.get<Job>(`${this.base}/jobs/${jobId}`);
  }

  getReviewTasks(
    params?: ReviewTaskFilters,
  ): Observable<{ items: ReviewTask[]; next_cursor: string | null; total?: number | null }> {
    const query = new URLSearchParams();
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit) query.set('limit', String(params.limit));
    if (params?.status) query.set('status', params.status);
    if (params?.priority) query.set('priority', params.priority);
    if (params?.supplier_id) query.set('supplier_id', params.supplier_id);
    if (params?.reason) query.set('reason', params.reason);
    if (params?.quotation_status) query.set('quotation_status', params.quotation_status);
    if (params?.search) query.set('search', params.search);
    if (params?.date_from) query.set('date_from', params.date_from);
    if (params?.date_to) query.set('date_to', params.date_to);
    if (params?.sort_by) query.set('sort_by', params.sort_by);
    if (params?.sort_order) query.set('sort_order', params.sort_order);
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<{ items: ReviewTask[]; next_cursor: string | null; total?: number | null }>(
      `${this.base}/review-tasks${qs}`,
    );
  }

  updateReviewTaskPriority(taskId: string, priority: ReviewTaskPriority): Observable<ReviewTask> {
    return this.http.patch<ReviewTask>(`${this.base}/review-tasks/${taskId}/priority`, { priority });
  }

  // --- matching & normalisation (Chunk 4.4) -------------------------------

  getQuotationMatches(quotationId: string): Observable<QuotationMatches> {
    return this.http.get<QuotationMatches>(`${this.base}/quotations/${quotationId}/matches`);
  }

  getMatchTasks(params?: {
    cursor?: string;
    limit?: number;
    status?: MatchTaskStatus | 'all';
    priority?: MatchTaskPriority;
    reason?: MatchTaskReason;
    quotation_id?: string;
    search?: string;
    date_from?: string;
    date_to?: string;
    sort_by?: 'created_at' | 'priority' | 'status';
    sort_order?: 'asc' | 'desc';
  }): Observable<{ items: MatchQueueItem[]; next_cursor: string | null; rfq_id?: string | null; total?: number | null }> {
    const query = new URLSearchParams();
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit) query.set('limit', String(params.limit));
    if (params?.status) query.set('status', params.status);
    if (params?.priority) query.set('priority', params.priority);
    if (params?.reason) query.set('reason', params.reason);
    if (params?.quotation_id) query.set('quotation_id', params.quotation_id);
    if (params?.search) query.set('search', params.search);
    if (params?.date_from) query.set('date_from', params.date_from);
    if (params?.date_to) query.set('date_to', params.date_to);
    if (params?.sort_by) query.set('sort_by', params.sort_by);
    if (params?.sort_order) query.set('sort_order', params.sort_order);
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<{ items: MatchQueueItem[]; next_cursor: string | null; rfq_id?: string | null; total?: number | null }>(
      `${this.base}/match-tasks${qs}`,
    );
  }

  getExactMatchCount(): Observable<{ count: number }> {
    return this.http.get<{ count: number }>(`${this.base}/match-tasks/exact-matches`);
  }

  confirmExactMatches(idempotencyKey: string): Observable<BulkConfirmResult> {
    return this.http.post<BulkConfirmResult>(
      `${this.base}/match-tasks/confirm-exact`,
      {},
      { headers: { 'Idempotency-Key': idempotencyKey } },
    );
  }

  listCatalogueRefreshReviews(params?: {
    status?: 'pending_review' | 'processing' | 'approved' | 'rejected' | 'all';
    cursor?: string;
    limit?: number;
  }): Observable<{ items: CatalogueRefreshReview[]; next_cursor: string | null }> {
    const query = new URLSearchParams();
    if (params?.status) query.set('status', params.status);
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit) query.set('limit', String(params.limit));
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<{ items: CatalogueRefreshReview[]; next_cursor: string | null }>(
      `${this.base}/catalogue-refresh-reviews${qs}`,
    );
  }

  approveCatalogueRefreshReview(reviewId: string): Observable<CatalogueRefreshReviewDecision> {
    return this.http.post<CatalogueRefreshReviewDecision>(
      `${this.base}/catalogue-refresh-reviews/${reviewId}/approve`,
      {},
    );
  }

  rejectCatalogueRefreshReview(reviewId: string): Observable<CatalogueRefreshReviewDecision> {
    return this.http.post<CatalogueRefreshReviewDecision>(
      `${this.base}/catalogue-refresh-reviews/${reviewId}/reject`,
      {},
    );
  }

  getMatchTaskForLine(lineId: string): Observable<MatchTask> {
    return this.http.get<MatchTask>(`${this.base}/quotation-lines/${lineId}/match-task`);
  }

  getNextMatchTask(
    excludeTaskId?: string,
    quotationId?: string,
  ): Observable<{
    next_task_id: string | null;
    next_quotation_line_id: string | null;
  }> {
    const query = new URLSearchParams();
    if (excludeTaskId) query.set('exclude_task_id', excludeTaskId);
    if (quotationId) query.set('quotation_id', quotationId);
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<{
      next_task_id: string | null;
      next_quotation_line_id: string | null;
    }>(`${this.base}/match-tasks/next${qs}`);
  }

  resolveMatch(
    lineId: string,
    body: MatchResolutionRequest,
    idempotencyKey?: string,
  ): Observable<MatchDecision> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<MatchDecision>(
      `${this.base}/quotation-lines/${lineId}/match`,
      body,
      { headers },
    );
  }

  getDecisionHistory(lineId: string): Observable<MatchDecisionHistory> {
    return this.http.get<MatchDecisionHistory>(`${this.base}/quotation-lines/${lineId}/match/history`);
  }

  addManualCandidate(lineId: string, productId: string): Observable<MatchCandidate> {
    return this.http.post<MatchCandidate>(
      `${this.base}/quotation-lines/${lineId}/match-candidates/manual`,
      { product_id: productId },
    );
  }

  correctMatch(
    lineId: string,
    body: MatchCorrectionRequest,
    idempotencyKey?: string,
  ): Observable<MatchCorrectionResponse> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<MatchCorrectionResponse>(
      `${this.base}/quotation-lines/${lineId}/match/corrections`,
      body,
      { headers },
    );
  }

  getLandedCost(lineId: string): Observable<LandedCost> {
    return this.http.get<LandedCost>(`${this.base}/quotation-lines/${lineId}/landed-cost`);
  }

  // --- smart compare & intelligence (Chunk 4.5) ----------------------------

  getOffers(params: {
    product_id: string;
    quantity: string;
    include_expired?: boolean;
    cursor?: string;
    limit?: number;
  }): Observable<{ items: Offer[]; next_cursor: string | null }> {
    const query = new URLSearchParams();
    query.set('product_id', params.product_id);
    query.set('quantity', params.quantity);
    if (params.include_expired !== undefined) {
      query.set('include_expired', String(params.include_expired));
    }
    if (params.cursor) query.set('cursor', params.cursor);
    if (params.limit) query.set('limit', String(params.limit));
    return this.http.get<{ items: Offer[]; next_cursor: string | null }>(
      `${this.base}/offers?${query.toString()}`,
    );
  }

  compareOffers(params: {
    product_id: string;
    quantity: string;
  }): Observable<OfferComparison> {
    const query = new URLSearchParams();
    query.set('product_id', params.product_id);
    query.set('quantity', params.quantity);
    return this.http.get<OfferComparison>(
      `${this.base}/offers/compare?${query.toString()}`,
    );
  }

  getPriceHistory(
    productId: string,
    params?: {
      supplier_id?: string;
      window_months?: number;
      cursor?: string;
      limit?: number;
    },
  ): Observable<PriceHistoryResponse> {
    const query = new URLSearchParams();
    if (params?.supplier_id) query.set('supplier_id', params.supplier_id);
    if (params?.window_months !== undefined) {
      query.set('window_months', String(params.window_months));
    }
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<PriceHistoryResponse>(
      `${this.base}/products/${productId}/price-history${qs}`,
    );
  }

  optimiseBasket(
    body: BasketOptimiseRequest,
    idempotencyKey?: string,
  ): Observable<BasketSplitJob> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<BasketSplitJob>(`${this.base}/baskets/optimise`, body, { headers });
  }

  listBasketSplitJobs(params?: { cursor?: string; limit?: number }): Observable<BasketSplitJobList> {
    const query = new URLSearchParams();
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit) query.set('limit', String(params.limit));
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<BasketSplitJobList>(`${this.base}/baskets${qs}`);
  }

  getBasketSplitJob(id: string): Observable<BasketSplitJob> {
    return this.http.get<BasketSplitJob>(`${this.base}/baskets/${id}`);
  }

  prepareSplitRequests(
    basketId: string,
    body: SplitPrepareRequest,
    idempotencyKey?: string,
  ): Observable<SplitPrepareResponse> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<SplitPrepareResponse>(
      `${this.base}/baskets/${basketId}/prepare-requests`,
      body,
      headers ? { headers } : undefined,
    );
  }

  getAlerts(params?: {
    kind?: AlertKind;
    cursor?: string;
    limit?: number;
  }): Observable<{ items: Alert[]; next_cursor: string | null }> {
    const query = new URLSearchParams();
    if (params?.kind) query.set('kind', params.kind);
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<{ items: Alert[]; next_cursor: string | null }>(
      `${this.base}/alerts${qs}`,
    );
  }

  dismissAlert(id: string, idempotencyKey?: string): Observable<AlertDismissal> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<AlertDismissal>(
      `${this.base}/alerts/${encodeURIComponent(id)}/dismiss`,
      {},
      { headers },
    );
  }

  // --- value proof, exports & billing (Chunk 4.6) ---------------------------

  recordPurchase(
    body: PurchaseOutcomeCreate,
    idempotencyKey?: string,
  ): Observable<PurchaseOutcomeCreated> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<PurchaseOutcomeCreated>(`${this.base}/purchases`, body, { headers });
  }

  getPurchasePrefill(purchaseOrderId: string): Observable<PurchaseOutcomePrefill> {
    const query = new URLSearchParams({ purchase_order_id: purchaseOrderId });
    return this.http.get<PurchaseOutcomePrefill>(`${this.base}/purchases/prefill?${query.toString()}`);
  }

  getSavings(params?: {
    status?: SavingStatus;
    period_start?: string;
    period_end?: string;
    supplier_id?: string;
    branch_id?: string | null;
    cursor?: string;
    limit?: number;
  }): Observable<SavingList> {
    const query = new URLSearchParams();
    if (params?.status) query.set('status', params.status);
    if (params?.period_start) query.set('period_start', params.period_start);
    if (params?.period_end) query.set('period_end', params.period_end);
    if (params?.supplier_id) query.set('supplier_id', params.supplier_id);
    if (params?.branch_id !== undefined && params?.branch_id !== null) {
      query.set('branch_id', params.branch_id);
    }
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<SavingList>(`${this.base}/savings${qs}`);
  }

  getSaving(id: string): Observable<SavingRecord> {
    return this.http.get<SavingRecord>(`${this.base}/savings/${encodeURIComponent(id)}`);
  }

  getSavingEvidence(id: string): Observable<SavingEvidence> {
    return this.http.get<SavingEvidence>(
      `${this.base}/savings/${encodeURIComponent(id)}/evidence`,
    );
  }

  verifySaving(id: string, idempotencyKey?: string): Observable<SavingRecord> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<SavingRecord>(
      `${this.base}/savings/${encodeURIComponent(id)}/verify`,
      {},
      { headers },
    );
  }

  createExport(body: ExportCreate, idempotencyKey?: string): Observable<ExportJob> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<ExportJob>(`${this.base}/exports`, body, { headers });
  }

  getExportJob(id: string): Observable<ExportJob> {
    return this.http.get<ExportJob>(`${this.base}/exports/${encodeURIComponent(id)}`);
  }

  getBillingAccount(): Observable<BillingAccount> {
    return this.http.get<BillingAccount>(`${this.base}/billing/account`);
  }

  checkActiveCatalogueProductsLimit(): Observable<LimitCheck> {
    return this.http.get<LimitCheck>(
      `${this.base}/billing/limits/active-catalogue-products`,
    );
  }

  // --- organisation model (007) ---------------------------------------------

  listBranches(params?: {
    is_active?: boolean;
    cursor?: string;
    limit?: number;
  }): Observable<BranchList> {
    const query = new URLSearchParams();
    if (params?.is_active !== undefined) query.set('is_active', String(params.is_active));
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<BranchList>(`${this.base}/organisation/branches${qs}`);
  }

  createBranch(body: BranchCreate, idempotencyKey?: string): Observable<Branch> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<Branch>(`${this.base}/organisation/branches`, body, { headers });
  }

  updateBranch(branchId: string, body: BranchUpdate): Observable<Branch> {
    return this.http.patch<Branch>(
      `${this.base}/organisation/branches/${branchId}`,
      body,
    );
  }

  listCostCentres(params?: {
    branch_id?: string;
    is_archived?: boolean;
    cursor?: string;
    limit?: number;
  }): Observable<CostCentreList> {
    const query = new URLSearchParams();
    if (params?.branch_id) query.set('branch_id', params.branch_id);
    if (params?.is_archived !== undefined) {
      query.set('is_archived', String(params.is_archived));
    }
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<CostCentreList>(`${this.base}/organisation/cost-centres${qs}`);
  }

  createCostCentre(body: CostCentreCreate, idempotencyKey?: string): Observable<CostCentre> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<CostCentre>(`${this.base}/organisation/cost-centres`, body, {
      headers,
    });
  }

  updateCostCentre(
    costCentreId: string,
    body: CostCentreUpdate,
  ): Observable<CostCentre> {
    return this.http.patch<CostCentre>(
      `${this.base}/organisation/cost-centres/${costCentreId}`,
      body,
    );
  }

  listBudgets(params?: {
    scope?: BudgetScope;
    branch_id?: string;
    cost_centre_id?: string;
    cursor?: string;
    limit?: number;
  }): Observable<BudgetList> {
    const query = new URLSearchParams();
    if (params?.scope) query.set('scope', params.scope);
    if (params?.branch_id) query.set('branch_id', params.branch_id);
    if (params?.cost_centre_id) query.set('cost_centre_id', params.cost_centre_id);
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<BudgetList>(`${this.base}/organisation/budgets${qs}`);
  }

  createBudget(body: BudgetCreate, idempotencyKey?: string): Observable<BudgetCreated> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<BudgetCreated>(`${this.base}/organisation/budgets`, body, {
      headers,
    });
  }

  createBranchRoleAssignment(
    body: BranchRoleAssignmentCreate,
    idempotencyKey?: string,
  ): Observable<BranchRoleAssignment> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<BranchRoleAssignment>(
      `${this.base}/organisation/branch-role-assignments`,
      body,
      { headers },
    );
  }

  removeBranchRoleAssignment(assignmentId: string): Observable<void> {
    return this.http.delete<void>(
      `${this.base}/organisation/branch-role-assignments/${assignmentId}`,
    );
  }

  // --- requests + approvals (008) --------------------------------------------

  listRequests(params?: {
    status?: PurchaseRequestStatus;
    branch_id?: string;
    cursor?: string;
    limit?: number;
    eligible_for_order?: boolean;
    q?: string;
    sort?: import('../../features/requests/requests-api').PurchaseRequestSort;
    mine?: boolean;
  }): Observable<PurchaseRequestList> {
    const query = new URLSearchParams();
    if (params?.status) query.set('status', params.status);
    if (params?.branch_id) query.set('branch_id', params.branch_id);
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    if (params?.eligible_for_order) query.set('eligible_for_order', 'true');
    if (params?.q?.trim()) query.set('q', params.q.trim());
    if (params?.sort && params.sort !== 'created_desc') query.set('sort', params.sort);
    if (params?.mine) query.set('mine', 'true');
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<PurchaseRequestList>(`${this.base}/requests${qs}`);
  }

  getRequest(requestId: string): Observable<PurchaseRequest> {
    return this.http.get<PurchaseRequest>(`${this.base}/requests/${requestId}`);
  }

  createRequest(
    body: PurchaseRequestCreate,
    idempotencyKey?: string,
  ): Observable<PurchaseRequest> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<PurchaseRequest>(`${this.base}/requests`, body, { headers });
  }

  updateRequest(requestId: string, body: PurchaseRequestUpdate): Observable<PurchaseRequest> {
    return this.http.patch<PurchaseRequest>(`${this.base}/requests/${requestId}`, body);
  }

  submitRequest(requestId: string, idempotencyKey?: string): Observable<PurchaseRequest> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<PurchaseRequest>(
      `${this.base}/requests/${requestId}/submit`,
      null,
      { headers },
    );
  }

  withdrawRequest(requestId: string, idempotencyKey?: string): Observable<PurchaseRequest> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<PurchaseRequest>(
      `${this.base}/requests/${requestId}/withdraw`,
      null,
      headers ? { headers } : undefined,
    );
  }

  approveRequest(
    requestId: string,
    body: ApprovalDecisionInput,
    idempotencyKey?: string,
  ): Observable<PurchaseRequest> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<PurchaseRequest>(`${this.base}/requests/${requestId}/approve`, body, { headers });
  }

  rejectRequest(
    requestId: string,
    body: ApprovalDecisionInput,
    idempotencyKey?: string,
  ): Observable<PurchaseRequest> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<PurchaseRequest>(`${this.base}/requests/${requestId}/reject`, body, { headers });
  }

  submitGroup(groupId: string, idempotencyKey?: string): Observable<PurchaseRequest[]> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<PurchaseRequest[]>(
      `${this.base}/request-groups/${groupId}/submit`,
      null,
      { headers },
    );
  }

  approveGroup(
    groupId: string,
    body?: ApprovalDecisionInput,
    idempotencyKey?: string,
  ): Observable<PurchaseRequest[]> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<PurchaseRequest[]>(
      `${this.base}/request-groups/${groupId}/approve`,
      body ?? {},
      { headers },
    );
  }

  rejectGroup(
    groupId: string,
    body: ApprovalDecisionInput,
    idempotencyKey?: string,
  ): Observable<PurchaseRequest[]> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<PurchaseRequest[]>(
      `${this.base}/request-groups/${groupId}/reject`,
      body,
      { headers },
    );
  }

  withdrawGroup(groupId: string, idempotencyKey?: string): Observable<PurchaseRequest[]> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<PurchaseRequest[]>(
      `${this.base}/request-groups/${groupId}/withdraw`,
      null,
      { headers },
    );
  }

  bulkDecide(body: BulkApprovalDecisionInput, idempotencyKey: string): Observable<BulkApprovalDecisionResponse> {
    return this.http.post<BulkApprovalDecisionResponse>(`${this.base}/approvals/bulk-decisions`, body, {
      headers: { 'Idempotency-Key': idempotencyKey },
    });
  }

  listPendingApprovals(params?: {
    sort?: PendingApprovalSort;
    branch_id?: string;
    cursor?: string;
    limit?: number;
  }): Observable<PendingApprovalList> {
    const query = new URLSearchParams();
    if (params?.sort) query.set('sort', params.sort);
    if (params?.branch_id) query.set('branch_id', params.branch_id);
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<PendingApprovalList>(`${this.base}/approvals/pending${qs}`);
  }

  listThresholdRules(params?: {
    cursor?: string;
    limit?: number;
  }): Observable<ThresholdRuleList> {
    const query = new URLSearchParams();
    if (params?.cursor) query.set('cursor', params.cursor);
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<ThresholdRuleList>(`${this.base}/approvals/threshold-rules${qs}`);
  }

  createThresholdRule(
    body: ThresholdRuleCreate,
    idempotencyKey?: string,
  ): Observable<ThresholdRule> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<ThresholdRule>(`${this.base}/approvals/threshold-rules`, body, {
      headers,
    });
  }

  updateThresholdRule(ruleId: string, body: ThresholdRuleUpdate): Observable<ThresholdRule> {
    return this.http.patch<ThresholdRule>(
      `${this.base}/approvals/threshold-rules/${ruleId}`,
      body,
    );
  }

  deleteThresholdRule(ruleId: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/approvals/threshold-rules/${ruleId}`);
  }

  listApprovalDelegations(params?: { membership_id?: string }): Observable<ApprovalDelegationList> {
    const query = new URLSearchParams();
    if (params?.membership_id) query.set('membership_id', params.membership_id);
    const qs = query.toString() ? `?${query.toString()}` : '';
    return this.http.get<ApprovalDelegationList>(`${this.base}/approvals/delegations${qs}`);
  }

  createApprovalDelegation(
    body: ApprovalDelegationCreate,
    idempotencyKey?: string,
  ): Observable<ApprovalDelegation> {
    const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined;
    return this.http.post<ApprovalDelegation>(`${this.base}/approvals/delegations`, body, {
      headers,
    });
  }

  cancelApprovalDelegation(delegationId: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/approvals/delegations/${delegationId}`);
  }
}

/** The upload URL is a Storage object URL our API issued; Storage authorises it with the JWT. */
function storageContext(): HttpContext {
  return new HttpContext().set(SEND_SESSION_TOKEN, true);
}
