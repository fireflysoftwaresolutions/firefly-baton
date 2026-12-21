"""Initiatives (R22): a goal and scope across projects, one workstream per member project, contracts and risks.

Each record is versioned on its own (the initiative, every workstream, contract and risk), so two members of
different projects can change their own workstreams at once. Who may change an initiative (R22.2) is decided by
the application from project roles; these classes keep the invariants of each record.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot

from baton_server.portfolio.domain.values import UNSET, Unset, bounded_text, parse_enum, require_reason
from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.versions import require_version

SLUG: Final = re.compile(r"^[a-z0-9][a-z0-9-]{1,80}$")
LONG_TEXT_LIMIT: Final = 20_000
NEXT_STEP_LIMIT: Final = 2_000


class InitiativeStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    DONE = "done"
    ARCHIVED = "archived"


class WorkstreamState(StrEnum):
    PLANNED = "planned"
    ACTIVE = "active"
    BLOCKED = "blocked"
    DONE = "done"


class ContractKind(StrEnum):
    API = "api"
    EVENT = "event"
    VERSION = "version"


class Level(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class RiskStatus(StrEnum):
    OPEN = "open"
    MITIGATED = "mitigated"
    ACCEPTED = "accepted"
    CLOSED = "closed"


def validate_slug(slug: str) -> str:
    if not SLUG.match(slug):
        raise ValidationFailed(
            "An initiative slug is 2 to 81 lowercase letters, digits or '-', starting with a letter or digit.",
            errors=[("/slug", "not a slug")],
        )
    return slug


@dataclass(frozen=True, slots=True)
class InitiativeChanges:
    name: str | Unset = UNSET
    status: str | Unset = UNSET
    goal: TextField | Unset | None = UNSET
    scope_in: TextField | Unset | None = UNSET
    scope_out: TextField | Unset | None = UNSET
    current_state: TextField | Unset | None = UNSET


_TEXT_FIELDS: Final = ("goal", "scope_in", "scope_out", "current_state")


def _same_text(a: TextField | None, b: TextField | None) -> bool:
    return (a.text if a else None) == (b.text if b else None)


@dataclass(slots=True, eq=False)
class Initiative(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    slug: str
    name: str
    created_at: dt.datetime
    status: InitiativeStatus = InitiativeStatus.ACTIVE
    goal: TextField | None = None
    scope_in: TextField | None = None
    scope_out: TextField | None = None
    current_state: TextField | None = None
    imported: bool = False
    version: int = 1

    @classmethod
    def create(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        slug: str,
        name: str,
        goal: TextField | None,
        scope_in: TextField | None,
        scope_out: TextField | None,
        project_ids: Sequence[uuid.UUID],
        now: dt.datetime,
        imported: bool = False,
        status: InitiativeStatus | str = InitiativeStatus.ACTIVE,
        current_state: TextField | None = None,
    ) -> tuple[Initiative, list[Workstream], list[DomainEvent]]:
        """A new initiative with its member projects; an imported one may start in another status and with its
        current state."""
        if not project_ids:
            raise ValidationFailed("An initiative has at least one project.", errors=[("/projects", "empty")])
        if len(set(project_ids)) != len(project_ids):
            raise ValidationFailed("Each project joins once.", errors=[("/projects", "duplicate")])
        initiative = cls(
            id,
            org_id,
            validate_slug(slug),
            bounded_text(name, pointer="/name", minimum=1, maximum=200),
            now,
            goal=goal,
            scope_in=scope_in,
            scope_out=scope_out,
            imported=imported,
            status=parse_enum(InitiativeStatus, status, "/status"),
            current_state=current_state,
        )
        texts = tuple(text for text in (goal, scope_in, scope_out, current_state) if text is not None)
        started = initiative.status.value if initiative.status is not InitiativeStatus.ACTIVE else None
        events = [
            DomainEvent(
                "initiative.created",
                "initiative",
                id,
                {"slug": initiative.slug, "changed": None, "status": started},
                texts,
            )
        ]
        workstreams = [Workstream.join(org_id, id, project_id, now) for project_id in project_ids]
        events.extend(initiative.joined(project_id) for project_id in project_ids)
        return initiative, workstreams, events

    def joined(self, project_id: uuid.UUID) -> DomainEvent:
        return DomainEvent("initiative.project_joined", "initiative", self.id, {"project": str(project_id)})

    def left(self, project_id: uuid.UUID) -> DomainEvent:
        return DomainEvent("initiative.project_left", "initiative", self.id, {"project": str(project_id)})

    def change(self, changes: InitiativeChanges, *, based_on: int | None, reason: TextField) -> list[DomainEvent]:
        require_reason(reason)
        next_version = require_version(self.version, based_on)
        changed: list[str] = []
        texts: list[TextField] = [reason]
        if not isinstance(changes.name, Unset):
            name = bounded_text(changes.name, pointer="/name", minimum=1, maximum=200)
            if name != self.name:
                self.name = name
                changed.append("name")
        if not isinstance(changes.status, Unset):
            status = parse_enum(InitiativeStatus, changes.status, "/status")
            if status is not self.status:
                self.status = status
                changed.append("status")
        for name in _TEXT_FIELDS:
            value: TextField | Unset | None = getattr(changes, name)
            if isinstance(value, Unset) or _same_text(getattr(self, name), value):
                continue
            setattr(self, name, value)
            changed.append(name)
            if value is not None:
                texts.append(value)
        self.version = next_version
        payload: dict[str, Any] = {
            "slug": self.slug,
            "changed": sorted(changed),
            "status": self.status.value if "status" in changed else None,
        }
        return [DomainEvent("initiative.changed", "initiative", self.id, payload, tuple(texts))]


@dataclass(slots=True)
class Workstream:
    """A member project's part of an initiative: owner, state, next step (R22.1)."""

    org_id: uuid.UUID
    initiative_id: uuid.UUID
    project_id: uuid.UUID
    joined_at: dt.datetime
    owner_member_id: uuid.UUID | None = None
    state: WorkstreamState = WorkstreamState.ACTIVE
    next_step: TextField | None = None
    left_at: dt.datetime | None = None
    version: int = 1

    @classmethod
    def join(cls, org_id: uuid.UUID, initiative_id: uuid.UUID, project_id: uuid.UUID, now: dt.datetime) -> Workstream:
        return cls(org_id, initiative_id, project_id, now)

    @property
    def member(self) -> bool:
        return self.left_at is None

    def rejoin(self, now: dt.datetime) -> None:
        if self.member:
            raise ValidationFailed(
                "The project is already a member of the initiative.", errors=[("/project", "member")]
            )
        self.left_at = None
        self.joined_at = now
        self.state = WorkstreamState.ACTIVE
        self.version += 1

    def leave(self, now: dt.datetime) -> None:
        if not self.member:
            raise TransitionNotAllowed("workstream", "left", "leave", ["join"])
        self.left_at = now
        self.version += 1

    def put(
        self,
        *,
        owner_member_id: uuid.UUID | None,
        state: str | WorkstreamState,
        next_step: TextField | None,
        based_on: int | None,
        reason: TextField | None = None,
    ) -> list[DomainEvent]:
        if not self.member:
            raise TransitionNotAllowed("workstream", "left", "change", ["join"])
        next_version = require_version(self.version, based_on)
        self.owner_member_id = owner_member_id
        self.state = parse_enum(WorkstreamState, state, "/state")
        self.next_step = next_step
        self.version = next_version
        payload = {
            "project": str(self.project_id),
            "state": self.state.value,
            "owner": str(owner_member_id) if owner_member_id else None,
        }
        texts = tuple(text for text in (next_step, reason) if text is not None)
        return [DomainEvent("initiative.workstream_changed", "initiative", self.initiative_id, payload, texts)]


@dataclass(slots=True, eq=False)
class InitiativeContract(AggregateRoot[uuid.UUID]):
    """An API, event or version contract every member project respects (R22.1)."""

    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    initiative_id: uuid.UUID
    kind: ContractKind
    name: str
    version_label: str
    owner_project_id: uuid.UUID
    created_at: dt.datetime
    description: TextField | None = None
    version: int = 1

    @classmethod
    def record(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        initiative_id: uuid.UUID,
        kind: str,
        name: str,
        version_label: str,
        owner_project_id: uuid.UUID,
        description: TextField | None,
        now: dt.datetime,
    ) -> tuple[InitiativeContract, list[DomainEvent]]:
        contract = cls(
            id,
            org_id,
            initiative_id,
            parse_enum(ContractKind, kind, "/kind"),
            bounded_text(name, pointer="/name", minimum=1, maximum=200),
            bounded_text(version_label, pointer="/version_label", minimum=1, maximum=60),
            owner_project_id,
            now,
            description,
        )
        return contract, [contract._event(None)]

    def update(
        self,
        *,
        kind: str,
        name: str,
        version_label: str,
        owner_project_id: uuid.UUID,
        description: TextField | None,
        based_on: int | None,
        reason: TextField | None,
    ) -> list[DomainEvent]:
        next_version = require_version(self.version, based_on)
        self.kind = parse_enum(ContractKind, kind, "/kind")
        self.name = bounded_text(name, pointer="/name", minimum=1, maximum=200)
        self.version_label = bounded_text(version_label, pointer="/version_label", minimum=1, maximum=60)
        self.owner_project_id = owner_project_id
        self.description = description
        self.version = next_version
        return [self._event(reason)]

    def _event(self, reason: TextField | None) -> DomainEvent:
        payload = {
            "kind": self.kind.value,
            "name": self.name,
            "version_label": self.version_label,
            "owner_project": str(self.owner_project_id),
        }
        texts = tuple(text for text in (self.description, reason) if text is not None)
        return DomainEvent("initiative.contract_changed", "contract", self.id, payload, texts)


@dataclass(slots=True, eq=False)
class Risk(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    initiative_id: uuid.UUID
    title: str
    likelihood: Level
    impact: Level
    created_at: dt.datetime
    status: RiskStatus = RiskStatus.OPEN
    mitigation: TextField | None = None
    version: int = 1

    @classmethod
    def record(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        initiative_id: uuid.UUID,
        title: str,
        likelihood: str,
        impact: str,
        status: str | None,
        mitigation: TextField | None,
        now: dt.datetime,
    ) -> tuple[Risk, list[DomainEvent]]:
        risk = cls(
            id,
            org_id,
            initiative_id,
            bounded_text(title, pointer="/title", minimum=1, maximum=200),
            parse_enum(Level, likelihood, "/likelihood"),
            parse_enum(Level, impact, "/impact"),
            now,
            parse_enum(RiskStatus, status or RiskStatus.OPEN, "/status"),
            mitigation,
        )
        return risk, [risk._event(None)]

    def update(
        self,
        *,
        title: str,
        likelihood: str,
        impact: str,
        status: str | None,
        mitigation: TextField | None,
        based_on: int | None,
        reason: TextField | None,
    ) -> list[DomainEvent]:
        next_version = require_version(self.version, based_on)
        self.title = bounded_text(title, pointer="/title", minimum=1, maximum=200)
        self.likelihood = parse_enum(Level, likelihood, "/likelihood")
        self.impact = parse_enum(Level, impact, "/impact")
        if status is not None:
            self.status = parse_enum(RiskStatus, status, "/status")
        self.mitigation = mitigation
        self.version = next_version
        return [self._event(reason)]

    def _event(self, reason: TextField | None) -> DomainEvent:
        payload = {"likelihood": self.likelihood.value, "impact": self.impact.value, "status": self.status.value}
        texts = tuple(text for text in (self.mitigation, reason) if text is not None)
        return DomainEvent("initiative.risk_changed", "risk", self.id, payload, texts)
