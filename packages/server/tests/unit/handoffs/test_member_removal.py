"""The one handoff of a removed member's open work (R59.4, D146, UC-22, AC-64, AC-326): the handoffs context builds
it from ``TeamMemberRemoved`` and ``MemberDeactivated`` with the id identity journaled, accepted at once for the
member who takes the work; it carries their claims, item locks, open items and live runs in the projects concerned.
A deactivated member's sessions end only after their claims moved, since a session end releases what it holds."""

import uuid
from collections.abc import Callable

import pytest

from baton_protocol.ids import encode
from baton_server.coordination.domain.claims import ClaimState, LeaseClass
from baton_server.handoffs.application.api import HandoffsApi
from baton_server.handoffs.application.bodies import HandoffBodies
from baton_server.handoffs.domain.handoffs import HandoffState, ReceiverKind
from baton_server.identity.domain.events import MemberDeactivated, TeamMemberRemoved
from baton_server.portfolio.domain.events import ProjectTeamChanged
from baton_server.shared.kernel.errors import ValidationFailed
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.handoffs.world import BEN, CAI, TEAM, World, member, session

OTHER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")
HANDOFF = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000aaaa")


@pytest.fixture
def world() -> World:
    world = World()
    world.live(BEN, "claude-code")
    world.projects.roles[member(CAI)] = {PROJECT}  # who takes the work holds a role where it goes
    return world


def bodies(world: World) -> HandoffBodies:
    return HandoffBodies(
        world.references,
        world.people,
        world.items,
        world.coordination,
        world.claims.journal,
        world.clock,
        world.projects,
    )


def api(world: World) -> HandoffsApi:
    return HandoffsApi(world.service, bodies(world))


def removed(projects: tuple[uuid.UUID, ...] = (PROJECT,)) -> TeamMemberRemoved:
    return TeamMemberRemoved(ORG, TEAM, member(BEN), member(CAI), HANDOFF, projects)


def entries(world: World) -> list[str]:
    return world.claims.types()


async def test_a_member_removed_from_a_team_hands_their_open_work_over_as_one_accepted_handoff(world: World) -> None:
    held = (await world.claim(BEN, "src/api/**")).claim
    item = world.items.add("DOC-ihu5cyodam75", PROJECT)
    world.items.responsible[item] = member(BEN)
    run = world.run(BEN)

    await api(world).on_team_member_removed(removed())

    handoff = world.handoffs.rows[HANDOFF]
    assert (handoff.state, handoff.receiver.kind, handoff.receiver.member_id) == (
        HandoffState.ACCEPTED,
        ReceiverKind.MEMBER,
        member(CAI),
    )
    assert (handoff.sender.member_id, handoff.claim_ids, handoff.item_ids, handoff.run_ids) == (
        member(BEN),
        (held.id,),
        (item,),
        (run,),
    )
    assert world.claims.store.rows[held.id].state is ClaimState.TRANSFERRED
    (fact,) = world.accepted
    assert (fact.from_member_id, fact.to_member_id, fact.item_ids, fact.run_ids) == (
        member(BEN),
        member(CAI),
        (item,),
        (run,),
    )
    assert (fact.principal, fact.by_baton) == (None, True), "baton's own handover, named as such"
    assert entries(world).count("handoff.proposed") == entries(world).count("handoff.accepted") == 1
    assert [(d.member_id, d.kind, d.ref_id) for d in world.inbox.items] == [
        (member(CAI), "notice", encode("hof", HANDOFF))
    ]


async def test_work_in_a_project_where_the_member_keeps_a_role_stays_with_them(world: World) -> None:
    world.projects.visible.add(OTHER)
    world.projects.roles[member(BEN)] = {OTHER}
    here = world.items.add("DOC-ihu5cyodam75", PROJECT)
    kept = world.items.add("DOC-ihu5cyodam76", OTHER)
    world.items.responsible.update({here: member(BEN), kept: member(BEN)})

    await api(world).on_team_member_removed(removed((PROJECT, OTHER)))

    assert world.handoffs.rows[HANDOFF].item_ids == (here,)


async def test_a_deactivation_moves_the_claims_before_it_ends_the_members_sessions(world: World) -> None:
    held = (await world.claim(BEN, "docs/**")).claim
    seen: list[ClaimState] = []
    world.sessions.on_end = lambda _: seen.append(world.claims.store.rows[held.id].state)

    await api(world).on_member_deactivated(MemberDeactivated(ORG, member(BEN), member(CAI), HANDOFF))

    assert world.sessions.ended_members == [member(BEN)]
    assert seen == [ClaimState.TRANSFERRED]
    (successor,) = [claim for claim in world.claims.store.rows.values() if claim.holder.member_id == member(CAI)]
    assert successor.lease_class is LeaseClass.PARKED
    assert world.handoffs.rows[HANDOFF].state is HandoffState.ACCEPTED


async def test_a_removal_with_no_open_work_still_leaves_the_handoff_identity_journaled_and_tells_nobody(
    world: World,
) -> None:
    await api(world).on_team_member_removed(removed())
    handoff = world.handoffs.rows[HANDOFF]
    assert handoff.state is HandoffState.ACCEPTED
    assert (handoff.claim_ids, handoff.item_ids, handoff.run_ids) == ((), (), ())
    assert world.inbox.items == []
    assert world.sessions.ended_members == []
    assert session(BEN) in world.sessions.sessions


@pytest.mark.parametrize(
    ("leaving", "pointer"),
    [
        (lambda: removed(), "/work_to"),
        (lambda: MemberDeactivated(ORG, member(BEN), member(CAI), HANDOFF), "/successor"),
    ],
    ids=["team removal", "deactivation"],
)
async def test_work_moves_only_to_a_member_who_may_work_in_its_projects(
    world: World, leaving: Callable[[], object], pointer: str
) -> None:
    held = (await world.claim(BEN, "src/api/**")).claim
    world.projects.roles[member(CAI)] = set()
    fact = leaving()
    react = (
        api(world).on_member_deactivated(fact)
        if isinstance(fact, MemberDeactivated)
        else api(world).on_team_member_removed(fact)  # type: ignore[arg-type]
    )
    with pytest.raises(ValidationFailed) as refused:
        await react
    assert refused.value.extensions["errors"] == [
        {"pointer": pointer, "message": "may not work in a project of the work"}
    ]
    assert world.claims.store.rows[held.id].state is ClaimState.GRANTED
    assert HANDOFF not in world.handoffs.rows


async def test_a_removal_handoff_shows_each_reader_only_the_claims_and_items_of_projects_they_may_see(
    world: World,
) -> None:
    world.projects.visible.add(OTHER)
    world.projects.roles[member(CAI)] = {PROJECT, OTHER}
    await world.claim(BEN, "src/api/**")
    there = (await world.claim(BEN, "notes/**")).claim
    world.claims.store.rows[there.id].project_id = OTHER
    mine = world.items.add("DOC-ihu5cyodam75", PROJECT)
    theirs = world.items.add("DOC-ihu5cyodam76", OTHER)
    world.items.responsible.update({mine: member(BEN), theirs: member(BEN)})
    await api(world).on_member_deactivated(MemberDeactivated(ORG, member(BEN), member(CAI), HANDOFF))
    handoff = world.handoffs.rows[HANDOFF]
    assert (handoff.project_id, len(handoff.claim_ids)) == (None, 2)

    world.projects.visible.discard(OTHER)  # the reader no longer sees the other project
    world.claims.store.hidden_projects.add(OTHER)
    body = await bodies(world).handoff(CAI, handoff)
    assert [claim["resource"]["patterns"] for claim in body["claims"]] == [["src/api/**"]]
    assert body["items"] == ["DOC-ihu5cyodam75"]


async def test_a_removal_hands_the_members_steps_in_other_peoples_runs_to_who_takes_the_work(world: World) -> None:
    step = uuid.uuid4()
    world.sessions.held_steps[step] = member(BEN)
    await api(world).on_team_member_removed(removed())
    assert world.sessions.handed_steps == [(step, member(BEN), member(CAI))]


async def test_a_refused_removal_moves_no_step(world: World) -> None:
    await world.claim(BEN, "src/api/**")
    world.sessions.held_steps[uuid.uuid4()] = member(BEN)
    world.projects.roles[member(CAI)] = set()
    with pytest.raises(ValidationFailed):
        await api(world).on_team_member_removed(removed())
    assert world.sessions.handed_steps == []


async def test_the_handoff_records_the_claims_the_removal_carried_under_the_scope_locks(world: World) -> None:
    live = (await world.claim(BEN, "src/api/**")).claim
    ended = (await world.claim(BEN, "docs/**")).claim
    read_before_the_locks = [live.id, ended.id]
    await world.claims.service.release(BEN, ended.id, ended.fencing_token or 0)  # it ends before the locks
    coordination = world.coordination

    async def stale_ids(*_: object, **__: object) -> list[uuid.UUID]:
        return read_before_the_locks

    coordination.member_claim_ids = stale_ids
    await api(world).on_team_member_removed(removed())
    assert world.handoffs.rows[HANDOFF].claim_ids == (live.id,)
    (proposed,) = world.entries("handoff.proposed")
    assert [str(claim) for claim in proposed.payload["claims"]] == [str(live.id)]
    assert [str(claim) for claim in proposed.payload["after"]["claims"]] == [str(live.id)]


async def test_a_project_moved_to_another_team_hands_each_leaving_persons_work_there_to_work_to(world: World) -> None:
    """AC-363: the move's handoff of a leaving person is made to the person named to take the work, under the id the
    move's journal entry names."""
    held = (await world.claim(BEN, "src/api/**")).claim
    moved = ProjectTeamChanged(
        org_id=ORG,
        project_id=PROJECT,
        from_team_id=TEAM,
        to_team_id=uuid.uuid4(),
        work_to=member(CAI),
        leaving=((member(BEN), HANDOFF),),
    )
    await api(world).on_project_team_changed(moved)
    handoff = world.handoffs.rows[HANDOFF]
    assert (handoff.state, handoff.sender.member_id, handoff.receiver.member_id, handoff.claim_ids) == (
        HandoffState.ACCEPTED,
        member(BEN),
        member(CAI),
        (held.id,),
    )
    assert world.sessions.ended_members == []


async def test_a_removal_withdraws_the_members_open_take_requests_where_the_work_moves(world: World) -> None:
    await api(world).on_team_member_removed(removed())
    await api(world).on_member_deactivated(MemberDeactivated(ORG, member(CAI), member(BEN), uuid.uuid4()))
    assert world.inbox.withdrawn_takes == [
        (member(BEN), (PROJECT,), "requester_ineligible"),
        (member(CAI), None, "requester_ineligible"),
    ]
