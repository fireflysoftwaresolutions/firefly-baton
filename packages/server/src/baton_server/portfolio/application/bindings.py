"""The portfolio's ports bound to the contexts that answer them.

Identity answers ``Directory`` as it is. Knowledge, work and the inbox depend on the portfolio themselves, so their
answers are looked up when first used (``Provider``), never while the container builds the portfolio.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence

from pyfly.container import Provider, bean, component, configuration

from baton_server.coordination.application.api import (
    ClaimFilter,
    ClaimState,
    CoordinationApi,
    LeaseClass,
    ResourceKind,
)
from baton_server.execution.application.api import ExecutionApi
from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.api import InboxApi
from baton_server.journal.application.api import AsOf
from baton_server.knowledge.application.api import KnowledgeApi
from baton_server.portfolio.application.ports import (
    Blocking,
    Directory,
    HandOverSources,
    HeldClaims,
    InitiativeProgress,
    InitiativeProgressSource,
    Mentions,
    MilestoneCounts,
    MilestoneProgress,
    NoteFacts,
    NoteFactsSource,
    WorkInFlight,
)
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.api import ItemDirectory, WorkApi


@configuration
class PortfolioBindings:
    @bean
    def portfolio_directory(self, identity: IdentityApi) -> Directory:
        return identity


@component
class KnowledgeNoteFacts(NoteFactsSource):
    def __init__(self, knowledge: Provider[KnowledgeApi]) -> None:
        self._knowledge = knowledge

    async def note_facts(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None) -> NoteFacts:
        return await self._knowledge.get().note_facts.note_facts(org_id, project_id, moment=moment)


@component
class WorkInitiativeProgress(InitiativeProgressSource):
    def __init__(self, work: Provider[WorkApi]) -> None:
        self._work = work

    async def initiative_progress(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> InitiativeProgress:
        progress = await self._work.get().initiative_progress(org_id, initiative_id, moment=moment)
        return InitiativeProgress(progress.items_open, progress.items_done)


@component
class InboxMentions(Mentions):
    def __init__(self, inbox: Provider[InboxApi]) -> None:
        self._inbox = inbox

    async def mention(
        self,
        principal: Principal,
        *,
        source_type: str,
        source_id: uuid.UUID,
        text: str,
        project_id: uuid.UUID | None,
        ref: str,
        written: str | None = None,
    ) -> None:
        await self._inbox.get().mention(
            principal,
            source_type=source_type,
            source_id=source_id,
            text=text,
            project_id=project_id,
            ref=ref,
            written=written,
        )


@component
class WorkMilestoneProgress(MilestoneProgress):
    """A milestone's items, counted by the work context over the reader's visible projects."""

    def __init__(self, work: Provider[WorkApi]) -> None:
        self._work = work

    async def milestone_counts(
        self, principal: Principal, milestone_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, MilestoneCounts]:
        return await self._work.get().milestone_counts(principal, milestone_ids, moment=moment)

    async def open_milestone_items(
        self, org_id: uuid.UUID, project_id: uuid.UUID, milestone_id: uuid.UUID
    ) -> Sequence[str]:
        return await self._work.get().open_milestone_items(org_id, project_id, milestone_id)


@component
class ProjectWorkInFlight(WorkInFlight):
    """Held claims and item locks from coordination, running and blocked runs from execution (R58.4)."""

    def __init__(
        self, coordination: Provider[CoordinationApi], execution: Provider[ExecutionApi], work: Provider[WorkApi]
    ) -> None:
        self._coordination = coordination
        self._execution = execution
        self._work = work

    async def blocking(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Blocking:
        claims: list[uuid.UUID] = []
        locked: list[uuid.UUID] = []
        page = PageRequest(limit=500)
        while True:
            found = await self._coordination.get().claims_of(
                org_id, ClaimFilter(project_id=project_id, states=(ClaimState.GRANTED,)), page
            )
            for claim in found.items:
                if claim.kind is ResourceKind.ITEM and claim.item_id is not None:
                    locked.append(claim.item_id)
                else:
                    claims.append(claim.id)
            if found.next_cursor is None:
                break
            page = PageRequest.of(500, found.next_cursor)
        items = await self._work.get().summaries(org_id, locked)
        runs = await self._execution.get().runs_in_flight(org_id, project_id)
        return Blocking(
            claims=tuple(sorted(claims, key=str)),
            locks=tuple(sorted(items[item].human_id for item in locked if item in items)),
            runs=tuple(sorted(runs, key=str)),
        )


@component
class ContextHandOverSources(HandOverSources):
    """A handover's work from the contexts that hold it (each reads the portfolio, so each is looked up when used)."""

    def __init__(
        self,
        work: Provider[WorkApi],
        items: Provider[ItemDirectory],
        coordination: Provider[CoordinationApi],
        execution: Provider[ExecutionApi],
        inbox: Provider[InboxApi],
    ) -> None:
        self._work = work
        self._items = items
        self._coordination = coordination
        self._execution = execution
        self._inbox = inbox

    async def open_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[str]:
        ids = await self._items.get().responsible_items(org_id, member_id, project_ids)
        found = await self._work.get().summaries(org_id, ids)
        return sorted(found[item].human_id for item in ids if item in found)

    async def held_claims(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> HeldClaims:
        coordination = self._coordination.get()
        carried = set(await coordination.member_claim_ids(org_id, member_id, project_ids))
        claims: list[uuid.UUID] = []
        parked: list[uuid.UUID] = []
        locked: list[uuid.UUID] = []
        page = PageRequest(limit=500)
        while carried:
            found = await coordination.claims_of(
                org_id, ClaimFilter(member_id=member_id, states=(ClaimState.GRANTED,)), page
            )
            for claim in found.items:
                if claim.id not in carried:
                    continue
                if claim.kind is ResourceKind.ITEM and claim.item_id is not None:
                    locked.append(claim.item_id)
                elif claim.lease_class is LeaseClass.PARKED:
                    parked.append(claim.id)
                else:
                    claims.append(claim.id)
            if found.next_cursor is None:
                break
            page = PageRequest.of(500, found.next_cursor)
        items = await self._work.get().summaries(org_id, locked)
        return HeldClaims(
            locks=tuple(sorted(items[item].human_id for item in locked if item in items)),
            claims=tuple(sorted(claims, key=str)),
            parked=tuple(sorted(parked, key=str)),
        )

    async def steps_in_others_runs(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        execution = self._execution.get()
        owned = set(await execution.live_runs_of_member(org_id, member_id, project_ids))
        held = await execution.open_steps_of(org_id, [member_id], project_ids)
        return [step.step_id for step in held if step.run_id not in owned]

    async def take_requests(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        return [request.id for request in await self._inbox.get().open_takes_by(org_id, member_id, project_ids)]

    async def runs_owned(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        return await self._execution.get().live_runs_of_member(org_id, member_id, project_ids)
