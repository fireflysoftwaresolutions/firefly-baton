"""previewTeamMemberRemoval (R59.4, D200): what a member hands over if they leave a team or become its viewer, read
from the portfolio for the team's projects where no grant of their own keeps them working; an admin or a lead of
the team reads it, nobody else."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping

import pytest

from baton_server.identity.application.ports import TeamProject
from baton_server.identity.application.teams import TeamService
from baton_server.shared.kernel.errors import Forbidden, NotFound
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.test_identity_access import BEA
from packages.server.tests.unit.identity.test_identity_services import ANA
from packages.server.tests.unit.identity.test_teams import CARL, _world

FRESH = dt.timedelta(minutes=1)
SURVEY, ARCHIVE, SHARED = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


class Handover:
    """The portfolio's answers: Bea's grant keeps her working in SHARED; the work body names what was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[list[uuid.UUID], list[uuid.UUID]]] = []

    async def projects_kept_by_grant(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        return frozenset({SHARED} & set(project_ids)) if member_id == BEA else frozenset()

    async def work_to_hand_over(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> Mapping[str, object]:
        self.asked.append((list(member_ids), list(project_ids)))
        return {"people": [{"member": str(member)} for member in member_ids]}


def preview_world() -> tuple[TeamService, Handover, uuid.UUID, object]:
    world, team = _world()
    world.projects.owned[team.id] = [
        TeamProject(SURVEY, "field-survey", False),
        TeamProject(ARCHIVE, "old-archive", True),
        TeamProject(SHARED, "shared-data", False),
    ]
    handover = Handover()
    service = TeamService(
        world.teams, world.members, world.organizations, world.projects, world.notices, world.journal,
        world.facts, world.clock, handover,
    )  # fmt: skip
    return service, handover, team.id, world


async def test_a_lead_reads_the_members_work_in_the_teams_projects_their_own_grant_does_not_keep() -> None:
    service, handover, team_id, world = preview_world()
    lead = world.as_member(ANA, OrgRole.MEMBER, signed_in=FRESH)  # type: ignore[attr-defined]

    body = await service.removal_preview(lead, team_id, BEA)

    assert body == {"people": [{"member": str(BEA)}]}
    assert handover.asked == [([BEA], [SURVEY, ARCHIVE])]


async def test_an_admin_reads_it_and_a_member_of_the_team_does_not() -> None:
    service, handover, team_id, world = preview_world()
    admin = world.as_member(CARL, OrgRole.ADMIN, signed_in=FRESH)  # type: ignore[attr-defined]
    member = world.as_member(BEA, OrgRole.MEMBER, signed_in=FRESH)  # type: ignore[attr-defined]

    await service.removal_preview(admin, team_id, BEA)
    with pytest.raises(Forbidden):
        await service.removal_preview(member, team_id, ANA)

    assert handover.asked == [([BEA], [SURVEY, ARCHIVE])]


async def test_an_unknown_team_or_a_member_outside_it_is_not_found() -> None:
    service, _, team_id, world = preview_world()
    lead = world.as_member(ANA, OrgRole.MEMBER, signed_in=FRESH)  # type: ignore[attr-defined]

    with pytest.raises(NotFound):
        await service.removal_preview(lead, uuid.uuid4(), BEA)
    with pytest.raises(NotFound):
        await service.removal_preview(dataclasses.replace(lead), team_id, CARL)
