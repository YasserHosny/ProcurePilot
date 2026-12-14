"""Move a workspace to another plan, as an operator (PPS-291).

Operator tool: pilot workspaces go on the free `growth` plan (1,000 catalogue products) while
self-serve sign-ups stay on `starter` (100). It changes the workspace's `billing_account` and
records a `billing.plan_changed` audit event naming the operator, in one transaction.

Only a `stub`-provider billing account is changed here: a workspace with a real payment
provider subscription must change plan through that provider, or the two would disagree.

The repo-root ``.env`` is loaded automatically (exported variables win); pass ``--env-file``
to specify an alternative file.

Run from the repo root with ``DATABASE_URL`` configured in ``.env`` or exported:

    pnpm db:set-workspace-plan --tenant-id <uuid> --plan growth --operator-email you@example.com
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

DEFAULT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


def load_env_file(path: Path) -> bool:
    """Load KEY=VALUE pairs from a dotenv file into os.environ without overriding.

    Returns False if the file does not exist.
    """
    path = Path(path)
    if not path.is_file():
        return False
    return load_dotenv(dotenv_path=path, override=False)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tenant-id", required=True, help="The workspace to move.")
    parser.add_argument("--plan", required=True, help="The plan code, e.g. growth.")
    parser.add_argument(
        "--operator-email", required=True, help="Who is making the change (audit trail)."
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_FILE,
        help="Path to .env file to load (defaults to repo-root .env).",
    )
    parser.add_argument("--json", action="store_true", help="Machine-readable output.")
    args = parser.parse_args(argv)
    args.plan = args.plan.strip()
    args.operator_email = args.operator_email.strip()
    if "@" not in args.operator_email:
        parser.error("--operator-email must be an email address")
    return args


def run(args: argparse.Namespace, dsn: str) -> dict[str, Any]:
    # Simple protocol: Supabase's transaction pooler can hand back stale prepared statements.
    with (
        psycopg.connect(dsn, row_factory=dict_row, prepare_threshold=None) as conn,
        conn.cursor() as cur,
    ):
        cur.execute("select id, name from tenant where id = %s::uuid", (args.tenant_id,))
        tenant = cur.fetchone()
        if tenant is None:
            raise SystemExit(f"No workspace with id {args.tenant_id}.")

        cur.execute("select code from plan where status = 'active' order by code")
        plans = [row["code"] for row in cur.fetchall()]
        if args.plan not in plans:
            raise SystemExit(f"Unknown or inactive plan {args.plan!r}; choose one of: {plans}.")

        cur.execute(
            "select plan_code, provider from billing_account where tenant_id = %s for update",
            (tenant["id"],),
        )
        account = cur.fetchone()
        if account is None:
            raise SystemExit(f"{tenant['name']} has no billing account.")
        if account["provider"] != "stub":
            raise SystemExit(
                f"{tenant['name']} is billed through {account['provider']!r}; "
                "change its plan with that provider instead."
            )

        result: dict[str, Any] = {
            "tenant_id": str(tenant["id"]),
            "tenant_name": tenant["name"],
            "from_plan": account["plan_code"],
            "to_plan": args.plan,
        }
        if account["plan_code"] == args.plan:
            return {**result, "status": "unchanged"}

        cur.execute(
            """
            update billing_account
               set plan_code = %s,
                   provider_subscription_id = %s,
                   assigned_at = now(),
                   updated_at = now()
             where tenant_id = %s
            """,
            (args.plan, f"stub_subscription:{tenant['id']}:{args.plan}", tenant["id"]),
        )
        cur.execute(
            """
            insert into audit_event
              (tenant_id, actor_membership_id, actor_email, action, target, outcome)
            values (%s, null, %s, 'billing.plan_changed', %s::jsonb, 'success')
            """,
            (
                tenant["id"],
                args.operator_email,
                json.dumps(
                    {
                        "from_plan": account["plan_code"],
                        "to_plan": args.plan,
                        "via": "operator_cli",
                    }
                ),
            ),
        )
        conn.commit()

    return {**result, "status": "changed"}


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    load_env_file(args.env_file)
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        print(
            "DATABASE_URL is not set. The repo-root .env is loaded automatically "
            "(exported variables win). Copy .env.example to .env or pass --env-file.",
            file=sys.stderr,
        )
        return 1

    result = run(args, dsn)
    if args.json:
        print(json.dumps(result))
    elif result["status"] == "unchanged":
        print(f"{result['tenant_name']} is already on {result['to_plan']}. Nothing to do.")
    else:
        print(
            f"Moved {result['tenant_name']} ({result['tenant_id']}) "
            f"from {result['from_plan']} to {result['to_plan']}."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
