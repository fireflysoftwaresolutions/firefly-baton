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
from collections.abc import Collection, Mapping, Sequence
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
    version: int  # raised by updateImport and by the erasure that rewrites the identity map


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
        """Insert the job in state ``open``; ``Conflict`` (``import-open``) when the organization already has an open
        import (C-MG-03, the partial unique index on open imports)."""
        ...

    async def open_import(self, org_id: uuid.UUID) -> ImportRow | None:
        """The organization's open import, if it has one."""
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

    async def replace_map(self, org_id: uuid.UUID, import_id: uuid.UUID, identity_map: Mapping[str, Any]) -> ImportRow:
        """Set the identity map and raise the version by one (updateImport); the caller holds the row's lock."""
        ...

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

    async def chain_heads(self, org_id: uuid.UUID, chains: Sequence[str]) -> Mapping[str, tuple[int, str]]:
        """The furthest record of each of these devkit audit chains the organization applied, as (position, hash):
        the heads its imports that are not dry runs reached (an abandoned one's included: what its batches applied
        stays). A chain no such import reached is absent (C-MG-04)."""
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
class LessonReach:
    """Whom an imported lesson reaches (R32.13): once confirmed, everyone who may see its scope (``Scope()`` is
    the organization's); until then only its author's agents, or no one when its author is a placeholder or devkit
    names none (``placeholder``). A lesson devkit archived or retired reaches no one: baton stores it and never
    recalls it, so the report counts it apart (``archived``, D444)."""

    scope: Scope
    placeholder: bool
    archived: bool = False


@dataclass(frozen=True, slots=True)
class Applied:
    """What a target did with a record: ``created`` or ``updated`` the record ``target_id``, or found it
    ``unchanged``."""

    outcome: str
    target_id: uuid.UUID
    confirmed: bool | None = None  # a lesson: stored confirmed by the importing member (D67), or not
    notes: tuple[str, ...] = ()  # parts of the record baton does not keep, for the report's problems
    reach: LessonReach | None = None  # a lesson: whom it reaches


@dataclass(frozen=True, slots=True)
class Audience:
    """Whom confirmed lessons reach (D98): how many people may see at least one of their projects, and the names of
    those projects; ``organization`` when a lesson belongs to the whole organization."""

    people: int
    projects: tuple[str, ...]
    organization: bool = False


@dataclass(frozen=True, slots=True)
class Identity:
    member_id: uuid.UUID
    device_id: uuid.UUID
    placeholder: bool


@dataclass(frozen=True, slots=True)
class Person:
    """A member as a problem names them (the contract's ``MemberRef``)."""

    display_name: str
    former: bool = False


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

    async def person(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Person | None:
        """The member who started an import, as ``import-open`` names them; None for an unknown id."""
        ...

    async def people_named(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Person]:
        """The members these ids name, in one read, ``former`` when deactivated or erased; unknown ids left out."""
        ...

    async def members_named(self, org_id: uuid.UUID, entries: Mapping[str, str]) -> Mapping[str, uuid.UUID]:
        """The active person each identity map entry's reference (a handle, or an ``mbr_`` TypeID, by identity) names,
        as a batch resolves the entry, in one read; an entry that names none is left out, and a handle two active
        people share answers 422 validation at its entry, naming each of them."""
        ...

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

    async def plan(
        self, target: Target, scope: Scope, payload: Mapping[str, Any], approver: uuid.UUID | None
    ) -> Applied:
        """``approver``: the member who approved an approved plan (D393)."""
        ...

    async def lesson(
        self, target: Target, scope: Scope, payload: Mapping[str, Any], author: uuid.UUID | None
    ) -> Applied: ...

    async def delivery_policy(self, target: Target, scope: Scope, payload: Mapping[str, Any]) -> Applied: ...

    async def session_line(self, target: Target, scope: Scope, payload: Mapping[str, Any]) -> Applied: ...

    async def operation(self, target: Target, payload: Mapping[str, Any]) -> Applied: ...

    async def lesson_audience(self, principal: Principal, scopes: Sequence[Scope]) -> Audience:
        """Whom lessons of these scopes reach once confirmed, counted now: the people who may see at least one of
        their projects (an initiative's: its member projects), the importer included, auditors and former members
        not; every such person of the organization for its own lessons (``Scope()``)."""
        ...


class ImportJournal(Protocol):
    """The import's own entries on the organization chain (events.md): ``import.started``, ``import.map_changed``,
    ``import.completed`` or
    ``import.abandoned``, and one ``imported.audit_record`` per devkit audit record it imports."""

    async def started(self, principal: Principal, import_id: uuid.UUID, *, dry_run: bool, map_sha256: str) -> None: ...

    async def map_changed(
        self,
        principal: Principal,
        import_id: uuid.UUID,
        *,
        dry_run: bool,
        map_sha256: str,
        added: int,
        removed: int,
        remapped: int,
    ) -> None:
        """``import.map_changed``: the new map's digest and how many identities it adds, drops and remaps; never an
        identity."""
        ...

    async def ended(
        self,
        principal: Principal,
        import_id: uuid.UUID,
        *,
        state: str,
        dry_run: bool,
        counts: Mapping[str, int],
        unverified: int,
    ) -> None:
        """``import.completed`` (``state`` completed) or ``import.abandoned`` (abandoned), with the counts and the
        audit records baton could not verify."""
        ...

    async def audit_records(
        self, principal: Principal, import_id: uuid.UUID, payloads: Sequence[Mapping[str, Any]]
    ) -> list[uuid.UUID]:
        """One entry per payload, in order, appended together; -> their entry ids."""
        ...
