"""Service accounts and the delegations members grant them (D11, C-BE-07).

A service account (firefly forge, agent bridge) acts with service tokens whose scopes are fixed at issue and never
carry ``admin``. A member delegates listed projects and scopes to a service account for at most 30 days; the scopes
of a delegation never exceed what the member's own token or console session carries (R17.5), and it ends when the
member is deactivated (EC-37).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection
from dataclasses import dataclass

from pyfly.domain import AggregateRoot

from baton_protocol.canonical import format_time
from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Conflict, Forbidden, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField
from baton_server.shared.kernel.principal import Scope

MAX_DELEGATION = dt.timedelta(days=30)
MAX_DELEGATED_PROJECTS = 100


def _account_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not 1 <= len(cleaned) <= 100:
        raise ValidationFailed("A service account name is 1 to 100 characters.", errors=[("/name", "length")])
    return cleaned


@dataclass(slots=True, eq=False)
class ServiceAccount(AggregateRoot[uuid.UUID]):
    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored account has its id
    name: str
    active: bool
    created_by: uuid.UUID
    created_at: dt.datetime
    version: int = 1

    @classmethod
    def create(
        cls, *, org_id: uuid.UUID, account_id: uuid.UUID, name: str, created_by: uuid.UUID, now: dt.datetime
    ) -> tuple[ServiceAccount, EntryDraft]:
        account = cls(
            org_id=org_id, id=account_id, name=_account_name(name), active=True, created_by=created_by, created_at=now
        )
        return account, EntryDraft("service_account.created", "service_account", account_id, {})

    def set_active(self, active: bool, reason: TextField | None) -> list[EntryDraft]:
        """Disabling journals ``service_account.disabled`` and enabling a disabled account ``service_account.enabled``,
        each with the admin's reason (none when a restore disables it again); the caller revokes the tokens of a
        disabled one in the same unit. A status the account has already journals nothing, so a restore can tell an
        account enabled again after its last disable."""
        if active == self.active:
            return []
        self.active = active
        self.version += 1
        kind = "service_account.enabled" if active else "service_account.disabled"
        return [EntryDraft(kind, "service_account", self.id, {}, (reason,) if reason else ())]


@dataclass(slots=True, eq=False)
class Delegation(AggregateRoot[uuid.UUID]):
    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored delegation has its id
    member_id: uuid.UUID
    service_account_id: uuid.UUID
    scopes: frozenset[Scope]
    project_ids: frozenset[uuid.UUID]
    expires_at: dt.datetime
    created_at: dt.datetime
    revoked_at: dt.datetime | None = None

    @classmethod
    def grant(
        cls,
        *,
        org_id: uuid.UUID,
        delegation_id: uuid.UUID,
        member_id: uuid.UUID,
        account: ServiceAccount,
        scopes: frozenset[Scope],
        project_ids: Collection[uuid.UUID],
        days: int,
        caller_scopes: frozenset[Scope],
        now: dt.datetime,
    ) -> tuple[Delegation, EntryDraft]:
        if not account.active:
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "The service account is disabled.")
        if not scopes:
            raise ValidationFailed("A delegation needs at least one scope.", errors=[("/scopes", "empty")])
        if Scope.ADMIN in scopes:
            raise ValidationFailed("A delegation never carries admin.", errors=[("/scopes", "not allowed: admin")])
        beyond = scopes - caller_scopes
        if beyond:
            names = ", ".join(sorted(scope.value for scope in beyond))
            raise Forbidden(f"You cannot delegate scopes you do not hold: {names}.")
        projects = frozenset(project_ids)
        if not 1 <= len(projects) <= MAX_DELEGATED_PROJECTS:
            raise ValidationFailed("A delegation names 1 to 100 projects.", errors=[("/projects", "count")])
        if not 1 <= days <= MAX_DELEGATION.days:
            raise ValidationFailed("expires_in_days is 1 to 30.", errors=[("/expires_in_days", "out of range")])
        delegation = cls(
            org_id=org_id,
            id=delegation_id,
            member_id=member_id,
            service_account_id=account.id,
            scopes=scopes,
            project_ids=projects,
            expires_at=now + dt.timedelta(days=days),
            created_at=now,
        )
        return delegation, delegation._event("delegation.granted")

    def live(self, now: dt.datetime) -> bool:
        return self.revoked_at is None and now < self.expires_at

    def revoke(self, now: dt.datetime) -> list[EntryDraft]:
        if self.revoked_at is not None:
            return []
        self.revoked_at = now
        return [self._event("delegation.revoked")]

    def _event(self, kind: str) -> EntryDraft:
        return EntryDraft(
            kind,
            "delegation",
            self.id,
            {
                "service_account": str(self.service_account_id),
                "scopes": sorted(scope.value for scope in self.scopes),
                "projects": sorted(str(project) for project in self.project_ids),
                "expires_at": format_time(self.expires_at),
            },
        )
