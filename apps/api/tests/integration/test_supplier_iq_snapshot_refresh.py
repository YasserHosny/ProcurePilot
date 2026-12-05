"""PPS-276: a change to a supplier's scorecard during the day writes a new snapshot.

v1 snapshots were unique per supplier, window and rule, so only a day's first scorecard was saved
and offer comparison kept its risk until the next day. They are now unique by a fingerprint of the
scorecard: an unchanged view writes nothing, a changed one writes a new row.
"""

from __future__ import annotations

import threading
import time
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
from procurepilot_api.modules.offers import supplier_iq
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


def _waiting_for_advisory_lock() -> bool:
    with psycopg.connect(TEST_DATABASE_URL) as conn:
        row = conn.execute(
            "select count(*) from pg_stat_activity "
            "where wait_event_type = 'Lock' and wait_event = 'advisory' "
            "and query like %s",
            ("%pg_advisory_xact_lock(hashtextextended%",),
        ).fetchone()
    return bool(row and row[0])


def test_a_refresh_reads_its_evidence_only_after_the_previous_refresh_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review F3 (round 1) and F3 (round 2): refreshes of one supplier are serialised from before
    the evidence is read, so a slower refresh can't save a score from older evidence after a
    newer one."""
    settings = settings_for_test_db(monkeypatch)
    with committed_smart_context("pps-276-lock") as context:
        supplier_id = context.supplier_ids[0]
        service = SupplierIqService(settings)
        evidence_read = threading.Event()
        load = supplier_iq._load_source_data

        def watched_load(*args: object, **kwargs: object) -> object:
            evidence_read.set()
            return load(*args, **kwargs)

        monkeypatch.setattr(supplier_iq, "_load_source_data", watched_load)
        worker = threading.Thread(
            target=lambda: service.get_scorecard(member=context.member, supplier_id=supplier_id)
        )
        with psycopg.connect(TEST_DATABASE_URL) as holder:
            holder.execute(
                REFRESH_LOCK_SQL, (refresh_lock_key(context.workspace.tenant_id, supplier_id),)
            )
            worker.start()
            deadline = time.monotonic() + 10
            while not _waiting_for_advisory_lock():
                assert time.monotonic() < deadline, "the refresh never waited for the lock"
                time.sleep(0.05)
            assert not evidence_read.is_set()
            holder.commit()
        worker.join(10)
        assert evidence_read.is_set()
        assert not worker.is_alive()


def test_the_evidence_is_read_in_one_statement(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review D1 (round 2): separate reads could see a purchase in one query and not the next."""
    settings_for_test_db(monkeypatch)
    with committed_smart_context("pps-276-one-read") as context:
        statements: list[str] = []
        execute = psycopg.Cursor.execute

        def counted(self: psycopg.Cursor, query: object, *args: object, **kwargs: object) -> object:
            statements.append(str(query))
            return execute(self, query, *args, **kwargs)

        with psycopg.connect(TEST_DATABASE_URL) as conn:
            act_as(conn.cursor(), context.workspace)
            monkeypatch.setattr(psycopg.Cursor, "execute", counted)
            today = datetime.now(UTC).date()
            source = supplier_iq._load_source_data(
                conn,
                supplier_id=context.supplier_ids[0],
                window_start=today - timedelta(days=180),
                window_end=today,
            )
            monkeypatch.undo()
        assert len(statements) == 1
        assert source.read_at is not None


def test_a_snapshot_is_timed_by_the_database_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review F2 (round 2): API hosts' clocks can disagree; the snapshot order offer comparison
    reads must follow the order snapshots were saved in."""
    settings = settings_for_test_db(monkeypatch)
    with committed_smart_context("pps-276-clock") as context:
        skewed = datetime.now(UTC) - timedelta(hours=1)
        monkeypatch.setattr(supplier_iq, "_utc_now", lambda: skewed)
        scorecard = SupplierIqService(settings).get_scorecard(
            member=context.member, supplier_id=context.supplier_ids[0]
        )
        assert abs(scorecard.computed_at - datetime.now(UTC)) < timedelta(minutes=5)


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
