"""The project registry (R21.1, R21.5): one project per devkit project id, one owning team, a visibility."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot

from baton_protocol.problems import ProblemType
from baton_server.portfolio.domain.values import UNSET, Unset, bounded_text, bounded_words, parse_enum
from baton_server.shared.kernel.errors import Conflict, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent
from baton_server.shared.kernel.versions import require_version

PROJECT_KEY: Final = re.compile(r"^(_local/[a-z0-9._-]+|[a-z0-9._-]+(/[a-z0-9._-]+){1,6})$")
COMMAND_NAME: Final = re.compile(r"^[a-z0-9_]{1,40}$")
MAX_COMMANDS: Final = 30
MAX_COMMAND_LENGTH: Final = 1000


class ProjectStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    BLOCKED = "blocked"
    DONE = "done"
    ARCHIVED = "archived"


class Priority(StrEnum):
    HIGH = "high"
    NORMAL = "normal"
    LOW = "low"


class Visibility(StrEnum):
    ORGANIZATION = "organization"
    TEAM = "team"


def validate_key(key: str) -> str:
    if not PROJECT_KEY.match(key) or any(segment in (".", "..") for segment in key.split("/")):
        raise ValidationFailed(
            "A project key is owner/repo, <host>/<group>/<repo> or _local/<name>, in lowercase.",
            errors=[("/key", "not a project key")],
        )
    return key


def validate_commands(commands: dict[str, Any]) -> dict[str, str]:
    """Named commands (build, test, lint): snake_case names, so the journal payload stays canonical."""
    if len(commands) > MAX_COMMANDS:
        raise ValidationFailed(f"At most {MAX_COMMANDS} commands.", errors=[("/commands", "too many")])
    kept: dict[str, str] = {}
    for name, value in commands.items():
        if not COMMAND_NAME.match(name):
            raise ValidationFailed(
                "Command names are 1 to 40 lowercase letters, digits or '_'.", errors=[(f"/commands/{name}", "name")]
            )
        if not isinstance(value, str):
            raise ValidationFailed("A command is a string.", errors=[(f"/commands/{name}", "not a string")])
        kept[name] = bounded_text(value, pointer=f"/commands/{name}", minimum=1, maximum=MAX_COMMAND_LENGTH)
    return kept


def _optional_text(value: str | None, pointer: str, maximum: int) -> str | None:
    return None if value is None else bounded_text(value, pointer=pointer, minimum=1, maximum=maximum)


@dataclass(frozen=True, slots=True)
class ProjectChanges:
    """The fields of ``updateProject``; ``UNSET`` leaves a field as it is, ``None`` clears a nullable one."""

    name: str | Unset = UNSET
    team_id: uuid.UUID | Unset = UNSET
    visibility: str | Unset = UNSET
    status: str | Unset = UNSET
    priority: str | Unset = UNSET
    milestone: str | Unset | None = UNSET
    due_date: dt.date | Unset | None = UNSET
    tags: list[str] | Unset = UNSET
    stack: list[str] | Unset = UNSET
    commands: dict[str, Any] | Unset = UNSET
    default_branch: str | Unset = UNSET
    remote_url: str | Unset = UNSET


# Fields whose new value project.changed carries (contracts/events.md); the others are listed by name only.
_PAYLOAD_VALUES: Final = frozenset(
    {"status", "priority", "milestone", "due_date", "tags", "stack", "commands", "default_branch", "team", "visibility"}
)


def _payload_value(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, StrEnum):
        return value.value
    return value


@dataclass(slots=True, eq=False)
class Project(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    key: str
    name: str
    team_id: uuid.UUID
    visibility: Visibility
    created_at: dt.datetime
    status: ProjectStatus = ProjectStatus.ACTIVE
    priority: Priority = Priority.NORMAL
    milestone: str | None = None
    due_date: dt.date | None = None
    tags: list[str] = field(default_factory=list[str])
    stack: list[str] = field(default_factory=list[str])
    commands: dict[str, str] = field(default_factory=dict[str, str])
    remote_url: str | None = None
    default_branch: str | None = None
    imported: bool = False
    archived_at: dt.datetime | None = None
    version: int = 1

    @classmethod
    def register(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        key: str,
        name: str,
        team_id: uuid.UUID,
        visibility: Visibility | str,
        now: dt.datetime,
        remote_url: str | None = None,
        default_branch: str | None = None,
        stack: list[str] | None = None,
        commands: dict[str, Any] | None = None,
        tags: list[str] | None = None,
        imported: bool = False,
    ) -> tuple[Project, list[DomainEvent]]:
        project = cls(
            id=id,
            org_id=org_id,
            key=validate_key(key),
            name=bounded_text(name, pointer="/name", minimum=1, maximum=200),
            team_id=team_id,
            visibility=parse_enum(Visibility, visibility, "/visibility"),
            created_at=now,
            tags=bounded_words(tags or [], pointer="/tags", maximum_items=30, maximum_length=50),
            stack=bounded_words(stack or [], pointer="/stack", maximum_items=30, maximum_length=40),
            commands=validate_commands(commands or {}),
            remote_url=_optional_text(remote_url, "/remote_url", 2048),
            default_branch=_optional_text(default_branch, "/default_branch", 255),
            imported=imported,
        )
        event = DomainEvent(
            "project.registered",
            "project",
            project.id,
            {"key": project.key, "team": str(team_id), "visibility": project.visibility.value},
        )
        return project, [event]

    @property
    def archived(self) -> bool:
        return self.status is ProjectStatus.ARCHIVED

    def ensure_writable(self) -> None:
        """An archived project accepts no claims and no writes except unarchive (R21.5)."""
        if self.archived:
            raise Conflict(ProblemType.ARCHIVED_PROJECT, "The project is archived; unarchive it first.")

    def change(self, changes: ProjectChanges, *, based_on: int | None) -> list[DomainEvent]:
        self.ensure_writable()
        next_version = require_version(self.version, based_on)
        updates: dict[str, Any] = {}
        if not isinstance(changes.name, Unset):
            updates["name"] = bounded_text(changes.name, pointer="/name", minimum=1, maximum=200)
        if not isinstance(changes.team_id, Unset):
            updates["team_id"] = changes.team_id
        if not isinstance(changes.visibility, Unset):
            updates["visibility"] = parse_enum(Visibility, changes.visibility, "/visibility")
        if not isinstance(changes.status, Unset):
            status = parse_enum(ProjectStatus, changes.status, "/status")
            if status is ProjectStatus.ARCHIVED:
                raise ValidationFailed("Archive a project with its archive action.", errors=[("/status", "archived")])
            updates["status"] = status
        if not isinstance(changes.priority, Unset):
            updates["priority"] = parse_enum(Priority, changes.priority, "/priority")
        if not isinstance(changes.milestone, Unset):
            updates["milestone"] = _optional_text(changes.milestone, "/milestone", 200)
        if not isinstance(changes.due_date, Unset):
            updates["due_date"] = changes.due_date
        if not isinstance(changes.tags, Unset):
            updates["tags"] = bounded_words(changes.tags, pointer="/tags", maximum_items=30, maximum_length=50)
        if not isinstance(changes.stack, Unset):
            updates["stack"] = bounded_words(changes.stack, pointer="/stack", maximum_items=30, maximum_length=40)
        if not isinstance(changes.commands, Unset):
            updates["commands"] = validate_commands(changes.commands)
        if not isinstance(changes.default_branch, Unset):
            updates["default_branch"] = _optional_text(changes.default_branch, "/default_branch", 255)
        if not isinstance(changes.remote_url, Unset):
            updates["remote_url"] = _optional_text(changes.remote_url, "/remote_url", 2048)
        changed = sorted(name for name, value in updates.items() if getattr(self, name) != value)
        for name in changed:
            setattr(self, name, updates[name])
        self.version = next_version
        payload: dict[str, Any] = {"changed": [_wire_name(name) for name in changed]}
        for name in changed:
            if _wire_name(name) in _PAYLOAD_VALUES:
                payload[_wire_name(name)] = _payload_value(updates[name])
        payload["changed"] = sorted(payload["changed"])
        return [DomainEvent("project.changed", "project", self.id, payload)]

    def archive(self, now: dt.datetime) -> list[DomainEvent]:
        if self.archived:
            raise TransitionNotAllowed("project", self.status.value, "archive", ["unarchive"])
        self.status = ProjectStatus.ARCHIVED
        self.archived_at = now
        self.version += 1
        return [DomainEvent("project.archived", "project", self.id)]

    def unarchive(self) -> list[DomainEvent]:
        if not self.archived:
            raise TransitionNotAllowed("project", self.status.value, "unarchive", ["archive"])
        self.status = ProjectStatus.ACTIVE
        self.archived_at = None
        self.version += 1
        return [DomainEvent("project.unarchived", "project", self.id)]


def _wire_name(attribute: str) -> str:
    return "team" if attribute == "team_id" else attribute
