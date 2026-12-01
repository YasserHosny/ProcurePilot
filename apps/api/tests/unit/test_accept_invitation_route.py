from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from procurepilot_api.errors import InvalidCredentialsError
from procurepilot_api.main import create_app
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.auth.service import get_auth_service
from procurepilot_api.modules.members import router as members_router
from procurepilot_api.modules.members.invitations import get_member_invitation_service
from procurepilot_api.modules.members.models import Me, SessionResponse
from procurepilot_api.modules.tenants.models import Tenant

TOKEN = "member-invitation-token-value-0001"
EMAIL = "viewer@restaurant.example"
JOINED_TENANT = uuid4()
OWN_TENANT = uuid4()
USER_ID = uuid4()


def _session(tenant_id: UUID) -> SessionResponse:
    return SessionResponse(
        access_token="access",
        refresh_token="refresh",
        expires_in=3600,
        user=Me(
            id=USER_ID,
            email=EMAIL,
            role=MemberRole.viewer,
            mfa_enabled=False,
            tenant=Tenant(
                id=tenant_id,
                name="Workspace",
                slug="workspace",
                region="SA",
                currency="SAR",
                tax_model="sa_vat_standard",
                default_locale="ar",
            ),
        ),
    )


class _Invitations:
    def require_acceptable_invitation(self, *, token: str) -> SimpleNamespace:
        return SimpleNamespace(id=uuid4(), email=EMAIL)

    def accept(self, **_: object) -> SimpleNamespace:
        return SimpleNamespace(
            id=uuid4(), tenant_id=JOINED_TENANT, email=EMAIL, role=MemberRole.viewer
        )


class _Auth:
    def __init__(self, *, existing: bool, session_tenant: UUID) -> None:
        self.existing = existing
        self.session_tenant = session_tenant

    def create_auth_user(self, *, email: str, password: str) -> UUID:
        if self.existing:
            raise InvalidCredentialsError(details={"reason": "signup_refused"})
        return USER_ID

    def login(self, *, email: str, password: str) -> SessionResponse:
        return _session(self.session_tenant)


class _AuditWriter:
    def __init__(self) -> None:
        self.tokens: list[str | None] = []

    def record(self, event: object, bearer_token: str | None = None) -> None:
        self.tokens.append(bearer_token)


@pytest.fixture
def audit(monkeypatch: pytest.MonkeyPatch) -> _AuditWriter:
    writer = _AuditWriter()
    monkeypatch.setattr(members_router, "get_audit_writer", lambda: writer)
    monkeypatch.setattr(
        members_router,
        "DigestsService",
        lambda: SimpleNamespace(provision_default_subscription=lambda **_: None),
    )
    return writer


def _accept(auth: _Auth) -> int:
    app = create_app()
    app.dependency_overrides[get_member_invitation_service] = _Invitations
    app.dependency_overrides[get_auth_service] = lambda: auth
    response = TestClient(app).post(
        "/api/v1/invitations/accept", json={"token": TOKEN, "password": "CurrentPassword1!"}
    )
    return response.status_code


def test_existing_account_records_the_acceptance_server_side(audit: _AuditWriter) -> None:
    # The account keeps its own workspace active, so its session names that workspace.
    status = _accept(_Auth(existing=True, session_tenant=OWN_TENANT))

    assert status == 200
    assert audit.tokens == [None]


def test_new_account_records_the_acceptance_with_its_session(audit: _AuditWriter) -> None:
    status = _accept(_Auth(existing=False, session_tenant=JOINED_TENANT))

    assert status == 200
    assert audit.tokens == ["access"]
