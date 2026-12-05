"""PPS-276: a change to a supplier's scorecard during the day writes a new snapshot.

v1 snapshots were unique per supplier, window and rule, so only a day's first scorecard was saved
and offer comparison kept its risk until the next day. They are now unique by a fingerprint of the
scorecard: an unchanged view writes nothing, a changed one writes a new row.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

import pytest
from psycopg.rows import dict_row

from integration.catalogue_helpers import TEST_DATABASE_URL, act_as
from integration.smart_compare_helpers import (
    SmartCompareContext,
    committed_smart_context,
    settings_for_test_db,
)
from integration.test_supplier_iq import _insert_purchase_record, _snapshot_count
from procurepilot_api.modules.offers.supplier_iq import SupplierIqService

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
