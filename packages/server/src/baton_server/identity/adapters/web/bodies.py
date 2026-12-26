"""Request bodies and answer bodies of identity's operations, as contracts/openapi.yaml names them.

Request models forbid unknown members, so a typo answers 422 ``validation`` instead of being ignored. Answers are
plain JSON with TypeIDs and RFC 3339 times; nothing secret is rendered except a token's plain text in
``TokenSecret``, shown once (the command gateway never stores it). A member's email is shown only to admins and to
the member themself.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from baton_protocol.canonical import format_time
from baton_protocol.ids import InvalidTypeIdError, decode, encode
from baton_server.identity.application.confirmations import ConfirmationView
from baton_server.identity.application.people import MergePreview
from baton_server.identity.application.references import FORMER_MEMBER, References, member_ref
from baton_server.identity.application.teams import TeamView
from baton_server.identity.application.tokens import TokenSecret
from baton_server.identity.application.views import ApprovalView, MeView
from baton_server.identity.application.work_profiles import MemberProfile
from baton_server.identity.domain.accounts import Delegation, ServiceAccount
from baton_server.identity.domain.availability import Availability, AwayPeriod
from baton_server.identity.domain.devices import Agent, Device
from baton_server.identity.domain.organization import Member, Organization, SurfaceContact
from baton_server.identity.domain.teams import Invitation, Team, TeamMembership
from baton_server.identity.domain.tokens import Token
from baton_server.journal.application.api import TextView
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope, Surface
from baton_server.shared.web.representation import ClientTime, authored_text

type Json = dict[str, Any]

ScopeName = Literal[
    "read", "claims", "work", "plans", "ledger", "handoffs", "inbox", "journal:read", "journal:export", "import"
]
ConnectorScopeName = Literal["read", "claims", "work", "plans", "ledger", "handoffs", "inbox", "journal:read"]
RoleName = Literal["admin", "auditor", "member"]
TeamRoleName = Literal["lead", "member", "viewer"]
TYPEID = r"^[a-z]{2,8}_[0-7][0-9a-hjkmnp-tv-z]{25}$"
MEMBER_ID = r"^mbr_[0-9a-hjkmnp-tv-z]{26}$"
CAPABILITY = r"^[a-z][a-z0-9_]{0,39}$"


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def path_id(text: str, prefix: str, kind: str) -> uuid.UUID:
    """A path id of the wrong prefix or shape is a resource that does not exist (R1.5)."""
    try:
        return decode(text, prefix)
    except InvalidTypeIdError:
        raise NotFound(kind) from None


def body_id(text: str, prefix: str, pointer: str) -> uuid.UUID:
    try:
        return decode(text, prefix)
    except InvalidTypeIdError:
        raise ValidationFailed(f"{pointer.lstrip('/')} is a {prefix}_ id.", errors=[(pointer, "not an id")]) from None


def query_id(text: str | None, prefix: str, name: str) -> uuid.UUID | None:
    return body_id(text, prefix, f"/{name}") if text is not None else None


def _time(value: dt.datetime | None) -> str | None:
    return format_time(value) if value is not None else None


def _scopes(scopes: frozenset[Scope]) -> list[str]:
    return sorted(scope.value for scope in scopes)


# -- request bodies --------------------------------------------------------------------------------------------------


class SurfaceSwitchesBody(_Body):
    claude_connectors: bool
    chatgpt_app: bool
    api_tokens: bool

    def switches(self) -> dict[Surface, bool]:
        return {
            Surface.CLAUDE_CONNECTORS: self.claude_connectors,
            Surface.CHATGPT_APP: self.chatgpt_app,
            Surface.API_TOKENS: self.api_tokens,
        }


class SurfaceContactWriteBody(_Body):
    """``SurfaceContactWrite``: both fields are required, the text null unless the setting is text. The text's rules
    are the domain's (``contact_text``), so a final newline or a bidirectional control answers 422 too."""

    setting: Literal["nobody", "admins", "text"]
    text: str | None = Field(min_length=1)

    def contact(self) -> tuple[SurfaceContact, str | None]:
        return SurfaceContact(self.setting), self.text


class PrivacyNoticeBody(_Body):
    controller: str = Field(min_length=1, max_length=300)
    contact: str = Field(min_length=1, max_length=300)
    notice_url: str = Field(min_length=1, max_length=2000, pattern=r"^https?://")
    notice_version: str = Field(min_length=1, max_length=40)
    hosting: str | None = Field(default=None, min_length=1, max_length=300)
    identity_provider: str | None = Field(default=None, min_length=1, max_length=300)

    def notice(self) -> dict[str, str]:
        return {name: value for name, value in self.model_dump().items() if value is not None}


class OrganizationUpdateBody(_Body):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    retention_months: int | None = Field(default=None, ge=3, le=120)
    legal_hold: bool | None = None
    legal_hold_reason: str | None = Field(default=None, min_length=1, max_length=500)
    stale_end_minutes: int | None = Field(default=None, ge=15, le=1440)
    idle_after_minutes: int | None = Field(default=None, ge=5, le=240)
    surfaces: SurfaceSwitchesBody | None = None
    member_auto_join_group: str | None = Field(default=None, min_length=1, max_length=200)
    privacy_notice: PrivacyNoticeBody | None = None
    surface_contact: SurfaceContactWriteBody | None = None
    reason: str = Field(min_length=10, max_length=2000)


class TeamCreateBody(_Body):
    name: str = Field(min_length=1, max_length=100)
    leads: list[Annotated[str, Field(pattern=MEMBER_ID)]] | None = Field(default=None, min_length=1, max_length=20)

    @model_validator(mode="after")
    def _distinct_leads(self) -> TeamCreateBody:
        if self.leads is not None and len(set(self.leads)) != len(self.leads):
            raise ValueError("each lead is named once")
        return self


class TeamUpdateBody(_Body):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    archived: bool | None = None


class TeamMemberPutBody(_Body):
    """``TeamMemberPut``: the role, and for a change to viewer that moves open work its reason (checked by the
    service: 10 to 500 characters, 422 ``reason-required``) and who takes the work, the caller by default (D200)."""

    role: TeamRoleName
    reason: str | None = Field(default=None, max_length=2000)
    work_to: str | None = Field(default=None, pattern=MEMBER_ID)


class TeamMemberRemoveBody(_Body):
    """``TeamMemberRemove``: the reason (10 to 500 characters; checked by the service, so a missing or short one
    answers 422 ``reason-required``) and who takes the member's open work, the caller by default (D146)."""

    reason: str | None = Field(default=None, max_length=2000)
    work_to: str | None = Field(default=None, pattern=MEMBER_ID)


class MemberWorkProfileBody(_Body):
    """``MemberWorkProfile``: at least one field; capabilities are the person's own (D158)."""

    capacity: int | None = Field(default=None, ge=1, le=50, strict=True)
    capabilities: list[Annotated[str, Field(pattern=CAPABILITY)]] | None = Field(default=None, max_length=20)
    base_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _something(self) -> MemberWorkProfileBody:
        if not self.model_fields_set:
            raise ValueError("set capacity, capabilities or both")
        if self.capabilities is not None and len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError("each capability is listed once")
        return self


class AwayPeriodCreateBody(_Body):
    starts_on: dt.date
    ends_on: dt.date
    note: str | None = Field(default=None, min_length=1, max_length=200)


class MemberUpdateBody(_Body):
    org_role: RoleName | None = None
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    time_zone: str | None = Field(default=None, min_length=1, max_length=60)


class MeUpdateBody(_Body):
    """``MeUpdate``: only the member's own name and time zone; never the organization role (ADR 0042)."""

    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    time_zone: str | None = Field(default=None, min_length=1, max_length=60)

    @model_validator(mode="after")
    def _something(self) -> Self:
        if self.display_name is None and self.time_zone is None:
            raise ValueError("name display_name or time_zone")
        return self


class MemberDeactivateBody(_Body):
    successor: str | None = Field(default=None, pattern=TYPEID)
    reason: str = Field(min_length=10, max_length=2000)


class MemberMergeBody(_Body):
    into: str = Field(pattern=TYPEID)
    reason: str = Field(min_length=10, max_length=2000)


class MemberEmailQueryBody(_Body):
    """``findMemberByEmail``'s ``MemberEmailQuery``: the whole address, in the body so it stays out of URLs and logs."""

    email: str = Field(min_length=3, max_length=320)


class InvitationCreateBody(_Body):
    email: str = Field(min_length=3, max_length=320)
    org_role: RoleName = "member"
    team: str | None = Field(default=None, pattern=TYPEID)
    team_role: TeamRoleName | None = None


class ServiceAccountCreateBody(_Body):
    name: str = Field(min_length=1, max_length=100)


class ServiceAccountUpdateBody(_Body):
    status: Literal["active", "disabled"]
    reason: str = Field(min_length=10, max_length=2000)


class ServiceTokenCreateBody(_Body):
    scopes: list[ScopeName] = Field(min_length=1)
    project_ids: list[str] = Field(default_factory=list[str], max_length=100)
    expires_in_days: int = Field(ge=1, le=365)


class DelegationCreateBody(_Body):
    service_account: str = Field(pattern=TYPEID)
    scopes: list[ScopeName] = Field(min_length=1)
    projects: list[str] = Field(min_length=1, max_length=100)
    expires_in_days: int = Field(ge=1, le=30)


class AgentUpdateBody(_Body):
    capacity: int | None = Field(default=None, ge=1, le=20, strict=True)
    label: str | None = Field(default=None, min_length=0, max_length=80)
    capabilities: list[str] | None = Field(default=None, max_length=20)
    surfaces: list[str] | None = Field(default=None, max_length=20)


class DeviceUpdateBody(_Body):
    name: str = Field(min_length=1, max_length=80)


class DeviceRevokeBody(_Body):
    lost: bool = False
    reason: str = Field(min_length=10, max_length=2000)


class TokenRevokeBody(_Body):
    compromised: bool = False
    usable_from: ClientTime | None = None
    reason: str = Field(min_length=10, max_length=2000)


class ConnectorTokenCreateBody(_Body):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[ConnectorScopeName] = Field(min_length=1)
    project_ids: list[str] = Field(default_factory=list[str], max_length=100)


class DeviceApprovalBody(_Body):
    user_code: str = Field(min_length=1, max_length=20)
    approve: bool
    device_name: str | None = Field(default=None, min_length=1, max_length=80)


def unique_scopes(names: list[str], pointer: str = "/scopes") -> frozenset[Scope]:
    if len(set(names)) != len(names):
        raise ValidationFailed("Each scope once.", errors=[(pointer, "duplicate")])
    return frozenset(Scope(name) for name in names)


def project_ids(values: list[str], pointer: str) -> frozenset[uuid.UUID]:
    return frozenset(body_id(value, "prj", pointer) for value in values)


# -- answer bodies ---------------------------------------------------------------------------------------------------


def page_body[T](page: Page[T], render: Any) -> Json:
    return {"items": [render(item) for item in page.items], "next_cursor": page.next_cursor}


def organization_body(organization: Organization) -> Json:
    return {
        "id": encode("org", organization.id),
        "slug": organization.slug,
        "name": organization.name,
        "default_team": encode("team", organization.default_team_id),
        "retention_months": organization.retention_months,
        "legal_hold": organization.legal_hold,
        "stale_end_minutes": organization.stale_end_minutes,
        "idle_after_minutes": organization.idle_after_minutes,
        "surfaces": {
            "claude_connectors": organization.surface_enabled(Surface.CLAUDE_CONNECTORS),
            "chatgpt_app": organization.surface_enabled(Surface.CHATGPT_APP),
            "api_tokens": organization.surface_enabled(Surface.API_TOKENS),
        },
        "surface_contact": {"setting": organization.surface_contact.value, "text": organization.surface_contact_text},
        "member_auto_join_group": organization.member_auto_join_group,
        "privacy_notice": dict(organization.privacy_notice) if organization.privacy_notice is not None else None,
        "version": organization.version,
        "created_at": format_time(organization.created_at),
    }


def availability_body(found: Availability | None) -> Json | None:
    if found is None:
        return None
    return {
        "away": found.away,
        "until": found.until.isoformat() if found.until is not None else None,
        "next": {"starts_on": found.next[0].isoformat(), "ends_on": found.next[1].isoformat()}
        if found.next is not None
        else None,
    }


def profile_body(profile: MemberProfile, viewer: Principal | None = None) -> Json:
    """A member with the capabilities and availability this reader may see (D152, H1): capabilities left out when
    hidden, availability null."""
    body = member_body(profile.member, viewer)
    if profile.capabilities is not None:
        body["capabilities"] = list(profile.capabilities)
    body["availability"] = availability_body(profile.availability)
    return body


def away_period_body(period: AwayPeriod, member: Json, note: TextView | None, author: Json | None) -> Json:
    """``AwayPeriod``: the note only when this reader may read it and it is not erased."""
    shown = (
        authored_text(note.body, author, limit=200)
        if note is not None and note.body is not None and not note.erased
        else None
    )
    return {
        "id": encode("awy", period.id),
        "member": member,
        "starts_on": period.starts_on.isoformat(),
        "ends_on": period.ends_on.isoformat(),
        "note": shown,
        "created_at": format_time(period.created_at),
    }


def member_body(member: Member, viewer: Principal | None = None) -> Json:
    sees_email = viewer is not None and (viewer.org_role is OrgRole.ADMIN or viewer.member_id == member.id)
    return {
        "capacity": member.capacity,
        "id": encode("mbr", member.id),
        "kind": member.kind.value,
        "status": member.status.value,
        "org_role": member.org_role.value,
        "display_name": member.display_name,
        "email": member.email if sees_email else None,
        "time_zone": member.time_zone,
        "placeholder_identity": member.placeholder_identity
        if viewer is not None and viewer.org_role is OrgRole.ADMIN
        else None,
        "created_at": format_time(member.created_at),
        "version": member.version,
    }


def former_ref(member_id: uuid.UUID) -> Json:
    """A member that is no longer loaded (erased, merged or left), named as every other reference names one."""
    return {"id": encode("mbr", member_id), "display_name": FORMER_MEMBER, "former": True}


def team_member_body(membership: TeamMembership, members: dict[uuid.UUID, Member]) -> Json:
    member = members.get(membership.member_id)
    reference = member_ref(member) if member is not None else former_ref(membership.member_id)
    body: Json = {"member": reference, "role": membership.role.value}
    if membership.added_at is not None:
        body["added_at"] = format_time(membership.added_at)
    return body


def team_body(
    team: Team, memberships: tuple[TeamMembership, ...] | None = None, members: dict[uuid.UUID, Member] | None = None
) -> Json:
    body: Json = {"id": encode("team", team.id), "name": team.name, "archived": team.archived, "version": team.version}
    if memberships is not None:
        body["members"] = [team_member_body(item, members or {}) for item in memberships]
    return body


def team_view_body(view: TeamView, members: dict[uuid.UUID, Member]) -> Json:
    return team_body(view.team, view.members, members)


def invitation_body(invitation: Invitation, members: Mapping[uuid.UUID, Member]) -> Json:
    """``invited_by`` names the admin who sent it from ``members`` (a former member when not found); null only for the
    bootstrap admin binding (D430)."""
    inviter: Json | None = None
    if invitation.invited_by is not None:
        found = members.get(invitation.invited_by)
        inviter = member_ref(found) if found is not None else former_ref(invitation.invited_by)
    return {
        "id": encode("inv", invitation.id),
        "invited_by": inviter,
        "email": invitation.email or "",
        "org_role": invitation.org_role.value,
        "team": encode("team", invitation.team_id) if invitation.team_id is not None else None,
        "team_role": invitation.team_role.value if invitation.team_role is not None else None,
        "expires_at": format_time(invitation.expires_at),
        "accepted_at": _time(invitation.accepted_at),
    }


def service_account_body(account: ServiceAccount) -> Json:
    return {
        "id": encode("sva", account.id),
        "name": account.name,
        "status": "active" if account.active else "disabled",
        "created_at": format_time(account.created_at),
        "version": account.version,
    }


def delegation_body(delegation: Delegation, members: dict[uuid.UUID, Member]) -> Json:
    member = members.get(delegation.member_id)
    reference = member_ref(member) if member is not None else former_ref(delegation.member_id)
    return {
        "id": encode("dlg", delegation.id),
        "member": reference,
        "service_account": encode("sva", delegation.service_account_id),
        "scopes": _scopes(delegation.scopes),
        "projects": sorted(encode("prj", project) for project in delegation.project_ids),
        "expires_at": format_time(delegation.expires_at),
        "revoked_at": _time(delegation.revoked_at),
    }


def agent_body(agent: Agent, references: References) -> Json:
    """``Agent``: its person first (R46.5) and the device or connector it runs on (R46.9), from ``references``,
    which hold its member and device."""
    member = references.members.get(agent.member_id) if agent.member_id is not None else None
    return {
        "id": encode("agt", agent.id),
        "member": member_ref(member) if member is not None else None,
        "service_account": encode("sva", agent.service_account_id) if agent.service_account_id else None,
        "host_kind": agent.host_kind,
        "label": agent.label,
        "created_at": format_time(agent.created_at),
        "version": agent.version,
        "capabilities": list(agent.capabilities),
        "surfaces": list(agent.surfaces),
        "capacity": agent.capacity,
        "device": references.device(agent.device_id),
    }


def device_body(device: Device, members: dict[uuid.UUID, Member] | None = None) -> Json:
    member = (members or {}).get(device.member_id) if device.member_id is not None else None
    return {
        "id": encode("dev", device.id),
        "member": member_ref(member) if member is not None else None,
        "kind": device.kind.value,
        "name": device.name,
        "platform": device.platform,
        "os_version": device.os_version,
        "connector_host": device.connector_host,
        "runner_platform": device.runner_platform,
        "status": device.status.value,
        "created_at": format_time(device.created_at),
        "last_seen_at": _time(device.last_seen_at),
        "version": device.version,
    }


def token_body(token: Token) -> Json:
    return {
        "id": encode("tok", token.id),
        "kind": token.kind.value,
        "scopes": _scopes(token.scopes),
        "device": encode("dev", token.device_id) if token.device_id is not None else None,
        "session": encode("ses", token.session_id) if token.session_id is not None else None,
        "created_at": format_time(token.created_at),
        "expires_at": format_time(token.expires_at),
        "last_used_at": _time(token.last_used_at),
        "revoked_at": _time(token.revoked_at),
        "revoked_reason": token.revoked_reason.value if token.revoked_reason is not None else None,
    }


SECRET_FIELD = "token"  # noqa: S105 - the name of the answer member that holds the secret, not a secret
"""The member of ``TokenSecret`` the command gateway never stores (C-DB-05)."""


def token_secret_body(issued: TokenSecret) -> Json:
    return {SECRET_FIELD: issued.secret, "token_info": token_body(issued.token)}


def merge_preview_body(preview: MergePreview) -> Json:
    counts = preview.counts
    return {
        "placeholder": member_ref(preview.placeholder),
        "into": member_ref(preview.into),
        "counts": {
            "imported_records": counts.imported_records,
            "items": counts.items,
            "plans": counts.plans,
            "lessons": counts.lessons,
            "lessons_unconfirmed": counts.lessons_unconfirmed,
            "comments": counts.comments,
            "session_lines": counts.session_lines,
        },
    }


def approval_body(view: ApprovalView) -> Json:
    authorization = view.authorization
    return {
        "state": view.state,
        "used_at": _time(authorization.used_at),
        "locked": authorization.locked,
        "user_code": authorization.user_code,
        "device_name": view.proposed_name,
        "platform": authorization.platform,
        "ip_country": authorization.ip_country,
        "created_at": format_time(authorization.created_at),
        "expires_at": format_time(authorization.expires_at),
        "reuses_device": device_body(view.reuses_device) if view.reuses_device is not None else None,
        "purpose": authorization.purpose,
    }


def _principal_kind(principal: Principal) -> str:
    if principal.console_session_id is not None:
        return "console"
    return principal.token_kind or "device"


def me_body(view: MeView) -> Json:
    principal = view.principal
    console = view.console
    member = view.member
    body: Json = {
        "member": member_body(member, principal) if member is not None else None,
        "organization": organization_body(view.organization),
        "principal": {
            "kind": _principal_kind(principal),
            "token": encode("tok", principal.token_id) if principal.token_id is not None else None,
            "scopes": _scopes(principal.scopes),
            "device": (
                {
                    "id": encode("dev", view.device.id),
                    "name": view.device.name,
                    "kind": view.device.kind.value,
                    "platform": view.device.platform,
                }
                if view.device is not None
                else ({"id": None, "name": "Web console", "kind": "web_console", "platform": None} if console else None)
            ),
            "session": dict(view.session) if view.session is not None else None,
            "agent": (
                {"id": encode("agt", view.agent.id), "host_kind": view.agent.host_kind, "label": view.agent.label}
                if view.agent is not None
                else None
            ),
            "signed_in_at": _time(console.auth_time) if console is not None else None,
            "session_expires_at": _time(console.expires_at) if console is not None else None,
            "session_idle_expires_at": _time(console.idle_expires_at) if console is not None else None,
            "admin_until": _time(view.admin_until),
            "recent_sign_in_until": _time(console.step_up_until()) if console is not None else None,
        },
        "csrf_token": view.csrf_token,
    }
    return body


def confirmation_body(view: ConfirmationView) -> Json:
    """``PersonConfirmationView``: what the person reads before Approve or Decline (ADR 0047)."""
    confirmation, device = view.confirmation, view.device
    return {
        "id": encode("pcf", confirmation.id),
        "state": view.state,
        "operation": confirmation.operation,
        "summary": view.summary,
        "device": {
            "id": encode("dev", confirmation.device_id),
            "name": device.name if device is not None else "A removed device",
            "kind": device.kind.value if device is not None else "local",
            "platform": device.platform if device is not None else None,
        },
        "created_at": format_time(confirmation.created_at) if confirmation.created_at is not None else None,
        "expires_at": format_time(confirmation.expires_at),
        "decided_at": _time(confirmation.decided_at),
        "used_at": _time(confirmation.used_at),
        "other_pending": view.other_pending,
    }
