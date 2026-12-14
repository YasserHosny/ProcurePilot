from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from procurepilot_api.modules.offers.delivery_scoring import DeliverySources
from procurepilot_api.modules.offers.schemas import SupplierScorecard
from procurepilot_api.modules.offers.supplier_iq import (
    SUPPLIER_RISK_RULE_VERSION,
    SUPPLIER_SCORECARD_RULE_VERSION,
    SupplierIqSourceData,
    _attach_latest_v2,
    calculate_scorecard,
    scorecard_fingerprint,
)


def test_supplier_iq_metrics_are_deterministic_and_evidence_backed() -> None:
    supplier_id = uuid4()
    now = datetime(2026, 9, 13, 12, tzinfo=UTC)
    scorecard = calculate_scorecard(
        supplier_id=supplier_id,
        window_start=date(2026, 3, 17),
        window_end=date(2026, 9, 13),
        computed_at=now,
        source_data=_source_data(now),
    )

    assert scorecard.metrics["fulfilment_rate"].value == "0.5000"
    assert scorecard.metrics["fulfilment_rate"].sample_count == 3
    assert scorecard.metrics["quality_score"].value == "0.6667"
    assert scorecard.metrics["price_competitiveness"].value == "0.7667"
    assert scorecard.metrics["spend_exposure"].value == "0.6000"
    assert scorecard.metrics["freshness_score"].value == "0.9444"
    assert scorecard.metrics["savings_contribution"].value == "0.3000"
    assert all(metric.source_ids for metric in scorecard.metrics.values())
    assert not scorecard.insufficient_evidence
    assert scorecard.source_counts == {
        "purchase_record": 3,
        "tenant_purchase_record": 5,
        "delivery_quality_issue": 1,
        "landed_cost": 3,
        "market_landed_cost": 3,
        "saving_record": 2,
        "tenant_saving_record": 4,
        "purchase_order": 0,
        "delivery_receipt_line": 0,
    }


def test_open_orders_count_toward_spend_but_not_delivery_or_quality() -> None:
    """Submitting an order records a purchase as «ordered» (ADR-029): its delivery isn't known yet,
    so it must not be scored as a failed delivery."""
    supplier_id = uuid4()
    now = datetime(2026, 9, 13, 12, tzinfo=UTC)
    source = _source_data(now)
    open_orders = [
        _purchase("ordered", "30.0000", now - timedelta(days=2)),
        _purchase("ordered", "40.0000", now - timedelta(days=1)),
    ]
    source.purchase_records.extend(open_orders)
    source.tenant_purchase_records.extend(open_orders)

    scorecard = calculate_scorecard(
        supplier_id=supplier_id,
        window_start=date(2026, 3, 17),
        window_end=date(2026, 9, 13),
        computed_at=now,
        source_data=source,
    )

    assert scorecard.metrics["fulfilment_rate"].value == "0.5000"
    assert scorecard.metrics["fulfilment_rate"].sample_count == 3
    assert scorecard.metrics["quality_score"].value == "0.6667"
    assert scorecard.metrics["quality_score"].sample_count == 3
    assert scorecard.metrics["spend_exposure"].sample_count == 5


def test_receipts_score_delivery_without_record_outcome() -> None:
    """PPS-251: an order submitted since PPS-247 is recorded as «ordered»; its receipt, not
    «Record outcome», now scores the delivery. In full raises the rate, short lowers it."""
    supplier_id = uuid4()
    now = datetime(2026, 9, 13, 12, tzinfo=UTC)

    def with_order(received: str) -> SupplierIqSourceData:
        source = _source_data(now)
        order_id, line_id = uuid4(), uuid4()
        # Its purchase, recorded on submit, is still «ordered»: nobody recorded an outcome.
        ordered = {
            **_purchase("ordered", "10.0000", now - timedelta(days=13)),
            "purchase_order_id": order_id,
            "purchase_order_line_id": line_id,
        }
        delivery = DeliverySources(
            orders=[
                {
                    "id": order_id,
                    "expected_delivery_date": date(2026, 9, 1),
                    "status": "received" if received == "10" else "partially_received",
                    "line_id": line_id,
                    "ordered_quantity": Decimal("10"),
                }
            ],
            receipts=[
                {
                    "id": uuid4(),
                    "purchase_order_id": order_id,
                    "purchase_order_line_id": line_id,
                    "received_quantity": Decimal(received),
                    "receipt_date": date(2026, 9, 1),
                }
            ],
            purchases=[*source.purchase_records, ordered],
        )
        return dataclasses.replace(source, delivery=delivery)

    def fulfilment(source: SupplierIqSourceData) -> tuple[str | None, int]:
        metric = calculate_scorecard(
            supplier_id=supplier_id,
            window_start=date(2026, 3, 17),
            window_end=date(2026, 9, 13),
            computed_at=now,
            source_data=source,
        ).metrics["fulfilment_rate"]
        return metric.value, metric.sample_count

    # The three recorded outcomes alone: (1 + 0.5 + 0) / 3.
    assert fulfilment(_source_data(now)) == ("0.5000", 3)
    assert fulfilment(with_order("10")) == ("0.6250", 4)
    assert fulfilment(with_order("5")) == ("0.5000", 4)


def test_supplier_iq_sparse_evidence_is_explicit() -> None:
    supplier_id = uuid4()
    now = datetime(2026, 9, 13, 12, tzinfo=UTC)
    scorecard = calculate_scorecard(
        supplier_id=supplier_id,
        window_start=date(2026, 3, 17),
        window_end=date(2026, 9, 13),
        computed_at=now,
        source_data=SupplierIqSourceData(
            purchase_records=[_purchase("delivered", "12.0000", now - timedelta(days=3))],
            tenant_purchase_records=[_purchase("delivered", "12.0000", now - timedelta(days=3))],
            quality_issues=[],
            landed_costs=[],
            market_landed_costs=[],
            saving_records=[],
            tenant_saving_records=[],
        ),
    )

    assert scorecard.insufficient_evidence
    assert scorecard.confidence == "low"
    assert scorecard.metrics["fulfilment_rate"].value is None
    assert scorecard.metrics["fulfilment_rate"].insufficient_evidence
    assert scorecard.metrics["quality_score"].value is None
    assert scorecard.metrics["savings_contribution"].insufficient_evidence


def test_v1_scorecard_attaches_latest_v2_detail_without_losing_compatibility() -> None:
    now = datetime(2026, 9, 20, 12, tzinfo=UTC)
    supplier_id = uuid4()
    scorecard = calculate_scorecard(
        supplier_id=supplier_id,
        window_start=date(2026, 3, 24),
        window_end=date(2026, 9, 20),
        computed_at=now,
        source_data=_source_data(now),
    )
    snapshot_id = uuid4()
    source_id = uuid4()
    enriched = _attach_latest_v2(
        scorecard,
        {
            "snapshot_id": snapshot_id,
            "state": "provisional",
            "risk_level": "medium",
            "release_posture": "g3_unmet",
            "valid_from": now,
            "valid_until": now + timedelta(days=1),
            "observed_history_days": 180,
            "v2_risk_score": "0.4200",
            "v2_components": {
                "concentration": {
                    "value": "0.4200",
                    "risk": "0.4200",
                    "sample_count": 3,
                    "product_count": 0,
                    "confidence": "medium",
                    "insufficient_evidence": False,
                    "excluded_counts": {"cancelled": 1},
                    "source_ids": [source_id],
                    "source_refs": [{"source_id": source_id, "source_kind": "purchase_order"}],
                    "window_start": date(2026, 3, 24),
                    "split_date": date(2026, 6, 22),
                    "window_end": date(2026, 9, 20),
                    "calculation_version": "supplier-risk-v2",
                    "currency_buckets": [
                        {
                            "currency": "GBP",
                            "supplier_spend": "420.0000",
                            "tenant_spend": "1000.0000",
                            "sample_count": 3,
                            "share": "0.4200",
                            "source_ids": [source_id],
                        }
                    ],
                }
            },
            "v2_weights": {"concentration": "1.0000"},
            "source_fingerprint": "v2-fingerprint",
        },
    )

    assert enriched.metrics == scorecard.metrics
    assert enriched.risk_score == scorecard.risk_score
    assert enriched.snapshot_id == snapshot_id
    assert enriched.v2_risk_score == Decimal("0.4200")
    assert enriched.v2_components["concentration"].excluded_counts == {"cancelled": 1}
    assert enriched.v2_components["concentration"].currency_buckets[0].currency == "GBP"


def test_supplier_iq_risk_score_is_rule_versioned_and_replayable() -> None:
    supplier_id = uuid4()
    now = datetime(2026, 9, 13, 12, tzinfo=UTC)
    first = calculate_scorecard(
        supplier_id=supplier_id,
        window_start=date(2026, 3, 17),
        window_end=date(2026, 9, 13),
        computed_at=now,
        source_data=_source_data(now),
    )
    second = calculate_scorecard(
        supplier_id=supplier_id,
        window_start=date(2026, 3, 17),
        window_end=date(2026, 9, 13),
        computed_at=now,
        source_data=_source_data(now),
    )

    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert first.rule_version == SUPPLIER_SCORECARD_RULE_VERSION
    assert first.risk_score.rule_version == SUPPLIER_RISK_RULE_VERSION
    assert first.risk_score.total == "0.3605"
    assert {sub_score.name for sub_score in first.risk_score.sub_scores} == {
        "fulfilment",
        "quality",
        "price",
        "exposure",
        "freshness",
        "savings",
    }


def _source_data(now: datetime) -> SupplierIqSourceData:
    product_ids = [UUID(int=index) for index in range(1, 4)]
    return SupplierIqSourceData(
        purchase_records=[
            _purchase("delivered", "10.0000", now - timedelta(days=20)),
            _purchase("partially_delivered", "20.0000", now - timedelta(days=15)),
            _purchase("disputed", "30.0000", now - timedelta(days=10)),
        ],
        tenant_purchase_records=[
            _purchase("delivered", "10.0000", now - timedelta(days=20)),
            _purchase("partially_delivered", "20.0000", now - timedelta(days=15)),
            _purchase("disputed", "30.0000", now - timedelta(days=10)),
            _purchase("delivered", "15.0000", now - timedelta(days=8)),
            _purchase("delivered", "25.0000", now - timedelta(days=7)),
        ],
        quality_issues=[_row(created_at=now - timedelta(days=9))],
        landed_costs=[
            _price(product_ids[0], "10.0000", now - timedelta(days=40)),
            _price(product_ids[1], "10.0000", now - timedelta(days=39)),
            _price(product_ids[2], "10.0000", now - timedelta(days=38)),
        ],
        market_landed_costs=[
            _price(product_ids[0], "8.0000", now - timedelta(days=37)),
            _price(product_ids[1], "10.0000", now - timedelta(days=36)),
            _price(product_ids[2], "5.0000", now - timedelta(days=35)),
        ],
        saving_records=[
            _saving("10.0000", now - timedelta(days=12)),
            _saving("20.0000", now - timedelta(days=11)),
        ],
        tenant_saving_records=[
            _saving("10.0000", now - timedelta(days=12)),
            _saving("20.0000", now - timedelta(days=11)),
            _saving("30.0000", now - timedelta(days=10)),
            _saving("40.0000", now - timedelta(days=9)),
        ],
    )


def _purchase(result: str, total: str, recorded_at: datetime) -> dict[str, object]:
    return _row(
        delivery_result=result,
        total_paid_amount=Decimal(total),
        total_paid_currency="GBP",
        recorded_at=recorded_at,
    )


def _price(product_id: UUID, unit_price: str, recorded_at: datetime) -> dict[str, object]:
    return _row(
        workspace_product_id=product_id,
        normalised_unit_price=Decimal(unit_price),
        currency="GBP",
        recorded_at=recorded_at,
    )


def _saving(delta: str, recorded_at: datetime) -> dict[str, object]:
    return _row(delta_amount=Decimal(delta), delta_currency="GBP", recorded_at=recorded_at)


def _row(**values: object) -> dict[str, object]:
    fingerprint = repr(sorted((key, str(value)) for key, value in values.items()))
    return {"id": uuid5(NAMESPACE_URL, fingerprint), **values}


def test_delivery_is_scored_as_of_the_window_end() -> None:
    """Review round 3, F3: computed just after midnight, the scorecard still scores delivery as
    of its window end, the date its sources were loaded for."""
    order_id, line_id = uuid4(), uuid4()
    source = dataclasses.replace(
        _source_data(datetime(2026, 9, 13, 12, tzinfo=UTC)),
        delivery=DeliverySources(
            orders=[
                {
                    "id": order_id,
                    "expected_delivery_date": date(2026, 9, 13),
                    "status": "submitted",
                    "line_id": line_id,
                    "ordered_quantity": Decimal("10"),
                }
            ]
        ),
    )
    scorecard = calculate_scorecard(
        supplier_id=uuid4(),
        window_start=date(2026, 3, 13),
        window_end=date(2026, 9, 13),
        computed_at=datetime(2026, 9, 14, 0, 0, 1, tzinfo=UTC),
        source_data=source,
    )
    assert order_id not in scorecard.metrics["fulfilment_rate"].source_ids


def test_a_receipt_dated_after_the_window_end_is_not_counted_as_analysed() -> None:
    """Review round 4, F4: source_counts names only the receipt lines the scorer read."""
    order_id, line_id = uuid4(), uuid4()
    receipt = {
        "id": uuid4(),
        "purchase_order_id": order_id,
        "purchase_order_line_id": line_id,
        "received_quantity": Decimal("10"),
    }
    source = dataclasses.replace(
        _source_data(datetime(2026, 9, 13, 12, tzinfo=UTC)),
        delivery=DeliverySources(
            receipts=[
                {**receipt, "receipt_date": date(2026, 9, 13)},
                {**receipt, "id": uuid4(), "receipt_date": date(2026, 9, 14)},
            ]
        ),
    )
    scorecard = calculate_scorecard(
        supplier_id=uuid4(),
        window_start=date(2026, 3, 13),
        window_end=date(2026, 9, 13),
        computed_at=datetime(2026, 9, 13, 12, tzinfo=UTC),
        source_data=source,
    )
    assert scorecard.source_counts["delivery_receipt_line"] == 1


def test_a_scorecard_fingerprint_names_its_content_not_when_it_was_computed() -> None:
    """PPS-276: the snapshot key. The same scorecard computed later has the same fingerprint; a
    changed metric, supplier or window doesn't."""
    supplier_id = uuid4()
    now = datetime(2026, 9, 13, 12, tzinfo=UTC)

    def scorecard(
        source: SupplierIqSourceData,
        *,
        computed_at: datetime = now,
        for_supplier: UUID = supplier_id,
        window_start: date = date(2026, 3, 13),
    ) -> SupplierScorecard:
        return calculate_scorecard(
            supplier_id=for_supplier,
            window_start=window_start,
            window_end=date(2026, 9, 13),
            computed_at=computed_at,
            source_data=source,
        )

    base = scorecard(_source_data(now))
    same = scorecard(_source_data(now), computed_at=now + timedelta(hours=3))
    more = _source_data(now)
    more = dataclasses.replace(
        more,
        purchase_records=[
            *more.purchase_records,
            _purchase("delivered", "10.0000", now - timedelta(days=1)),
        ],
    )

    assert scorecard_fingerprint(base) == scorecard_fingerprint(same)
    assert scorecard_fingerprint(base) != scorecard_fingerprint(scorecard(more))
    assert scorecard_fingerprint(base) != scorecard_fingerprint(
        scorecard(_source_data(now), for_supplier=uuid4())
    )
    assert scorecard_fingerprint(base) != scorecard_fingerprint(
        scorecard(_source_data(now), window_start=date(2026, 6, 13))
    )
