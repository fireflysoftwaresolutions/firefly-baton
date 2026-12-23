"""Identity's ports bound to the contexts that answer them.

The portfolio and the inbox depend on identity themselves, so their APIs are looked up when first used
(``Provider``), never while the container builds identity.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence

from pyfly.container import Provider, component

from baton_server.identity.application.ports import MemberNotices, ProjectDirectory, TeamHandover, TeamProject
from baton_server.inbox.application.api import InboxApi, InboxKind
from baton_server.portfolio.application.api import PortfolioApi


@component
class PortfolioProjectDirectory(ProjectDirectory):
    def __init__(self, portfolio: Provider[PortfolioApi]) -> None:
        self._portfolio = portfolio

    async def team_projects(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[TeamProject]:
        found = await self._portfolio.get().team_projects(org_id, team_id)
        return [TeamProject(project.id, project.key, project.archived) for project in found]

    async def projects_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, frozenset[uuid.UUID]]:
        return await self._portfolio.get().projects_of_members(org_id, member_ids)


@component
class PortfolioTeamHandover(TeamHandover):
    def __init__(self, portfolio: Provider[PortfolioApi]) -> None:
        self._portfolio = portfolio

    async def projects_kept_by_grant(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        return await self._portfolio.get().projects_kept_by_grant(org_id, member_id, project_ids)

    async def work_to_hand_over(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> Mapping[str, object]:
        return await self._portfolio.get().work_to_hand_over(org_id, member_ids, project_ids)


@component
class InboxMemberNotices(MemberNotices):
    def __init__(self, inbox: Provider[InboxApi]) -> None:
        self._inbox = inbox

    async def tell(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, summary: str, ref_type: str, ref_id: str
    ) -> None:
        if member_ids:
            await self._inbox.get().notify(
                org_id,
                member_ids=member_ids,
                kind=InboxKind.NOTICE.value,
                ref_type=ref_type,
                ref_id=ref_id,
                summary=summary,
                project_id=None,
            )
