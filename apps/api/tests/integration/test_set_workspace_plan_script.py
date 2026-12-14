"""PPS-291: operators move a pilot workspace to another plan with an audited CLI."""

from __future__ import annotations

import argparse
import runpy
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import psycopg
import pytest

from integration.catalogue_helpers import (
    TEST_DATABASE_URL,
    delete_committed_workspaces,
    make_workspace,
)

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="TEST_DATABASE_URL is required for the plan CLI tests"
)

_SCRIPT = Path(__file__).parents[2] / "scripts" / "set_workspace_plan.py"


@pytest.fixture
def script() -> dict:
    return runpy.run_path(str(_SCRIPT))


@pytest.fixture
def starter_workspace() -> Iterator[UUID]:
    """A committed workspace on the free starter plan, as sign-up leaves it."""
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            workspace = make_workspace(cur, "plan-cli")
            cur.execute(
                "insert into billing_account (tenant_id, plan_code, provider, "
                "provider_customer_id, provider_subscription_id, status) "
                "values (%s, 'starter', 'stub', %s, %s, 'active') "
                "on conflict (tenant_id) do nothing",
                (
                    workspace.tenant_id,
                    f"stub_customer:{workspace.tenant_id}",
                    f"stub_subscription:{workspace.tenant_id}:starter",
                ),
            )
        conn.commit()
    try:
        yield workspace.tenant_id
    finally:
        delete_committed_workspaces([workspace.tenant_id])


def _args(tenant_id: UUID, plan: str) -> argparse.Namespace:
    return argparse.Namespace(
        tenant_id=str(tenant_id), plan=plan, operator_email="ops@example.test", json=True
    )


def _plan_and_audit(tenant_id: UUID) -> tuple[str, list[tuple[str, dict]]]:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        plan = conn.execute(
            "select plan_code from billing_account where tenant_id = %s", (tenant_id,)
        ).fetchone()[0]
        audit = conn.execute(
            "select actor_email, target from audit_event "
            "where tenant_id = %s and action = 'billing.plan_changed' order by id",
            (tenant_id,),
        ).fetchall()
    return plan, audit


def test_operator_moves_a_starter_workspace_to_growth_with_an_audit_event(
    script: dict, starter_workspace: UUID
) -> None:
    result = script["run"](_args(starter_workspace, "growth"), TEST_DATABASE_URL)

    assert result["status"] == "changed"
    assert (result["from_plan"], result["to_plan"]) == ("starter", "growth")
    plan, audit = _plan_and_audit(starter_workspace)
    assert plan == "growth"
    assert audit == [
        (
            "ops@example.test",
            {"from_plan": "starter", "to_plan": "growth", "via": "operator_cli"},
        )
    ]


def test_moving_to_the_current_plan_changes_and_records_nothing(
    script: dict, starter_workspace: UUID
) -> None:
    result = script["run"](_args(starter_workspace, "starter"), TEST_DATABASE_URL)

    assert result["status"] == "unchanged"
    assert _plan_and_audit(starter_workspace) == ("starter", [])


def test_an_unknown_plan_is_refused_and_nothing_changes(
    script: dict, starter_workspace: UUID
) -> None:
    with pytest.raises(SystemExit):
        script["run"](_args(starter_workspace, "enterprise-gold"), TEST_DATABASE_URL)

    assert _plan_and_audit(starter_workspace) == ("starter", [])
