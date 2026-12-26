"""The open work a person hands over when they lose their role, or their right to work, in projects (R58.3, R59.4,
D146, D190, D201).

``work_to_hand_over`` is the one read behind the previews: a project's move to another team (``previewProjectMove``,
here), a revoked or lowered grant (``previewProjectGrantRevoke``, here) and a member's removal from a team or their
change to a team viewer (identity's ``previewTeamMemberRemoval``, through ``PortfolioApi``). For each person it
lists, from the contexts that hold them, their open items, their item locks, their other live claims, the claims
parked for them, the steps they hold in other people's runs (which the handover reassigns) and their open take
requests (which it withdraws); the rest moves as one handoff per person. ``deleteProjectGrant``, which takes no reason
and names no receiver, refuses a removal that would leave such work behind (409 ``work-in-flight``).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from pyfly.container import service

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.portfolio.application.access import require_person, require_scope
from baton_server.portfolio.application.ports import HandOverSources
from baton_server.portfolio.application.services import PortfolioService
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound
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

    @property
    def empty(self) -> bool:
        return not any(
            (self.items, self.locks, self.claims, self.parked_claims, self.running_steps, self.take_requests)
        )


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

    async def preview_revoke(
        self, principal: Principal, project_id: uuid.UUID, member_id: uuid.UUID
    ) -> list[PersonWork]:
        """``previewProjectGrantRevoke``: the member's open work in the project that moves when their grant is
        revoked or lowered to viewer; empty when they keep a right to work there through the owning team or have no
        open work. Maintainers and admins read it."""
        project, _ = await self._portfolio.access.require(
            principal, project_id, ProjectRole.MAINTAINER, scope=Scope.READ
        )
        grant = await self._portfolio.deps.grants.get(principal.org_id, project_id, member_id)
        if grant is None:
            raise NotFound("grant")
        if not await self._portfolio.grant_takes_right_to_work(principal.org_id, project, member_id, grant.role, None):
            return []
        [person] = await self.work_to_hand_over(principal.org_id, [member_id], [project_id])
        return [] if person.empty else [person]

    async def delete_grant(self, principal: Principal, project_id: uuid.UUID, member_id: uuid.UUID) -> None:
        """``deleteProjectGrant``: a removal that would leave open work with a member who can no longer work in the
        project answers 409 ``work-in-flight`` with that work in ``blocking`` and changes nothing (D201): their items,
        item locks, claims (parked ones too), the runs they own and the steps they hold in other people's runs;
        ``revokeProjectGrant`` hands it over instead. Their open take requests do not block: a handover withdraws
        them. A grant change is the person's (D306), so a token an agent holds answers 403 ``person-required``
        before any work is looked at."""
        project, _ = await self._portfolio.access.require(
            principal, project_id, ProjectRole.MAINTAINER, scope=Scope.WORK
        )
        require_person(principal, console_path=f"/projects/{project.key}/settings/members")
        grant = await self._portfolio.deps.grants.get(principal.org_id, project_id, member_id)
        if grant is None:
            raise NotFound("grant")
        if await self._portfolio.grant_takes_right_to_work(principal.org_id, project, member_id, grant.role, None):
            sources = self._require_sources()
            [person] = await self.work_to_hand_over(principal.org_id, [member_id], [project_id])
            runs = sorted(await sources.runs_owned(principal.org_id, member_id, [project_id]), key=str)
            if person.items or person.locks or person.claims or person.parked_claims or person.running_steps or runs:
                raise Conflict(
                    ProblemType.WORK_IN_FLIGHT,
                    "The member has open work in the project: revoke the grant to hand it over.",
                    extensions={
                        "blocking": {
                            "items": list(person.items),
                            "locks": list(person.locks),
                            "claims": [encode("clm", claim) for claim in (*person.claims, *person.parked_claims)],
                            "runs": [encode("run", run) for run in runs],
                            "steps": [encode("stp", step) for step in person.running_steps],
                        }
                    },
                )
        await self._portfolio.delete_grant(principal, project_id, member_id)
