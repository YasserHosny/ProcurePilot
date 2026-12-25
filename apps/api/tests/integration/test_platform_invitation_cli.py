"""Platform-invitation CLI against a real database (PPS-310). UNRUN without TEST_DATABASE_URL.

Create stores only the token's hash and audits without it; a second create for the same email is
refused unless --replace; revoke is quiet when there is nothing pending.
"""

from __future__ import annotations

import os
import re
from uuid import uuid4

import psycopg
import pytest

from procurepilot_api.modules.tenants.invitations import hash_platform_invitation_token
from procurepilot_api.workers.platform_invitation_cli import main

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is not set; needs a Postgres with the migrations applied",
)


def _email() -> str:
    return f"pinv-{uuid4().hex[:12]}@example.test"


def _rows(email: str) -> list[tuple]:
    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        return conn.execute(
            "select status::text, token_hash, expires_at > now(), spent_at "
            "from platform_invitation where lower(email) = %s order by created_at, id",
            (email,),
        ).fetchall()


def _audit(action: str, email: str) -> list[dict]:
    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        rows = conn.execute(
            "select tenant_id, actor_email, target from audit_event "
            "where action = %s and target ->> 'invitation_email' = %s order by id",
            (action, email),
        ).fetchall()
    return [{"tenant_id": r[0], "actor": r[1], "target": r[2]} for r in rows]


def _token(out: str) -> str:
    match = re.search(r"^token:\s+(\S+)$", out, flags=re.MULTILINE)
    assert match, out
    return match.group(1)


def test_create_stores_the_hash_prints_the_link_once_and_audits_without_the_token(
    capsys: pytest.CaptureFixture[str],
) -> None:
    email = _email()

    code = main(
        [
            "create",
            email.upper(),
            "--days",
            "3",
            "--created-by",
            "tests",
            "--base-url",
            "https://app.example.test/",
        ]
    )

    out = capsys.readouterr().out
    assert code == 0
    assert f"invited: {email}" in out
    token = _token(out)
    assert f"https://app.example.test/onboarding/signup?token={token}" in out

    rows = _rows(email)
    assert len(rows) == 1
    status, token_hash, usable, spent_at = rows[0]
    assert (status, usable, spent_at) == ("pending", True, None)
    assert token_hash == hash_platform_invitation_token(token)
    assert token not in token_hash

    events = _audit("platform_invitation.created", email)
    assert len(events) == 1
    assert events[0]["actor"] == "tests"
    assert events[0]["tenant_id"] is None
    assert token not in str(events[0]["target"])


def test_a_second_create_is_refused_unless_replace(capsys: pytest.CaptureFixture[str]) -> None:
    email = _email()
    assert main(["create", email, "--created-by", "tests"]) == 0
    first = _token(capsys.readouterr().out)

    assert main(["create", email, "--created-by", "tests"]) == 1
    assert "already has a pending invitation" in capsys.readouterr().err
    assert [row[0] for row in _rows(email)] == ["pending"]

    assert main(["create", email, "--replace", "--created-by", "tests"]) == 0
    second = _token(capsys.readouterr().out)

    assert second != first
    rows = _rows(email)
    assert [row[0] for row in rows] == ["revoked", "pending"]
    assert rows[0][1] == hash_platform_invitation_token(first)
    assert rows[1][1] == hash_platform_invitation_token(second)
    assert len(_audit("platform_invitation.revoked", email)) == 1
    assert len(_audit("platform_invitation.created", email)) == 2


def test_revoke_is_audited_and_quiet_the_second_time(capsys: pytest.CaptureFixture[str]) -> None:
    email = _email()
    assert main(["create", email, "--created-by", "tests"]) == 0
    capsys.readouterr()

    assert main(["revoke", email, "--revoked-by", "tests"]) == 0
    assert f"revoked: {email}" in capsys.readouterr().out
    assert [row[0] for row in _rows(email)] == ["revoked"]

    assert main(["revoke", email, "--revoked-by", "tests"]) == 0
    assert "nothing to do" in capsys.readouterr().out
    assert len(_audit("platform_invitation.revoked", email)) == 1


def test_list_shows_usable_invitations_and_never_a_token(
    capsys: pytest.CaptureFixture[str],
) -> None:
    kept, gone = _email(), _email()
    assert main(["create", kept, "--created-by", "tests"]) == 0
    kept_token = _token(capsys.readouterr().out)
    assert main(["create", gone, "--created-by", "tests"]) == 0
    assert main(["revoke", gone, "--revoked-by", "tests"]) == 0
    capsys.readouterr()

    assert main(["list"]) == 0
    usable = capsys.readouterr().out
    assert f"{kept}\tpending" in usable
    assert gone not in usable

    assert main(["list", "--all"]) == 0
    everything = capsys.readouterr().out
    assert f"{gone}\trevoked" in everything
    assert kept_token not in everything
    assert hash_platform_invitation_token(kept_token) not in everything


def test_an_invalid_email_is_refused_before_touching_the_database(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["create", "not-an-email"]) == 1
    assert "not a valid email address" in capsys.readouterr().err
