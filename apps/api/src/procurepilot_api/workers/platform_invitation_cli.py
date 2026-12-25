"""Create, list and revoke platform invitations: how a new business is let in (FR-033, PPS-310).

    python -m procurepilot_api.workers.platform_invitation_cli create owner@example.com [--days 7]
    python -m procurepilot_api.workers.platform_invitation_cli list [--all]
    python -m procurepilot_api.workers.platform_invitation_cli revoke owner@example.com

Sign-up is invitation-gated and there is no invitation UI: before this command the only way to
mint one was `pnpm db:seed` (local only) or SQL by hand. It connects over DATABASE_URL, the trusted
server-side connection the workers use, because `platform_invitation` has no client grants.

`create` prints the token and a ready sign-up link ONCE. Only the token's SHA-256 is stored, so
neither this command nor a database read can show it again: if the link is lost, create a new
invitation with `--replace`. An invitation is bound to its email (sign-up refuses another), is
spent by the first sign-up and expires after `--days` (default PLATFORM_INVITATION_TTL_DAYS).

Every change is audited in the same transaction (`platform_invitation.created`,
`platform_invitation.revoked`); the token is never written to the audit trail or to logs.
Revoking an email with no pending invitation is a quiet no-op, so the command is safe to repeat.
"""

from __future__ import annotations

import argparse
import getpass
import secrets
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from procurepilot_api import db
from procurepilot_api.config import get_settings
from procurepilot_api.modules.tenants.invitations import hash_platform_invitation_token
from procurepilot_api.shared.logging import get_trace_id
from procurepilot_api.workers.platform_operator_cli import normalise_email

SIGNUP_PATH = "/onboarding/signup"
MAX_TTL_DAYS = 90


class InvitationCliError(Exception):
    """A refusal the operator running the CLI should read, not a stack trace."""


def _ttl_days(raw: str) -> int:
    try:
        days = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a whole number of days: {raw!r}") from exc
    if not 1 <= days <= MAX_TTL_DAYS:
        raise argparse.ArgumentTypeError(f"--days must be between 1 and {MAX_TTL_DAYS}")
    return days


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="platform_invitation_cli",
        description="Create, list and revoke ProcurePilot platform invitations.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create", help="invite a business owner to sign up")
    create.add_argument("email")
    create.add_argument(
        "--days",
        type=_ttl_days,
        default=None,
        help="days until the invitation expires (default: PLATFORM_INVITATION_TTL_DAYS)",
    )
    create.add_argument(
        "--replace",
        action="store_true",
        help="revoke this email's pending invitation and create a new one",
    )
    create.add_argument(
        "--base-url",
        default=None,
        help="web app address for the sign-up link (default: WEB_PUBLIC_URL)",
    )
    create.add_argument(
        "--created-by",
        default=None,
        help="who is inviting (default: the OS user running the command)",
    )

    revoke = sub.add_parser("revoke", help="revoke an email's pending invitation (idempotent)")
    revoke.add_argument("email")
    revoke.add_argument("--revoked-by", default=None)

    listing = sub.add_parser("list", help="show invitations that can still be used")
    listing.add_argument("--all", action="store_true", help="include spent, revoked and expired")
    return parser


def new_token() -> str:
    """43 URL-safe characters: sign-up requires at least 32, and it needs no escaping in a link."""
    return secrets.token_urlsafe(32)


def signup_link(base_url: str | None, token: str) -> str | None:
    """The address to send the owner. None when the web address is not configured."""
    if not base_url or not base_url.strip():
        return None
    return f"{base_url.strip().rstrip('/')}{SIGNUP_PATH}?{urlencode({'token': token})}"


def effective_status(status: str, expires_at: datetime, *, now: datetime) -> str:
    """`pending` rows are never flipped to `expired` by a job: derive it, as sign-up does."""
    if status == "pending" and expires_at <= now:
        return "expired"
    return status


def _audit(
    conn: psycopg.Connection[Any],
    *,
    action: str,
    actor: str | None,
    target: dict[str, object],
) -> None:
    """Append an audit event on the SAME connection, so it commits or rolls back with the change."""
    conn.execute(
        "select record_audit_event(%s, 'success'::audit_outcome, null, null, %s, %s::jsonb, %s)",
        (action, actor, Jsonb(target), get_trace_id()),
    )


def _revoke_pending(
    cur: psycopg.Cursor[dict[str, Any]], *, email: str, only_usable: bool
) -> list[dict[str, Any]]:
    usable = "and expires_at > now() " if only_usable else ""
    cur.execute(
        "update platform_invitation set status = 'revoked' "  # noqa: S608
        f"where lower(email) = %s and status = 'pending' {usable}"
        "returning id, expires_at",
        (email,),
    )
    return list(cur.fetchall())


def create_invitation(
    conn: psycopg.Connection[Any],
    *,
    email: str,
    ttl_days: int,
    created_by: str,
    replace: bool = False,
) -> tuple[dict[str, Any], str]:
    """Insert a pending invitation and return (row, token). The token exists only in the return."""
    token = new_token()
    expires_at = datetime.now(UTC) + timedelta(days=ttl_days)
    with conn.cursor(row_factory=dict_row) as cur:
        # One invitation in flight per email, so two people cannot each hold a working link.
        cur.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"pinv:{email}",))
        cur.execute(
            "select id, expires_at from platform_invitation "
            "where lower(email) = %s and status = 'pending' and expires_at > now()",
            (email,),
        )
        pending = cur.fetchall()
        if pending and not replace:
            raise InvitationCliError(
                f"{email} already has a pending invitation (expires "
                f"{pending[0]['expires_at']:%Y-%m-%d}); its link cannot be shown again. "
                "Use --replace to revoke it and create a new one"
            )
        replaced = _revoke_pending(cur, email=email, only_usable=True) if pending else []
        cur.execute(
            "insert into platform_invitation (email, token_hash, expires_at) "
            "values (%s, %s, %s) returning id, email, expires_at, created_at",
            (email, hash_platform_invitation_token(token), expires_at),
        )
        row = cur.fetchone()
    assert row is not None
    for old in replaced:
        _audit(
            conn,
            action="platform_invitation.revoked",
            actor=created_by,
            target={
                "invitation_id": str(old["id"]),
                "invitation_email": email,
                "replaced_by": str(row["id"]),
            },
        )
    _audit(
        conn,
        action="platform_invitation.created",
        actor=created_by,
        target={
            "invitation_id": str(row["id"]),
            "invitation_email": email,
            "expires_at": row["expires_at"].isoformat(),
        },
    )
    return dict(row), token


def revoke_invitation(conn: psycopg.Connection[Any], *, email: str, revoked_by: str) -> int:
    """Revoke every pending invitation for this email. Returns how many there were."""
    with conn.cursor(row_factory=dict_row) as cur:
        revoked = _revoke_pending(cur, email=email, only_usable=False)
    for row in revoked:
        _audit(
            conn,
            action="platform_invitation.revoked",
            actor=revoked_by,
            target={"invitation_id": str(row["id"]), "invitation_email": email},
        )
    return len(revoked)


def list_invitations(conn: psycopg.Connection[Any], *, include_all: bool) -> list[dict[str, Any]]:
    """Never selects token_hash: nothing this command prints can be turned into a link."""
    where = "" if include_all else "where status = 'pending' and expires_at > now()"
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "select email, status::text as status, expires_at, created_at, spent_at "  # noqa: S608
            f"from platform_invitation {where} order by created_at, email"
        )
        return list(cur.fetchall())


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        # Refuse a bad address before opening a connection.
        email = normalise_email(args.email) if args.command != "list" else ""
        settings = get_settings()
        with db.connect(settings.database_url.get_secret_value()) as conn:
            if args.command == "create":
                row, token = create_invitation(
                    conn,
                    email=email,
                    ttl_days=args.days or settings.platform_invitation_ttl_days,
                    created_by=args.created_by or getpass.getuser(),
                    replace=args.replace,
                )
                link = signup_link(args.base_url or settings.web_public_url, token)
                print(f"invited: {row['email']} (expires {row['expires_at']:%Y-%m-%d %H:%M} UTC)")
                print(f"token:   {token}")
                if link:
                    print(f"link:    {link}")
                else:
                    print(
                        f"link:    <web address>{SIGNUP_PATH}?token={token}  "
                        "(set WEB_PUBLIC_URL or pass --base-url for a full link)"
                    )
                print("Shown once. Send the link to this person only; it lets them sign up.")
            elif args.command == "revoke":
                count = revoke_invitation(
                    conn, email=email, revoked_by=args.revoked_by or getpass.getuser()
                )
                if count:
                    print(f"revoked: {email}")
                else:
                    print(f"nothing to do: {email} has no pending invitation")
            else:
                now = datetime.now(UTC)
                for row in list_invitations(conn, include_all=args.all):
                    state = effective_status(row["status"], row["expires_at"], now=now)
                    print(
                        f"{row['email']}\t{state}\texpires {row['expires_at']:%Y-%m-%d}"
                        f"\tcreated {row['created_at']:%Y-%m-%d}"
                    )
    except (InvitationCliError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
