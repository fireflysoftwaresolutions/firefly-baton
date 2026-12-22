"""The authenticated caller and the vocabulary of rights (ADR 0009).

The authentication filter resolves a token or a console session into a ``Principal`` before the application layer
runs. Effective rights are computed per request from the current roles and grants (C-BE-02): the principal carries
the token's scopes and the member's current organization role, never stored rights.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol, runtime_checkable

from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel


class Scope(StrEnum):
    READ = "read"
    CLAIMS = "claims"
    WORK = "work"
    PLANS = "plans"
    LEDGER = "ledger"
    HANDOFFS = "handoffs"
    INBOX = "inbox"
    JOURNAL_READ = "journal:read"
    JOURNAL_EXPORT = "journal:export"
    IMPORT = "import"
    ADMIN = "admin"


ALL_SCOPES: frozenset[Scope] = frozenset(Scope)
# Every scope a person has in the console; ``admin`` still needs the organization role.
CONSOLE_SCOPES: frozenset[Scope] = ALL_SCOPES


class OrgRole(StrEnum):
    ADMIN = "admin"
    AUDITOR = "auditor"
    MEMBER = "member"


class ProjectRole(StrEnum):
    MAINTAINER = "maintainer"
    CONTRIBUTOR = "contributor"
    VIEWER = "viewer"

    def at_least(self, other: ProjectRole) -> bool:
        order = {ProjectRole.VIEWER: 0, ProjectRole.CONTRIBUTOR: 1, ProjectRole.MAINTAINER: 2}
        return order[self] >= order[other]


class Surface(StrEnum):
    """Surface families an organization switches on or off (D31); local devices and the console are always on."""

    LOCAL = "local"
    CONSOLE = "console"
    CLAUDE_CONNECTORS = "claude_connectors"
    CHATGPT_APP = "chatgpt_app"
    API_TOKENS = "api_tokens"

    @property
    def switchable(self) -> bool:
        return self in (Surface.CLAUDE_CONNECTORS, Surface.CHATGPT_APP, Surface.API_TOKENS)


class PrincipalKind(StrEnum):
    MEMBER = "member"
    SERVICE_ACCOUNT = "service_account"


@dataclass(frozen=True, slots=True)
class Principal:
    """Who calls, through what, with which scopes.

    ``member_id`` is the person the call acts for (the delegating member for a delegated token); ``service_account_id``
    is the service account acting (directly or for that member). ``step_up_until`` is set for a console session
    whose OIDC sign-in is under 15 minutes old, and for the one-hour admin token (C-BE-08).
    """

    org_id: uuid.UUID
    kind: PrincipalKind
    scopes: frozenset[Scope]
    trust: TrustLevel
    surface: Surface
    member_id: uuid.UUID | None = None
    service_account_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    device_label: DeviceLabel | None = None
    session_id: uuid.UUID | None = None
    token_id: uuid.UUID | None = None
    token_kind: str | None = None
    console_session_id: uuid.UUID | None = None
    org_role: OrgRole | None = None
    project_ids: frozenset[uuid.UUID] | None = None
    step_up_until: dt.datetime | None = None
    on_behalf_of: uuid.UUID | None = None
    lane_id: uuid.UUID | None = None
    extra: dict[str, str] = field(default_factory=dict[str, str])

    def has_scope(self, scope: Scope) -> bool:
        return scope in self.scopes

    def is_admin(self) -> bool:
        return self.org_role is OrgRole.ADMIN

    def can_see_project(self, project_id: uuid.UUID) -> bool:
        """The token's own project limit (delegations); team visibility is checked by the portfolio."""
        return self.project_ids is None or project_id in self.project_ids

    def stepped_up(self, now: dt.datetime) -> bool:
        return self.step_up_until is not None and now < self.step_up_until

    def attribution(self) -> Attribution:
        return Attribution(
            org_id=self.org_id,
            member_id=self.member_id,
            agent_id=self.agent_id,
            device_id=self.device_id,
            device_label=self.device_label,
            session_id=self.session_id,
            lane_id=self.lane_id,
            service_account_id=self.service_account_id,
            on_behalf_of=self.on_behalf_of,
            trust=self.trust,
        )

    def with_lane(self, lane_id: uuid.UUID | None) -> Principal:
        return Principal(
            org_id=self.org_id,
            kind=self.kind,
            scopes=self.scopes,
            trust=self.trust,
            surface=self.surface,
            member_id=self.member_id,
            service_account_id=self.service_account_id,
            agent_id=self.agent_id,
            device_id=self.device_id,
            device_label=self.device_label,
            session_id=self.session_id,
            token_id=self.token_id,
            token_kind=self.token_kind,
            console_session_id=self.console_session_id,
            org_role=self.org_role,
            project_ids=self.project_ids,
            step_up_until=self.step_up_until,
            on_behalf_of=self.on_behalf_of,
            lane_id=lane_id,
            extra=dict(self.extra),
        )


@runtime_checkable
class CallerAuthenticator(Protocol):
    """Resolves a request's credentials into a ``Principal`` (identity implements it; the web filter calls it).

    Both raise ``Unauthorized`` for credentials that resolve to no live caller, and ``authenticate_console``
    raises ``Forbidden`` for a mutating call whose ``X-Baton-CSRF`` does not match the session's.
    """

    async def authenticate_bearer(self, presented: str, request_id: str) -> Principal: ...

    async def authenticate_console_cookie(
        self, cookie: str, *, csrf: str | None, mutating: bool, request_id: str
    ) -> Principal: ...


@dataclass(frozen=True, slots=True)
class RefusedCaller:
    """Whom a refused credential still names (its organization, member and device): a token that resolved but may
    no longer be used, such as a lost device's. Carried on the refusal, never rendered in the answer."""

    org_id: uuid.UUID
    member_id: uuid.UUID | None
    device_id: uuid.UUID | None


_REFUSED_CALLER = "__baton_refused_caller__"


def with_refused_caller[E: Exception](error: E, caller: RefusedCaller) -> E:
    """Attach the caller a refusal names, so the web filter can journal a refused call that must be journaled."""
    setattr(error, _REFUSED_CALLER, caller)
    return error


def refused_caller_of(error: BaseException) -> RefusedCaller | None:
    caller = getattr(error, _REFUSED_CALLER, None)
    return caller if isinstance(caller, RefusedCaller) else None


@runtime_checkable
class RefusedCallRecorder(Protocol):
    """Journals a call refused at sign-in that the journal must show, in a unit of its own (EC-15: a lost device's
    replay); the integration layer implements it, the authentication filter calls it."""

    async def refused(self, caller: RefusedCaller, operation: str, slug: str, request_id: str) -> None: ...
