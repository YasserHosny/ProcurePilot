"""Spec 026: linking takes the RFQ's preparation lock (PPS-246).

A link that arrives while a prepare holds `rfq-prepare:<tenant>:<rfq>` waits for it, and is refused
when that prepare converted the RFQ. Needs committed rows, so the tenant is deleted afterwards.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import psycopg
import pytest

from integration.catalogue_helpers import delete_committed_workspaces
from integration.fixtures.rfq_link import LinkWorkspace, act_as, build_link_workspace

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is not set; needs a Postgres with the migrations applied",
)


@pytest.fixture
def committed() -> Iterator[LinkWorkspace]:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            workspace = build_link_workspace(cur, "link-lock")
        conn.commit()
    try:
        yield workspace
    finally:
        delete_committed_workspaces([workspace.tenant_id])


def _hold_prepare_lock(cur: psycopg.Cursor, w: LinkWorkspace) -> None:
    cur.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"rfq-prepare:{w.tenant_id}:{w.other_rfq_id}",),
    )


def test_a_link_waits_for_a_prepare_and_sees_the_conversion(committed: LinkWorkspace) -> None:
    w = committed
    with (
        psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as preparer,
        psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as linker,
    ):
        with preparer.cursor() as prep, linker.cursor() as link:
            # Only the advisory lock is held here, no row lock: a link that didn't take the same
            # lock would go straight through.
            _hold_prepare_lock(prep, w)

            act_as(link, w)
            link.execute("set local lock_timeout = '500ms'")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                link.execute(
                    "select link_quotation_to_rfq(%s, %s)", (w.dhahabi_upload_id, w.other_rfq_id)
                )
            linker.rollback()

            prep.execute("update rfq set status = 'converted' where id = %s", (w.other_rfq_id,))
            preparer.commit()

            act_as(link, w)
            with pytest.raises(psycopg.errors.RaiseException) as refused:
                link.execute(
                    "select link_quotation_to_rfq(%s, %s)", (w.dhahabi_upload_id, w.other_rfq_id)
                )
            assert refused.value.diag.message_primary == "rfq_not_linkable"
            assert refused.value.diag.message_detail == "converted"
            linker.rollback()
