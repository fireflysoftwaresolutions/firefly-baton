"""What the handoffs context reads of other contexts, through their published APIs only (overview, "Context map").

Identity answers ``People`` and the inbox ``Inbox`` as they are (``HandoffBindings``); execution's sessions and runs,
work's items and portfolio's projects go through the adapters below, which keep only what a handoff needs.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping

from pyfly.container import bean, configuration, service

from baton_server.execution.application.api import ExecutionApi
from baton_server.handoffs.application.ports import (
    Inbox,
    ItemFacts,
    Items,
    People,
    Projects,
    RunFacts,
    SessionFacts,
    Sessions,
)
from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.api import InboxApi
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.principal import Principal, ProjectRole
from baton_server.work.application.api import ItemDirectory

DEFAULT_WINDOW_HOURS = 16


@configuration
class HandoffBindings:
    @bean
    def handoff_people(self, identity: IdentityApi) -> People:
        return identity

    @bean
    def handoff_inbox(self, inbox: InboxApi) -> Inbox:
        return inbox


@service
class HandoffSessions(Sessions):
    def __init__(self, execution: ExecutionApi) -> None:
        self._execution = execution

    async def own(self, principal: Principal, session_id: uuid.UUID) -> SessionFacts | None:
        found = await self._execution.own_session(principal, session_id)
        return SessionFacts(found.session_id, found.member_id, found.project_id) if found is not None else None

    async def refuse_direct_at_mcp(self, principal: Principal, session_id: uuid.UUID) -> None:
        await self._execution.refuse_direct_at_mcp(principal, session_id)

    async def visible(
        self, principal: Principal, session_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, SessionFacts]:
        found = await self._execution.describe(principal, "session", session_ids)
        return {key: SessionFacts(key, node.member_id, node.project_id) for key, node in found.items()}

    async def runs(self, principal: Principal, run_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, RunFacts]:
        found = await self._execution.describe(principal, "run", run_ids)
        return {key: RunFacts(key, node.member_id, node.project_id) for key, node in found.items()}

    async def live_runs_of(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[uuid.UUID]:
        return list(await self._execution.live_runs_of_member(org_id, member_id, project_ids))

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
        return await self._execution.hand_over_steps(
            org_id,
            member_id=member_id,
            receiver_id=receiver_id,
            project_ids=project_ids,
            attribution=attribution,
            handoff_id=handoff_id,
        )

    async def end_member_sessions(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        return await self._execution.end_member_sessions(org_id, member_id)


@service
class HandoffItems(Items):
    def __init__(self, directory: ItemDirectory) -> None:
        self._directory = directory

    async def by_human_id(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, ItemFacts]:
        if not human_ids:
            return {}
        found = await self._directory.items_by_human_id(org_id, human_ids)
        return {human: ItemFacts(item.id, item.human_id, item.project_id) for human, item in found.items()}

    async def by_id(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, ItemFacts]:
        if not item_ids:
            return {}
        found = await self._directory.item_summaries(org_id, list(item_ids))
        return {key: ItemFacts(item.id, item.human_id, item.project_id) for key, item in found.items()}

    async def responsible_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[uuid.UUID]:
        return list(await self._directory.responsible_items(org_id, member_id, project_ids))


@service
class HandoffProjects(Projects):
    def __init__(self, portfolio: PortfolioApi) -> None:
        self._portfolio = portfolio

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        return await self._portfolio.visible_projects(principal)

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        return (await self._portfolio.roles(principal)).get(project_id)

    async def window_hours(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> int:
        values = (await self._portfolio.effective_policy(org_id, project_id)).values
        return int(values.get("handoff_window_hours", DEFAULT_WINDOW_HOURS))

    async def works_in(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[uuid.UUID]:
        """The projects of the member's teams and grants where that role is at least contributor."""
        held = (await self._portfolio.projects_of_members(org_id, [member_id])).get(member_id, frozenset())
        working: set[uuid.UUID] = set()
        for project_id in sorted(held, key=str):
            if member_id in await self._portfolio.members_with_role(
                org_id, project_id, ProjectRole.CONTRIBUTOR, among=[member_id]
            ):
                working.add(project_id)
        return frozenset(working)
