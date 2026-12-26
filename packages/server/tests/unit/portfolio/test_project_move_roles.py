"""Moving a project to another team changes the derived roles and hands over orphaned work (R58.3, R58.8): before the
move its lead sees whose work will be orphaned; afterwards the new team's people hold their derived roles, a grant
stays with who granted it, and whoever leaves holds no role and hands their work to the person named."""

import uuid
from collections.abc import Collection, Sequence

from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.application.moves import ProjectMoves
from baton_server.portfolio.application.ports import HeldClaims
from baton_server.portfolio.domain.events import ProjectTeamChanged
from baton_server.portfolio.domain.projects import ProjectChanges
from baton_server.shared.kernel.principal import ProjectRole
from packages.server.tests.unit.portfolio.test_portfolio_services import (
    ANA,
    BEN,
    CARL,
    ORG,
    REASON,
    ROOT,
    WEB_TEAM,
    Harness,
    principal,
)
from packages.server.tests.unit.portfolio.test_project_moves import Facts

DOC3 = "DOC-ihu5cyodam75"


class BensWork:
    """Ben's open work in the project, as the contexts that hold it answer."""

    async def open_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[str]:
        return [DOC3] if member_id == BEN else []

    async def held_claims(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> HeldClaims:
        return HeldClaims()

    async def steps_in_others_runs(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        return []

    async def take_requests(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        return []

    async def runs_owned(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        return []


async def test_a_lead_of_both_teams_sees_bens_item_then_the_move_leaves_him_no_role_and_keeps_the_grant() -> None:
    """AC-336 (in part: the handoff the handoffs context builds from the move, and the console's Members page, are not
    proved here): Ana leads Payments and Web, Ben is in Payments only and responsible for DOC-3, and Root holds a
    grant Ana gave; Ana previews the move to Web and sees Ben's DOC-3; she moves the project naming Carl to take the
    work of who leaves; afterwards Carl, Web's lead, maintains it, Root keeps his grant and who granted it, Ben holds no
    role, and the move hands Ben's work to Carl."""
    harness = Harness()
    facts = Facts()
    harness.service.deps.bus = facts
    project = await harness.register()
    harness.directory.join(ANA, WEB_TEAM, "lead")
    await harness.service.put_grant(principal(ANA), project, ROOT, role="contributor", reason=REASON)
    moves = ProjectMoves(harness.service, BensWork())

    preview = await moves.preview_move(principal(ANA), project, WEB_TEAM)
    await harness.service.update_project(
        principal(ANA), project, ProjectChanges(team_id=WEB_TEAM), based_on=1, work_to=CARL
    )

    assert [(person.member_id, tuple(person.items)) for person in preview] == [(BEN, (DOC3,))]
    holders = PortfolioApi(harness.service)
    assert await holders.members_with_role(ORG, project, ProjectRole.MAINTAINER) == {ANA, CARL}
    assert await holders.members_with_role(ORG, project, ProjectRole.VIEWER) == {ANA, CARL, ROOT}
    assert [(g.member_id, g.role, g.granted_by) for g in await harness.service.grants(principal(ANA), project)] == [
        (ROOT, ProjectRole.CONTRIBUTOR, ANA)
    ]
    [moved] = [fact for fact in facts.published if isinstance(fact, ProjectTeamChanged)]
    assert (moved.to_team_id, moved.work_to, [member for member, _ in moved.leaving]) == (WEB_TEAM, CARL, [BEN])
