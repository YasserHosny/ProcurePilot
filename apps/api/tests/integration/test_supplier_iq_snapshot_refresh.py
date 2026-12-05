"""PPS-276: a change to a supplier's scorecard during the day writes a new snapshot.

v1 snapshots were unique per supplier, window and rule, so only a day's first scorecard was saved
and offer comparison kept its risk until the next day. They are now unique by a fingerprint of the
scorecard: an unchanged view writes nothing, a changed one writes a new row.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from psycopg.rows import dict_row

from integration.catalogue_helpers import TEST_DATABASE_URL, act_as
from integration.smart_compare_helpers import (
    SmartCompareContext,
    committed_smart_context,
    settings_for_test_db,
)
from integration.test_supplier_iq import _insert_purchase_record, _snapshot_count
from procurepilot_api.modules.offers.supplier_iq import (
    REFRESH_LOCK_SQL,
    SupplierIqService,
    refresh_lock_key,
)

psycopg = pytest.importorskip("psycopg")

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")


def _comparison_risk(context: SmartCompareContext, supplier_id: UUID) -> str:
    """The risk offer comparison reads: the supplier's latest snapshot (offers/service.py)."""
    with psycopg.connect(TEST_DATABASE_URL) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            act_as(cur, context.workspace)
            cur.execute(
                """
                select distinct on (supplier_id) risk_score
                from supplier_scorecard_snapshot
                where supplier_id = %s
                order by supplier_id, window_end desc, computed_at desc, id desc
                """,
                (supplier_id,),
            )
            row = cur.fetchone()
    assert row is not None
    return str(row["risk_score"]["total"])


def test_a_changed_scorecard_writes_a_new_snapshot_the_same_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = settings_for_test_db(monkeypatch)
    with committed_smart_context("pps-276-refresh") as context:
        supplier_id = context.supplier_ids[0]
        for result in ("partially_delivered", "disputed", "disputed"):
            _insert_purchase_record(context, result, Decimal("10.0000"))
        service = SupplierIqService(settings)

        first = service.get_scorecard(member=context.member, supplier_id=supplier_id)
        service.get_scorecard(member=context.member, supplier_id=supplier_id)
        assert _snapshot_count(context, supplier_id) == 1

        _insert_purchase_record(context, "delivered", Decimal("10.0000"))
        refreshed = service.get_scorecard(member=context.member, supplier_id=supplier_id)

        assert refreshed.risk_score.total != first.risk_score.total
        assert _snapshot_count(context, supplier_id) == 2
        assert _comparison_risk(context, supplier_id) == refreshed.risk_score.total


def _forget_purchase(purchase_id: UUID) -> None:
    """Take a purchase out of the record, as the table owner (a fixture): the scorecard goes back
    to what it was before it, as when an order's purchases are reversed."""
    with psycopg.connect(TEST_DATABASE_URL) as conn:
        conn.execute("set session_replication_role = replica")
        conn.execute("delete from purchase_record where id = %s", (purchase_id,))
        conn.commit()


def test_a_scorecard_that_changes_back_writes_a_snapshot_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review F1: A, then B, then A again the same day: offer comparison must read A, not B."""
    settings = settings_for_test_db(monkeypatch)
    with committed_smart_context("pps-276-back") as context:
        supplier_id = context.supplier_ids[0]
        for result in ("partially_delivered", "disputed", "disputed"):
            _insert_purchase_record(context, result, Decimal("10.0000"))
        service = SupplierIqService(settings)

        first = service.get_scorecard(member=context.member, supplier_id=supplier_id)
        extra = _insert_purchase_record(context, "delivered", Decimal("10.0000"))
        changed = service.get_scorecard(member=context.member, supplier_id=supplier_id)
        _forget_purchase(extra)
        back = service.get_scorecard(member=context.member, supplier_id=supplier_id)

        assert changed.risk_score.total != first.risk_score.total
        assert back.risk_score.total == first.risk_score.total
        assert _snapshot_count(context, supplier_id) == 3
        assert _comparison_risk(context, supplier_id) == first.risk_score.total


def test_a_refresh_waits_for_another_refresh_of_the_same_supplier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review F3: refreshes of one supplier are serialised from before the evidence is read, so a
    slower refresh can't save a score from older evidence after a newer one."""
    settings = settings_for_test_db(monkeypatch)
    with committed_smart_context("pps-276-lock") as context:
        supplier_id = context.supplier_ids[0]
        service = SupplierIqService(settings)
        finished = threading.Event()

        def refresh() -> None:
            service.get_scorecard(member=context.member, supplier_id=supplier_id)
            finished.set()

        with psycopg.connect(TEST_DATABASE_URL) as holder:
            holder.execute(
                REFRESH_LOCK_SQL, (refresh_lock_key(context.workspace.tenant_id, supplier_id),)
            )
            worker = threading.Thread(target=refresh)
            worker.start()
            assert not finished.wait(1.5)
            holder.commit()
        worker.join(10)
        assert finished.is_set()


def test_a_snapshot_without_a_fingerprint_can_still_be_saved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review F2: during a rollout the API still running saves v1.1 snapshots without a
    fingerprint; the migration must not reject them."""
    settings_for_test_db(monkeypatch)
    with committed_smart_context("pps-276-rollout") as context:
        today = datetime.now(UTC).date()
        with psycopg.connect(TEST_DATABASE_URL) as conn:
            with conn.cursor() as cur:
                act_as(cur, context.workspace)
                cur.execute(
                    """
                    insert into supplier_scorecard_snapshot (
                      id, tenant_id, supplier_id, window_start, window_end, rule_version,
                      metrics, risk_score, source_counts, computed_at, computed_by_membership_id
                    )
                    values (%s, %s, %s, %s, %s, 'supplier-scorecard-v1.1', '{}', '{}', '{}',
                            now(), %s)
                    """,
                    (
                        uuid4(),
                        context.workspace.tenant_id,
                        context.supplier_ids[0],
                        today - timedelta(days=180),
                        today,
                        context.workspace.membership_id,
                    ),
                )
            conn.commit()
        assert _snapshot_count(context, context.supplier_ids[0]) == 1
