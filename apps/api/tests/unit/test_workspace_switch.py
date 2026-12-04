"""PPS-271: the API's workspace switch."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from procurepilot_api.errors import ServiceUnavailableError
from procurepilot_api.modules.members import router as members_router
from procurepilot_api.modules.members import service as members_service
from procurepilot_api.modules.members.models import ActiveWorkspaceRequest


class _FakeRpc:
    def __init__(self, calls: list[tuple[str, dict[str, Any]]]) -> None:
        self._calls = calls

    def rpc(self, name: str, params: dict[str, Any]) -> _FakeRpc:
        self._calls.append((name, params))
        return self

    def execute(self) -> SimpleNamespace:
        return SimpleNamespace(data=True)


def test_the_switch_writes_no_separate_audit_event(monkeypatch: pytest.MonkeyPatch) -> None:
    """set_active_workspace records it, in the same transaction as the move."""
    calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(members_service, "authenticated_client", lambda *_: _FakeRpc(calls))

    def refuse() -> None:
        raise AssertionError("the switch's audit event is written by set_active_workspace")

    monkeypatch.setattr(members_service, "get_audit_writer", refuse)
    service = members_service.MemberService(SimpleNamespace())  # type: ignore[arg-type]
    target = uuid4()

    service.switch_active_workspace(
        bearer_token="t", member=SimpleNamespace(tenant_id=uuid4()), tenant_id=target
    )

    assert calls == [("set_active_workspace", {"p_tenant_id": str(target)})]


def test_a_failed_reissue_moves_the_active_workspace_back() -> None:
    """The new session is issued after the move; if that fails, the member stays where they were,
    rather than landing in the other workspace at their next refresh."""
    source, target = uuid4(), uuid4()
    switched: list[object] = []
    service = SimpleNamespace(
        switch_active_workspace=lambda *, bearer_token, member, tenant_id: switched.append(
            tenant_id
        )
    )

    def reissue_fails(*, refresh_token: str) -> None:
        raise ServiceUnavailableError(details={"dependency": "supabase_auth"})

    auth = SimpleNamespace(reissue_session=reissue_fails)

    with pytest.raises(ServiceUnavailableError):
        members_router.switch_active_workspace(
            payload=ActiveWorkspaceRequest(tenant_id=target, refresh_token="r"),
            token="t",
            member=SimpleNamespace(tenant_id=source),  # type: ignore[arg-type]
            service=service,  # type: ignore[arg-type]
            auth=auth,  # type: ignore[arg-type]
        )

    assert switched == [target, source]
