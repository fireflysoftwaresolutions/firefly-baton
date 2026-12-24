"""A project's move to another team (R58.3, ADR 0045, D146, D190): who will hold no role in it afterwards and their
open work, previewed by an admin or a lead of both teams; the move itself hands each person's work to ``work_to``
as one handoff (the handoffs context reacts to ``ProjectTeamChanged``)."""

import uuid
from collections.abc import Collection, Sequence

import pytest

from baton_protocol.ids import encode
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.application.bodies import PortfolioBodies
from baton_server.portfolio.application.moves import PersonWork, ProjectMoves
from baton_server.portfolio.application.ports import HeldClaims
from baton_server.portfolio.domain.events import ProjectTeamChanged
from baton_server.portfolio.domain.projects import ProjectChanges
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.portfolio.test_portfolio_services import (
    ANA,
    BEN,
    CARL,
    ORG,
    PAYMENTS_TEAM,
    REASON,
    ROOT,
    WEB_TEAM,
    Harness,
    principal,
)
from packages.server.tests.web.support import FakeReferences, schema_named, validate

LOCK_ITEM = "DOC-ihu5cyodam75"
CLAIM, PARKED, STEP, TAKE = (uuid.UUID(int=n) for n in (11, 12, 13, 14))


class Sources:
    """Each member's open work as the contexts that hold it answer; the projects each read was asked about."""

    def __init__(self) -> None:
        self.asked: list[tuple[uuid.UUID, frozenset[uuid.UUID]]] = []

    async def open_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[str]:
        self.asked.append((member_id, frozenset(project_ids)))
        return ["T-ihu5cyodam76"] if member_id == BEN else []

    async def held_claims(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> HeldClaims:
        return HeldClaims((LOCK_ITEM,), (CLAIM,), (PARKED,)) if member_id == BEN else HeldClaims()

    async def steps_in_others_runs(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        return [STEP] if member_id == BEN else []

    async def take_requests(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        return [TAKE] if member_id == BEN else []

    async def runs_owned(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        return []


class Facts:
    def __init__(self) -> None:
        self.published: list[object] = []

    async def publish(self, event: object) -> None:
        self.published.append(event)


@pytest.fixture
def harness() -> Harness:
    built = Harness()
    built.facts_seen = Facts()  # type: ignore[attr-defined]
    built.service.deps.bus = built.facts_seen  # type: ignore[misc, attr-defined]
    return built


def moves(harness: Harness) -> tuple[ProjectMoves, Sources]:
    sources = Sources()
    return ProjectMoves(harness.service, sources), sources


async def test_the_preview_lists_who_loses_their_role_with_their_open_work_and_keeps_the_rest(
    harness: Harness,
) -> None:
    project = await harness.register()
    service, sources = moves(harness)
    people = await service.preview_move(principal(ROOT, role=OrgRole.ADMIN), project, WEB_TEAM)
    assert people == [
        PersonWork(ANA),
        PersonWork(BEN, ("T-ihu5cyodam76",), (LOCK_ITEM,), (CLAIM,), (PARKED,), (STEP,), (TAKE,)),
    ]
    assert {projects for _, projects in sources.asked} == {frozenset({project})}
    await harness.service.put_grant(principal(ANA), project, ROOT, role="contributor", reason=REASON)
    harness.directory.join(ANA, WEB_TEAM, "member")
    harness.directory.join(BEN, WEB_TEAM, "member")
    assert await service.preview_move(principal(ROOT, role=OrgRole.ADMIN), project, WEB_TEAM) == []  # a grant stays


async def test_only_an_admin_or_a_lead_of_both_teams_previews_a_move(harness: Harness) -> None:
    project = await harness.register()
    service, _ = moves(harness)
    with pytest.raises(Forbidden):
        await service.preview_move(principal(ANA), project, WEB_TEAM)
    with pytest.raises(Forbidden):
        await service.preview_move(principal(CARL), project, WEB_TEAM)
    harness.directory.join(ANA, WEB_TEAM, "lead")
    assert [p.member_id for p in await service.preview_move(principal(ANA), project, WEB_TEAM)] == [BEN]
    with pytest.raises(NotFound):
        await service.preview_move(principal(ANA), project, uuid.UUID(int=99))


async def test_moving_a_project_hands_each_leaving_persons_work_to_work_to_as_one_handoff(harness: Harness) -> None:
    """AC-363: A team move names every handoff it creates."""
    project = await harness.register()
    harness.directory.join(CARL, PAYMENTS_TEAM, "member")
    await harness.service.update_project(
        principal(ANA), project, ProjectChanges(team_id=WEB_TEAM), based_on=1, work_to=CARL
    )
    [fact] = [f for f in harness.facts_seen.published if isinstance(f, ProjectTeamChanged)]  # type: ignore[attr-defined]
    assert (fact.project_id, fact.from_team_id, fact.to_team_id, fact.work_to) == (
        project,
        PAYMENTS_TEAM,
        WEB_TEAM,
        CARL,
    )
    assert [member for member, _ in fact.leaving] == sorted([ANA, BEN], key=str)
    [changed] = harness.entries("project.changed")
    assert changed.payload["team"] == str(WEB_TEAM)
    # Two people leave: the entry lists both handoffs in member id order, the ids the handoffs context builds them
    # under; the deprecated single handoff stays unset, since the move created more than one.
    assert changed.payload["handoffs"] == [str(handoff) for _, handoff in fact.leaving]
    assert len(set(changed.payload["handoffs"])) == 2
    assert "handoff" not in changed.payload


async def test_a_move_that_one_person_leaves_names_its_handoff_in_both_fields(harness: Harness) -> None:
    project = await harness.register()
    harness.directory.join(ANA, WEB_TEAM, "member")
    await harness.service.update_project(principal(ANA), project, ProjectChanges(team_id=WEB_TEAM), based_on=1)
    [fact] = [f for f in harness.facts_seen.published if isinstance(f, ProjectTeamChanged)]  # type: ignore[attr-defined]
    [(member, handoff)] = fact.leaving
    assert member == BEN
    [changed] = harness.entries("project.changed")
    assert (changed.payload["handoff"], changed.payload["handoffs"]) == (str(handoff), [str(handoff)])


async def test_a_move_refuses_a_receiver_who_leaves_with_the_work(harness: Harness) -> None:
    project = await harness.register()
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.update_project(
            principal(ANA), project, ProjectChanges(team_id=WEB_TEAM), based_on=1, work_to=BEN
        )
    assert refused.value.extensions["errors"] == [{"pointer": "/work_to", "message": "leaves the project"}]
    _ = PAYMENTS_TEAM


async def test_the_portfolio_api_answers_the_work_a_removal_hands_over_in_the_contracts_shape(harness: Harness) -> None:
    project = await harness.register()
    service, sources = moves(harness)
    references = FakeReferences()
    for member, name in ((ANA, "Ana"), (BEN, "Ben")):
        references.person(member, name)
    api = PortfolioApi(harness.service, bodies=PortfolioBodies(references, harness.service), moves=service)
    body = await api.work_to_hand_over(ORG, [BEN, ANA], [project])
    validate(body, schema_named("WorkToHandOver"))
    assert [(p["member"]["display_name"], p["take_requests"]) for p in body["people"]] == [
        ("Ana", []),
        ("Ben", [encode("req", TAKE)]),
    ]
    assert {projects for _, projects in sources.asked} == {frozenset({project})}
