"""What ``postWatchEvents`` reads and writes outside the watch's own rules (ADR 0039 decision 4).

``WatchSequences`` is the device's record of the client sequences baton already took, the idempotency of the
operation; ``shared.persistence.watch`` implements it over ``watch_client_events``. The others are the published
interfaces of portfolio, coordination, execution and the inbox, as ``integration.watch.gateways`` adapts them.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from baton_server.shared.kernel.principal import Principal, ProjectRole


class WatchSequences(Protocol):
    async def seen(self, org_id: uuid.UUID, device_id: uuid.UUID, client_seq: int) -> bool:
        """Record the device's client sequence; False when it was recorded before (a repeated observation)."""
        ...


@dataclass(frozen=True, slots=True)
class WatchedFolder:
    """The project a path of a source belongs to, as the watch needs it: the source's kind, the library a folder
    syncs (``base_uri``, R43.5), and whether the project is archived."""

    project_id: uuid.UUID
    source_kind: str
    archived: bool
    base_uri: str | None = None
    project_name: str | None = None
    """The project's name, for a refusal that names it; not yet sanitized."""


class WatchedSources(Protocol):
    async def folder_of(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> WatchedFolder | None:
        """The project the path of the source belongs to; None for an unknown source or a path no binding holds."""
        ...

    async def roles(self, principal: Principal) -> Mapping[uuid.UUID, ProjectRole]:
        """The caller's role in each project they may see."""
        ...

    async def case_sensitive(self, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        """Whether the project compares paths case-sensitively, for the journal's path index."""
        ...


@dataclass(frozen=True, slots=True)
class HeldBy:
    """Another holder's claim in the way of a watched edit, with the contract's ``Conflict`` body of it."""

    claim_id: uuid.UUID
    project_id: uuid.UUID | None
    member_id: uuid.UUID | None
    session_id: uuid.UUID | None
    holder_name: str
    """The holder as people name them (the member's display name, else the agent's label); not yet sanitized."""
    body: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class EditCheck:
    """One watched path's answer: under an exempt pattern of the project, or the claims of others it conflicts
    with (by path, and by the document it maps to when the folder syncs a library)."""

    path: str
    exempt: bool = False
    held_by: tuple[HeldBy, ...] = field(default=())


class EditConflicts(Protocol):
    async def check(
        self,
        principal: Principal,
        *,
        source_id: uuid.UUID,
        project_id: uuid.UUID,
        paths: Sequence[str],
        documents: Mapping[str, str],
    ) -> list[EditCheck]:
        """Each path of one project's source as an exclusive edit of the whole file: the exclusive and shared claims
        of other members that cover it, or the document ``documents`` maps it to (R47.3, R43.5). One answer per
        path, in the order given. Read-only: nothing is claimed, blocked or reverted."""
        ...


class DeviceSessions(Protocol):
    async def live_on_device(self, principal: Principal, session_id: uuid.UUID) -> bool:
        """Whether the session is a live session of the caller's member on the caller's device (D76)."""
        ...

    async def observer_name(self, principal: Principal) -> str:
        """The device's member as people name them, for the holder's notice; not yet sanitized."""
        ...


class HolderNotices(Protocol):
    async def tell_session(
        self, org_id: uuid.UUID, session_id: uuid.UUID, *, claim_id: uuid.UUID, observer_id: uuid.UUID, listed: str
    ) -> None:
        """A notice in the holder session's next answer that keeps the observing member's id and what they saved,
        worded with the observer's name when it is taken, so an erasure leaves no name behind (D812)."""
        ...

    async def tell_member(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        *,
        claim_id: uuid.UUID,
        project_id: uuid.UUID | None,
        summary: str,
    ) -> None:
        """An inbox notice for the holder member about their claim."""
        ...
