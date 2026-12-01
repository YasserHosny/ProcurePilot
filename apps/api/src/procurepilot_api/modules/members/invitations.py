from __future__ import annotations

import hashlib
import logging
import math
import os
import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol
from urllib.parse import quote
from uuid import UUID

import psycopg
from postgrest.exceptions import APIError
from supabase import Client, create_client

from procurepilot_api import db
from procurepilot_api.config import Settings, get_settings
from procurepilot_api.deps import CurrentMember
from procurepilot_api.errors import (
    ConflictError,
    InvitationRefusedError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
)
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.members.invitation_email import render_invitation_email
from procurepilot_api.modules.members.models import MemberInvitation, Membership
from procurepilot_api.modules.members.service import authenticated_client
from procurepilot_api.shared.audit import AuditEventCreate, get_audit_writer
from procurepilot_api.shared.mailer import Mailer, MailgunMailer

logger = logging.getLogger(__name__)

INVITATION_COLUMNS = (
    "id,tenant_id,email,display_name,role,token_hash,invited_by,expires_at,status,created_at"
)


class MemberInvitationRecord(MemberInvitation):
    tenant_id: UUID
    token_hash: str
    invited_by: UUID
    created_at: datetime | None = None


class MemberInvitationRepository(Protocol):
    def workspace_for_email(self, *, bearer_token: str, tenant_id: UUID) -> tuple[str, str]:
        pass

    def rotate_token(
        self,
        *,
        bearer_token: str,
        invitation_id: UUID,
        token_hash: str,
        expires_at: datetime,
        rotated_before: datetime | None = None,
    ) -> MemberInvitationRecord | None:
        pass

    def get_pending(
        self, *, bearer_token: str, invitation_id: UUID
    ) -> MemberInvitationRecord | None:
        pass

    def issue(
        self,
        *,
        bearer_token: str,
        tenant_id: UUID,
        invited_by: UUID,
        email: str,
        role: MemberRole,
        token_hash: str,
        expires_at: datetime,
        display_name: str | None = None,
    ) -> MemberInvitationRecord:
        pass

    def list_pending(self, *, bearer_token: str) -> list[MemberInvitationRecord]:
        pass

    def revoke(
        self,
        *,
        bearer_token: str,
        invitation_id: UUID,
    ) -> MemberInvitationRecord | None:
        pass

    def get_by_hash(self, token_hash: str) -> MemberInvitationRecord | None:
        pass

    def mark_expired(self, invitation_id: UUID) -> None:
        pass

    def mark_accepted(self, invitation_id: UUID) -> None:
        pass

    def preview_email(self, token: str) -> str:
        """The address an acceptable invitation was sent to; refused like accept() otherwise."""
        return self.require_acceptable_invitation(token=token).email

    def accept(
        self,
        *,
        bearer_token: str,  # noqa: ARG002 - kept for protocol compatibility; acceptance is anon
        invitation: MemberInvitationRecord,
        user_id: UUID,
        email: str,
        token_hash: str,
    ) -> Membership:
        pass

    def find_membership(self, *, tenant_id: UUID, user_id: UUID) -> Membership | None:
        pass


class SupabaseMemberInvitationRepository:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def workspace_for_email(self, *, bearer_token: str, tenant_id: UUID) -> tuple[str, str]:
        client = authenticated_client(self._settings, bearer_token)
        response = (
            client.table("tenant")
            .select("name,default_locale")
            .eq("id", str(tenant_id))
            .single()
            .execute()
        )
        return str(response.data["name"]), str(response.data["default_locale"])

    def rotate_token(
        self,
        *,
        bearer_token: str,
        invitation_id: UUID,
        token_hash: str,
        expires_at: datetime,
        rotated_before: datetime | None = None,
    ) -> MemberInvitationRecord | None:
        client = authenticated_client(self._settings, bearer_token)
        try:
            # Update already returns rows; the pinned builder does not support .select().
            query = (
                client.table("member_invitation")
                .update({"token_hash": token_hash, "expires_at": expires_at.isoformat()})
                .eq("id", str(invitation_id))
                .eq("status", "pending")
            )
            if rotated_before is not None:
                query = query.lte("expires_at", rotated_before.isoformat())
            response = query.execute()
        except APIError as exc:
            raise ServiceUnavailableError(details={"dependency": "database"}) from exc
        rows = [_invitation(row) for row in _rows(response.data)]
        return rows[0] if rows else None

    def get_pending(
        self, *, bearer_token: str, invitation_id: UUID
    ) -> MemberInvitationRecord | None:
        client = authenticated_client(self._settings, bearer_token)
        try:
            response = (
                client.table("member_invitation")
                .select(INVITATION_COLUMNS)
                .eq("id", str(invitation_id))
                .eq("status", "pending")
                .limit(2)
                .execute()
            )
        except APIError as exc:
            raise ServiceUnavailableError(details={"dependency": "database"}) from exc
        rows = [_invitation(row) for row in _rows(response.data)]
        return rows[0] if rows else None

    def issue(
        self,
        *,
        bearer_token: str,
        tenant_id: UUID,
        invited_by: UUID,
        email: str,
        role: MemberRole,
        token_hash: str,
        expires_at: datetime,
        display_name: str | None = None,
    ) -> MemberInvitationRecord:
        client = authenticated_client(self._settings, bearer_token)
        payload = {
            "tenant_id": str(tenant_id),
            "email": email,
            "display_name": display_name,
            "role": role.value,
            "token_hash": token_hash,
            "invited_by": str(invited_by),
            "expires_at": expires_at.isoformat(),
            "status": "pending",
        }
        try:
            # `.insert(...).execute()` already returns the inserted rows. Chaining `.select()`
            # after an insert is not supported by the pinned supabase-py and raised
            # AttributeError: 'SyncQueryRequestBuilder' object has no attribute 'select'
            # — surfacing as a 500 on every invitation.
            response = client.table("member_invitation").insert(payload).execute()
        except APIError as exc:
            if _api_error_code(exc) == "23505":
                raise ConflictError(details={"reason": "pending_invitation_exists"}) from exc
            raise ServiceUnavailableError(details={"dependency": "database"}) from exc
        return _one_invitation(response.data)

    def list_pending(self, *, bearer_token: str) -> list[MemberInvitationRecord]:
        client = authenticated_client(self._settings, bearer_token)
        try:
            response = (
                client.table("member_invitation")
                .select(INVITATION_COLUMNS)
                .eq("status", "pending")
                .order("created_at", desc=True)
                .execute()
            )
        except APIError as exc:
            raise ServiceUnavailableError(details={"dependency": "database"}) from exc
        return [_invitation(row) for row in _rows(response.data)]

    def revoke(
        self,
        *,
        bearer_token: str,
        invitation_id: UUID,
    ) -> MemberInvitationRecord | None:
        client = authenticated_client(self._settings, bearer_token)
        try:
            response = (
                # No `.select()` after `.update()`: the pinned supabase-py builder does not
                # support it, and it fails the same way `.insert(...).select(...)` did.
                client.table("member_invitation")
                .update({"status": "revoked"})
                .eq("id", str(invitation_id))
                .eq("status", "pending")
                .execute()
            )
        except APIError as exc:
            raise ServiceUnavailableError(details={"dependency": "database"}) from exc
        rows = [_invitation(row) for row in _rows(response.data)]
        return rows[0] if rows else None

    def get_by_hash(self, token_hash: str) -> MemberInvitationRecord | None:
        client = self._service_role_client()
        try:
            response = (
                client.table("member_invitation")
                .select(INVITATION_COLUMNS)
                .eq("token_hash", token_hash)
                .limit(2)
                .execute()
            )
        except APIError as exc:
            raise ServiceUnavailableError(details={"dependency": "database"}) from exc
        rows = [_invitation(row) for row in _rows(response.data)]
        if len(rows) > 1:
            raise ServiceUnavailableError(details={"reason": "duplicate_invitation_token"})
        return rows[0] if rows else None

    def mark_expired(self, invitation_id: UUID) -> None:
        try:
            (
                self._service_role_client()
                .table("member_invitation")
                .update({"status": "expired"})
                .eq("id", str(invitation_id))
                .eq("status", "pending")
                .execute()
            )
        except APIError as exc:
            raise ServiceUnavailableError(details={"dependency": "database"}) from exc

    def mark_accepted(self, invitation_id: UUID) -> None:
        try:
            (
                self._service_role_client()
                .table("member_invitation")
                .update({"status": "accepted"})
                .eq("id", str(invitation_id))
                .in_("status", ["pending", "accepted"])
                .execute()
            )
        except APIError as exc:
            raise ServiceUnavailableError(details={"dependency": "database"}) from exc

    def accept(
        self,
        *,
        bearer_token: str,  # noqa: ARG002 - kept for protocol compatibility; acceptance is anon
        invitation: MemberInvitationRecord,
        user_id: UUID,
        email: str,
        token_hash: str,
    ) -> Membership:
        """Turn an invitation into a membership.

        Goes through the `accept_member_invitation` RPC (migration 0009) rather than writing the
        membership directly. The invitee holds no claim for the target workspace — that is what
        being invited means — so neither the invitation nor the membership is visible to them
        under RLS. The previous implementation resolved that with a service-role client, which
        works but places an RLS bypass in a request path reachable by anyone holding a token.

        The RPC re-derives authority instead: it matches on the token hash AND the caller's own
        email, so an intercepted invitation cannot be redeemed by anyone but its addressee. It is
        idempotent, returning the membership a first acceptance created rather than failing or
        duplicating.
        """
        # Server-side connection, deliberately: the invitee has no session yet and cannot get
        # one, because a session needs a tenant_id claim that only exists once this call has
        # created the membership. The route has already proven the invitee owns the address
        # (sign-up or password check), and the RPC re-checks the token hash and address. The
        # function is no longer executable by anon (migration 20261018000004): through
        # /rest/v1/rpc the anon key let any holder of an invitation link redeem it for an
        # arbitrary user id.
        try:
            with db.connect(self._settings.database_url.get_secret_value()) as conn:
                row = conn.execute(
                    "select accept_member_invitation(%s, %s::uuid, %s)",
                    (token_hash, str(user_id), email),
                ).fetchone()
                if row and row[0] and invitation.display_name:
                    # The name the owner gave when inviting (PPS-125). Same connection, after the
                    # RPC created the row; a name the member has already set is kept.
                    conn.execute(
                        "update membership set display_name = %s "
                        "where id = %s and tenant_id = %s and display_name is null",
                        (invitation.display_name, row[0], str(invitation.tenant_id)),
                    )
        except psycopg.Error as exc:
            raise ServiceUnavailableError(details={"dependency": "database"}) from exc

        membership_id = row[0] if row else None
        if not membership_id:
            # Unknown, expired, revoked, or already spent by someone else. Deliberately one
            # answer for all four: which it was is itself information (FR-005).
            raise PermissionDeniedError(details={"reason": "invitation_not_acceptable"})

        membership = self.find_membership(tenant_id=invitation.tenant_id, user_id=user_id)
        if membership is None:
            raise ServiceUnavailableError(details={"reason": "membership_not_readable"})
        return membership

    def find_membership(self, *, tenant_id: UUID, user_id: UUID) -> Membership | None:
        # Service role: called immediately after acceptance, when the caller's token still names
        # their PREVIOUS workspace (the claim only follows on the next refresh), so the new
        # membership is not yet visible to them under RLS. Scoped to one tenant and one user id
        # that the RPC has already validated.
        client = self._service_role_client()
        try:
            response = (
                client.table("membership")
                .select(
                    "id,tenant_id,user_id,email,role,mfa_enabled,preferred_locale,"
                    "is_active_workspace,status,created_at"
                )
                .eq("tenant_id", str(tenant_id))
                .eq("user_id", str(user_id))
                .limit(2)
                .execute()
            )
        except APIError as exc:
            raise ServiceUnavailableError(details={"dependency": "database"}) from exc
        rows = [_membership(row) for row in _rows(response.data)]
        if len(rows) > 1:
            raise ServiceUnavailableError(details={"reason": "duplicate_membership"})
        return rows[0] if rows else None

    def _service_role_client(self) -> Client:
        return create_client(
            self._settings.supabase_url,
            self._settings.supabase_service_role_key.get_secret_value(),
        )


class MemberInvitationService:
    def __init__(
        self,
        repository: MemberInvitationRepository | None = None,
        settings: Settings | None = None,
        mailer: Mailer | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._mailer = mailer
        self._repository = repository or SupabaseMemberInvitationRepository(self._settings)

    def issue(
        self,
        *,
        bearer_token: str,
        member: CurrentMember,
        email: str,
        role: MemberRole,
        display_name: str | None = None,
    ) -> MemberInvitation:
        token = generate_member_invitation_token()
        invitation = self._repository.issue(
            bearer_token=bearer_token,
            tenant_id=member.tenant_id,
            invited_by=member.membership_id,
            email=email,
            role=role,
            display_name=display_name,
            token_hash=hash_member_invitation_token(token),
            expires_at=(
                datetime.now(UTC) + timedelta(days=self._settings.member_invitation_ttl_days)
            ),
        )
        get_audit_writer().record(
            AuditEventCreate(
                tenant_id=member.tenant_id,
                actor_membership_id=member.membership_id,
                actor_email=member.email,
                action="member.invited",
                target={
                    "invitation_id": str(invitation.id),
                    "email": email,
                    "role": role.value,
                },
                outcome="success",
            ),
            bearer_token=bearer_token,
        )
        delivery = self._send_invitation_email(
            bearer_token=bearer_token, member=member, invitation=invitation, token=token
        )
        return MemberInvitation(
            id=invitation.id,
            email=invitation.email,
            display_name=invitation.display_name,
            role=invitation.role,
            status=invitation.status,
            expires_at=invitation.expires_at,
            token=token,
            email_delivery=delivery,
        )

    def resend(
        self, *, bearer_token: str, member: CurrentMember, invitation_id: UUID
    ) -> MemberInvitation:
        """Rotate on the same id to preserve audit history and invalidate the old link immediately.

        Overwriting its hash avoids the revoke-then-insert window against
        member_invitation_one_pending_idx and keeps storage hash-only.

        Also refuses a resend within the cooldown window (default 60s) right after the
        initial invite (since it was just emailed) or after a previous resend, raising
        ConflictError with reason 'resent_recently'.
        """
        now = datetime.now(UTC)
        ttl = self._settings.member_invitation_ttl_days
        cooldown = self._settings.member_invitation_resend_cooldown_seconds
        not_after = now + timedelta(days=ttl) - timedelta(seconds=cooldown)

        token = generate_member_invitation_token()
        invitation = self._repository.rotate_token(
            bearer_token=bearer_token,
            invitation_id=invitation_id,
            token_hash=hash_member_invitation_token(token),
            expires_at=now + timedelta(days=ttl),
            rotated_before=not_after,
        )
        if invitation is None:
            pending = self._repository.get_pending(
                bearer_token=bearer_token,
                invitation_id=invitation_id,
            )
            if pending is not None:
                cooldown_expires_at = (
                    _as_utc(pending.expires_at) - timedelta(days=ttl) + timedelta(seconds=cooldown)
                )
                remaining = int(math.ceil((cooldown_expires_at - now).total_seconds()))
                retry_after_seconds = max(1, remaining)
                raise ConflictError(
                    details={
                        "reason": "resent_recently",
                        "retry_after_seconds": retry_after_seconds,
                    }
                )
            raise NotFoundError(details={"resource": "invitation"})
        get_audit_writer().record(
            AuditEventCreate(
                tenant_id=member.tenant_id,
                actor_membership_id=member.membership_id,
                actor_email=member.email,
                action="member.invitation_resent",
                target={"invitation_id": str(invitation.id)},
                outcome="success",
            ),
            bearer_token=bearer_token,
        )
        delivery = self._send_invitation_email(
            bearer_token=bearer_token,
            member=member,
            invitation=invitation,
            token=token,
            resend=True,
        )
        return MemberInvitation(
            id=invitation.id,
            email=invitation.email,
            display_name=invitation.display_name,
            role=invitation.role,
            status=invitation.status,
            expires_at=invitation.expires_at,
            token=token,
            email_delivery=delivery,
        )

    def _send_invitation_email(
        self,
        *,
        bearer_token: str,
        member: CurrentMember,
        invitation: MemberInvitationRecord,
        token: str,
        resend: bool = False,
    ) -> Literal["sent", "not_configured", "failed"]:
        delivery: Literal["sent", "not_configured", "failed"] = "not_configured"
        try:
            mailer = self._mailer
            mode = os.environ.get("RFQ_MAILER_MODE", self._settings.rfq_mailer_mode)
            if (
                mailer is None
                and mode == "mailgun"
                and self._settings.mailgun_api_key
                and self._settings.mailgun_sending_domain
            ):
                mailer = MailgunMailer()
            if mailer is not None:
                name, locale = self._repository.workspace_for_email(
                    bearer_token=bearer_token, tenant_id=member.tenant_id
                )
                origin = self._settings.web_origin or self._settings.api_cors_origins[0]
                accept_url = (
                    f"{origin.rstrip('/')}/onboarding/accept-invitation"
                    f"?token={quote(token, safe='')}"
                )
                rendered = render_invitation_email(
                    workspace_name=name,
                    inviter_email=member.email,
                    role=invitation.role.value,
                    expires_at=invitation.expires_at,
                    accept_url=accept_url,
                    locale=locale,
                )
                mailer.send(
                    to=invitation.email,
                    subject=rendered.subject,
                    body=rendered.text,
                    html=rendered.html,
                    from_name=rendered.from_name,
                )
                delivery = "sent"
        except Exception as exc:
            delivery = "failed"
            logger.warning(
                "Invitation email failed invitation_id=%s exception=%s",
                invitation.id,
                type(exc).__name__,
            )
        target: dict[str, object] = {
            "invitation_id": str(invitation.id),
            "email": invitation.email,
            "delivery": delivery,
        }
        if resend:
            target["resend"] = True
        get_audit_writer().record(
            AuditEventCreate(
                tenant_id=member.tenant_id,
                actor_membership_id=member.membership_id,
                actor_email=member.email,
                action="member.invitation_emailed",
                target=target,
                outcome="success" if delivery == "sent" else "refused",
            ),
            bearer_token=bearer_token,
        )
        return delivery

    def list_pending(self, *, bearer_token: str) -> list[MemberInvitation]:
        return [
            MemberInvitation.model_validate(
                invitation.model_dump(
                    exclude={"token_hash", "tenant_id", "invited_by", "created_at"}
                )
            )
            for invitation in self._repository.list_pending(bearer_token=bearer_token)
        ]

    def revoke(
        self,
        *,
        bearer_token: str,
        member: CurrentMember,
        invitation_id: UUID,
    ) -> None:
        invitation = self._repository.revoke(
            bearer_token=bearer_token,
            invitation_id=invitation_id,
        )
        get_audit_writer().record(
            AuditEventCreate(
                tenant_id=member.tenant_id,
                actor_membership_id=member.membership_id,
                actor_email=member.email,
                action="member.invitation_revoked",
                target={"invitation_id": str(invitation_id)},
                outcome="success",
            ),
            bearer_token=bearer_token,
        )
        del invitation

    def invitation_for_token(self, token: str) -> MemberInvitationRecord:
        invitation = self._repository.get_by_hash(hash_member_invitation_token(token))
        if invitation is None:
            raise InvitationRefusedError(details={"reason": "not_found"})
        return invitation

    def require_acceptable_invitation(
        self,
        *,
        token: str,
        accepting_email: str | None = None,
    ) -> MemberInvitationRecord:
        invitation = self.invitation_for_token(token)
        self._validate_acceptance(invitation, accepting_email=accepting_email)
        return invitation

    def accept(
        self,
        *,
        bearer_token: str,  # noqa: ARG002 - kept for protocol compatibility; acceptance is anon
        token: str,
        user_id: UUID,
        accepting_email: str | None = None,
    ) -> Membership:
        invitation = self.invitation_for_token(token)
        self._validate_acceptance(invitation, accepting_email=accepting_email)

        if invitation.status == "accepted":
            membership = self._repository.find_membership(
                tenant_id=invitation.tenant_id,
                user_id=user_id,
            )
            if membership is None:
                raise InvitationRefusedError(details={"reason": "accepted_membership_not_found"})
            return membership
        if invitation.status != "pending":
            raise InvitationRefusedError(details={"reason": invitation.status})
        if _as_utc(invitation.expires_at) <= datetime.now(UTC):
            self._repository.mark_expired(invitation.id)
            raise InvitationRefusedError(details={"reason": "expired"})

        existing = self._repository.find_membership(
            tenant_id=invitation.tenant_id,
            user_id=user_id,
        )
        if existing is not None:
            self._repository.mark_accepted(invitation.id)
            return existing

        return self._repository.accept(
            bearer_token=bearer_token,
            invitation=invitation,
            user_id=user_id,
            email=accepting_email or invitation.email,
            token_hash=hash_member_invitation_token(token),
        )

    def _validate_acceptance(
        self,
        invitation: MemberInvitationRecord,
        *,
        accepting_email: str | None,
    ) -> None:
        if (
            accepting_email is not None
            and invitation.email.casefold() != accepting_email.casefold()
        ):
            raise InvitationRefusedError(details={"reason": "email_mismatch"})
        if invitation.status == "accepted":
            return
        if invitation.status != "pending":
            raise InvitationRefusedError(details={"reason": invitation.status})
        if _as_utc(invitation.expires_at) <= datetime.now(UTC):
            self._repository.mark_expired(invitation.id)
            raise InvitationRefusedError(details={"reason": "expired"})


def generate_member_invitation_token() -> str:
    return secrets.token_urlsafe(32)


def hash_member_invitation_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def get_member_invitation_service() -> MemberInvitationService:
    return MemberInvitationService()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _rows(data: object) -> list[dict[str, object]]:
    if isinstance(data, list) and all(isinstance(row, dict) for row in data):
        return data
    raise ServiceUnavailableError(details={"dependency": "database"})


def _invitation(row: dict[str, object]) -> MemberInvitationRecord:
    return MemberInvitationRecord.model_validate(row)


def _one_invitation(data: object) -> MemberInvitationRecord:
    rows = [_invitation(row) for row in _rows(data)]
    if len(rows) != 1:
        raise ServiceUnavailableError(details={"reason": "invitation_write_failed"})
    return rows[0]


def _membership(row: dict[str, object]) -> Membership:
    return Membership.model_validate(row)


def _one_membership(data: object) -> Membership:
    rows = [_membership(row) for row in _rows(data)]
    if len(rows) != 1:
        raise ServiceUnavailableError(details={"reason": "membership_write_failed"})
    return rows[0]


def _api_error_code(exc: APIError) -> str | None:
    code = getattr(exc, "code", None)
    return str(code) if code else None
