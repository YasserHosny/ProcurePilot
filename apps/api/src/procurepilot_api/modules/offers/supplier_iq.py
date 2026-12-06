from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import partial
from uuid import UUID

import psycopg
from dateutil.relativedelta import relativedelta
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb, set_json_loads

from procurepilot_api.config import Settings, get_settings
from procurepilot_api.deps import CurrentMember
from procurepilot_api.errors import (
    ConflictError,
    PermissionDeniedError,
    ServiceUnavailableError,
    UnprocessableEntityError,
)
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.offers.delivery_scoring import (
    DELIVERY_SOURCES_SQL,
    DeliverySources,
    ScoredDelivery,
    rows_from_json,
    score_deliveries,
)
from procurepilot_api.modules.offers.quality_attribution import QUALITY_ISSUES_SQL
from procurepilot_api.modules.offers.schemas import (
    SupplierRiskScore,
    SupplierRiskSubScore,
    SupplierScorecard,
    SupplierScoreMetric,
)
from procurepilot_api.modules.offers.service import _authenticated_db
from procurepilot_api.modules.offers.supplier_iq_repository import (
    SnapshotPage,
    list_latest,
    load_latest_scorecard_v2,
    load_risk_input,
    persist_snapshot,
)
from procurepilot_api.modules.offers.supplier_iq_v2 import calculate_supplier_risk
from procurepilot_api.modules.offers.supplier_terms import _supplier_visible
from procurepilot_api.shared.audit import AuditEventCreate, get_audit_writer
from procurepilot_api.shared.logging import get_trace_id

# v1.1 (PPS-251): delivery and quality are scored from delivery receipts, not «Record outcome».
SUPPLIER_SCORECARD_RULE_VERSION = "supplier-scorecard-v1.1"
SUPPLIER_RISK_RULE_VERSION = "supplier-risk-v1"
DEFAULT_WINDOW_DAYS = 180
MIN_SAMPLE_COUNT = 3
FRESHNESS_TARGET_DAYS = Decimal("180")


def _utc_now() -> datetime:
    """The service clock. Evidence windows end on the UTC date, not the host's or tenant's."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class SupplierIqSourceData:
    purchase_records: list[dict[str, object]]
    tenant_purchase_records: list[dict[str, object]]
    quality_issues: list[dict[str, object]]
    landed_costs: list[dict[str, object]]
    market_landed_costs: list[dict[str, object]]
    saving_records: list[dict[str, object]]
    tenant_saving_records: list[dict[str, object]]
    # PPS-251: the orders, receipt lines and outcomes delivery is scored from, read together.
    # Without them, delivery is scored from `purchase_records` alone.
    delivery: DeliverySources | None = None
    # The database clock when the evidence was read (PPS-276): what the snapshot is timed by.
    read_at: datetime | None = None


@dataclass(frozen=True)
class SupplierRiskRecomputeSummary:
    generated_snapshots: int
    release_posture: str = "g3_unmet"


class SupplierIqService:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def get_scorecard(
        self,
        *,
        member: CurrentMember,
        supplier_id: UUID,
        bearer_token: str | None = None,
        window_months: int = 6,
    ) -> SupplierScorecard:
        bounded_months = max(1, min(24, int(window_months)))
        with _authenticated_db(self._settings, member) as conn:
            _supplier_visible(conn, supplier_id)
            # One refresh of a supplier at a time, from before its evidence is read until its
            # snapshot commits, so snapshots are saved in the order their evidence was read.
            conn.execute(REFRESH_LOCK_SQL, (refresh_lock_key(member.tenant_id, supplier_id),))
            # The window ends on the database's UTC date, read under the lock (PPS-280): an API
            # host whose clock runs ahead could otherwise save tomorrow's window, which offer
            # comparison would prefer over a later, fresher refresh.
            today = _database_utc_date(conn)
            window_start = today - relativedelta(months=bounded_months)
            source_data = _load_source_data(
                conn,
                supplier_id=supplier_id,
                window_start=window_start,
                window_end=today,
            )
            scorecard = calculate_scorecard(
                supplier_id=supplier_id,
                window_start=window_start,
                window_end=today,
                # The database clock, read with the evidence under the refresh lock: API hosts'
                # clocks can disagree, and offer comparison orders snapshots by this.
                computed_at=source_data.read_at or _utc_now(),
                source_data=source_data,
            )
            _persist_snapshot(conn, member=member, scorecard=scorecard)
            scorecard = _attach_latest_v2(
                scorecard,
                load_latest_scorecard_v2(conn, supplier_id=supplier_id),
            )
        _record_audit(
            bearer_token=bearer_token,
            member=member,
            action="supplier_iq.scorecard_viewed",
            target={
                "supplier_id": str(supplier_id),
                "window_start": scorecard.window_start.isoformat(),
                "window_end": scorecard.window_end.isoformat(),
                "rule_version": scorecard.rule_version,
            },
        )
        return scorecard

    def recompute_all(
        self,
        *,
        member: CurrentMember,
        idempotency_key: UUID | None,
        bearer_token: str | None = None,
    ) -> SupplierRiskRecomputeSummary:
        if idempotency_key is None:
            raise UnprocessableEntityError(details={"header": "Idempotency-Key is required"})
        if member.role not in {MemberRole.owner, MemberRole.buyer}:
            raise PermissionDeniedError()
        generated = 0
        with _authenticated_db_with_failure_audit(
            self._settings, member, idempotency_key=idempotency_key
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"{member.tenant_id}:{idempotency_key}",),
                )
            # The database's UTC date, not the API host's (PPS-280): offer comparison orders
            # snapshots by window end first, v2 ones included.
            window_end = _database_utc_date(conn)
            window_start = window_end - timedelta(days=DEFAULT_WINDOW_DAYS)
            with conn.cursor() as cur:
                cur.execute(
                    "select id from supplier where status in ('active', 'preferred') order by id"
                )
                supplier_ids = [UUID(str(row[0])) for row in cur.fetchall()]
            results = []
            for supplier_id in supplier_ids:
                payload = load_risk_input(
                    conn,
                    supplier_id=supplier_id,
                    window_start=window_start,
                    window_end=window_end,
                )
                result = calculate_supplier_risk(payload)
                results.append(result)
            request_fingerprint = hashlib.sha256(
                json.dumps(
                    sorted(result.source_fingerprint for result in results),
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            with conn.cursor() as cur:
                cur.execute(
                    """
                    select request_fingerprint, generated_snapshots, release_posture
                    from supplier_iq_recompute_idempotency
                    where tenant_id = %s and idempotency_key = %s
                    """,
                    (member.tenant_id, idempotency_key),
                )
                existing = cur.fetchone()
            if existing is not None:
                if existing[0] != request_fingerprint:
                    raise ConflictError(details={"reason": "idempotency_key_reused"})
                _record_audit_db(
                    conn,
                    member=member,
                    action="supplier_iq.recompute_replayed",
                    outcome="success",
                    target={
                        "idempotency_key": str(idempotency_key),
                        "generated_snapshots": int(existing[1]),
                        "release_posture": str(existing[2]),
                    },
                )
                return SupplierRiskRecomputeSummary(
                    generated_snapshots=int(existing[1]),
                    release_posture=str(existing[2]),
                )
            for result in results:
                write = persist_snapshot(conn, member=member, result=result)
                generated += int(write.created)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    insert into supplier_iq_recompute_idempotency (
                      tenant_id, idempotency_key, request_fingerprint,
                      generated_snapshots, release_posture
                    ) values (%s, %s, %s, %s, %s)
                    """,
                    (
                        member.tenant_id,
                        idempotency_key,
                        request_fingerprint,
                        generated,
                        "g3_unmet",
                    ),
                )
                _record_audit_db(
                    conn,
                    member=member,
                    action="supplier_iq.recomputed",
                    outcome="success",
                    target={
                        "idempotency_key": str(idempotency_key),
                        "generated_snapshots": generated,
                        "release_posture": "g3_unmet",
                    },
                )
        return SupplierRiskRecomputeSummary(generated_snapshots=generated)

    def list_risks(
        self,
        *,
        member: CurrentMember,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SnapshotPage:
        with _authenticated_db(self._settings, member) as conn:
            return list_latest(conn, cursor=cursor, limit=limit)

    def latest_v2(
        self,
        *,
        member: CurrentMember,
        supplier_id: UUID,
    ) -> dict[str, object] | None:
        with _authenticated_db(self._settings, member) as conn:
            _supplier_visible(conn, supplier_id)
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    select id, supplier_id, window_start, window_end, state, confidence,
                           release_posture, valid_from, valid_until, source_fingerprint,
                           observed_history_days, risk_score, computed_at
                    from supplier_scorecard_snapshot
                    where supplier_id = %s and rule_version = 'supplier-scorecard-v2'
                    order by window_end desc, computed_at desc, id desc
                    limit 1
                    """,
                    (supplier_id,),
                )
                row = cur.fetchone()
            return dict(row) if row is not None else None


@contextmanager
def _authenticated_db_with_failure_audit(
    settings: Settings,
    member: CurrentMember,
    *,
    idempotency_key: UUID,
) -> Iterator[psycopg.Connection]:
    with _authenticated_db(settings, member) as conn:
        try:
            yield conn
        except Exception:
            conn.rollback()
            try:
                with _authenticated_db(settings, member) as audit_conn:
                    _record_audit_db(
                        audit_conn,
                        member=member,
                        action="supplier_iq.recompute_failed",
                        outcome="refused",
                        target={"idempotency_key": str(idempotency_key)},
                    )
            except Exception as audit_error:
                raise ServiceUnavailableError(
                    details={"dependency": "audit_event"}
                ) from audit_error
            raise


def get_supplier_iq_service() -> SupplierIqService:
    return SupplierIqService()


def _attach_latest_v2(
    scorecard: SupplierScorecard,
    latest: dict[str, object] | None,
) -> SupplierScorecard:
    if latest is None:
        return scorecard
    return SupplierScorecard.model_validate(
        {
            **scorecard.model_dump(),
            **latest,
        }
    )


def calculate_scorecard(
    *,
    supplier_id: UUID,
    window_start: date,
    window_end: date,
    computed_at: datetime,
    source_data: SupplierIqSourceData,
) -> SupplierScorecard:
    delivery = source_data.delivery or DeliverySources(purchases=source_data.purchase_records)
    deliveries = score_deliveries(
        orders=delivery.orders,
        receipts=delivery.receipts,
        purchases=delivery.purchases,
        # As of the date the sources were loaded for, not a clock read later.
        today=window_end,
    )
    metrics = {
        "fulfilment_rate": _fulfilment_metric(deliveries, window_start, window_end),
        "quality_score": _quality_metric(deliveries, source_data, window_start, window_end),
        "price_competitiveness": _price_metric(source_data, window_start, window_end),
        "spend_exposure": _spend_exposure_metric(source_data, window_start, window_end),
        "freshness_score": _freshness_metric(source_data, window_start, window_end, computed_at),
        "savings_contribution": _savings_metric(source_data, window_start, window_end),
    }
    risk_score = _risk_score(metrics)
    source_counts = {
        "purchase_record": len(source_data.purchase_records),
        "tenant_purchase_record": len(source_data.tenant_purchase_records),
        "delivery_quality_issue": len(source_data.quality_issues),
        "landed_cost": len(source_data.landed_costs),
        "market_landed_cost": len(source_data.market_landed_costs),
        "saving_record": len(source_data.saving_records),
        "tenant_saving_record": len(source_data.tenant_saving_records),
        "purchase_order": len({row["id"] for row in delivery.orders}),
        "delivery_receipt_line": sum(
            1 for row in delivery.receipts if row["receipt_date"] <= window_end
        ),
    }
    insufficient_evidence = any(metric.insufficient_evidence for metric in metrics.values())
    return SupplierScorecard(
        supplier_id=supplier_id,
        window_start=window_start,
        window_end=window_end,
        metrics=metrics,
        risk_score=risk_score,
        source_counts=source_counts,
        confidence=_combined_confidence(metric.confidence for metric in metrics.values()),
        insufficient_evidence=insufficient_evidence,
        computed_at=computed_at,
        rule_version=SUPPLIER_SCORECARD_RULE_VERSION,
    )


def _fulfilment_metric(
    deliveries: list[ScoredDelivery],
    window_start: date,
    window_end: date,
) -> SupplierScoreMetric:
    """The average delivery score: receipts for orders, the recorded outcome otherwise."""
    sample_count = len(deliveries)
    value: Decimal | None = None
    if sample_count >= MIN_SAMPLE_COUNT:
        value = sum((delivery.score for delivery in deliveries), Decimal("0")) / Decimal(
            sample_count
        )
    return _metric(
        value=value,
        sample_count=sample_count,
        source_ids=_delivery_source_ids(deliveries),
        window_start=window_start,
        window_end=window_end,
    )


def _delivery_source_ids(deliveries: list[ScoredDelivery]) -> list[UUID]:
    """Each delivery, then the receipt lines or purchase records its score came from."""
    return [
        source_id for delivery in deliveries for source_id in (delivery.id, *delivery.source_ids)
    ]


def _quality_metric(
    deliveries: list[ScoredDelivery],
    source_data: SupplierIqSourceData,
    window_start: date,
    window_end: date,
) -> SupplierScoreMetric:
    sample_count = len(deliveries)
    value: Decimal | None = None
    if sample_count >= MIN_SAMPLE_COUNT:
        issue_rate = Decimal(len(source_data.quality_issues)) / Decimal(sample_count)
        value = max(Decimal("0"), Decimal("1") - issue_rate)
    return _metric(
        value=value,
        sample_count=sample_count,
        source_ids=[*_delivery_source_ids(deliveries), *_ids(source_data.quality_issues)],
        window_start=window_start,
        window_end=window_end,
    )


def _price_metric(
    source_data: SupplierIqSourceData,
    window_start: date,
    window_end: date,
) -> SupplierScoreMetric:
    sample_count = len(source_data.landed_costs)
    ratios: list[Decimal] = []
    market_by_product: dict[UUID, list[dict[str, object]]] = {}
    for row in source_data.market_landed_costs:
        market_by_product.setdefault(UUID(str(row["workspace_product_id"])), []).append(row)
    for row in source_data.landed_costs:
        product_id = UUID(str(row["workspace_product_id"]))
        supplier_price = Decimal(str(row["normalised_unit_price"]))
        competitors = [
            Decimal(str(market_row["normalised_unit_price"]))
            for market_row in market_by_product.get(product_id, [])
            if str(market_row["currency"]) == str(row["currency"])
        ]
        if supplier_price > 0 and competitors:
            ratios.append(min(Decimal("1"), min(competitors) / supplier_price))
    value = (
        sum(ratios, Decimal("0")) / Decimal(len(ratios))
        if len(ratios) >= MIN_SAMPLE_COUNT
        else None
    )
    return _metric(
        value=value,
        sample_count=sample_count,
        source_ids=[*_ids(source_data.landed_costs), *_ids(source_data.market_landed_costs)],
        window_start=window_start,
        window_end=window_end,
    )


def _spend_exposure_metric(
    source_data: SupplierIqSourceData,
    window_start: date,
    window_end: date,
) -> SupplierScoreMetric:
    supplier_spend = _money_sum(source_data.purchase_records, "total_paid_amount")
    tenant_spend = _money_sum(source_data.tenant_purchase_records, "total_paid_amount")
    value = supplier_spend / tenant_spend if tenant_spend > 0 else None
    return _metric(
        value=value,
        sample_count=len(source_data.purchase_records),
        source_ids=_ids(source_data.purchase_records),
        window_start=window_start,
        window_end=window_end,
        insufficient=value is None,
    )


def _freshness_metric(
    source_data: SupplierIqSourceData,
    window_start: date,
    window_end: date,
    computed_at: datetime,
) -> SupplierScoreMetric:
    dated_rows = [
        *source_data.purchase_records,
        *source_data.landed_costs,
        *source_data.saving_records,
    ]
    timestamps = [_row_timestamp(row) for row in dated_rows if _row_timestamp(row) is not None]
    value: Decimal | None = None
    if timestamps:
        latest = max(timestamps)
        age_days = max(0, (computed_at - latest).days)
        value = max(Decimal("0"), Decimal("1") - (Decimal(age_days) / FRESHNESS_TARGET_DAYS))
    return _metric(
        value=value,
        sample_count=len(dated_rows),
        source_ids=_ids(dated_rows),
        window_start=window_start,
        window_end=window_end,
        insufficient=value is None,
    )


def _savings_metric(
    source_data: SupplierIqSourceData,
    window_start: date,
    window_end: date,
) -> SupplierScoreMetric:
    supplier_savings = _positive_money_sum(source_data.saving_records, "delta_amount")
    tenant_savings = _positive_money_sum(source_data.tenant_saving_records, "delta_amount")
    value = supplier_savings / tenant_savings if tenant_savings > 0 else None
    return _metric(
        value=value,
        sample_count=len(source_data.saving_records),
        source_ids=_ids(source_data.saving_records),
        window_start=window_start,
        window_end=window_end,
        insufficient=value is None,
    )


def _risk_score(metrics: dict[str, SupplierScoreMetric]) -> SupplierRiskScore:
    components = [
        ("fulfilment", _risk_from_score(metrics["fulfilment_rate"].value), Decimal("0.2500")),
        ("quality", _risk_from_score(metrics["quality_score"].value), Decimal("0.2500")),
        ("price", _risk_from_score(metrics["price_competitiveness"].value), Decimal("0.2000")),
        ("exposure", _decimal_or_half(metrics["spend_exposure"].value), Decimal("0.1500")),
        ("freshness", _risk_from_score(metrics["freshness_score"].value), Decimal("0.1000")),
        (
            "savings",
            max(
                Decimal("0"),
                Decimal("0.5000") - _decimal_or_half(metrics["savings_contribution"].value),
            ),
            Decimal("0.0500"),
        ),
    ]
    sub_scores = [
        SupplierRiskSubScore(
            name=name,
            score=_decimal_string(score),
            weight=_decimal_string(weight),
            evidence={
                "metric": _metric_name_for_risk(name),
                "insufficient_evidence": metrics[_metric_name_for_risk(name)].insufficient_evidence,
                "sample_count": metrics[_metric_name_for_risk(name)].sample_count,
            },
        )
        for name, score, weight in components
    ]
    total = sum(score * weight for _, score, weight in components)
    return SupplierRiskScore(
        total=_decimal_string(min(Decimal("1"), max(Decimal("0"), total))),
        confidence=_combined_confidence(metric.confidence for metric in metrics.values()),
        sub_scores=sub_scores,
        rule_version=SUPPLIER_RISK_RULE_VERSION,
    )


def _metric(
    *,
    value: Decimal | None,
    sample_count: int,
    source_ids: list[UUID],
    window_start: date,
    window_end: date,
    insufficient: bool | None = None,
) -> SupplierScoreMetric:
    insufficient_evidence = (
        sample_count < MIN_SAMPLE_COUNT if insufficient is None else insufficient
    )
    return SupplierScoreMetric(
        value=None if value is None else _decimal_string(value),
        sample_count=sample_count,
        source_ids=_unique_ids(source_ids),
        confidence=_confidence(sample_count),
        insufficient_evidence=insufficient_evidence,
        window_start=window_start,
        window_end=window_end,
    )


def _load_source_data(
    conn: psycopg.Connection,
    *,
    supplier_id: UUID,
    window_start: date,
    window_end: date,
) -> SupplierIqSourceData:
    """All the scorecard's evidence in one statement, so one snapshot of the database: separate
    reads could see a purchase in one query and not in the next (PPS-276)."""
    params = {
        "supplier_id": supplier_id,
        "window_start": window_start,
        "window_end": window_end + timedelta(days=1),
    }
    with conn.cursor(row_factory=dict_row) as cur:
        set_json_loads(partial(json.loads, parse_float=Decimal), cur)
        cur.execute(_SOURCE_DATA_SQL, params)
        row = cur.fetchone()
    assert row is not None
    delivery = row["delivery"]
    return SupplierIqSourceData(
        purchase_records=_typed_rows(row["purchase_records"]),
        tenant_purchase_records=_typed_rows(row["tenant_purchase_records"]),
        quality_issues=_typed_rows(row["quality_issues"]),
        landed_costs=_typed_rows(row["landed_costs"]),
        market_landed_costs=_typed_rows(row["market_landed_costs"]),
        saving_records=_typed_rows(row["saving_records"]),
        tenant_saving_records=_typed_rows(row["tenant_saving_records"]),
        delivery=DeliverySources(
            orders=rows_from_json(delivery["orders"]),
            receipts=rows_from_json(delivery["receipts"]),
            purchases=rows_from_json(delivery["purchases"]),
        ),
        read_at=row["read_at"],
    )


_UUID_FIELDS = (
    "id",
    "supplier_id",
    "purchase_order_id",
    "purchase_order_line_id",
    "workspace_product_id",
)
_TIMESTAMP_FIELDS = ("recorded_at", "created_at")
_AMOUNT_FIELDS = ("total_paid_amount", "delta_amount", "normalised_unit_price")


def _typed_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """Rows read as JSON, with ids, timestamps and amounts typed as a plain query returns them."""
    typed = []
    for raw in rows:
        row = dict(raw)
        for key in _UUID_FIELDS:
            if row.get(key) is not None:
                row[key] = UUID(str(row[key]))
        for key in _TIMESTAMP_FIELDS:
            if row.get(key) is not None:
                row[key] = datetime.fromisoformat(str(row[key]))
        for key in _AMOUNT_FIELDS:
            if row.get(key) is not None:
                row[key] = Decimal(str(row[key]))
        typed.append(row)
    return typed


def _database_utc_date(conn: psycopg.Connection) -> date:
    row = conn.execute("select (clock_timestamp() at time zone 'utc')::date").fetchone()
    assert row is not None
    return row[0]


# A transaction-level lock, released when the refresh's transaction ends.
REFRESH_LOCK_SQL = "select pg_advisory_xact_lock(hashtextextended(%s, 0))"


def refresh_lock_key(tenant_id: UUID, supplier_id: UUID) -> str:
    return f"supplier-scorecard:{tenant_id}:{supplier_id}"


_FINGERPRINT_FIELDS = frozenset(
    {
        "supplier_id",
        "window_start",
        "window_end",
        "metrics",
        "risk_score",
        "source_counts",
        "confidence",
        "insufficient_evidence",
        "rule_version",
    }
)


def scorecard_fingerprint(scorecard: SupplierScorecard) -> str:
    """The scorecard's content, not when it was computed (PPS-276). A view whose fingerprint
    differs from the latest snapshot of its supplier, window and rule writes a new snapshot; one
    that changes nothing writes none."""
    content = scorecard.model_dump(mode="json", include=set(_FINGERPRINT_FIELDS))
    for metric in content["metrics"].values():
        metric["source_ids"] = sorted(metric["source_ids"])
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _persist_snapshot(
    conn: psycopg.Connection,
    *,
    member: CurrentMember,
    scorecard: SupplierScorecard,
) -> None:
    """Append the scorecard unless the latest fingerprinted snapshot of its supplier, window and
    rule is the same (a row without one, from the API before PPS-276, doesn't count). A score that
    changes and changes back is saved again, so the latest snapshot, which offer comparison reads,
    is always the current score. The caller holds the refresh lock."""
    with conn.cursor() as cur:
        cur.execute("savepoint supplier_iq_snapshot")
        try:
            cur.execute(
                """
                insert into supplier_scorecard_snapshot (
                  tenant_id,
                  supplier_id,
                  window_start,
                  window_end,
                  rule_version,
                  metrics,
                  risk_score,
                  source_counts,
                  computed_at,
                  computed_by_membership_id,
                  source_fingerprint
                )
                select %(tenant_id)s, %(supplier_id)s, %(window_start)s, %(window_end)s,
                       %(rule_version)s, %(metrics)s, %(risk_score)s, %(source_counts)s,
                       %(computed_at)s, %(membership_id)s, %(fingerprint)s
                where %(fingerprint)s::text is distinct from (
                  select latest.source_fingerprint
                  from supplier_scorecard_snapshot latest
                  where latest.supplier_id = %(supplier_id)s
                    and latest.window_start = %(window_start)s
                    and latest.window_end = %(window_end)s
                    and latest.rule_version = %(rule_version)s
                  order by latest.source_fingerprint is null, latest.computed_at desc,
                           latest.id desc
                  limit 1
                )
                """,
                {
                    "tenant_id": member.tenant_id,
                    "supplier_id": scorecard.supplier_id,
                    "window_start": scorecard.window_start,
                    "window_end": scorecard.window_end,
                    "rule_version": scorecard.rule_version,
                    "metrics": Jsonb(
                        {
                            name: metric.model_dump(mode="json")
                            for name, metric in scorecard.metrics.items()
                        }
                    ),
                    "risk_score": Jsonb(scorecard.risk_score.model_dump(mode="json")),
                    "source_counts": Jsonb(scorecard.source_counts),
                    "computed_at": scorecard.computed_at,
                    "membership_id": member.membership_id,
                    "fingerprint": scorecard_fingerprint(scorecard),
                },
            )
        except psycopg.Error:
            cur.execute("rollback to savepoint supplier_iq_snapshot")
        finally:
            cur.execute("release savepoint supplier_iq_snapshot")


def _record_audit(
    *,
    bearer_token: str | None,
    member: CurrentMember,
    action: str,
    target: dict[str, object],
) -> None:
    get_audit_writer().record(
        AuditEventCreate(
            tenant_id=member.tenant_id,
            actor_membership_id=member.membership_id,
            actor_email=member.email,
            action=action,
            target=target,
            outcome="success",
            trace_id=get_trace_id(),
        ),
        bearer_token=bearer_token,
    )


def _record_audit_db(
    conn: psycopg.Connection,
    *,
    member: CurrentMember,
    action: str,
    outcome: str,
    target: dict[str, object],
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            select record_audit_event(%s, %s::audit_outcome, %s, %s, %s, %s::jsonb, %s)
            """,
            (
                action,
                outcome,
                member.tenant_id,
                member.membership_id,
                member.email,
                Jsonb(target),
                get_trace_id(),
            ),
        )


def _ids(rows: Iterable[dict[str, object]]) -> list[UUID]:
    return [UUID(str(row["id"])) for row in rows]


def _unique_ids(ids: Iterable[UUID]) -> list[UUID]:
    return [UUID(value) for value in sorted({str(item) for item in ids})]


def _money_sum(rows: Iterable[dict[str, object]], field: str) -> Decimal:
    return sum(
        (Decimal(str(row[field])) for row in rows if row.get(field) is not None),
        Decimal("0"),
    )


def _positive_money_sum(rows: Iterable[dict[str, object]], field: str) -> Decimal:
    return sum(
        (max(Decimal("0"), Decimal(str(row[field]))) for row in rows if row.get(field) is not None),
        Decimal("0"),
    )


def _row_timestamp(row: dict[str, object]) -> datetime | None:
    for key in ("recorded_at", "created_at"):
        value = row.get(key)
        if isinstance(value, datetime):
            return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return None


def _risk_from_score(value: str | None) -> Decimal:
    return Decimal("1") - _decimal_or_half(value)


def _decimal_or_half(value: str | None) -> Decimal:
    return Decimal("0.5000") if value is None else Decimal(value)


def _metric_name_for_risk(name: str) -> str:
    return {
        "fulfilment": "fulfilment_rate",
        "quality": "quality_score",
        "price": "price_competitiveness",
        "exposure": "spend_exposure",
        "freshness": "freshness_score",
        "savings": "savings_contribution",
    }[name]


def _confidence(sample_count: int) -> str:
    if sample_count >= 10:
        return "high"
    if sample_count >= MIN_SAMPLE_COUNT:
        return "medium"
    return "low"


def _combined_confidence(confidences: Iterable[str]) -> str:
    values = list(confidences)
    if not values or "low" in values:
        return "low"
    if "medium" in values:
        return "medium"
    return "high"


def _decimal_string(value: Decimal) -> str:
    quantized = value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return format(quantized, "f")


_SUPPLIER_PURCHASE_SQL = """
select pr.id, pr.delivery_result, pr.total_paid_amount, pr.total_paid_currency, pr.recorded_at,
       pr.purchase_order_line_id, pol.purchase_order_id
from current_purchase_record pr
left join purchase_order_line pol
  on pol.tenant_id = pr.tenant_id and pol.id = pr.purchase_order_line_id
where pr.supplier_id = %(supplier_id)s
  and pr.recorded_at >= %(window_start)s
  and pr.recorded_at < %(window_end)s
order by pr.recorded_at, pr.id
"""

_TENANT_PURCHASE_SQL = """
select id, supplier_id, total_paid_amount, total_paid_currency, recorded_at
from current_purchase_record
where recorded_at >= %(window_start)s
  and recorded_at < %(window_end)s
order by recorded_at, id
"""

_QUALITY_SQL = QUALITY_ISSUES_SQL

_SUPPLIER_PRICE_SQL = """
select
  lc.id,
  md.matched_workspace_product_id as workspace_product_id,
  (lc.total_amount / nullif(lc.normalised_base_quantity, 0)) as normalised_unit_price,
  lc.total_currency as currency,
  lc.recorded_at
from current_landed_cost lc
join current_match_decision md
  on md.tenant_id = lc.tenant_id
 and md.id = lc.match_decision_id
join quotation_line ql
  on ql.tenant_id = lc.tenant_id
 and ql.id = lc.quotation_line_id
join quotation q
  on q.tenant_id = ql.tenant_id
 and q.id = ql.quotation_id
where q.supplier_id = %(supplier_id)s
  and q.status = 'reviewed'
  and lc.recorded_at >= %(window_start)s
  and lc.recorded_at < %(window_end)s
order by lc.recorded_at, lc.id
"""

_MARKET_PRICE_SQL = """
select
  lc.id,
  md.matched_workspace_product_id as workspace_product_id,
  (lc.total_amount / nullif(lc.normalised_base_quantity, 0)) as normalised_unit_price,
  lc.total_currency as currency,
  lc.recorded_at
from current_landed_cost lc
join current_match_decision md
  on md.tenant_id = lc.tenant_id
 and md.id = lc.match_decision_id
join quotation_line ql
  on ql.tenant_id = lc.tenant_id
 and ql.id = lc.quotation_line_id
join quotation q
  on q.tenant_id = ql.tenant_id
 and q.id = ql.quotation_id
where q.status = 'reviewed'
  and q.supplier_id is distinct from %(supplier_id)s
  and lc.recorded_at >= %(window_start)s
  and lc.recorded_at < %(window_end)s
order by lc.recorded_at, lc.id
"""

_SUPPLIER_SAVING_SQL = """
select id, delta_amount, delta_currency, recorded_at
from current_saving_record
where status = 'verified'
  and supplier_id = %(supplier_id)s
  and recorded_at >= %(window_start)s
  and recorded_at < %(window_end)s
order by recorded_at, id
"""

_TENANT_SAVING_SQL = """
select id, supplier_id, delta_amount, delta_currency, recorded_at
from current_saving_record
where status = 'verified'
  and recorded_at >= %(window_start)s
  and recorded_at < %(window_end)s
order by recorded_at, id
"""


def _json_rows(query: str) -> str:
    return f"(select coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb) from ({query}) t)"


_SOURCE_DATA_SQL = f"""
select
  clock_timestamp() as read_at,
  {_json_rows(_SUPPLIER_PURCHASE_SQL)} as purchase_records,
  {_json_rows(_TENANT_PURCHASE_SQL)} as tenant_purchase_records,
  {_json_rows(_QUALITY_SQL)} as quality_issues,
  {_json_rows(_SUPPLIER_PRICE_SQL)} as landed_costs,
  {_json_rows(_MARKET_PRICE_SQL)} as market_landed_costs,
  {_json_rows(_SUPPLIER_SAVING_SQL)} as saving_records,
  {_json_rows(_TENANT_SAVING_SQL)} as tenant_saving_records,
  (select to_jsonb(d) from ({DELIVERY_SOURCES_SQL}) d) as delivery
"""
