"""The open work a person hands over when they lose their role in projects (R58.3, R59.4, D146, D190).

``work_to_hand_over`` is the one read behind both previews: a project's move to another team (``previewProjectMove``,
here) and a member's removal from a team (identity's ``previewTeamMemberRemoval``, through ``PortfolioApi``). For
each person it lists, from the contexts that hold them, their open items, their item locks, their other live claims,
the claims parked for them, the steps they hold in other people's runs (which the removal reassigns) and their open
take requests (which the removal withdraws); the rest moves as one handoff per person.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from pyfly.container import service

from baton_server.portfolio.application.access import require_scope
from baton_server.portfolio.application.ports import HandOverSources
from baton_server.portfolio.application.services import PortfolioService
from baton_server.shared.kernel.errors import Forbidden, NotFound
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope


@dataclass(frozen=True, slots=True)
class PersonWork:
    """One person's open work in the projects concerned (``WorkToHandOver.people``)."""

    member_id: uuid.UUID
    items: tuple[str, ...] = ()
    locks: tuple[str, ...] = ()
    claims: tuple[uuid.UUID, ...] = ()
    parked_claims: tuple[uuid.UUID, ...] = ()
    running_steps: tuple[uuid.UUID, ...] = ()
    take_requests: tuple[uuid.UUID, ...] = ()


@service
class ProjectMoves:
    def __init__(self, portfolio: PortfolioService, sources: HandOverSources | None = None) -> None:
        self._portfolio = portfolio
        self._sources = sources

    def _require_sources(self) -> HandOverSources:
        if self._sources is None:
            raise LookupError("the portfolio was built without the contexts that hold the work")
        return self._sources

    async def work_to_hand_over(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> list[PersonWork]:
        """Each member's open work in the projects, by member id (the bodies put them in name order)."""
        sources = self._require_sources()
        projects = sorted(set(project_ids), key=str)
        found: list[PersonWork] = []
        for member_id in sorted(set(member_ids), key=str):
            held = await sources.held_claims(org_id, member_id, projects)
            found.append(
                PersonWork(
                    member_id,
                    items=tuple(await sources.open_items(org_id, member_id, projects)),
                    locks=held.locks,
                    claims=held.claims,
                    parked_claims=held.parked,
                    running_steps=tuple(await sources.steps_in_others_runs(org_id, member_id, projects)),
                    take_requests=tuple(await sources.take_requests(org_id, member_id, projects)),
                )
            )
        return found

    async def preview_move(self, principal: Principal, project_id: uuid.UUID, team_id: uuid.UUID) -> list[PersonWork]:
        """``previewProjectMove``: who will hold no role in the project once it belongs to ``team_id``, with their
        open work there. An admin, or a lead of both teams, reads it; any other reader of the project gets 403."""
        require_scope(principal, Scope.READ)
        project, _ = await self._portfolio.access.require(principal, project_id, ProjectRole.VIEWER)
        org_id = principal.org_id
        directory = self._portfolio.deps.directory
        if team_id not in await directory.team_names(org_id, [team_id]):
            raise NotFound("team")
        if not principal.is_admin():
            teams = await directory.teams_of(org_id, principal.member_id) if principal.member_id else {}
            if any(teams.get(team) != "lead" for team in (project.team_id, team_id)):
                raise Forbidden("An admin, or a lead of both teams, previews a project's move.")
        if team_id == project.team_id:
            return []
        leaving = await self._portfolio.leaving_on_move(org_id, project, team_id)
        return await self.work_to_hand_over(org_id, leaving, [project.id]) if leaving else []
