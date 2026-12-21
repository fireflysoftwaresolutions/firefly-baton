"""Ports of the inbox context (layout.md, "Ports per aggregate").

The Database engineer implements ``RequestRepository``, ``InboxRepository`` and ``MentionRepository`` in
``inbox/adapters/persistence``; the identity context's ``IdentityApi`` satisfies ``Directory``. The conventions of
``portfolio.application.ports`` hold: the caller's unit of work, the organization passed explicitly, versioned
saves raising ``StaleVersion``, texts as ``TextField`` values, ``Page`` results from ``page_of``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.inbox.domain.requests import Request, RequestState
from baton_server.shared.kernel.pagination import Page, PageRequest


class Direction(StrEnum):
    SENT = "sent"
    RECEIVED = "received"


@dataclass(frozen=True, slots=True)
class RequestQuery:
    """``listRequests``: sent by ``member_id``, or received by it, its teams or its agents."""

    member_id: uuid.UUID
    direction: Direction | None = None
    team_ids: frozenset[uuid.UUID] = frozenset()
    agent_ids: frozenset[uuid.UUID] = frozenset()
    state: RequestState | None = None
    project_id: uuid.UUID | None = None


class RequestRepository(Protocol):
    async def get(self, org_id: uuid.UUID, request_id: uuid.UUID) -> Request | None: ...
    async def add(self, request: Request) -> None: ...
    async def save(self, request: Request, *, based_on: int) -> None: ...
    async def list(self, org_id: uuid.UUID, query: RequestQuery, page: PageRequest) -> Page[Request]:
        """Newest first by ``(created_at, id)``; with no direction, both sent and received."""
        ...

    async def due(self, org_id: uuid.UUID, now: dt.datetime, limit: int) -> Sequence[Request]:
        """Open requests whose ``due_at`` passed, ``ORDER BY due_at FOR UPDATE SKIP LOCKED`` (the sweeper)."""
        ...


@dataclass(frozen=True, slots=True)
class InboxQuery:
    member_id: uuid.UUID
    done: bool | None = None
    kind: InboxKind | None = None
    project_id: uuid.UUID | None = None
    visible_projects: frozenset[uuid.UUID] | None = None
    """When set, items of other projects are left out (items without a project always stay)."""


class InboxRepository(Protocol):
    async def get(self, org_id: uuid.UUID, item_id: uuid.UUID) -> InboxItem | None: ...
    async def add(self, item: InboxItem) -> None: ...
    async def save(self, item: InboxItem) -> None:
        """Stores ``taken_by_member_id`` and ``done_at`` (personal state; no version)."""
        ...

    async def list(self, org_id: uuid.UUID, query: InboxQuery, page: PageRequest) -> Page[InboxItem]:
        """Newest first by ``created_at``, then id ascending (the contract's ``x-baton-sort`` of ``listInbox``);
        ``done=False`` keeps the open items only."""
        ...

    async def group(self, org_id: uuid.UUID, group_key: str) -> Sequence[InboxItem]:
        """The open items of a team fan-out (``inbox_items_group_ix``)."""
        ...

    async def open_for_ref(self, org_id: uuid.UUID, ref_type: str, ref_id: str) -> Sequence[InboxItem]:
        """Open items pointing at one record (the addressees' copies of a request)."""
        ...

    async def has_open(
        self, org_id: uuid.UUID, member_id: uuid.UUID, kind: InboxKind, ref_type: str, ref_id: str
    ) -> bool: ...
    async def open_count(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int: ...


@dataclass(frozen=True, slots=True)
class MentionTarget:
    """A resolved mention: a member or a team."""

    member_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None


class MentionRepository(Protocol):
    async def replace(
        self, org_id: uuid.UUID, source_type: str, source_id: uuid.UUID, targets: Sequence[MentionTarget]
    ) -> None:
        """The mentions of one source, as of its latest text (``mentions`` rows deleted and inserted)."""
        ...

    async def for_sources(
        self, org_id: uuid.UUID, source_type: str, source_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[MentionTarget]]: ...


class MemberSummary(Protocol):
    @property
    def id(self) -> uuid.UUID: ...
    @property
    def display_name(self) -> str: ...
    @property
    def former(self) -> bool: ...


class Directory(Protocol):
    """The identity context's read side (``IdentityApi``)."""

    async def members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, MemberSummary]: ...
    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Mapping[uuid.UUID, str]: ...
    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]: ...
    async def resolve_handles(
        self, org_id: uuid.UUID, handles: Collection[str], candidates: Collection[uuid.UUID] | None = None
    ) -> Mapping[str, uuid.UUID]: ...
    async def resolve_team_names(self, org_id: uuid.UUID, names: Collection[str]) -> Mapping[str, uuid.UUID]: ...
    async def agent_members(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        """Each agent's member."""
        ...

    async def agents_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
