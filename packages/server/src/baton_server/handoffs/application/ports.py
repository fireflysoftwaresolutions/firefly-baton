"""Ports of the handoffs context: its repository (the Database engineer's adapter in ``adapters/persistence``), and
what it reads of other contexts, bound to their published APIs by ``application.directory``.

Every method runs in the caller's unit of work. ``HandoffRepository.lock`` takes the handoff row ``FOR UPDATE`` and
is called only after the carried claims' scope locks (claims.md P10 step 2, the lock order of data-model.md).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from baton_server.handoffs.domain.handoffs import Handoff, HandoffState
from baton_server.identity.application.api import HistoryOperation, HistoryRead
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole


@dataclass(frozen=True, slots=True)
class HandoffQuery:
    """listHandoffs' filters. ``sent_by_member`` selects the handoffs a member sent; ``received_by_member`` the ones it
    receives (``receiver_member_id``, which a session, agent or "my next session" receiver also sets) or that one of
    ``received_team_ids`` receives; with both set, a handoff matching either is listed. ``visible_project_ids`` limits
    the projects (None: no limit); a handoff without a project always passes it."""

    sent_by_member: uuid.UUID | None = None
    received_by_member: uuid.UUID | None = None
    received_team_ids: frozenset[uuid.UUID] = frozenset()
    project_id: uuid.UUID | None = None
    state: HandoffState | None = None
    pending: bool | None = None
    visible_project_ids: frozenset[uuid.UUID] | None = None


class HandoffRepository(Protocol):
    async def add(self, handoff: Handoff) -> None:
        """Insert the handoffs row and one ``handoff_items`` row per carried claim, item and run."""
        ...

    async def get(self, org_id: uuid.UUID, handoff_id: uuid.UUID) -> Handoff | None:
        """The handoff and what it carries, without a row lock."""
        ...

    async def get_many(self, org_id: uuid.UUID, handoff_ids: Collection[uuid.UUID]) -> list[Handoff]:
        """The handoffs of ``handoff_ids`` that exist, with what they carry, in one read without row locks; unknown
        ids are left out."""
        ...

    async def lock(self, org_id: uuid.UUID, handoff_id: uuid.UUID) -> Handoff | None:
        """The same, with the handoffs row read ``FOR UPDATE``."""
        ...

    async def save(self, handoff: Handoff, *, based_on: int) -> None:
        """Write the mutable columns where the stored version is ``based_on``; another version raises
        ``StaleVersion``."""
        ...

    async def list(self, org_id: uuid.UUID, query: HandoffQuery, page: PageRequest) -> Page[Handoff]:
        """Ordered by ``created_at`` descending, then ``id`` ascending (``x-baton-sort``), keyset pages."""
        ...

    async def due(self, org_id: uuid.UUID, at: dt.datetime, limit: int) -> list[uuid.UUID]:
        """Pending handoffs whose window ended by ``at``, ordered by ``expires_at, id``; no row lock."""
        ...

    async def reminders_due(self, org_id: uuid.UUID, at: dt.datetime, limit: int) -> list[uuid.UUID]:
        """Pending handoffs whose ``next_reminder_at`` is at or before ``at``, ordered by it and ``id``; no row lock."""
        ...

    async def due_organizations(self) -> list[uuid.UUID]:
        """Organizations with a due handoff or reminder (``baton_due_organizations()``)."""
        ...

    async def pending_for(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        team_ids: Collection[uuid.UUID],
        project_id: uuid.UUID | None,
        limit: int,
    ) -> list[Handoff]:
        """Pending handoffs the member or one of its teams receives, in the project (any when None), newest first."""
        ...

    async def accepted_for(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID, since: dt.datetime, limit: int
    ) -> list[Handoff]:
        """Handoffs the member accepted in the project since ``since`` and has not dismissed, newest first."""
        ...

    async def since(
        self,
        org_id: uuid.UUID,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None = None,
        *,
        moment: AsOf | None = None,
    ) -> list[Handoff]:
        """Handoffs created or decided at or after ``since`` in ``project_ids`` (none for an empty collection), the
        member's as sender, receiving member or decider when ``member_id`` is given; newest first by the later of
        the two times, then id. As of ``moment``, as they stood then."""
        ...


class HandoffHistory(Protocol):
    """Handoffs as they stood at a past moment (ADR 0036), through ``AsOfReader`` over ``handoffs`` and
    ``handoff_items`` and their history; a handoff that did not exist then is None."""

    async def get(self, org_id: uuid.UUID, handoff_id: uuid.UUID, *, moment: AsOf) -> Handoff | None: ...
    async def list(
        self, org_id: uuid.UUID, query: HandoffQuery, page: PageRequest, *, moment: AsOf
    ) -> Page[Handoff]: ...


class AgentFacts(Protocol):
    """What a handoff to an agent reads of it (identity's ``Agent``): its person, None for a service account's, and
    its host kind (``direct`` is the person's own record, never a receiver, D729)."""

    @property
    def member_id(self) -> uuid.UUID | None: ...
    @property
    def host_kind(self) -> str: ...


class People(Protocol):
    """Members, teams and agents (identity's ``IdentityApi`` answers it as it is)."""

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, object]: ...
    async def devices(self, org_id: uuid.UUID, device_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, object]:
        """The devices by id, each with its ``name``; unknown ids are absent."""
        ...

    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Mapping[uuid.UUID, str]:
        """Each team of the member with their role there: ``lead``, ``member`` or ``viewer``."""
        ...

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID, *, working: bool = False) -> list[uuid.UUID]:
        """The team's members; with ``working``, its leads and members only (a viewer receives none of the team's
        handoffs, ADR 0048)."""
        ...

    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]: ...
    async def agents(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, AgentFacts]:
        """The agents by id, a person's direct record included; unknown ids are absent."""
        ...

    async def permit_history_read(
        self,
        principal: Principal,
        *,
        subject_member_id: uuid.UUID,
        operation: HistoryOperation,
        filters: Sequence[str],
        reason_header: str | None,
    ) -> HistoryRead | None:
        """D51: 403 for a reader who is neither admin nor auditor, 422 ``reason-required`` without a reason; else the
        read, journaled in its own unit as ``access.member_history_read``."""
        ...


@dataclass(frozen=True, slots=True)
class SessionFacts:
    """A session as a handoff names it: whose it is and its project."""

    id: uuid.UUID
    member_id: uuid.UUID | None
    project_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class RunFacts:
    id: uuid.UUID
    owner_member_id: uuid.UUID | None
    project_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class ItemFacts:
    id: uuid.UUID
    human_id: str
    project_id: uuid.UUID | None


class Sessions(Protocol):
    """Sessions and runs, from execution's ``ExecutionApi``."""

    async def own(self, principal: Principal, session_id: uuid.UUID) -> SessionFacts | None:
        """The caller's own session (its member's, from outside a session); None for any other."""
        ...

    async def refuse_direct_at_mcp(self, principal: Principal, session_id: uuid.UUID) -> None:
        """403 ``forbidden`` when an MCP call with a device token names its person's direct session: the person's
        own session never receives what an agent accepts (contracts/mcp.md "Sessions")."""
        ...

    async def visible(
        self, principal: Principal, session_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, SessionFacts]:
        """Sessions the caller may see; others are absent."""
        ...

    async def runs(self, principal: Principal, run_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, RunFacts]:
        """Runs the caller may see; others are absent."""
        ...

    async def live_runs_of(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[uuid.UUID]:
        """The member's running and blocked runs in the projects (every project when None), by id: what a removal
        hands over (R59.4, UC-22)."""
        ...

    async def hand_over_steps(
        self,
        org_id: uuid.UUID,
        *,
        member_id: uuid.UUID,
        receiver_id: uuid.UUID,
        project_ids: Collection[uuid.UUID] | None,
        attribution: Attribution,
        handoff_id: uuid.UUID | None = None,
    ) -> list[uuid.UUID]:
        """A removal's steps (D190): the member's open steps in other people's runs, in the projects (every project
        when None), go to ``receiver_id`` through the assignment rule as the handoff ``handoff_id``; the steps
        moved."""
        ...

    async def end_member_sessions(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """End every live session of a deactivated member (``member_removed``), after their claims moved."""
        ...


class Items(Protocol):
    """Work items by the human id the API names them with, from work's ``ItemDirectory``."""

    async def by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, ItemFacts]: ...
    async def by_id(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, ItemFacts]: ...
    async def responsible_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[uuid.UUID]:
        """The open items the member or one of their agents is responsible for, in the projects (every project when
        None), by id."""
        ...


class Projects(Protocol):
    """Projects and the caller's project roles, from portfolio's ``PortfolioApi``."""

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]: ...
    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None: ...
    async def window_hours(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> int:
        """The project's acceptance window (``handoff_window_hours`` of its effective policy, R35.3)."""
        ...

    async def works_in(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[uuid.UUID]:
        """The projects that are not archived where the member may work: at least contributor through the owning
        team or a grant (a viewer's role keeps no work there, ADR 0048)."""
        ...


class Inbox(Protocol):
    """The receiver's inbox, through the inbox's ``InboxApi``."""

    async def notify(
        self,
        org_id: uuid.UUID,
        *,
        member_ids: Collection[uuid.UUID],
        kind: str,
        ref_type: str,
        ref_id: str,
        summary: str,
        project_id: uuid.UUID | None,
        group_key: str | None = None,
        exclude: uuid.UUID | None = None,
        ends_at: dt.datetime | None = None,
    ) -> Sequence[object]:
        """``ends_at``: when what the items are about ends on its own (a pending handoff's expiry), which orders the
        inbox (D196)."""
        ...

    async def close(
        self, org_id: uuid.UUID, *, ref_type: str, ref_id: str, taken_by_member_id: uuid.UUID | None = None
    ) -> int:
        """End every open inbox item of the reference; with ``taken_by_member_id``, as taken by that member."""
        ...

    async def withdraw_takes_of(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        project_ids: Collection[uuid.UUID] | None,
        reason: str = "requester_ineligible",
    ) -> int:
        """A removal withdraws the open take requests the member or their agents sent in the projects (every
        project when None, D190); answers how many."""
        ...
