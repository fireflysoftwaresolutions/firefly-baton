"""A viewer of a project reads its work and never changes it (ADR 0048, D200): every work operation the contract marks
``viewer: refused`` answers 403 ``forbidden`` to a member whose role in the project is viewer, and to their agents;
a viewer is never made responsible (422 naming the person), never takes work and never receives a team's work.
Watching an item stays open to them: being informed is following the work.

In the harness Carl leads another team, so he views the organization-visible project; Ben becomes a viewer when his
role in the project's team is lowered to viewer."""

import dataclasses
import uuid

import pytest

from baton_server.inbox.domain.events import DeciderBasis, PassedOver, PassReason, TeamAssignmentTaken
from baton_server.shared.kernel.errors import Forbidden, ValidationFailed
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.assignments import AssigneeSpec, RoleChange
from baton_server.work.application.board import BoardDeps, BoardService
from baton_server.work.application.ports import BoardScopeKind, WipLimit
from baton_server.work.application.services import ItemUpdate
from baton_server.work.domain.items import ItemState
from packages.server.tests.unit.work.test_plan_work import WHY, Plans
from packages.server.tests.unit.work.test_work_services import (
    ANA,
    BEN,
    CARL,
    CARL_IN_PROJECT,
    ORG,
    OTHER_TEAM,
    SESSION_TOKEN,
    TEAM,
    Harness,
    principal,
)

AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e17000c0c0")
DANA = CARL_IN_PROJECT
EVE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000e0e0")
GRANTED = "the Web team reviews the payment pages"


def agent_of(member: uuid.UUID) -> Principal:
    """The member's agent through a session token: it never exceeds its person."""
    return dataclasses.replace(principal(member), agent_id=AGENT, token_kind=SESSION_TOKEN)


def to_viewer(harness: Harness, member: uuid.UUID) -> None:
    harness.directory.join(member, TEAM, "viewer")


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


@pytest.mark.parametrize("caller", [principal(CARL), agent_of(CARL)], ids=["viewer", "viewers-agent"])
async def test_a_viewer_and_their_agent_cannot_assign_or_take_an_item(harness: Harness, caller: Principal) -> None:
    human_id = await harness.new()
    with pytest.raises(Forbidden):
        await harness.service.assign_item(
            caller, human_id, RoleChange(responsible=AssigneeSpec(member_id=BEN)), based_on=None
        )
    with pytest.raises(Forbidden):
        await harness.service.take_item(caller, human_id, for_person=False, note=None, based_on=None)
    item = (await harness.service.item(principal(ANA), human_id)).item
    assert (item.assignee_member_id, item.version) == (None, 1)


async def test_a_viewer_is_never_made_responsible(harness: Harness) -> None:
    human_id = await harness.new(by=ANA)
    to_viewer(harness, BEN)
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.assign_item(
            principal(ANA), human_id, RoleChange(responsible=AssigneeSpec(member_id=BEN)), based_on=None
        )
    assert refused.value.extensions["errors"] == [{"pointer": "/responsible", "message": "may not work here"}]
    assert refused.value.extensions["person"]["display_name"] == "Ben"


async def test_a_viewer_is_never_made_accountable(harness: Harness) -> None:
    human_id = await harness.new(by=ANA)
    to_viewer(harness, BEN)
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.assign_item(principal(ANA), human_id, RoleChange(accountable=BEN), based_on=None)
    assert refused.value.extensions["errors"] == [{"pointer": "/accountable", "message": "may not work here"}]
    item = (await harness.service.item(principal(ANA), human_id)).item
    assert (item.accountable_member_id, item.version) == (None, 1)


async def test_a_viewer_watches_an_item_to_follow_it(harness: Harness) -> None:
    human_id = await harness.new(by=ANA)
    to_viewer(harness, BEN)
    await harness.service.watch(principal(BEN), human_id, watching=True)
    assert (await harness.service.item(principal(BEN), human_id)).watching is True
    assert [entry.payload["member"] for entry in harness.entries("watch.added")] == [str(BEN)]


async def test_an_author_lowered_to_viewer_no_longer_edits_or_deletes_their_comment(harness: Harness) -> None:
    human_id = await harness.new()
    comment = await harness.service.add_comment(principal(BEN), human_id, "The totals match the ledger.")
    to_viewer(harness, BEN)
    with pytest.raises(Forbidden):
        await harness.service.edit_comment(principal(BEN), comment.comment.id, "Edited", based_on=1)
    with pytest.raises(Forbidden):
        await harness.service.delete_comment(principal(BEN), comment.comment.id)
    with pytest.raises(Forbidden):
        await harness.service.update_item(
            principal(BEN), human_id, ItemUpdate(priority="high"), based_on=1, reason=None
        )


async def test_a_team_viewer_never_takes_the_teams_work(harness: Harness) -> None:
    human_id = await harness.new(by=ANA, assignee_team_id=TEAM)
    to_viewer(harness, BEN)
    taken = TeamAssignmentTaken(ORG, "item", human_id, BEN, principal(BEN).attribution(), principal=principal(BEN))
    with pytest.raises(Forbidden):
        await harness.service.on_team_assignment_taken(taken)
    item = (await harness.service.item(principal(ANA), human_id)).item
    assert (item.assignee_team_id, item.assignee_member_id) == (TEAM, None)


async def test_a_teams_work_reaches_only_its_members_who_may_work_in_the_project(harness: Harness) -> None:
    to_viewer(harness, BEN)
    await harness.new(by=CARL_IN_PROJECT, assignee_team_id=TEAM)
    told = [call["members"] for call in harness.inbox.notified if call["kind"] == "team_assignment"]
    assert told == [[ANA]]  # Dana created it, and Ben only views the project


async def test_a_plan_owner_lowered_to_viewer_no_longer_changes_its_work(harness: Harness) -> None:
    plans = Plans(harness)
    plan = await plans.plan(by=BEN)
    item = await harness.new(by=BEN)
    to_viewer(harness, BEN)
    with pytest.raises(Forbidden):
        await plans.work.add_work(principal(BEN), plan, items=[item], runs=[], reason=WHY)


async def test_a_plan_owner_lowered_to_viewer_sets_no_board_limits(harness: Harness) -> None:
    plans = Plans(harness)
    plan = await plans.plan(by=BEN)
    stored = await harness.plans.get_by_human_id(ORG, plan)
    assert stored is not None
    board = BoardService(
        BoardDeps(
            items=harness.items,
            work=harness.service,
            plans=plans.service,
            assignments=harness.assignments,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            clock=harness.clock,
            limits=harness.board_limits,
            load=harness.load,
            locks=harness.board_limits,
        )
    )
    limits = (WipLimit(ItemState.IN_PROGRESS, 3, None),)
    to_viewer(harness, BEN)
    with pytest.raises(Forbidden):
        await board.put_limits(
            principal(BEN), kind=BoardScopeKind.PLAN, scope_id=stored.id, limits=limits, based_on=None
        )


async def web_works_in_the_project(harness: Harness) -> None:
    """The Web team, which does not own the project: Carl leads it and Eve only views it; both hold a contributor
    grant, so the project's role alone would let either work there."""
    harness.directory.person(EVE, "Eve")
    harness.directory.join(EVE, OTHER_TEAM, "viewer")
    for member in (CARL, EVE):
        await harness.portfolio.put_grant(principal(ANA), harness.project, member, role="contributor", reason=GRANTED)


async def test_a_team_viewer_with_a_grant_is_not_told_of_the_teams_work(harness: Harness) -> None:
    await web_works_in_the_project(harness)
    await harness.new(by=ANA, assignee_team_id=OTHER_TEAM)
    told = [call["members"] for call in harness.inbox.notified if call["kind"] == "team_assignment"]
    assert told == [[CARL]]


async def test_a_team_viewer_with_a_grant_still_never_takes_the_teams_work(harness: Harness) -> None:
    await web_works_in_the_project(harness)
    human_id = await harness.new(by=ANA, assignee_team_id=OTHER_TEAM)
    taken = TeamAssignmentTaken(ORG, "item", human_id, EVE, principal(EVE).attribution(), principal=principal(EVE))
    with pytest.raises(Forbidden):
        await harness.service.on_team_assignment_taken(taken)
    item = (await harness.service.item(principal(ANA), human_id)).item
    assert (item.assignee_team_id, item.assignee_member_id) == (OTHER_TEAM, None)


async def ask_for_work_in_bens_plan(harness: Harness) -> str:
    """Ana's item in Ben's plan, with nobody accountable, which Dana will ask to take: Ben, as the plan's owner, comes
    before the maintainers in the chain of who decides."""
    plans = Plans(harness)
    plan = await plans.plan(by=BEN)
    human_id = await harness.new(by=ANA, assignee_member_id=ANA)
    await harness.service.assign_item(principal(ANA), human_id, RoleChange(accountable=None, reason=WHY), based_on=None)
    await plans.work.add_work(principal(BEN), plan, items=[human_id], runs=[], reason=WHY)
    return human_id


async def test_a_plan_owner_lowered_to_viewer_never_decides_a_take_request(harness: Harness) -> None:
    human_id = await ask_for_work_in_bens_plan(harness)
    to_viewer(harness, BEN)
    outcome = await harness.service.take_item(principal(DANA), human_id, for_person=True, note=None, based_on=None)
    assert outcome.request is not None
    request = harness.inbox.takes[outcome.request.id]
    assert (request.to.member_id, request.basis) == (ANA, DeciderBasis.MAINTAINER.value)


async def test_an_open_take_request_passes_on_when_its_plan_owner_becomes_a_viewer(harness: Harness) -> None:
    human_id = await ask_for_work_in_bens_plan(harness)
    outcome = await harness.service.take_item(principal(DANA), human_id, for_person=True, note=None, based_on=None)
    assert outcome.request is not None
    request = harness.inbox.takes[outcome.request.id]
    assert (request.to.member_id, request.basis) == (BEN, DeciderBasis.PLAN_OWNER.value)
    to_viewer(harness, BEN)
    assert await harness.service.pass_on_takes(ORG) == 1
    assert (request.to.member_id, request.passed_over[-1]) == (ANA, PassedOver(BEN, PassReason.NO_ROLE))


async def test_a_member_who_only_views_another_team_cannot_take_that_teams_item_at_once(harness: Harness) -> None:
    harness.directory.join(BEN, OTHER_TEAM, "viewer")
    human_id = await harness.new(assignee_team_id=OTHER_TEAM, by=ANA)
    outcome = await harness.service.take_item(principal(BEN), human_id, for_person=False, note=None, based_on=None)
    assert outcome.request is not None, "a viewer of the team asks for its work; only its leads and members take it"
    item = (await harness.service.item(principal(ANA), human_id)).item
    assert (item.assignee_team_id, item.assignee_member_id) == (OTHER_TEAM, None)


async def test_teammates_cost_no_read_per_person_a_change_names(harness: Harness) -> None:
    async def team_reads(*people: uuid.UUID) -> int:
        human_id = await harness.new(by=ANA, assignee_member_id=ANA)
        before = len(harness.directory.reads)
        change = RoleChange(consulted_add=tuple(AssigneeSpec(member_id=person) for person in people))
        await harness.service.assign_item(principal(ANA), human_id, change, based_on=None)
        return harness.directory.reads[before:].count("teams_of")

    assert await team_reads(BEN, DANA, CARL) == await team_reads(BEN)
