"""The import API's ports: the import jobs and the records they applied (``ImportStore``, written over the
``imports`` and ``import_records`` tables in ``shared.persistence``), and what an applied record becomes in the
other contexts (``ImportTargets``, implemented in ``integration.devkit.gateways`` over each context's published
application API, never its repositories).

Every port method runs inside the open unit of the command that calls it: an import batch is one READ COMMITTED
transaction (data-model.md, "Transactions per command").
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol

from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True, slots=True)
class NewImport:
    org_id: uuid.UUID
    id: uuid.UUID
    source_ref: str
    source_commit: str | None
    dry_run: bool
    identity_map: Mapping[str, Any]
    started_by_member_id: uuid.UUID
    source_system: str = "devkit"


@dataclass(frozen=True, slots=True)
class ImportRow:
    org_id: uuid.UUID
    id: uuid.UUID
    source_system: str
    source_ref: str
    source_commit: str | None
    dry_run: bool
    state: str
    identity_map: Mapping[str, Any]
    report: Mapping[str, Any]
    started_by_member_id: uuid.UUID
    created_at: dt.datetime
    completed_at: dt.datetime | None


@dataclass(frozen=True, slots=True)
class RecordVersion:
    """The highest version of one source id this organization has applied."""

    source_id: str
    source_version: int
    content_sha256: bytes
    target_id: uuid.UUID
    record_kind: str


@dataclass(frozen=True, slots=True)
class AppliedRecord:
    org_id: uuid.UUID
    source_id: str
    source_version: int
    record_kind: str
    target_id: uuid.UUID
    import_id: uuid.UUID
    content_sha256: bytes
    source_system: str = "devkit"


class ImportStore(Protocol):
    async def open(self, new: NewImport) -> ImportRow:
        """Insert the job in state ``open``; ``Conflict`` (``conflict``) when the organization already has an open
        import (C-MG-03, the partial unique index on open imports)."""
        ...

    async def get(self, org_id: uuid.UUID, import_id: uuid.UUID, *, for_update: bool = False) -> ImportRow | None:
        """``for_update`` locks the row, which serializes the batches of one import."""
        ...

    async def page(
        self, org_id: uuid.UUID, request: PageRequest, *, started_by: uuid.UUID | None = None
    ) -> Page[ImportRow]:
        """Newest first: ``created_at`` descending, then ``id`` ascending (the operation's ``x-baton-sort``);
        ``started_by`` keeps one member's imports only (a member who is not an admin lists their own)."""
        ...

    def savepoint(self) -> AbstractAsyncContextManager[None]:
        """A savepoint in the open unit: an exception inside it rolls back what the block wrote and propagates,
        and the unit stays usable, so one refused record does not undo its batch."""
        ...

    async def save_report(self, org_id: uuid.UUID, import_id: uuid.UUID, report: Mapping[str, Any]) -> None: ...

    async def finish(
        self, org_id: uuid.UUID, import_id: uuid.UUID, *, state: str, report: Mapping[str, Any]
    ) -> ImportRow:
        """Set the final state and report and ``completed_at = now()``."""
        ...

    async def latest(
        self, org_id: uuid.UUID, source_system: str, source_ids: Sequence[str]
    ) -> Mapping[str, RecordVersion]:
        """The highest applied version of each source id that has one."""
        ...

    async def add_records(self, records: Sequence[AppliedRecord]) -> None:
        """Insert, ``ON CONFLICT DO NOTHING`` on the primary key."""
        ...


@dataclass(frozen=True, slots=True)
class History:
    """One devkit changelog entry, with its actor mapped to a member or placeholder id (never the identity text)."""

    version: int | None
    original_time: dt.datetime
    original_member: uuid.UUID | None
    change: str
    why: str | None


@dataclass(frozen=True, slots=True)
class Applied:
    """What a target did with a record: ``created`` or ``updated`` the record ``target_id``, or found it
    ``unchanged``."""

    outcome: str
    target_id: uuid.UUID
    confirmed: bool | None = None  # a lesson: stored confirmed by the importing member (D67), or not
    notes: tuple[str, ...] = ()  # parts of the record baton does not keep, for the report's problems


@dataclass(frozen=True, slots=True)
class Identity:
    member_id: uuid.UUID
    device_id: uuid.UUID
    placeholder: bool


@dataclass(frozen=True, slots=True)
class Scope:
    """Where a record belongs, resolved: a project, an initiative, or the organization (a global lesson)."""

    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class Target:
    """The common part of every record a target applies: who imports, the import, the source and its history."""

    principal: Principal
    import_id: uuid.UUID
    source_id: str
    source_version: int
    original_time: dt.datetime | None
    original_member: uuid.UUID | None
    history: Sequence[History] = field(default_factory=tuple[History, ...])


class ImportTargets(Protocol):
    """The other contexts, as the appliers see them. Each method is an upsert by the devkit key in its payload."""

    async def retention_months(self, org_id: uuid.UUID) -> int:
        """The organization's journal retention (R32.11 counts imported history older than it)."""
        ...

    async def identities(
        self, principal: Principal, identities: Sequence[str], identity_map: Mapping[str, Mapping[str, str]]
    ) -> Mapping[str, Identity]: ...

    async def resolve_projects(self, principal: Principal, keys: Sequence[str]) -> Mapping[str, uuid.UUID]:
        """Projects imported by key so far (this import or an earlier one)."""
        ...

    async def resolve_initiatives(self, principal: Principal, slugs: Sequence[str]) -> Mapping[str, uuid.UUID]: ...

    async def project(self, target: Target, payload: Mapping[str, Any]) -> Applied: ...

    async def note(self, target: Target, project_id: uuid.UUID, payload: Mapping[str, Any]) -> Applied: ...

    async def initiative(
        self, target: Target, payload: Mapping[str, Any], project_ids: Sequence[uuid.UUID]
    ) -> Applied: ...

    async def item(
        self, target: Target, scope: Scope, payload: Mapping[str, Any], assignee: uuid.UUID | None
    ) -> Applied: ...

    async def plan(self, target: Target, scope: Scope, payload: Mapping[str, Any]) -> Applied: ...

    async def lesson(
        self, target: Target, scope: Scope, payload: Mapping[str, Any], author: uuid.UUID | None
    ) -> Applied: ...

    async def delivery_policy(self, target: Target, scope: Scope, payload: Mapping[str, Any]) -> Applied: ...

    async def session_line(self, target: Target, scope: Scope, payload: Mapping[str, Any]) -> Applied: ...

    async def operation(self, target: Target, payload: Mapping[str, Any]) -> Applied: ...


class ImportJournal(Protocol):
    """The import's own entries on the organization chain (events.md): ``import.started``, ``import.completed``
    and one ``imported.audit_record`` per verified devkit audit record."""

    async def started(self, principal: Principal, import_id: uuid.UUID, *, dry_run: bool, map_sha256: str) -> None: ...

    async def completed(
        self, principal: Principal, import_id: uuid.UUID, *, dry_run: bool, counts: Mapping[str, int]
    ) -> None: ...

    async def audit_records(
        self, principal: Principal, import_id: uuid.UUID, payloads: Sequence[Mapping[str, Any]]
    ) -> list[uuid.UUID]:
        """One entry per payload, in order, appended together; -> their entry ids."""
        ...
