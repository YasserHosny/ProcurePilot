"""``pnpm db:check-privileges`` must pass on a database built from the migrations, and fail when a
client role is given a right the migrations never grant."""

from __future__ import annotations

import os
import runpy
from pathlib import Path

import pytest

from integration.test_tenant_isolation import make_workspace
from procurepilot_api.db import connect

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is not set; needs a Postgres with the migrations applied",
)

_SCRIPT = Path(__file__).parents[2] / "scripts" / "check_privileges.py"
run = runpy.run_path(_SCRIPT)["run"]


def test_migrated_database_passes_every_check() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        failures, _warnings = run(conn, None)
    assert failures == []


def test_an_ungranted_client_privilege_is_reported() -> None:
    """The grant is made inside a transaction that is rolled back, so nothing persists."""
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute("grant truncate, update on push_notification to authenticated")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert "authenticated holds TRUNCATE on push_notification" in failures


def test_a_table_without_forced_rls_open_to_clients_is_reported() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute("create table public.zz_privilege_check_probe (id int)")
            conn.execute("grant select on public.zz_privilege_check_probe to authenticated")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert (
        "zz_privilege_check_probe is accessible to a client role without ENABLE + FORCE "
        "row-level security"
    ) in failures


def test_a_privilege_granted_to_public_is_reported() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute("grant select, truncate on push_notification to public")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert "anon holds SELECT on push_notification" in failures
    assert "authenticated holds TRUNCATE on push_notification" in failures


def test_a_privilege_inherited_through_a_role_is_reported() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute("create role zz_privilege_check_inherited nologin")
            conn.execute("grant trigger on push_notification to zz_privilege_check_inherited")
            conn.execute("grant zz_privilege_check_inherited to authenticated")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert "authenticated holds TRIGGER on push_notification" in failures


def test_a_table_open_to_clients_through_public_without_forced_rls_is_reported() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute("create table public.zz_privilege_check_probe (id int)")
            conn.execute("revoke all on public.zz_privilege_check_probe from anon, authenticated")
            conn.execute("grant select on public.zz_privilege_check_probe to public")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert (
        "zz_privilege_check_probe is accessible to a client role without ENABLE + FORCE "
        "row-level security"
    ) in failures


@pytest.mark.parametrize("privilege", ["UPDATE", "DELETE"])
def test_a_mutable_grant_on_audit_event_is_reported(privilege: str) -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute(f"grant {privilege.lower()} on audit_event to authenticated")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert f"authenticated holds {privilege} on audit_event, which is append-only" in failures


@pytest.mark.parametrize(
    "column", ["forwarding_address", "tenant_id", "created_by", "daily_count", "daily_count_date"]
)
def test_a_client_update_grant_on_a_server_managed_email_config_column_is_reported(
    column: str,
) -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute(f"grant update ({column}) on tenant_email_config to authenticated")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert f"authenticated can UPDATE tenant_email_config.{column}" in failures


def test_a_client_insert_grant_on_email_config_is_reported() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute("grant insert (enabled) on tenant_email_config to authenticated")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert "authenticated can INSERT into tenant_email_config" in failures


def test_a_client_role_made_a_member_of_the_apis_email_config_role_is_reported() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute("grant ingestion_app to anon")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert "anon is a member of ingestion_app, the API's own role" in failures
    # Membership alone hands over the insert grant, so that is reported too.
    assert "anon can INSERT into tenant_email_config" in failures


def test_a_stored_address_that_is_not_the_workspaces_own_is_a_warning() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            with conn.cursor() as cur:
                workspace = make_workspace(cur, "privcheck")
                cur.execute(
                    "update tenant_email_config set forwarding_address = 'elsewhere-' || "
                    "forwarding_address where tenant_id = %s",
                    (workspace.tenant_id,),
                )
            _failures, warnings = run(conn, None)
        finally:
            conn.rollback()
    assert any(
        "tenant_email_config row(s) hold an address whose local part is not" in line
        for line in warnings
    )


def test_a_stored_address_under_another_workspaces_slug_is_reported() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            with conn.cursor() as cur:
                holder = make_workspace(cur, "privcheck-holder")
                other = make_workspace(cur, "privcheck-other")
                cur.execute(
                    "delete from tenant_email_config where tenant_id = %s", (other.tenant_id,)
                )
                cur.execute(
                    "update tenant_email_config set forwarding_address = "
                    "(select upper(slug) from tenant where id = %s) || '@ingest.procurepilot.test' "
                    "where tenant_id = %s",
                    (other.tenant_id, holder.tenant_id),
                )
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert (
        f"tenant_email_config for workspace {holder.tenant_id} holds an address under another "
        "workspace's slug"
    ) in failures


@pytest.mark.parametrize("column", ["tenant_id", "email", "role", "invited_by", "created_at"])
def test_a_client_update_grant_on_a_fixed_invitation_column_is_reported(column: str) -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute(f"grant update ({column}) on member_invitation to authenticated")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert f"authenticated can UPDATE member_invitation.{column}" in failures


def test_a_client_delete_grant_on_invitations_is_reported() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute("grant delete on member_invitation to authenticated")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert "authenticated can DELETE member_invitation" in failures


def test_an_anon_insert_grant_on_invitations_is_reported() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute("grant insert (email) on member_invitation to anon")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert "anon can INSERT into member_invitation" in failures


@pytest.mark.parametrize(
    "table",
    [
        "supplier_confirmation",
        "supplier_confirmation_line",
        "delivery_receipt",
        "delivery_receipt_line",
    ],
)
def test_a_client_insert_grant_on_order_evidence_is_reported(table: str) -> None:
    """Confirmations and receipts are written only by the API, as ledger_app (PPS-265)."""
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute(f"grant insert on {table} to authenticated")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert f"authenticated can INSERT {table}; only ledger_app writes it" in failures


def test_a_policy_that_authorizes_with_the_token_role_is_reported() -> None:
    """Only worker policies (`current_member_role() IS NULL`) may read the token role (PPS-260)."""
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute(
                "create policy token_role_probe on webhook_subscription for select "
                "to authenticated using (current_member_role() = 'owner')"
            )
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert (
        "policy token_role_probe on webhook_subscription authorizes with the token's member_role"
        in failures
    )


def test_a_policy_that_only_needs_the_token_role_to_be_present_is_reported() -> None:
    """The worker form is exempt only on the worker policies themselves, not in any shape."""
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute(
                "create policy token_role_present_probe on webhook_subscription for select "
                "to authenticated using (not (current_member_role() is null))"
            )
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert (
        "policy token_role_present_probe on webhook_subscription authorizes with the token's "
        "member_role" in failures
    )


def test_a_client_insert_grant_on_audit_event_is_reported() -> None:
    """audit_event is written only through record_audit_event, which binds the actor (PPS-259)."""
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute("grant insert on audit_event to authenticated")
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert (
        "authenticated holds INSERT on audit_event, which is written only through "
        "record_audit_event" in failures
    )


def test_a_client_column_insert_grant_on_audit_event_is_reported() -> None:
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute(
                "grant insert (tenant_id, action, outcome, actor_membership_id) on audit_event "
                "to authenticated"
            )
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert (
        "authenticated holds INSERT on audit_event, which is written only through "
        "record_audit_event" in failures
    )


def test_a_policy_that_calls_the_tenant_check_per_row_is_reported() -> None:
    """current_tenant_id() looks the membership up, so policies call it once per statement."""
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute(
                "create policy per_row_tenant_probe on webhook_subscription for select "
                "to authenticated using (tenant_id = current_tenant_id())"
            )
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert (
        "policy per_row_tenant_probe on webhook_subscription calls current_tenant_id() without "
        "(select ...)" in failures
    )


def test_a_policy_that_reads_the_raw_tenant_claim_is_reported() -> None:
    """claimed_tenant_id() ignores removal; no policy may read it (PPS-278)."""
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute(
                "create policy raw_claim_probe on webhook_subscription for select "
                "to authenticated using (tenant_id = (select claimed_tenant_id()))"
            )
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert "policy raw_claim_probe on webhook_subscription reads claimed_tenant_id()" in failures


@pytest.mark.parametrize(
    ("grant", "failure"),
    [
        (
            "grant execute on function record_rfq_delivery_event(uuid, text, text, timestamptz,"
            " text, text) to authenticated",
            "authenticated can EXECUTE record_rfq_delivery_event; only the API's webhook calls it",
        ),
        (
            "grant insert on rfq_recipient_delivery_event to anon",
            "anon can INSERT rfq_recipient_delivery_event; "
            "only record_rfq_delivery_event writes it",
        ),
        (
            "grant update (reason) on rfq_recipient_delivery_event to authenticated",
            "authenticated can UPDATE rfq_recipient_delivery_event; "
            "only record_rfq_delivery_event writes it",
        ),
    ],
)
def test_a_client_right_to_write_delivery_events_is_reported(grant: str, failure: str) -> None:
    """RFQ delivery events come only from the mail provider's signed webhook (PPS-242)."""
    with connect(TEST_DATABASE_URL) as conn:
        try:
            conn.execute(grant)
            failures, _warnings = run(conn, None)
        finally:
            conn.rollback()
    assert failure in failures
