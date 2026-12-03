from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest

psycopg = pytest.importorskip("psycopg")
sql = psycopg.sql

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


@dataclass(frozen=True)
class Workspace:
    tenant_id: UUID
    user_id: UUID
    membership_id: UUID
    role: str
    label: str

    def claims(self) -> str:
        return (
            f'{{"sub":"{self.user_id}","tenant_id":"{self.tenant_id}",'
            f'"role":"authenticated","member_role":"{self.role}"}}'
        )


def connection() -> Iterator[psycopg.Connection]:
    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        yield conn
        conn.rollback()


def make_workspace(cur: psycopg.Cursor, label: str, *, role: str = "owner") -> Workspace:
    tenant_id, user_id, membership_id, invitation_id = uuid4(), uuid4(), uuid4(), uuid4()
    email = f"{label}-{role}-{user_id.hex[:10]}@example.test"
    # Through the transaction-mode pooler this connection may land on a server backend that an
    # earlier session-level `set role` left as `authenticated`; fixtures must run as the owner.
    cur.execute("reset role")
    cur.execute(
        "insert into supported_region (code,label_en,label_ar) values ('GB','UK','ب') "
        "on conflict do nothing"
    )
    cur.execute(
        "insert into supported_currency (code,label_en,label_ar) values ('GBP','Pound','ج') "
        "on conflict do nothing"
    )
    cur.execute(
        "insert into supported_currency (code,label_en,label_ar) values ('USD','Dollar','د') "
        "on conflict do nothing"
    )
    cur.execute(
        "insert into supported_tax_model (code,label_en,label_ar,region_code) "
        "values ('uk_vat','UK VAT','ض','GB') on conflict do nothing"
    )
    cur.execute(
        "insert into auth.users (id,email) values (%s,%s)",
        (user_id, email),
    )
    cur.execute(
        "insert into platform_invitation (id,email,token_hash,expires_at) "
        "values (%s,%s,%s, now() + interval '7 days')",
        (invitation_id, email, f"hash-{invitation_id}"),
    )
    cur.execute(
        "insert into tenant (id,name,slug,region,currency,tax_model,platform_invitation_id) "
        "values (%s,%s,%s,'GB','GBP','uk_vat',%s)",
        (
            tenant_id,
            f"{label} Ltd",
            # tenant.slug's own check constraint requires lowercase — the display name above
            # keeps the caller's original casing, but the slug must not, regardless of what
            # casing a caller passes (e.g. test_forecasting_isolation.py's "IsoForecastA").
            f"{label.lower()}-{tenant_id.hex[:8]}",
            invitation_id,
        ),
    )
    cur.execute(
        "insert into membership (id,tenant_id,user_id,email,role,is_active_workspace) "
        "values (%s,%s,%s,%s,%s,true)",
        (membership_id, tenant_id, user_id, f"{label}-{role}@example.test", role),
    )
    return Workspace(tenant_id, user_id, membership_id, role, label)


def act_as(cur: psycopg.Cursor, workspace: Workspace) -> None:
    cur.execute("set local role authenticated")
    cur.execute("select set_config('request.jwt.claims', %s, true)", (workspace.claims(),))


def act_as_ledger_app(cur: psycopg.Cursor, workspace: Workspace) -> None:
    """As `act_as`, in the API's own role: only it writes orders and savings (PPS-252)."""
    cur.execute("set local role ledger_app")
    cur.execute("select set_config('request.jwt.claims', %s, true)", (workspace.claims(),))


def execute_as_table_owner(cur: psycopg.Cursor, workspace: Workspace, *args: object) -> None:
    """Shape a guarded table's rows in a fixture, then act as `workspace` again.

    Some tables carry guard triggers that only restrict client roles (`authenticated`, `anon`);
    a fixture that needs a state no client session may write (a decided step, a back-dated
    row) writes it as the table owner.
    """
    cur.execute("reset role")
    cur.execute(*args)
    act_as(cur, workspace)


def reset_role(cur: psycopg.Cursor) -> None:
    cur.execute("reset role")
    cur.execute("select set_config('request.jwt.claims', '{}', true)")


def delete_tenant_scoped_rows(cur: psycopg.Cursor, tenant_id: UUID) -> None:
    cur.execute(
        """
        select c.table_name
        from information_schema.columns c
        join information_schema.tables t
          on t.table_schema = c.table_schema and t.table_name = c.table_name
        where c.table_schema = 'public'
          and c.column_name = 'tenant_id'
          and t.table_type = 'BASE TABLE'
        order by c.table_name
        """
    )
    tables = [table_name for (table_name,) in cur.fetchall() if table_name != "audit_event"]
    # Plain alphabetical order ignores FK dependencies between tenant-scoped tables (e.g.
    # demand_forecast sorts before reorder_proposal, which references it) — disable trigger/FK
    # enforcement for this teardown-only, test-infrastructure delete, same pattern already used
    # for the owner-retention trigger elsewhere in this test suite.
    cur.execute("set session_replication_role = replica")
    try:
        # Pipeline mode sends all ~90 deletes in one network round trip instead of one each —
        # against the hosted pooler (~68 ms RTT) that is ~0.3 s per tenant instead of ~6 s.
        with cur.connection.pipeline():
            for table_name in tables:
                cur.execute(
                    sql.SQL("delete from {} where tenant_id = %s").format(
                        sql.Identifier(table_name)
                    ),
                    (tenant_id,),
                )
    finally:
        cur.execute("set session_replication_role = default")


def delete_committed_workspaces(tenant_ids: Sequence[UUID]) -> None:
    """Delete workspaces a test committed, with their members, invitations and products.

    The owner-guard trigger refuses to delete a workspace's last owner, even by cascade, so
    memberships go first with triggers off. The tenant delete then runs with triggers back on:
    replica mode would also skip its FK cascades and orphan the child rows.
    """
    if not tenant_ids:
        return
    ids = list(tenant_ids)
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            cur.execute("reset role")
            cur.execute("select user_id from membership where tenant_id = any(%s)", (ids,))
            user_ids = [user_id for (user_id,) in cur.fetchall()]
            cur.execute("select platform_invitation_id from tenant where id = any(%s)", (ids,))
            invitation_ids = [invitation_id for (invitation_id,) in cur.fetchall()]
            cur.execute(
                "select canonical_product_id from workspace_product where tenant_id = any(%s)",
                (ids,),
            )
            canonical_ids = [canonical_id for (canonical_id,) in cur.fetchall()]

            cur.execute("set local session_replication_role = replica")
            cur.execute("delete from membership where tenant_id = any(%s)", (ids,))
            cur.execute("set local session_replication_role = default")
            cur.execute("delete from tenant where id = any(%s)", (ids,))
            cur.execute("delete from platform_invitation where id = any(%s)", (invitation_ids,))
            cur.execute(
                "delete from auth.users u where u.id = any(%s) "
                "and not exists (select 1 from membership m where m.user_id = u.id)",
                (user_ids,),
            )
            cur.execute(
                "delete from canonical_product c where c.id = any(%s) "
                "and not exists (select 1 from workspace_product p "
                "where p.canonical_product_id = c.id)",
                (canonical_ids,),
            )
        conn.commit()


def make_canonical_product(cur: psycopg.Cursor, name: str, *, gtin: str | None = None) -> UUID:
    product_id = uuid4()
    cur.execute("select current_role, current_setting('request.jwt.claims', true)")
    role_row = cur.fetchone()
    current_role = role_row[0] if role_row is not None else None
    claims = role_row[1] if role_row is not None else None
    cur.execute("reset role")
    try:
        cur.execute(
            "insert into canonical_product (id,name,gtin,base_unit) values (%s,%s,%s,'litre')",
            (product_id, name, gtin),
        )
    finally:
        if current_role == "authenticated":
            cur.execute("set local role authenticated")
            cur.execute("select set_config('request.jwt.claims', %s, true)", (claims or "{}",))
    return product_id


def make_workspace_product(
    cur: psycopg.Cursor,
    workspace: Workspace,
    *,
    name: str,
    canonical_product_id: UUID | None = None,
    supplier_id: UUID | None = None,
) -> UUID:
    product_id = uuid4()
    canonical_id = canonical_product_id or make_canonical_product(cur, f"{name} canonical")
    act_as(cur, workspace)
    cur.execute(
        "insert into workspace_product "
        "(id,tenant_id,canonical_product_id,tenant_name,preferred_supplier_id) "
        "values (%s,%s,%s,%s,%s)",
        (product_id, workspace.tenant_id, canonical_id, name, supplier_id),
    )
    cur.execute(
        "insert into pack_definition (tenant_id,workspace_product_id,pack_count,unit_size) "
        "values (%s,%s,6,5)",
        (workspace.tenant_id, product_id),
    )
    return product_id
