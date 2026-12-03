"""Spec 026: linking serialises with whatever else changes the quotation or the RFQ (PPS-246).

A link waits for a prepare holding `rfq-prepare:<tenant>:<rfq>`, for a direct cancel_rfq, for the
quotation's confirmation and for another link of the same quotation, then decides on what they
committed. Needs committed rows, so the tenant is deleted afterwards.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator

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


def _in_thread(
    call: Callable[[psycopg.Cursor], object],
) -> tuple[threading.Thread, dict, list[int]]:
    """Run `call` on its own connection; the caller waits for it to block, then lets it finish."""
    outcome: dict = {}
    pid: list[int] = []

    def run() -> None:
        with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
            pid.append(conn.info.backend_pid)
            with conn.cursor() as cur:
                try:
                    outcome["result"] = call(cur)
                    conn.commit()
                except psycopg.Error as exc:
                    outcome["error"] = exc
                    conn.rollback()

    thread = threading.Thread(target=run)
    thread.start()
    return thread, outcome, pid


def _wait_until_blocked(pid: list[int]) -> None:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None, autocommit=True) as conn:
        for _ in range(100):
            if pid:
                row = conn.execute(
                    "select wait_event_type from pg_stat_activity where pid = %s", (pid[0],)
                ).fetchone()
                if row and row[0] == "Lock":
                    return
            time.sleep(0.05)
    raise AssertionError("the second call never waited on a lock")


def _linker(w: LinkWorkspace, rfq_id: object) -> Callable[[psycopg.Cursor], object]:
    def call(cur: psycopg.Cursor) -> object:
        act_as(cur, w)
        cur.execute("select link_quotation_to_rfq(%s, %s)", (w.dhahabi_upload_id, rfq_id))
        return cur.fetchone()[0]

    return call


def test_two_links_of_one_quotation_run_one_after_the_other(committed: LinkWorkspace) -> None:
    w = committed
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as first:
        with first.cursor() as cur:
            act_as(cur, w)
            cur.execute("select link_quotation_to_rfq(%s, %s)", (w.dhahabi_upload_id, w.rfq_id))
            thread, outcome, pid = _in_thread(_linker(w, w.rfq_id))
            _wait_until_blocked(pid)
        first.commit()
    thread.join(10)
    assert "error" not in outcome, outcome.get("error")
    assert outcome["result"]["changed"] is False


def test_a_link_waiting_on_confirmation_sees_the_quotation_authorized(
    committed: LinkWorkspace,
) -> None:
    w = committed
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as confirmer:
        with confirmer.cursor() as cur:
            cur.execute(
                "update quotation set status = 'reviewed' where id = %s", (w.dhahabi_upload_id,)
            )
            thread, outcome, pid = _in_thread(_linker(w, w.rfq_id))
            _wait_until_blocked(pid)
        confirmer.commit()
    thread.join(10)
    assert outcome.get("error") is not None, "linked a quotation that had just been authorized"
    assert outcome["error"].diag.message_primary == "quotation_not_editable"


def test_a_link_waiting_on_a_direct_cancel_sees_the_rfq_cancelled(
    committed: LinkWorkspace,
) -> None:
    w = committed
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as canceller:
        with canceller.cursor() as cur:
            act_as(cur, w)
            cur.execute("select cancel_rfq(%s)", (w.other_rfq_id,))
            assert cur.fetchone()[0] is True
            thread, outcome, pid = _in_thread(_linker(w, w.other_rfq_id))
            _wait_until_blocked(pid)
        canceller.commit()
    thread.join(10)
    assert outcome.get("error") is not None, "linked to an RFQ that had just been cancelled"
    assert outcome["error"].diag.message_primary == "rfq_not_linkable"
    assert outcome["error"].diag.message_detail == "cancelled"
