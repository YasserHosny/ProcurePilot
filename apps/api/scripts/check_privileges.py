"""Check a migrated database's client-role privileges against what the migrations intend.

Read-only. ``pnpm db:migrate`` runs it after ``supabase migration up``; run it on its own with
``pnpm db:check-privileges``. It exits non-zero if any check fails.

Why it exists: deploys never run migrations, and Supabase projects' default privileges can grant
ALL to anon and authenticated on new tables (see
``supabase/migrations/20261018000005_public_table_least_privilege.sql``). CI's isolation suite runs
against a stand-in database with neither problem, so a hosted database can fall behind or drift
while CI stays green. The checks mirror the schema-wide privilege tests in
``tests/integration/test_tenant_isolation.py``, without creating test tenants:

1. every migration file in ``supabase/migrations`` is recorded as applied;
2. anon can only SELECT the shared reference tables;
3. no table grants TRUNCATE, REFERENCES, TRIGGER or MAINTAIN to anon or authenticated;
4. no client role can SELECT or UPDATE integration access/refresh tokens;
5. the default privileges of role postgres grant nothing to anon or authenticated;
6. every other table a client role can access has row-level security enabled and forced;
7. no client role can UPDATE, DELETE or TRUNCATE audit_event (it is append-only), nor INSERT
   into it: it is written only through record_audit_event, which binds the actor to the caller
   (PPS-259);
8. no client role can INSERT into tenant_email_config or UPDATE its server-managed columns (the
   workspace's inbound address, its tenant and creator, and the daily counter), and none is a
   member of ingestion_app, the role the API inserts that row as;
9. no stored inbound address sits under another workspace's slug. (An address that is merely not
   the one the API would mint is a warning.)
10. no client role can change an invitation's tenant, address, role or issuer, or delete one, and
    anon cannot write invitations at all (migration 20261203150000);
11. no client role can INSERT, UPDATE or DELETE the ledger tables (purchase_order,
    purchase_order_line, purchase_record, saving_record, saving_reversal) or the order evidence
    (supplier_confirmation, delivery_receipt and their lines), and none is a member of ledger_app,
    the role the API writes them as (PPS-252, PPS-265);
12. no policy authorizes with the token's member_role claim (`current_member_role()`): only worker
    policies may read it, as `current_member_role() IS NULL`; authorization uses the live
    `current_membership_role()` (PPS-260);
13. every policy calls `current_tenant_id()` as `(select current_tenant_id())`, once per statement
    (it looks the caller's membership up), and none reads `claimed_tenant_id()`, the raw claim that
    ignores removal (PPS-278);
14. no client role can EXECUTE record_rfq_delivery_event or write rfq_recipient_delivery_event:
    RFQ delivery events come only from the mail provider's signed webhook (PPS-242).

Checks 2, 3, 6 and 7 use effective privileges (``has_table_privilege``), so a right reaching a
client role through PUBLIC or through an inherited role counts the same as a direct grant.

The default privileges of role supabase_admin are reported as a warning only: on hosted the
migrating role cannot change them, and migrations create no tables as supabase_admin.

The repo-root ``.env`` is loaded automatically (exported variables win).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import psycopg
from dotenv import load_dotenv

from procurepilot_api.db import connect

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ENV_FILE = REPO_ROOT / ".env"
MIGRATIONS_DIR = REPO_ROOT / "supabase" / "migrations"

# Shared, non-tenant lookup tables: anon may read them, and they need no forced RLS.
REFERENCE_TABLES = (
    "supported_base_unit",
    "supported_currency",
    "supported_region",
    "supported_tax_model",
)

TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")

# tenant_email_config columns only the server writes (migration 20261203120000).
EMAIL_CONFIG_SERVER_COLUMNS = (
    "id",
    "tenant_id",
    "forwarding_address",
    "daily_count",
    "daily_count_date",
    "created_at",
    "created_by",
)


# member_invitation columns fixed once an invitation is written (migration 20261203150000).
INVITATION_FIXED_COLUMNS = ("id", "tenant_id", "email", "role", "invited_by", "created_at")


def migration_versions(directory: Path) -> set[str]:
    return {path.stem.split("_", maxsplit=1)[0] for path in directory.glob("*.sql")}


def unapplied_migrations(local: Iterable[str], applied: Iterable[str]) -> list[str]:
    return sorted(set(local) - set(applied))


def _rows(cur: psycopg.Cursor[Any], sql: str) -> list[tuple[Any, ...]]:
    cur.execute(sql)
    return [tuple(row) for row in cur.fetchall()]


# The policies a worker session (tenant claim, no member_role) writes through; they test the token
# role for absence only (PPS-260, check 12).
_WORKER_POLICIES = (
    ("accounting_connection", "accounting_connection_worker_update"),
    ("pos_connection", "pos_connection_worker_update"),
    ("purchase_bill_match", "purchase_bill_match_automatic_delete"),
    ("purchase_bill_match", "purchase_bill_match_automatic_insert"),
    ("reconciliation_discrepancy", "reconciliation_discrepancy_worker_insert"),
    ("reconciliation_discrepancy", "reconciliation_discrepancy_worker_update"),
    ("three_way_match", "three_way_match_worker_insert"),
    ("three_way_match", "three_way_match_worker_update"),
)


def run(conn: psycopg.Connection[Any], migrations_dir: Path | None) -> tuple[list[str], list[str]]:
    """Return (failures, warnings) as human-readable lines.

    migrations_dir=None skips check 1, for databases migrated without the Supabase CLI (CI's
    stand-in applies the files with psql and has no supabase_migrations schema).
    """
    failures: list[str] = []
    warnings: list[str] = []
    with conn.cursor() as cur:
        if migrations_dir is not None:
            cur.execute("select to_regclass('supabase_migrations.schema_migrations')")
            row = cur.fetchone()
            if row is None or row[0] is None:
                failures.append("supabase_migrations.schema_migrations does not exist")
            else:
                applied = [
                    r[0]
                    for r in _rows(cur, "select version from supabase_migrations.schema_migrations")
                ]
                for version in unapplied_migrations(migration_versions(migrations_dir), applied):
                    failures.append(f"migration {version} is not applied")

        privileges = list(TABLE_PRIVILEGES)
        cur.execute("select current_setting('server_version_num')::int >= 170000")
        row = cur.fetchone()
        if row is not None and row[0]:
            privileges.append("MAINTAIN")
        effective = _rows(
            cur,
            f"""
            select c.relname, r.role, p.privilege
            from pg_class c
            cross join unnest(array['anon', 'authenticated']) r(role)
            cross join unnest(array[{", ".join(f"'{p}'" for p in privileges)}]) p(privilege)
            where c.relnamespace = 'public'::regnamespace
              and c.relkind in ('r', 'p', 'v', 'm', 'f')
              and has_table_privilege(r.role, c.oid, p.privilege)
            union all
            select c.relname, r.role, p.privilege
            from pg_class c
            cross join unnest(array['anon', 'authenticated']) r(role)
            cross join unnest(array['SELECT', 'UPDATE', 'USAGE']) p(privilege)
            where c.relnamespace = 'public'::regnamespace
              and c.relkind = 'S'
              and has_sequence_privilege(r.role, c.oid, p.privilege)
            order by 1, 2, 3
            """,
        )

        for name, role, privilege in effective:
            if role == "anon" and (name not in REFERENCE_TABLES or privilege != "SELECT"):
                failures.append(f"anon holds {privilege} on {name}")

        for name, role, privilege in effective:
            if privilege in ("TRUNCATE", "REFERENCES", "TRIGGER", "MAINTAIN"):
                failures.append(f"{role} holds {privilege} on {name}")

        for name, role, privilege in effective:
            if name == "audit_event" and privilege in ("UPDATE", "DELETE"):
                failures.append(f"{role} holds {privilege} on audit_event, which is append-only")

        # audit_event is written only through record_audit_event, which binds the actor (PPS-259):
        # no client INSERT on the table or on any of its columns.
        for (role,) in _rows(
            cur,
            """
            select r
            from unnest(array['anon', 'authenticated']) r
            where has_table_privilege(r, 'audit_event', 'INSERT')
               or has_any_column_privilege(r, 'audit_event', 'INSERT')
            order by 1
            """,
        ):
            failures.append(
                f"{role} holds INSERT on audit_event, which is written only through "
                "record_audit_event"
            )

        for table, column, privilege, role, granted in _rows(
            cur,
            """
            select t, col, priv, r, has_column_privilege(r, t, col, priv)
            from unnest(array['accounting_connection', 'pos_connection']) t
            cross join unnest(array['access_token', 'refresh_token']) col
            cross join unnest(array['SELECT', 'UPDATE']) priv
            cross join unnest(array['anon', 'authenticated']) r
            order by 1, 2, 3, 4
            """,
        ):
            if granted:
                failures.append(f"{role} can {privilege} {table}.{column}")

        for column, role, granted in _rows(
            cur,
            f"""
            select col, r, has_column_privilege(r, 'tenant_email_config', col, 'UPDATE')
            from unnest(array[{", ".join(f"'{c}'" for c in EMAIL_CONFIG_SERVER_COLUMNS)}]) col
            cross join unnest(array['anon', 'authenticated']) r
            order by 1, 2
            """,
        ):
            if granted:
                failures.append(f"{role} can UPDATE tenant_email_config.{column}")

        for (role,) in _rows(
            cur,
            """
            select r
            from unnest(array['anon', 'authenticated']) r
            where has_table_privilege(r, 'tenant_email_config', 'INSERT')
               or has_any_column_privilege(r, 'tenant_email_config', 'INSERT')
            order by 1
            """,
        ):
            failures.append(f"{role} can INSERT into tenant_email_config")

        for (role,) in _rows(
            cur,
            """
            select r.rolname
            from pg_roles r
            join pg_roles api on api.rolname = 'ingestion_app'
            where r.rolname in ('anon', 'authenticated', 'service_role', 'authenticator')
              and pg_has_role(r.oid, api.oid, 'MEMBER')
            order by 1
            """,
        ):
            failures.append(f"{role} is a member of ingestion_app, the API's own role")

        for column, role, granted in _rows(
            cur,
            f"""
            select col, r, has_column_privilege(r, 'member_invitation', col, 'UPDATE')
            from unnest(array[{", ".join(f"'{c}'" for c in INVITATION_FIXED_COLUMNS)}]) col
            cross join unnest(array['anon', 'authenticated']) r
            order by 1, 2
            """,
        ):
            if granted:
                failures.append(f"{role} can UPDATE member_invitation.{column}")

        for (role,) in _rows(
            cur,
            """
            select r from unnest(array['anon', 'authenticated']) r
            where has_table_privilege(r, 'member_invitation', 'DELETE')
            order by 1
            """,
        ):
            failures.append(f"{role} can DELETE member_invitation")

        for (role,) in _rows(
            cur,
            """
            select 'anon' where has_table_privilege('anon', 'member_invitation', 'INSERT')
               or has_any_column_privilege('anon', 'member_invitation', 'INSERT')
            """,
        ):
            failures.append(f"{role} can INSERT into member_invitation")

        # The ledger tables and the order evidence are written only by the API, as ledger_app
        # (PPS-252, PPS-265).
        for role, table, privilege in _rows(
            cur,
            """
            select r, t, p
            from unnest(array['anon', 'authenticated']) r,
                 unnest(array['purchase_order', 'purchase_order_line', 'purchase_record',
                              'saving_record', 'saving_reversal', 'supplier_confirmation',
                              'supplier_confirmation_line', 'delivery_receipt',
                              'delivery_receipt_line']) t,
                 unnest(array['INSERT', 'UPDATE', 'DELETE']) p
            where has_table_privilege(r, t, p)
               or (p <> 'DELETE' and has_any_column_privilege(r, t, p))
            order by 1, 2, 3
            """,
        ):
            failures.append(f"{role} can {privilege} {table}; only ledger_app writes it")

        for (role,) in _rows(
            cur,
            """
            select r.rolname
            from pg_roles r
            join pg_roles api on api.rolname = 'ledger_app'
            where r.rolname in ('anon', 'authenticated', 'service_role', 'authenticator')
              and pg_has_role(r.oid, api.oid, 'MEMBER')
            order by 1
            """,
        ):
            failures.append(f"{role} is a member of ledger_app, the API's own role")

        # RFQ delivery events come only from the mail provider's signed webhook, which records them
        # through record_rfq_delivery_event as service_role (PPS-242).
        for (role,) in _rows(
            cur,
            """
            select r
            from unnest(array['anon', 'authenticated']) r
            where exists (
              select 1 from pg_proc f
              where f.proname = 'record_rfq_delivery_event'
                and f.pronamespace = 'public'::regnamespace
                and has_function_privilege(r, f.oid, 'EXECUTE')
            )
            order by 1
            """,
        ):
            failures.append(
                f"{role} can EXECUTE record_rfq_delivery_event; only the API's webhook calls it"
            )
        for role, privilege in _rows(
            cur,
            """
            select r, p
            from unnest(array['anon', 'authenticated']) r,
                 unnest(array['INSERT', 'UPDATE', 'DELETE']) p
            where to_regclass('public.rfq_recipient_delivery_event') is not null
              and (has_table_privilege(r, 'rfq_recipient_delivery_event', p)
                   or (p <> 'DELETE'
                       and has_any_column_privilege(r, 'rfq_recipient_delivery_event', p)))
            order by 1, 2
            """,
        ):
            failures.append(
                f"{role} can {privilege} rfq_recipient_delivery_event; "
                "only record_rfq_delivery_event writes it"
            )

        # Policies authorize with the live membership, never the token's claim (PPS-260). Only the
        # worker policies may read it, and only to test for its absence: a worker session carries
        # no member_role, a member's token always does.
        worker_policies = [f"{table}.{policy}" for table, policy in _WORKER_POLICIES]
        cur.execute(
            """
            select policyname, tablename
            from pg_policies
            where coalesce(qual, '') || coalesce(with_check, '') like '%%current_member_role()%%'
              and not (
                tablename || '.' || policyname = any(%s)
                and regexp_count(coalesce(qual, '') || coalesce(with_check, ''),
                                 'current_member_role\\(\\)')
                  = regexp_count(coalesce(qual, '') || coalesce(with_check, ''),
                                 '\\(current_member_role\\(\\) IS NULL\\)')
              )
            order by 2, 1
            """,
            (worker_policies,),
        )
        for policy, table in cur.fetchall():
            failures.append(f"policy {policy} on {table} authorizes with the token's member_role")

        # current_tenant_id() looks the caller's membership up (PPS-278): a policy calls it once per
        # statement, as (select current_tenant_id()), never per row. claimed_tenant_id() is the raw
        # claim, which ignores removal: never in a policy.
        for policy, table in _rows(
            cur,
            r"""
            select policyname, tablename
            from pg_policies
            where regexp_count(coalesce(qual, '') || coalesce(with_check, ''),
                               'current_tenant_id\(\)')
                > regexp_count(coalesce(qual, '') || coalesce(with_check, ''),
                               '\( SELECT current_tenant_id\(\) AS current_tenant_id\)')
            order by 2, 1
            """,
        ):
            failures.append(
                f"policy {policy} on {table} calls current_tenant_id() without (select ...)"
            )
        for policy, table in _rows(
            cur,
            """
            select policyname, tablename
            from pg_policies
            where coalesce(qual, '') || coalesce(with_check, '') like '%claimed_tenant_id()%'
            order by 2, 1
            """,
        ):
            failures.append(f"policy {policy} on {table} reads claimed_tenant_id()")

        # Stored addresses. One whose local part is another workspace's slug would take that
        # workspace's inbound mail: a failure. Any other address the API would not have minted
        # is only reported, since it cannot reach another workspace.
        for (tenant_id,) in _rows(
            cur,
            """
            select c.tenant_id
            from tenant_email_config c
            join tenant other
              on other.slug = lower(split_part(c.forwarding_address, '@', 1))
             and other.id <> c.tenant_id
            order by 1
            """,
        ):
            failures.append(
                f"tenant_email_config for workspace {tenant_id} holds an address under another "
                "workspace's slug"
            )
        cur.execute(
            """
            select count(*)
            from tenant_email_config c
            join tenant t on t.id = c.tenant_id
            where split_part(c.forwarding_address, '@', 1) <> t.slug
            """
        )
        row = cur.fetchone()
        if row is not None and row[0]:
            warnings.append(
                f"{row[0]} tenant_email_config row(s) hold an address whose local part is not "
                "the workspace's slug; the API never writes one, so review them by hand"
            )

        default_acl = """
            select d.defaclobjtype, a.grantee::regrole::text, a.privilege_type
            from pg_default_acl d
            cross join lateral aclexplode(d.defaclacl) a
            where d.defaclrole = %s::regrole
              and d.defaclnamespace = 'public'::regnamespace
              and d.defaclobjtype in ('r', 'S')
              and a.grantee in ('anon'::regrole, 'authenticated'::regrole)
            order by 1, 2, 3
        """
        kinds = {"r": "tables", "S": "sequences"}
        cur.execute(default_acl, ("postgres",))
        for kind, grantee, privilege in cur.fetchall():
            failures.append(
                f"postgres's default privileges grant {privilege} on new {kinds[kind]} to {grantee}"
            )
        cur.execute("select 1 from pg_roles where rolname = 'supabase_admin'")
        if cur.fetchone():
            cur.execute(default_acl, ("supabase_admin",))
            grants = sorted({f"{grantee} ({kinds[kind]})" for kind, grantee, _ in cur.fetchall()})
            if grants:
                warnings.append(
                    "supabase_admin's default privileges grant rights on new public objects to "
                    + ", ".join(grants)
                    + "; a table created outside migrations (dashboard, SQL editor) needs an "
                    "explicit REVOKE"
                )

        for (name,) in _rows(
            cur,
            """
            select c.relname
            from pg_class c
            where c.relnamespace = 'public'::regnamespace
              and c.relkind in ('r', 'p')
              and not (c.relrowsecurity and c.relforcerowsecurity)
              and exists (
                select 1
                from unnest(array['anon', 'authenticated']) r(role)
                cross join unnest(array['SELECT', 'INSERT', 'UPDATE', 'DELETE']) p(privilege)
                where has_table_privilege(r.role, c.oid, p.privilege)
              )
            order by 1
            """,
        ):
            if name not in REFERENCE_TABLES:
                failures.append(
                    f"{name} is accessible to a client role without ENABLE + FORCE "
                    "row-level security"
                )
    return failures, warnings


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_FILE,
        help="Path to .env file to load (defaults to repo-root .env).",
    )
    parser.add_argument("--migrations-dir", type=Path, default=MIGRATIONS_DIR)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.env_file.is_file():
        load_dotenv(dotenv_path=args.env_file, override=False)
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        print("DATABASE_URL is not set.", file=sys.stderr)
        return 2
    with connect(dsn) as conn:
        conn.read_only = True
        failures, warnings = run(conn, args.migrations_dir)
    for line in warnings:
        print(f"WARNING: {line}")
    for line in failures:
        print(f"FAIL: {line}")
    if failures:
        print(f"Privilege check failed: {len(failures)} problem(s).", file=sys.stderr)
        return 1
    print("Privilege check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
