"""Who records «member.removed» (PPS-278).

A removed member's token reaches nothing in the workspace, so record_audit_event refuses it. When an
owner removes themselves, the API records the removal server-side; any other removal is recorded
with the remover's own token, as before.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from procurepilot_api.deps import CurrentMember
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.members import service as members_module
from procurepilot_api.modules.members.service import MemberService
from procurepilot_api.modules.requests.service import RequestsService
from procurepilot_api.shared.audit import AuditEventCreate


class _MembershipTable:
    def __init__(self, member_id: UUID) -> None:
        self._member_id = member_id

    def update(self, _payload: dict[str, object]) -> _MembershipTable:
        return self

    def eq(self, _column: str, _value: object) -> _MembershipTable:
        return self

    def execute(self) -> SimpleNamespace:
        row = {
            "id": str(self._member_id),
            "email": "member@example.test",
            "role": "owner",
            "status": "removed",
        }
        return SimpleNamespace(data=[row])


class _Client:
    def __init__(self, member_id: UUID) -> None:
        self._member_id = member_id

    def table(self, _name: str) -> _MembershipTable:
        return _MembershipTable(self._member_id)


class _AuditWriter:
    def __init__(self) -> None:
        self.calls: list[tuple[AuditEventCreate, str | None]] = []

    def record(self, event: AuditEventCreate, bearer_token: str | None = None) -> None:
        self.calls.append((event, bearer_token))


def _owner() -> CurrentMember:
    return CurrentMember(
        membership_id=uuid4(),
        tenant_id=uuid4(),
        user_id=uuid4(),
        email="owner@example.test",
        role=MemberRole.owner,
    )


def _remove(
    monkeypatch: pytest.MonkeyPatch, actor: CurrentMember, member_id: UUID
) -> list[tuple[str, str | None]]:
    writer = _AuditWriter()
    monkeypatch.setattr(
        members_module, "authenticated_client", lambda _settings, _token: _Client(member_id)
    )
    monkeypatch.setattr(members_module, "get_audit_writer", lambda: writer)
    monkeypatch.setattr(
        RequestsService, "escalate_pending_steps_for_removed_member", lambda *_a, **_k: 0
    )
    MemberService().remove_member(bearer_token="owner-token", actor=actor, member_id=member_id)
    return [(event.action, token) for event, token in writer.calls]


def test_an_owner_removing_themselves_is_audited_server_side(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = _owner()
    assert _remove(monkeypatch, actor, actor.membership_id) == [("member.removed", None)]


def test_removing_someone_else_is_audited_with_the_removers_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _remove(monkeypatch, _owner(), uuid4()) == [("member.removed", "owner-token")]
