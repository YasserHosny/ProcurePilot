from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr

from procurepilot_api.modules.documents.schemas import Document

QuotationStatus = Literal["pending", "extracting", "extracted", "in_review", "reviewed", "refused"]
ArithmeticStatus = Literal["not_applicable", "reconciled", "mismatch"]
ExtractionMethod = Literal["structured_parse", "bedrock", "azure_di"]
EntityType = Literal["quotation", "quotation_line"]
ReviewTaskStatus = Literal["open", "in_progress", "resolved"]
ReviewTaskPriority = Literal["low", "normal", "high"]
ReviewTaskReason = Literal[
    "ready_to_authorise",
    "low_confidence",
    "arithmetic_mismatch",
    "read_failure",
    "review_required",
    "no_supplier_match",
    "currency_unresolved",
    "date_unparsed",
    "merged_line_items",
    "line_count_mismatch",
    "total_unverified",
]

STICKY_REVIEW_REASONS = frozenset(
    {
        "merged_line_items",
        "line_count_mismatch",
        "total_unverified",
        "currency_unresolved",
        "date_unparsed",
        "read_failure",
    }
)


class StrictApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Money(StrictApiModel):
    amount: StrictStr = Field(pattern=r"^-?\d+(\.\d{1,4})?$")
    currency: StrictStr = Field(pattern=r"^[A-Z]{3}$")


class QuotationCreate(StrictApiModel):
    document_id: UUID
    supplier_id: UUID | None = None


class ConfirmRequest(StrictApiModel):
    previous_quotation_id: UUID | None = None
    acknowledge_mismatch: bool = False


class RfqLinkRequest(StrictApiModel):
    rfq_id: UUID


class ReplaceDocumentRequest(StrictApiModel):
    document_id: UUID


class RefuseRequest(StrictApiModel):
    reason: str | None = None


class Pack(BaseModel):
    pack_count: int = Field(ge=1)
    unit_size: str
    unit: str | None = None


class QuotationLine(BaseModel):
    id: UUID
    line_number: int = Field(ge=1)
    original_text: str
    quantity: str | None = None
    pack: Pack | None = None
    unit_price: Money | None = None
    vat_rate: str | None = None
    delivery_fee: Money | None = None
    discount: Money | None = None


class FieldExtraction(BaseModel):
    id: UUID
    quotation_id: UUID
    entity_type: EntityType
    entity_id: UUID
    field_name: str
    extracted_value: Any
    confidence: str
    source_page: int | None = None
    source_region: dict[str, Any] | None = None
    extraction_method: ExtractionMethod
    model_version: str
    corrected_value: Any | None = None
    corrected_by: UUID | None = None
    corrected_at: datetime | None = None


class FieldCorrection(StrictApiModel):
    field_extraction_id: UUID
    corrected_value: Any


class NewQuotationLine(StrictApiModel):
    original_text: str = Field(min_length=1, max_length=500)
    quantity: StrictStr | None = Field(default=None, pattern=r"^\d+(\.\d{1,6})?$")
    unit_price_amount: StrictStr | None = Field(default=None, pattern=r"^-?\d+(\.\d{1,4})?$")
    unit_price_currency: StrictStr | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class QuotationReviewPatch(StrictApiModel):
    prices_include_vat: StrictBool = False
    vat_rate: Decimal = Field(default=Decimal("0"), ge=0, lt=1)
    supplier_id: UUID | None = None
    currency: StrictStr | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    reviewer_notes: str | None = None
    corrections: list[FieldCorrection] = Field(default_factory=list)
    add_lines: list[NewQuotationLine] = Field(default_factory=list)
    remove_line_ids: list[UUID] = Field(default_factory=list, max_length=50)


class ReviewTaskPriorityPatch(StrictApiModel):
    priority: ReviewTaskPriority


class ReviewTask(BaseModel):
    id: UUID
    quotation_id: UUID
    status: ReviewTaskStatus
    priority: ReviewTaskPriority
    reason: ReviewTaskReason
    created_at: datetime
    resolved_at: datetime | None = None
    supplier_name: str | None = None
    stated_total: Money | None = None


class ReviewTaskList(BaseModel):
    items: list[ReviewTask]
    next_cursor: str | None = None
    total: int | None = Field(default=None, ge=0)


class AuditTrailEntry(BaseModel):
    id: int
    action: str
    actor_email: str | None = None
    outcome: str
    target: dict[str, object] | None = None
    trace_id: str | None = None
    occurred_at: str


class AuditTrailResponse(BaseModel):
    items: list[AuditTrailEntry]


class Quotation(BaseModel):
    id: UUID
    document_id: UUID
    supplier_id: UUID | None = None
    suggested_supplier_id: UUID | None = None
    supplier_match_confidence: str | None = None
    currency: str | None = None
    issue_date: date | None = None
    expiry_date: date | None = None
    status: QuotationStatus
    previous_quotation_id: UUID | None = None
    stated_total: Money | None = None
    arithmetic_status: ArithmeticStatus | None = None
    created_at: datetime
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    deleted_at: datetime | None = None
    reviewer_notes: str | None = None


class QuotationVersionReference(BaseModel):
    id: UUID
    status: QuotationStatus
    created_at: datetime


RfqResponseSource = Literal["email_thread", "member_link"]


class RfqLink(BaseModel):
    """The RFQ a quotation answers (spec 026)."""

    rfq_id: UUID
    reference_number: int
    sent_at: datetime | None = None
    source: RfqResponseSource
    # A member link, and the quotation is not yet authorized.
    editable: bool
    # This request added the supplier to the RFQ as a manual recipient.
    recipient_added: bool = False


class QuotationDetail(Quotation):
    prices_include_vat: bool = False
    vat_rate: str | None = None
    document: Document
    lines: list[QuotationLine]
    field_extractions: list[FieldExtraction]
    review_task: ReviewTask | None = None
    previous_version: QuotationVersionReference | None = None
    next_versions: list[QuotationVersionReference] = Field(default_factory=list)
    uploaded_by_email: str | None = None
    reviewed_by_email: str | None = None
    suggested_supplier_name: str | None = None
    # The RFQ this quotation answers (spec 026); null when none, or the member can't see it.
    rfq_link: RfqLink | None = None


def decimal_string(value: object, *, scale: int | None = None) -> str | None:
    if value is None:
        return None
    decimal = Decimal(str(value))
    if scale is not None:
        decimal = decimal.quantize(Decimal(10) ** -scale)
    return format(decimal, "f")
