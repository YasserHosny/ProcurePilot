from __future__ import annotations

from fastapi.testclient import TestClient

from procurepilot_api.errors import InvitationRefusedError
from procurepilot_api.main import create_app
from procurepilot_api.modules.members.invitations import get_member_invitation_service

TOKEN = "member-invitation-token-value-0001"


class _Service:
    def __init__(self, refuse: bool = False) -> None:
        self.refuse = refuse
        self.tokens: list[str] = []

    def preview_email(self, token: str) -> str:
        self.tokens.append(token)
        if self.refuse:
            raise InvitationRefusedError(details={"reason": "revoked"})
        return "owner@restaurant.example"


def _client(service: _Service) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_member_invitation_service] = lambda: service
    return TestClient(app)


def test_preview_returns_the_invited_email_without_a_session() -> None:
    service = _Service()

    response = _client(service).post("/api/v1/invitations/preview", json={"token": TOKEN})

    assert response.status_code == 200
    assert response.json() == {"email": "owner@restaurant.example"}
    assert service.tokens == [TOKEN]


def test_preview_of_a_refused_invitation_is_403() -> None:
    response = _client(_Service(refuse=True)).post(
        "/api/v1/invitations/preview", json={"token": TOKEN}
    )

    assert response.status_code == 403


def test_preview_rejects_a_short_token() -> None:
    service = _Service()

    response = _client(service).post("/api/v1/invitations/preview", json={"token": "short"})

    assert response.status_code == 422
    assert service.tokens == []
