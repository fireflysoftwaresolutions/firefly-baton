"""Ports of the coordination context (layout.md: ``ClaimScope`` opened by ``ScopeLocks.lock``, ``ClaimRepository``
reads, ``FencingSequence``). Only an open ``ClaimScope`` changes a claim: every state change runs on one, after its
advisory locks are held (ADR 0005)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from baton_server.coordination.domain.claims import Claim, ClaimState, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole


class ClaimScope(Protocol):
    """One locked scope inside the open unit of work."""

    @property
    def scope(self) -> str: ...

    @property
    def decided_at(self) -> dt.datetime:
        """``clock_timestamp()`` read once, right after every scope lock of the transaction was held."""
        ...

    async def candidates(self, request: Claim | None = None) -> list[Claim]:
        """Granted and waiting claims of the scope that could matter to ``request`` (the check candidates plus the
        range under each of its prefixes, waiters included), or all of them when ``request`` is None, each with
        ``session_lease_end``, ``session_live`` and ``carried_until`` filled in."""
        ...

    async def insert(self, claim: Claim) -> None: ...

    async def update(self, claim: Claim) -> None:
        """Write the claim's state, mode, token, times, patterns and links; conditional on its previous state."""
        ...

    async def next_fencing_token(self) -> int:
        """``nextval('fencing_token_seq')``: one global, strictly growing sequence."""
        ...


class ClaimScopes(Protocol):
    async def open(self, org_id: uuid.UUID, scopes: Sequence[str]) -> Mapping[str, ClaimScope]:
        """``pg_advisory_xact_lock`` of each scope's key in ascending key order, then the decision time."""
        ...


@dataclass(frozen=True, slots=True)
class ClaimFilter:
    project_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    kind: ResourceKind | None = None
    states: tuple[ClaimState, ...] = (ClaimState.GRANTED, ClaimState.WAITING)
    source_id: uuid.UUID | None = None
    item_ids: tuple[uuid.UUID, ...] = ()


class ClaimReader(Protocol):
    async def get(self, org_id: uuid.UUID, claim_id: uuid.UUID) -> Claim | None: ...
    async def check_candidates(
        self, org_id: uuid.UUID, source_id: uuid.UUID, prefix_keys: Sequence[str]
    ) -> list[Claim]:
        """P2's one query: live granted claims of the source whose pattern prefix key is one of ``prefix_keys``."""
        ...

    async def list(self, org_id: uuid.UUID, claim_filter: ClaimFilter, page: PageRequest) -> Page[Claim]: ...
    async def scopes_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[str]:
        """Scopes of the session's granted (not carried) and waiting claims."""
        ...

    async def queue(self, org_id: uuid.UUID, claim: Claim) -> list[Claim]:
        """Waiting claims of the claim's scope, in queue order."""
        ...

    async def due_scopes(self, org_id: uuid.UUID, limit: int) -> list[str]:
        """The sweeper's queries of P7 (``FOR UPDATE SKIP LOCKED``), grouped by scope."""
        ...

    async def item_locks(self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID]) -> list[Claim]: ...
    async def locks_on_branch(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID, branch: str, renew_before: dt.datetime
    ) -> list[Claim]:
        """Member-bound locks of the member linked to ``branch`` whose lease ends before ``renew_before`` (P4)."""
        ...


class SessionLeases(Protocol):
    """The sessions row a claim's lease follows (written by the coordination adapter inside the scope lock)."""

    async def extend(
        self, org_id: uuid.UUID, session_id: uuid.UUID, lease_time: dt.timedelta, at: dt.datetime
    ) -> dt.datetime:
        """``lease_end = GREATEST(lease_end, at + lease_time)``; returns the lease end."""
        ...

    async def end(self, org_id: uuid.UUID, session_id: uuid.UUID, at: dt.datetime) -> None:
        """``lease_end = at, state = 'ended'``, run by the first batch of a session end after its scope locks."""
        ...

    async def active(self, org_id: uuid.UUID, session_id: uuid.UUID) -> bool:
        """True when the session is in state ``active`` (a break of an active holder needs a confirmation)."""
        ...


@dataclass(frozen=True, slots=True)
class PathProject:
    """The project a path belongs to (the binding whose prefix covers it) and its coordination policy."""

    project_id: uuid.UUID
    policy: CoordinationPolicy
    archived: bool = False


class Projects(Protocol):
    """What coordination needs of the portfolio, adapted from ``portfolio.application.api`` by the composition root."""

    async def project_of_path(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject | None: ...
    async def project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> PathProject | None: ...
    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None: ...
