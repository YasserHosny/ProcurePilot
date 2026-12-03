from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from integration.catalogue_helpers import TEST_DATABASE_URL
from integration.smart_compare_helpers import SmartCompareContext
from procurepilot_api.modules.exports.schemas import ExportCreate, ExportFilters
from procurepilot_api.modules.savings.schemas import Money, PurchaseOutcomeCreate, SavingRecord
from procurepilot_api.modules.savings.service import SavingsService


def purchase_payload(
    context: SmartCompareContext,
    *,
    actual: str = "8.0000",
) -> PurchaseOutcomeCreate:
    return PurchaseOutcomeCreate(
        workspace_product_id=context.product_id,
        supplier_id=context.supplier_ids[0],
        quantity=Decimal("10.000000"),
        base_unit="litre",
        unit_price=Money(amount=Decimal(actual) / Decimal("10.0000"), currency="GBP"),
        total_paid=Money(amount=Decimal(actual), currency="GBP"),
        delivery_result="delivered",
    )


def record_purchase(
    service: SavingsService,
    context: SmartCompareContext,
    *,
    actual: str = "8.0000",
) -> SavingRecord:
    outcome, _created = service.record_purchase(
        member=context.member,
        payload=purchase_payload(context, actual=actual),
    )
    return outcome.saving_record


def period_around_today() -> tuple[date, date]:
    """A reporting period that holds whatever a fixture records now or in the last few days.

    The savings and purchases readers keep a row when `recorded_at::date` falls inside the
    period, and the fixtures record their rows at now(), so a fixed calendar year stops matching
    them the day that year ends. The 30 days either side also make the period indifferent to the
    database session's timezone and to a run that crosses midnight.
    """
    today = datetime.now(UTC).date()
    return today - timedelta(days=30), today + timedelta(days=30)


def export_request(*, supplier_id: UUID | None = None) -> ExportCreate:
    period_start, period_end = period_around_today()
    return ExportCreate(
        kind="savings_ledger",
        format="xlsx",
        filters=ExportFilters(
            period_start=period_start,
            period_end=period_end,
            supplier_id=supplier_id,
        ),
    )


def fetch_savings(tenant_id: UUID) -> list[dict[str, object]]:
    with psycopg.connect(TEST_DATABASE_URL or "", row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select * from saving_record where tenant_id = %s order by recorded_at, id",
                (tenant_id,),
            )
            return [dict(row) for row in cur.fetchall()]


def fetch_export_jobs(tenant_id: UUID) -> list[dict[str, object]]:
    with psycopg.connect(TEST_DATABASE_URL or "", row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select * from export_job where tenant_id = %s order by created_at desc, id desc",
                (tenant_id,),
            )
            return [dict(row) for row in cur.fetchall()]
