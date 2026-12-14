from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator, model_validator

type PurchaseRequestStatus = Literal[
    "draft", "submitted", "approved", "rejected", "withdrawn", "ordered", "delivered"
]
type PurchaseRequestSort = Literal[
    "created_desc", "created_asc", "required_by_asc", "required_by_desc", "total_desc", "total_asc"
]


# Terminal request states have no pending approval work; approved/ordered still progress.
TERMINAL_REQUEST_STATUSES = ("withdrawn", "rejected", "delivered")

type ApprovalStepStatus = Literal["pending", "approved", "rejected"]
type ApprovalStepSource = Literal[
    "threshold_match", "group_threshold_match", "delegate", "owner_fallback"
]


class StrictApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Money(StrictApiModel):
    amount: StrictStr = Field(pattern=r"^-?\d+(\.\d{1,4})?$")
    currency: StrictStr = Field(pattern=r"^[A-Z]{3}$")


class BudgetStatus(BaseModel):
    remaining_amount: Money | None = None
    exceeds: bool = False
    status: Literal["within", "near", "over", "no_budget"] = "within"
    reason_code: str | None = None


class PurchaseRequestLine(BaseModel):
    id: UUID
    workspace_product_id: UUID
    quantity: StrictStr = Field(pattern=r"^\d+(\.\d{1,6})?$")
    quantity_received: StrictStr | None = Field(default=None, pattern=r"^\d+(\.\d{1,6})?$")
    note: str | None = None
    estimated_unit_price: Money | None = None
    estimated_unit_price_source_landed_cost_id: UUID | None = None
    # The supplier's own quoted per-pack price (before VAT/delivery/discounts) from the RFQ
    # response the request was prepared from; null for any line without that provenance. This,
    # not `estimated_unit_price` (a landed estimate), is what a purchase order may pre-fill.
    quoted_unit_price: Money | None = None
    quoted_prices_include_vat: bool = False
    quoted_vat_rate: str | None = None
    quoted_net_unit_price: Money | None = None
    product_name: str | None = None
    base_unit: str | None = None
    pack_base_quantity: StrictStr | None = Field(default=None, pattern=r"^\d+(\.\d{1,6})?$")


class PurchaseRequestLineInput(StrictApiModel):
    workspace_product_id: UUID
    quantity: StrictStr = Field(pattern=r"^\d+(\.\d{1,6})?$")
    note: str | None = None

    @field_validator("note")
    @classmethod
    def trim_note(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


class ApprovalStep(BaseModel):
    self_approval: bool = False
    id: UUID
    assigned_membership_id: UUID
    assigned_name: str | None = None
    assigned_email: str | None = None
    decided_name: str | None = None
    decided_email: str | None = None
    source: ApprovalStepSource
    status: ApprovalStepStatus
    comment: str | None = None
    decided_by_membership_id: UUID | None = None
    decided_at: datetime | None = None


class AutoPreparedProvenance(BaseModel):
    """Set when an RFQ auto-preparation guardrail, not a person, drafted the request (finding
    38a). The supplier is the one whose RFQ response won the guardrail."""

    guardrail_id: UUID
    rfq_id: UUID | None = None
    supplier_id: UUID | None = None
    supplier_name: str | None = None
    created_at: datetime


class RequestSource(BaseModel):
    """The RFQ response a request was prepared from, so request, approval and order screens can
    say which supplier and RFQ it is about (UX audit 2026-10-28, R1-H4)."""

    rfq_id: UUID
    # None when the reader cannot read the RFQ (approvers, branch managers): show no number then.
    rfq_reference_number: int | None = None
    rfq_response_id: UUID
    quotation_id: UUID
    supplier_id: UUID
    supplier_name: str | None = None


class RequestGroupSibling(BaseModel):
    id: UUID
    position: int
    supplier_name: str | None = None


class RequestGroupSummary(BaseModel):
    id: UUID
    rfq_id: UUID
    rfq_reference_number: int | None = None
    position: int
    size: int
    combined_total: Money
    best_single_total: Money | None
    saving: Money | None
    sibling_request_ids: list[UUID]
    siblings: list[RequestGroupSibling] = Field(default_factory=list)


class PurchaseRequest(BaseModel):
    id: UUID
    request_group: RequestGroupSummary | None = None
    source_rfq_response_id: UUID | None = None
    source: RequestSource | None = None
    auto_prepared: AutoPreparedProvenance | None = None
    branch_id: UUID
    cost_centre_id: UUID | None = None
    requested_by_membership_id: UUID
    requester_name: str | None = None
    requester_email: str | None = None
    required_by_date: date
    status: PurchaseRequestStatus
    lines: list[PurchaseRequestLine]
    estimated_total: Money | None = None
    has_incomplete_estimate: bool
    budget_status: BudgetStatus | None = None
    approval_step: ApprovalStep | None = None
    has_quantity_to_order: bool | None = None
    submitted_at: datetime | None = None
    withdrawn_at: datetime | None = None
    delivered_at: datetime | None = None
    delivery_confirmed_by_membership_id: UUID | None = None
    has_delivery_discrepancy: bool = False
    created_at: datetime
    updated_at: datetime | None = None


class PurchaseRequestCreate(StrictApiModel):
    branch_id: UUID
    cost_centre_id: UUID | None = None
    required_by_date: date
    lines: list[PurchaseRequestLineInput] = Field(min_length=1)


class PurchaseRequestUpdate(StrictApiModel):
    branch_id: UUID | None = None
    cost_centre_id: UUID | None = None
    required_by_date: date | None = None
    lines: list[PurchaseRequestLineInput] | None = Field(default=None, min_length=1)


class PurchaseRequestList(BaseModel):
    items: list[PurchaseRequest]
    next_cursor: str | None = None
    # Requests matching the filters across all pages, when the list path can count them in
    # the page query itself; None where it cannot (an offset past the end, order eligibility).
    total: int | None = Field(default=None, ge=0)


PendingApprovalSort = Literal[
    "submitted_desc", "submitted_asc", "required_by_asc", "total_desc", "total_asc"
]


class PendingApprovalList(BaseModel):
    items: list[PurchaseRequest]
    next_cursor: str | None = None
    total: int = Field(ge=0)


class ApprovalDecisionInput(StrictApiModel):
    comment: str | None = None


class BulkApprovalDecisionInput(StrictApiModel):
    decision: Literal["approved", "rejected"]
    comment: str | None = Field(default=None, max_length=2000)
    request_ids: list[UUID] = Field(min_length=1, max_length=25)

    @field_validator("request_ids")
    @classmethod
    def unique_request_ids(cls, value: list[UUID]) -> list[UUID]:
        if len(value) != len(set(value)):
            raise ValueError("Request ids must be unique.")
        return value

    @model_validator(mode="after")
    def rejection_requires_comment(self) -> BulkApprovalDecisionInput:
        if self.decision == "rejected" and (self.comment is None or not self.comment.strip()):
            raise ValueError("A rejection comment is required.")
        return self


class BulkApprovalDecisionResult(BaseModel):
    request_id: UUID
    outcome: Literal["decided", "failed"]
    error_code: str | None = None
    request: PurchaseRequest | None = None


class BulkApprovalDecisionResponse(BaseModel):
    results: list[BulkApprovalDecisionResult] = Field(min_length=1, max_length=25)
    decided_count: int = Field(ge=0, le=25)
    failed_count: int = Field(ge=0, le=25)


class DeliveryConfirmationLineInput(StrictApiModel):
    purchase_request_line_id: UUID
    quantity_received: StrictStr = Field(pattern=r"^\d+(\.\d{1,6})?$")


class DeliveryConfirmationCreate(StrictApiModel):
    lines: list[DeliveryConfirmationLineInput] = Field(min_length=1)


class QualityIssueCreate(StrictApiModel):
    description: str = Field(min_length=1)


class QualityIssuePhoto(BaseModel):
    id: UUID
    delivery_quality_issue_id: UUID
    url: str
    created_at: datetime


class QualityIssue(BaseModel):
    id: UUID
    purchase_request_id: UUID
    reported_by_membership_id: UUID
    description: str
    photos: list[QualityIssuePhoto]
    created_at: datetime


class QualityIssueList(BaseModel):
    items: list[QualityIssue]


class ThresholdRule(BaseModel):
    id: UUID
    branch_id: UUID | None = None
    min_amount: StrictStr = Field(pattern=r"^\d+(\.\d{1,4})?$")
    max_amount: StrictStr | None = Field(default=None, pattern=r"^\d+(\.\d{1,4})?$")
    currency: StrictStr = Field(pattern=r"^[A-Z]{3}$")
    approver_membership_id: UUID
    created_by: UUID
    created_at: datetime
    updated_at: datetime | None = None


class ThresholdRuleCreate(StrictApiModel):
    branch_id: UUID | None = None
    min_amount: StrictStr = Field(pattern=r"^\d+(\.\d{1,4})?$")
    max_amount: StrictStr | None = Field(default=None, pattern=r"^\d+(\.\d{1,4})?$")
    currency: StrictStr = Field(pattern=r"^[A-Z]{3}$")
    approver_membership_id: UUID


class ThresholdRuleUpdate(StrictApiModel):
    branch_id: UUID | None = None
    min_amount: StrictStr | None = Field(default=None, pattern=r"^\d+(\.\d{1,4})?$")
    max_amount: StrictStr | None = Field(default=None, pattern=r"^\d+(\.\d{1,4})?$")
    currency: StrictStr | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    approver_membership_id: UUID | None = None


class ThresholdRuleList(BaseModel):
    items: list[ThresholdRule]
    next_cursor: str | None = None


class ApprovalDelegation(BaseModel):
    id: UUID
    delegator_membership_id: UUID
    delegate_membership_id: UUID
    starts_on: date
    ends_on: date
    created_at: datetime


class ApprovalDelegationCreate(StrictApiModel):
    delegator_membership_id: UUID | None = None
    delegate_membership_id: UUID
    starts_on: date
    ends_on: date


class ApprovalDelegationList(BaseModel):
    items: list[ApprovalDelegation]


class LowStockReport(BaseModel):
    id: UUID
    branch_id: UUID
    member_id: UUID
    workspace_product_id: UUID
    count_remaining: StrictStr | None = Field(default=None, pattern=r"^\d+(\.\d{1,6})?$")
    created_at: datetime


class LowStockReportCreate(StrictApiModel):
    branch_id: UUID
    workspace_product_id: UUID
    count_remaining: StrictStr | None = Field(default=None, pattern=r"^\d+(\.\d{1,6})?$")


class LowStockReportList(BaseModel):
    items: list[LowStockReport]
    next_cursor: str | None = None
