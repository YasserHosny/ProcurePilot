import re
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from procurepilot_api.modules.quotations.schemas import (  # noqa: F401 - RfqLink re-exported
    QuotationStatus,
    RfqLink,
    RfqResponseSource,
)

RfqStatus = Literal["draft", "sent", "responded", "expired", "converted", "cancelled"]
# manual: added to the RFQ by linking their quote (spec 026); never emailed or reminded.
RfqRecipientStatus = Literal["draft", "sent", "failed", "manual"]


class Rfq(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    created_by_membership_id: UUID
    status: RfqStatus
    cancelled_at: datetime | None = None
    needed_by_date: date
    tenant_terms: str | None = None
    idempotency_key: UUID
    created_at: datetime
    reference_number: int


class RfqLine(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    rfq_id: UUID
    workspace_product_id: UUID
    quantity: Decimal
    position: int
    product_name: str | None = None
    product_variant: str | None = None
    created_at: datetime


class RfqRecipient(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    rfq_id: UUID
    supplier_id: UUID
    supplier_name: str | None = None
    supplier_contact_email: str | None = None
    response_count: int = 0
    status: RfqRecipientStatus
    outbound_message_id: str | None = None
    sent_at: datetime | None = None
    # PPS-242: what the mail provider reported for the email last sent; a bounce outranks a
    # delivery. None until an event arrives, and for a recipient never emailed.
    delivery_status: Literal["delivered", "bounced"] | None = None
    delivery_status_at: datetime | None = None
    failure_reason: Literal["delivery_error", "missing_contact_email"] | None = None
    send_attempts: int = 0
    last_attempt_at: datetime | None = None
    reminder_count: int = 0
    last_reminder_at: datetime | None = None
    can_remind: bool = False
    remind_blocked_reason: str | None = None
    created_at: datetime


class RfqReminderPreview(BaseModel):
    subject: str
    body_text: str
    locale: str
    allowed: bool
    blocked_reason: str | None = None


class RfqResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    rfq_recipient_id: UUID
    quotation_id: UUID
    created_at: datetime


class AutoPreparationGuardrail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    created_by_membership_id: UUID
    max_order_value_amount: Decimal
    max_order_value_currency: str
    supplier_allowlist: list[UUID] | None = None
    category_allowlist: list[str] | None = None
    min_response_count: int
    max_price_variance_pct: Decimal
    enabled: bool
    default_branch_id: UUID
    default_cost_centre_id: UUID | None = None
    # PPS-148: hold instead of firing when a split saves more than this share of the best single
    # reply's landed total (0.0100 = 1%); None turns the hold off.
    split_hold_threshold_pct: Decimal | None = None
    created_at: datetime


class AutoPreparationEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    guardrail_id: UUID
    rfq_response_id: UUID
    purchase_request_id: UUID | None = None
    created_at: datetime


class RfqResponseLineComparison(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    workspace_product_id: UUID | None
    product_name: str | None = None
    product_variant: str | None = None
    original_text: str
    quoted_quantity: Decimal
    quoted_unit_price_amount: Decimal
    quoted_unit_price_currency: str
    pending_match: bool


class RfqGuardrailEvaluation(BaseModel):
    guardrail_id: UUID
    fired: bool
    reason: str
    purchase_request_id: UUID | None = None
    # PPS-244: with reason "awaiting_replies", how many suppliers haven't replied, of how many.
    awaiting_reply_count: int | None = None
    recipient_count: int | None = None
    # PPS-148: with reason "split_cheaper", what splitting the RFQ would save over the best single
    # reply's landed total, and that saving as a share of it.
    split_saving_amount: Decimal | None = None
    split_saving_currency: str | None = None
    split_saving_pct: Decimal | None = None


class RfqProductLandedCost(BaseModel):
    """A reply's landed cost for the RFQ's quantity of one product, priced as the split does."""

    workspace_product_id: UUID
    product_name: str | None = None
    total_amount: Decimal
    total_currency: str


class RfqResponseComparison(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    rfq_id: UUID
    supplier_id: UUID
    supplier_name: str | None = None
    quotation_id: UUID
    submitted_at: datetime
    quotation_status: QuotationStatus
    # Spec 026: how the reply arrived, and who linked it (display name, else email local part).
    source: RfqResponseSource = "email_thread"
    linked_by_name: str | None = None
    lines: list[RfqResponseLineComparison]
    guardrail_evaluations: list[RfqGuardrailEvaluation] = Field(default_factory=list)
    rfq_landed_costs: list[RfqProductLandedCost] = Field(default_factory=list)
    # The supplier has a delivery fee, minimum order or quantity tiers in force; the split
    # prices those, a per-product comparison cannot.
    supplier_terms_apply: bool = False
    quote_expiry_date: date | None = None
    # The landed cost of an RFQ product on this reply has lapsed, so the comparison and the
    # split leave it out (PPS-241).
    quote_expired: bool = False


class RfqResponseComparisonList(BaseModel):
    items: list[RfqResponseComparison]


class RfqPrepareRequestInput(BaseModel):
    rfq_response_id: UUID
    branch_id: UUID
    cost_centre_id: UUID | None = None
    required_by_date: date


class RfqPrepareRequestResponse(BaseModel):
    purchase_request_id: UUID
    status: str = "draft"


class GuardrailCreateInput(BaseModel):
    max_order_value_amount: Decimal
    max_order_value_currency: str
    supplier_allowlist: list[UUID] | None = None
    category_allowlist: list[str] | None = None
    min_response_count: int = Field(default=1, ge=1)
    max_price_variance_pct: Decimal = Field(ge=0, le=1)
    default_branch_id: UUID
    default_cost_centre_id: UUID | None = None
    enabled: bool = True
    split_hold_threshold_pct: Decimal | None = Field(default=Decimal("0.0100"), ge=0, le=1)

    @field_validator("max_order_value_currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        if re.fullmatch(r"[A-Z]{3}", value) is None:
            raise ValueError("Currency must be exactly three uppercase letters")
        return value


class GuardrailUpdateInput(BaseModel):
    max_order_value_amount: Decimal | None = None
    max_order_value_currency: str | None = None
    supplier_allowlist: list[UUID] | None = None
    category_allowlist: list[str] | None = None
    min_response_count: int | None = Field(default=None, ge=1)
    max_price_variance_pct: Decimal | None = Field(default=None, ge=0, le=1)
    default_branch_id: UUID | None = None
    default_cost_centre_id: UUID | None = None
    enabled: bool | None = None
    # An explicit null turns the hold off; an omitted one leaves it unchanged.
    split_hold_threshold_pct: Decimal | None = Field(default=None, ge=0, le=1)

    @field_validator(
        "min_response_count",
        "max_price_variance_pct",
        "max_order_value_amount",
        "max_order_value_currency",
        "enabled",
        mode="before",
    )
    @classmethod
    def reject_explicit_null(cls, value: object) -> object:
        # Omitted fields keep their defaults and are excluded from the PATCH update.
        if value is None:
            raise ValueError("Field may not be null")
        return value

    @field_validator("max_order_value_currency")
    @classmethod
    def validate_currency(cls, value: str | None) -> str | None:
        if value is not None and re.fullmatch(r"[A-Z]{3}", value) is None:
            raise ValueError("Currency must be exactly three uppercase letters")
        return value


class RfqItemSummary(BaseModel):
    """The RFQ's first lines' product names, in RFQ line order, and how many lines it has."""

    first_items: list[str]
    item_count: int


class RfqSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    reference_number: int
    status: RfqStatus
    cancelled_at: datetime | None = None
    needed_by_date: date
    created_at: datetime
    sent_at: datetime | None = None
    created_by_membership_id: UUID
    recipient_count: int
    response_count: int
    converted_purchase_request_ids: list[UUID] = Field(default_factory=list)
    request_group_id: UUID | None = None
    # PPS-248: the first line's product and the line count, so rows can be told apart.
    item_summary: RfqItemSummary = Field(
        default_factory=lambda: RfqItemSummary(first_items=[], item_count=0)
    )
    # PPS-249: converted, and every request it became has since been withdrawn. None when the
    # caller can see none of those requests (a buyer scoped to another branch).
    request_withdrawn: bool | None = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def converted_purchase_request_id(self) -> UUID | None:
        """The first converted request, kept for clients that predate splits (spec 024)."""
        return (
            self.converted_purchase_request_ids[0] if self.converted_purchase_request_ids else None
        )


class RfqList(BaseModel):
    items: list[RfqSummary]
    next_cursor: str | None = None
    total: int | None = Field(default=None, ge=0)


class RfqDetail(BaseModel):
    converted_purchase_request_ids: list[UUID] = Field(default_factory=list)
    request_group_id: UUID | None = None
    request_withdrawn: bool | None = False
    rfq: Rfq
    lines: list[RfqLine]
    recipients: list[RfqRecipient]


class LinkableRfq(BaseModel):
    """An RFQ a quote from one supplier can be linked to: the upload and review pickers."""

    rfq_id: UUID
    reference_number: int
    sent_at: datetime | None = None
    needed_by_date: date
    effective_status: Literal["sent", "responded", "expired"]
    item_summary: RfqItemSummary
    supplier_is_recipient: bool
    supplier_has_reply: bool
    # The only RFQ where the supplier is a recipient with no reply yet; at most one per list.
    suggested: bool = False


class LinkableRfqList(BaseModel):
    items: list[LinkableRfq]
