"""PPS-271: a workspace switch and its audit event commit together, in set_active_workspace.

The API used to move the active flag through set_active_workspace and then record
`member.active_workspace_switched` in a separate call, naming the target workspace with the
source workspace's token. record_audit_event refuses that (20261018000004), so every switch to
another workspace failed after the flag had already moved, and the next token refresh landed the
member in the other workspace.
"""

from __future__ import annotations

import threading
from uuid import UUID, uuid4

import psycopg
import pytest

from integration.test_membership_write_policies import (
    TEST_DATABASE_URL,
    act_as,
    add_member,
    conn,  # noqa: F401  (fixture)
    make_tenant,
)

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL is not set")


def _join(cur: psycopg.Cursor, tenant_id: UUID, user_id: UUID, role: str) -> UUID:
    """A second membership for an existing user, not their active workspace."""
    membership_id = uuid4()
    cur.execute(
        "insert into membership (id,tenant_id,user_id,email,role,is_active_workspace) "
        "values (%s,%s,%s,%s,%s,false)",
        (membership_id, tenant_id, user_id, f"{user_id}@t", role),
    )
    return membership_id


def _active(cur: psycopg.Cursor, user_id: UUID) -> list[UUID]:
    cur.execute("reset role")
    cur.execute(
        "select tenant_id from membership where user_id = %s and is_active_workspace", (user_id,)
    )
    return [row[0] for row in cur.fetchall()]


def _switch_events(cur: psycopg.Cursor, tenant_id: UUID) -> list[tuple[object, ...]]:
    cur.execute("reset role")
    cur.execute(
        "select actor_membership_id, actor_email, outcome::text, target from audit_event "
        "where tenant_id = %s and action = 'member.active_workspace_switched'",
        (tenant_id,),
    )
    return cur.fetchall()


def test_switching_records_its_audit_event_in_the_target_workspace(
    conn: psycopg.Connection,  # noqa: F811
) -> None:
    cur = conn.cursor()
    source, target = make_tenant(cur), make_tenant(cur)
    _source_membership, user_id = add_member(cur, source, "owner")
    target_membership = _join(cur, target, user_id, "buyer")
    act_as(cur, source, user_id, "owner")

    cur.execute("select set_active_workspace(%s)", (target,))

    assert cur.fetchone()[0] is True
    assert _active(cur, user_id) == [target]
    assert _switch_events(cur, target) == [
        (target_membership, f"{user_id}@t", "success", {"tenant_id": str(target)})
    ]
    assert _switch_events(cur, source) == []


def test_a_workspace_the_caller_does_not_belong_to_changes_nothing(
    conn: psycopg.Connection,  # noqa: F811
) -> None:
    cur = conn.cursor()
    source, other = make_tenant(cur), make_tenant(cur)
    _membership, user_id = add_member(cur, source, "owner")
    act_as(cur, source, user_id, "owner")

    cur.execute("select set_active_workspace(%s)", (other,))

    # Reported as absent, never as forbidden (FR-005).
    assert cur.fetchone()[0] is False
    assert _active(cur, user_id) == [source]
    assert _switch_events(cur, other) == []


def test_if_the_audit_event_cannot_be_written_the_active_workspace_does_not_move(
    conn: psycopg.Connection,  # noqa: F811
) -> None:
    cur = conn.cursor()
    source, target = make_tenant(cur), make_tenant(cur)
    _source_membership, user_id = add_member(cur, source, "owner")
    _join(cur, target, user_id, "buyer")
    # Within this test's transaction only: make the audit insert fail.
    cur.execute(
        "create function pps271_refuse_audit() returns trigger language plpgsql as $$ "
        "begin raise exception 'audit unavailable'; end; $$"
    )
    cur.execute(
        "create trigger pps271_refuse_audit before insert on audit_event "
        "for each row execute function pps271_refuse_audit()"
    )
    cur.execute("savepoint before_switch")
    act_as(cur, source, user_id, "owner")

    with pytest.raises(psycopg.errors.RaiseException):
        cur.execute("select set_active_workspace(%s)", (target,))

    cur.execute("rollback to savepoint before_switch")
    assert _active(cur, user_id) == [source]


def test_a_membership_removed_during_the_switch_is_not_made_active() -> None:
    """The removal (an owner, committing while the switch runs) wins: the switch finds no active
    membership there and changes nothing, rather than flagging a removed row active."""
    with psycopg.connect(TEST_DATABASE_URL or "", autocommit=True) as setup:
        cur = setup.cursor()
        source, target = make_tenant(cur), make_tenant(cur)
        _source_membership, user_id = add_member(cur, source, "owner")
        target_membership = _join(cur, target, user_id, "buyer")

    with (
        psycopg.connect(TEST_DATABASE_URL or "") as remover,
        psycopg.connect(TEST_DATABASE_URL or "") as switcher,
    ):
        remover.execute(
            "update membership set status = 'removed', is_active_workspace = false where id = %s",
            (target_membership,),
        )
        result: list[object] = []

        def switch() -> None:
            cur = switcher.cursor()
            act_as(cur, source, user_id, "owner")
            cur.execute("select set_active_workspace(%s)", (target,))
            result.append(cur.fetchone()[0])
            switcher.commit()

        worker = threading.Thread(target=switch)
        worker.start()
        worker.join(timeout=2)
        assert worker.is_alive(), "the switch should wait for the removal's row lock"
        remover.commit()
        worker.join(timeout=10)

    assert result == [False]
    with psycopg.connect(TEST_DATABASE_URL or "") as check:
        cur = check.cursor()
        assert _active(cur, user_id) == [source]
        assert _switch_events(cur, target) == []
