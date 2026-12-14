from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, Query, Response, status
from fastapi.responses import StreamingResponse

from procurepilot_api.deps import CurrentMember, bearer_token, current_member
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.auth.rbac import require_role
from procurepilot_api.modules.quotations.confirmation_service import (
    QuotationConfirmationService,
    get_quotation_confirmation_service,
)
from procurepilot_api.modules.quotations.review_service import (
    QuotationReviewService,
    get_quotation_review_service,
)
from procurepilot_api.modules.quotations.schemas import (
    AuditTrailResponse,
    ConfirmRequest,
    Quotation,
    QuotationCreate,
    QuotationDetail,
    QuotationReviewPatch,
    QuotationStatus,
    RefuseRequest,
    ReplaceDocumentRequest,
    ReviewTask,
    ReviewTaskList,
    ReviewTaskPriority,
    ReviewTaskPriorityPatch,
    ReviewTaskReason,
    RfqLink,
    RfqLinkRequest,
)
from procurepilot_api.modules.quotations.service import QuotationService, get_quotation_service
from procurepilot_api.modules.rfq.link_service import RfqLinkService, get_rfq_link_service

router = APIRouter(tags=["quotations"])
WRITE_ROLES = (MemberRole.owner, MemberRole.buyer)


@router.post("/quotations", status_code=status.HTTP_201_CREATED, response_model=Quotation)
def create_quotation(
    payload: Annotated[QuotationCreate, Body()],
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(require_role(*WRITE_ROLES))],
    service: Annotated[QuotationService, Depends(get_quotation_service)],
    response: Response,
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> Quotation:
    quotation, created = service.create_quotation(
        bearer_token=token, member=member, payload=payload, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return quotation


@router.get("/quotations/{quotation_id}", response_model=QuotationDetail)
def get_quotation(
    quotation_id: UUID,
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(current_member)],
    service: Annotated[QuotationService, Depends(get_quotation_service)],
    links: Annotated[RfqLinkService, Depends(get_rfq_link_service)],
) -> QuotationDetail:
    detail = service.get_quotation(bearer_token=token, quotation_id=quotation_id)
    detail.rfq_link = links.quotation_link(member=member, quotation_id=quotation_id)
    return detail


@router.put("/quotations/{quotation_id}/rfq-link", response_model=RfqLink)
def link_quotation_to_rfq(
    quotation_id: UUID,
    payload: Annotated[RfqLinkRequest, Body()],
    member: Annotated[CurrentMember, Depends(require_role(*WRITE_ROLES))],
    links: Annotated[RfqLinkService, Depends(get_rfq_link_service)],
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> RfqLink:
    """Spec 026: link the quotation to the RFQ it answers, or move its link, until authorize.

    A replayed Idempotency-Key returns the first call's link and changes nothing.
    """
    return links.link(
        member=member,
        quotation_id=quotation_id,
        rfq_id=payload.rfq_id,
        idempotency_key=idempotency_key,
    )


@router.delete("/quotations/{quotation_id}/rfq-link", status_code=status.HTTP_204_NO_CONTENT)
def unlink_quotation_from_rfq(
    quotation_id: UUID,
    member: Annotated[CurrentMember, Depends(require_role(*WRITE_ROLES))],
    links: Annotated[RfqLinkService, Depends(get_rfq_link_service)],
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """Spec 026: remove a member link before authorize. No link: nothing to do.

    A replayed Idempotency-Key changes nothing.
    """
    links.unlink(member=member, quotation_id=quotation_id, idempotency_key=idempotency_key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/quotations/{quotation_id}/audit-trail", response_model=AuditTrailResponse)
def get_quotation_audit_trail(
    quotation_id: UUID,
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(current_member)],
    service: Annotated[QuotationService, Depends(get_quotation_service)],
) -> AuditTrailResponse:
    return service.get_audit_trail(bearer_token=token, member=member, quotation_id=quotation_id)


@router.post("/quotations/{quotation_id}/archive", response_model=Quotation)
def archive_quotation(
    quotation_id: UUID,
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(require_role(*WRITE_ROLES))],
    service: Annotated[QuotationService, Depends(get_quotation_service)],
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> Quotation:
    return service.archive_quotation(
        bearer_token=token,
        member=member,
        quotation_id=quotation_id,
        idempotency_key=idempotency_key,
    )


@router.post("/quotations/{quotation_id}/restore", response_model=Quotation)
def restore_quotation(
    quotation_id: UUID,
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(require_role(*WRITE_ROLES))],
    service: Annotated[QuotationService, Depends(get_quotation_service)],
    _idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> Quotation:
    return service.restore_quotation(bearer_token=token, member=member, quotation_id=quotation_id)


@router.post("/quotations/{quotation_id}/retry-extraction", response_model=Quotation)
def retry_extraction(
    quotation_id: UUID,
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(require_role(*WRITE_ROLES))],
    service: Annotated[QuotationService, Depends(get_quotation_service)],
    response: Response,
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> Quotation:
    quotation, created = service.retry_extraction(
        bearer_token=token,
        member=member,
        quotation_id=quotation_id,
        idempotency_key=idempotency_key,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return quotation


@router.post("/quotations/{quotation_id}/replace-document", response_model=Quotation)
def replace_document(
    quotation_id: UUID,
    payload: Annotated[ReplaceDocumentRequest, Body()],
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(require_role(*WRITE_ROLES))],
    service: Annotated[QuotationService, Depends(get_quotation_service)],
    response: Response,
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> Quotation:
    quotation, created = service.replace_document(
        bearer_token=token,
        member=member,
        quotation_id=quotation_id,
        new_document_id=payload.document_id,
        idempotency_key=idempotency_key,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return quotation


@router.get("/quotations/{quotation_id}/export")
def export_quotation(
    quotation_id: UUID,
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(current_member)],
    service: Annotated[QuotationService, Depends(get_quotation_service)],
    format: Annotated[Literal["csv"], Query()] = "csv",
) -> StreamingResponse:
    csv_body = service.export_quotation_csv(
        bearer_token=token, member=member, quotation_id=quotation_id
    )
    return StreamingResponse(
        iter([csv_body]),
        media_type="text/csv",
        headers={"Content-Disposition": (f'attachment; filename="quotation-{quotation_id}.csv"')},
    )


@router.patch("/quotations/{quotation_id}", response_model=QuotationDetail)
def patch_quotation_review(
    quotation_id: UUID,
    payload: Annotated[QuotationReviewPatch, Body()],
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(require_role(*WRITE_ROLES))],
    service: Annotated[QuotationReviewService, Depends(get_quotation_review_service)],
    links: Annotated[RfqLinkService, Depends(get_rfq_link_service)],
    _idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> QuotationDetail:
    detail = service.apply_review_patch(
        bearer_token=token, member=member, quotation_id=quotation_id, patch=payload
    )
    # Spec 026: the same answer as GET, so a save doesn't drop the link from the screen.
    detail.rfq_link = links.quotation_link(member=member, quotation_id=quotation_id)
    return detail


@router.post("/quotations/{quotation_id}/confirm", response_model=Quotation)
def confirm_quotation(
    quotation_id: UUID,
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(require_role(*WRITE_ROLES))],
    service: Annotated[QuotationConfirmationService, Depends(get_quotation_confirmation_service)],
    payload: Annotated[ConfirmRequest | None, Body()] = None,
    _idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> Quotation:
    return service.confirm(
        bearer_token=token, member=member, quotation_id=quotation_id, payload=payload
    )


@router.post("/quotations/{quotation_id}/refuse", response_model=Quotation)
def refuse_quotation(
    quotation_id: UUID,
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(require_role(*WRITE_ROLES))],
    service: Annotated[QuotationReviewService, Depends(get_quotation_review_service)],
    payload: Annotated[RefuseRequest | None, Body()] = None,
    _idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> Quotation:
    from procurepilot_api.modules.quotations.service import _quotation

    row = service.refuse_quotation(
        bearer_token=token,
        member=member,
        quotation_id=quotation_id,
        reason=payload.reason if payload else None,
    )
    return _quotation(row)


@router.get("/review-tasks", response_model=ReviewTaskList)
def list_review_tasks(
    token: Annotated[str, Depends(bearer_token)],
    _member: Annotated[CurrentMember, Depends(current_member)],
    service: Annotated[QuotationService, Depends(get_quotation_service)],
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(le=100)] = 50,
    status: Annotated[Literal["open", "in_progress", "resolved", "all"], Query()] = "open",
    priority: Annotated[ReviewTaskPriority | None, Query()] = None,
    supplier_id: Annotated[UUID | None, Query()] = None,
    reason: Annotated[ReviewTaskReason | None, Query()] = None,
    quotation_status: Annotated[QuotationStatus | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    date_from: Annotated[str | None, Query()] = None,
    date_to: Annotated[str | None, Query()] = None,
    sort_by: Annotated[
        Literal["created_at", "stated_total", "priority", "status"], Query()
    ] = "created_at",
    sort_order: Annotated[Literal["asc", "desc"], Query()] = "desc",
) -> ReviewTaskList:
    return service.list_review_tasks(
        bearer_token=token,
        cursor=cursor,
        limit=limit,
        status=status,
        priority=priority,
        supplier_id=supplier_id,
        reason=reason,
        quotation_status=quotation_status,
        search=search,
        date_from=date_from,
        date_to=date_to,
        sort_by=sort_by,
        sort_order=sort_order,
    )


@router.patch("/review-tasks/{task_id}/priority", response_model=ReviewTask)
def update_review_task_priority(
    task_id: UUID,
    payload: Annotated[ReviewTaskPriorityPatch, Body()],
    token: Annotated[str, Depends(bearer_token)],
    member: Annotated[CurrentMember, Depends(require_role(*WRITE_ROLES))],
    service: Annotated[QuotationService, Depends(get_quotation_service)],
) -> ReviewTask:
    return service.update_review_task_priority(
        bearer_token=token, member=member, task_id=task_id, priority=payload.priority
    )
