"""Work follows the right to work (ADR 0048, D200, D201): a revoked or lowered grant and a team role lowered to
viewer hand the member's open work over as one handoff, as a removal does; a team viewer receives none of the
team's handoffs; and the right to work is at least contributor, never a viewer's role."""

import uuid
from collections.abc import Collection
from typing import cast

import pytest

from baton_protocol.problems import ProblemType
from baton_server.coordination.domain.claims import ClaimState
from baton_server.handoffs.application.api import HandoffsApi
from baton_server.handoffs.application.bodies import HandoffBodies
from baton_server.handoffs.application.directory import HandoffProjects
from baton_server.handoffs.domain.handoffs import HandoffState, ReceiverKind
from baton_server.identity.domain.events import TeamMemberLowered
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.domain.events import ProjectWorkRightLost
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.principal import ProjectRole
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.handoffs.world import ANA, BEN, CAI, TEAM, World, member

OTHER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")
HANDOFF = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000bbbb")


@pytest.fixture
def world() -> World:
    world = World()
    world.live(BEN, "claude-code")
    world.projects.roles[member(CAI)] = {PROJECT, OTHER}
    return world


def api(world: World) -> HandoffsApi:
    bodies = HandoffBodies(
        world.references,
        world.people,
        world.items,
        world.coordination,
        world.claims.journal,
        world.clock,
        world.projects,
    )
    return HandoffsApi(world.service, bodies)


def revoked(project: uuid.UUID = PROJECT) -> ProjectWorkRightLost:
    return ProjectWorkRightLost(ORG, project, member(BEN), member(CAI), HANDOFF)


def lowered(*, reason_given: bool, projects: tuple[uuid.UUID, ...] = (PROJECT,)) -> TeamMemberLowered:
    return TeamMemberLowered(ORG, TEAM, member(BEN), member(CAI), HANDOFF, projects, reason_given)


async def test_a_revoked_grant_hands_the_open_work_in_that_project_over_as_one_accepted_handoff(world: World) -> None:
    """AC-358 (in part: delete answers 409, revoke preview): Revoking a grant hands the work over."""
    held = (await world.claim(BEN, "src/api/**")).claim
    here = world.items.add("DOC-ihu5cyodam75", PROJECT)
    elsewhere = world.items.add("DOC-ihu5cyodam76", OTHER)
    world.items.responsible.update({here: member(BEN), elsewhere: member(BEN)})
    run = world.run(BEN)
    step = uuid.uuid4()
    world.sessions.held_steps[step] = member(BEN)

    await api(world).on_project_work_right_lost(revoked())

    handoff = world.handoffs.rows[HANDOFF]
    assert (handoff.state, handoff.project_id, handoff.sender.member_id, handoff.receiver.member_id) == (
        HandoffState.ACCEPTED,
        PROJECT,
        member(BEN),
        member(CAI),
    )
    assert (handoff.claim_ids, handoff.item_ids, handoff.run_ids) == ((held.id,), (here,), (run,))
    assert world.claims.store.rows[held.id].state is ClaimState.TRANSFERRED
    assert world.sessions.handed_steps == [(step, member(BEN), member(CAI))]
    assert world.sessions.step_handoffs == [HANDOFF]
    assert world.inbox.withdrawn_takes == [(member(BEN), (PROJECT,), "requester_ineligible")]


async def test_a_revoke_keeps_the_work_where_the_member_still_may_work(world: World) -> None:
    world.projects.roles[member(BEN)] = {PROJECT}  # a contributor through the owning team
    held = (await world.claim(BEN, "src/api/**")).claim

    await api(world).on_project_work_right_lost(revoked())

    assert world.handoffs.rows[HANDOFF].claim_ids == ()
    assert world.claims.store.rows[held.id].state is ClaimState.GRANTED


async def test_a_revoke_whose_receiver_may_not_work_there_is_refused_at_work_to(world: World) -> None:
    world.projects.roles[member(CAI)] = {OTHER}
    held = (await world.claim(BEN, "src/api/**")).claim

    with pytest.raises(ValidationFailed) as refused:
        await api(world).on_project_work_right_lost(revoked())

    assert refused.value.extensions["errors"] == [
        {"pointer": "/work_to", "message": "may not work in a project of the work"}
    ]
    assert world.claims.store.rows[held.id].state is ClaimState.GRANTED


async def test_a_team_member_made_viewer_hands_their_work_in_the_teams_projects_over(world: World) -> None:
    held = (await world.claim(BEN, "src/api/**")).claim

    await api(world).on_team_member_lowered(lowered(reason_given=True))

    handoff = world.handoffs.rows[HANDOFF]
    assert (handoff.state, handoff.claim_ids, handoff.receiver.member_id) == (
        HandoffState.ACCEPTED,
        (held.id,),
        member(CAI),
    )


async def test_making_a_viewer_without_a_reason_is_refused_when_it_moves_work(world: World) -> None:
    await world.claim(BEN, "src/api/**")

    with pytest.raises(ValidationFailed) as refused:
        await api(world).on_team_member_lowered(lowered(reason_given=False))

    assert refused.value.slug is ProblemType.REASON_REQUIRED
    assert refused.value.extensions["errors"] == [{"pointer": "/reason", "message": "required when work moves"}]


async def test_making_a_viewer_without_a_reason_is_allowed_when_no_work_moves(world: World) -> None:
    await api(world).on_team_member_lowered(lowered(reason_given=False))

    handoff = world.handoffs.rows[HANDOFF]
    assert (handoff.claim_ids, handoff.item_ids, handoff.run_ids) == ((), (), ())


async def test_a_team_viewer_receives_none_of_the_teams_handoffs(world: World) -> None:
    world.live(CAI, "codex")
    world.people.team_viewers.add((TEAM, member(BEN)))
    held = await world.claim(ANA, "src/api/**")

    handoff = await world.hand(ANA, kind=ReceiverKind.TEAM, claims=(held.claim.id,))

    assert [item.member_id for item in world.inbox.items] == [member(CAI)]
    with pytest.raises(NotFound):  # not a party to it, so it does not exist for them
        await world.service.accept(BEN, handoff.id, None)
    pending = await world.service.pending_for(BEN, PROJECT, 5)
    assert pending == []
    await world.service.accept(CAI, handoff.id, None)
    assert world.handoffs.rows[handoff.id].decided_by_member_id == member(CAI)


class Portfolio:
    """What ``HandoffProjects.works_in`` asks of portfolio: the projects of a member's teams and grants, and who holds
    at least a role in each."""

    def __init__(self, held: frozenset[uuid.UUID], working: dict[uuid.UUID, frozenset[uuid.UUID]]) -> None:
        self.held = held
        self.working = working
        self.asked: list[ProjectRole] = []

    async def projects_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
        return dict.fromkeys(member_ids, self.held)

    async def members_with_role(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        role: ProjectRole,
        *,
        among: Collection[uuid.UUID] | None = None,
    ) -> frozenset[uuid.UUID]:
        self.asked.append(role)
        members = self.working.get(project_id, frozenset())
        return frozenset(members & set(among)) if among is not None else members


async def test_a_viewers_role_keeps_no_right_to_work() -> None:
    viewer_only = uuid.uuid4()
    portfolio = Portfolio(frozenset({PROJECT, viewer_only}), {PROJECT: frozenset({member(BEN)})})
    projects = HandoffProjects(cast("PortfolioApi", portfolio))

    assert await projects.works_in(ORG, member(BEN)) == frozenset({PROJECT})
    assert set(portfolio.asked) == {ProjectRole.CONTRIBUTOR}
