"""The organization, its teams and members, and the rules that protect them (overview, "Identity and access")."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Conflict, Forbidden, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.principal import OrgRole, Surface

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
REASON_MIN = 10


def require_reason(reason: str | None, *, minimum: int = REASON_MIN, maximum: int = 2000) -> str:
    """Changes of scope need a reason of at least 10 characters (R21, R23)."""
    text = (reason or "").strip()
    if len(text) < minimum or len(text) > maximum:
        raise ValidationFailed(
            f"A reason of {minimum} to {maximum} characters is required.",
            errors=[("/reason", "missing or too short")],
            slug=ProblemType.REASON_REQUIRED,
        )
    return text


@dataclass(slots=True)
class Organization:
    id: uuid.UUID
    slug: str
    name: str
    default_team_id: uuid.UUID
    created_at: dt.datetime
    retention_months: int = 13
    legal_hold: bool = False
    stale_end_minutes: int = 60
    idle_after_minutes: int = 15
    member_auto_join_group: str | None = None
    surfaces: dict[Surface, bool] = field(
        default_factory=lambda: {
            Surface.CLAUDE_CONNECTORS: False,
            Surface.CHATGPT_APP: False,
            Surface.API_TOKENS: False,
        }
    )
    version: int = 1

    @classmethod
    def found(
        cls, *, org_id: uuid.UUID, slug: str, name: str, default_team_id: uuid.UUID, now: dt.datetime
    ) -> tuple[Organization, list[DomainEvent]]:
        if not _SLUG.match(slug):
            raise ValidationFailed("A slug is 2 to 63 lowercase letters, digits or '-'.", errors=[("/slug", "format")])
        title = " ".join(name.split())
        if not 1 <= len(title) <= 200:
            raise ValidationFailed("A name is 1 to 200 characters.", errors=[("/name", "length")])
        organization = cls(id=org_id, slug=slug, name=title, default_team_id=default_team_id, created_at=now)
        return organization, [DomainEvent("org.created", "org", org_id, {"slug": slug})]

    def surface_enabled(self, surface: Surface) -> bool:
        """Local devices and the console are always on; each switchable family is off by default (D31)."""
        if not surface.switchable:
            return True
        return self.surfaces.get(surface, False)

    def require_surface(self, surface: Surface) -> None:
        if not self.surface_enabled(surface):
            raise Forbidden(
                f"The {surface.value} surface is switched off for organization {self.slug}.",
                slug=ProblemType.SURFACE_DISABLED,
                extensions={"surface": surface.value},
            )

    def change(
        self,
        *,
        reason: str,
        name: str | None = None,
        retention_months: int | None = None,
        stale_end_minutes: int | None = None,
        idle_after_minutes: int | None = None,
        member_auto_join_group: str | object | None = ...,
        surfaces: dict[Surface, bool] | None = None,
        legal_hold: bool | None = None,
        legal_hold_reason: str | None = None,
        author_member_id: uuid.UUID | None = None,
    ) -> list[DomainEvent]:
        """Apply an update; one entry for the settings, one per surface switch, one for a legal hold change."""
        require_reason(reason)
        changed: list[str] = []
        settings: dict[str, int | None] = {}
        if name is not None and name != self.name:
            title = " ".join(name.split())
            if not 1 <= len(title) <= 200:
                raise ValidationFailed("A name is 1 to 200 characters.", errors=[("/name", "length")])
            self.name = title
            changed.append("name")
        for attribute, value, low, high in (
            ("retention_months", retention_months, 3, 120),
            ("stale_end_minutes", stale_end_minutes, 15, 1440),
            ("idle_after_minutes", idle_after_minutes, 5, 240),
        ):
            if value is None or value == getattr(self, attribute):
                continue
            if not low <= value <= high:
                raise ValidationFailed(f"{attribute} is {low} to {high}.", errors=[(f"/{attribute}", "out of range")])
            setattr(self, attribute, value)
            changed.append(attribute)
            settings[attribute] = value
        if member_auto_join_group is not ... and member_auto_join_group != self.member_auto_join_group:
            group = member_auto_join_group if isinstance(member_auto_join_group, str) else None
            self.member_auto_join_group = group
            changed.append("member_auto_join_group")
        events: list[DomainEvent] = []
        reason_text = TextField("reason", reason, author_member_id)
        if changed:
            self.version += 1
            events.append(
                DomainEvent(
                    "org.settings_changed",
                    "org",
                    self.id,
                    {
                        "changed": changed,
                        "retention_months": settings.get("retention_months"),
                        "stale_end_minutes": settings.get("stale_end_minutes"),
                        "idle_after_minutes": settings.get("idle_after_minutes"),
                    },
                    (reason_text,),
                )
            )
        for surface, enabled in sorted((surfaces or {}).items()):
            if not surface.switchable:
                raise ValidationFailed(
                    "Only connector, app and API surfaces can be switched.", errors=[("/surfaces", surface.value)]
                )
            if self.surfaces.get(surface, False) == enabled:
                continue
            self.surfaces[surface] = enabled
            if not changed:
                self.version += 1
                changed.append("surfaces")
            events.append(
                DomainEvent(
                    "org.surface_changed",
                    "org",
                    self.id,
                    {"surface": surface.value, "enabled": enabled},
                    (reason_text,),
                )
            )
        if legal_hold is not None and legal_hold != self.legal_hold:
            self.legal_hold = legal_hold
            if not changed:
                self.version += 1
            hold_reason = require_reason(legal_hold_reason or reason, minimum=1, maximum=500)
            events.append(
                DomainEvent(
                    "org.legal_hold_set" if legal_hold else "org.legal_hold_released",
                    "org",
                    self.id,
                    {},
                    (TextField("reason", hold_reason, author_member_id),),
                )
            )
        return events


class MemberStatus(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    DEACTIVATED = "deactivated"
    ERASED = "erased"


class MemberKind(StrEnum):
    PERSON = "person"
    PLACEHOLDER = "placeholder"


@dataclass(slots=True)
class Member:
    org_id: uuid.UUID
    id: uuid.UUID
    kind: MemberKind
    status: MemberStatus
    org_role: OrgRole
    display_name: str
    created_at: dt.datetime
    email: str | None = None
    oidc_issuer: str | None = None
    oidc_subject: str | None = None
    time_zone: str = "UTC"
    placeholder_identity: str | None = None
    deactivated_at: dt.datetime | None = None
    version: int = 1

    @property
    def active(self) -> bool:
        return self.status is MemberStatus.ACTIVE

    def require_active(self) -> None:
        if not self.active:
            raise Forbidden("The membership is not active.", slug=ProblemType.MEMBERSHIP_INACTIVE)

    def change_role(self, role: OrgRole, *, active_admins: int) -> list[DomainEvent]:
        if role is self.org_role:
            return []
        if self.org_role is OrgRole.ADMIN and active_admins <= 1:
            raise Forbidden("The last active admin cannot be demoted.")
        self.org_role = role
        self.version += 1
        return [DomainEvent("member.role_changed", "member", self.id, {"org_role": role.value})]

    def deactivate(
        self, *, now: dt.datetime, successor_id: uuid.UUID, handoff_id: uuid.UUID, active_admins: int
    ) -> list[DomainEvent]:
        if self.status is not MemberStatus.ACTIVE:
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "Only an active member can be deactivated.")
        if self.org_role is OrgRole.ADMIN and active_admins <= 1:
            raise Forbidden("The last active admin cannot be removed.")
        if successor_id == self.id:
            raise ValidationFailed("A successor is another member.", errors=[("/successor", "self")])
        self.status = MemberStatus.DEACTIVATED
        self.deactivated_at = now
        self.version += 1
        return [
            DomainEvent(
                "member.deactivated", "member", self.id, {"successor": str(successor_id), "handoff": str(handoff_id)}
            )
        ]

    def reactivate(self) -> list[DomainEvent]:
        if self.status is not MemberStatus.DEACTIVATED:
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "Only a deactivated member can be reactivated.")
        self.status = MemberStatus.ACTIVE
        self.deactivated_at = None
        self.version += 1
        return [DomainEvent("member.reactivated", "member", self.id, {})]


def require_bootstrap_allowed(existing_organizations: int, *, allow_additional: bool) -> None:
    """``baton-server bootstrap`` refuses when any organization exists (C-BE-09)."""
    if existing_organizations > 0 and not allow_additional:
        raise Forbidden("An organization exists already; bootstrap runs once per deployment.")


class TeamRole(StrEnum):
    LEAD = "lead"
    MEMBER = "member"
