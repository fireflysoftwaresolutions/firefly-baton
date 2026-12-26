"""A board's WIP limits (R57.6, D140): a write checks the version it read under the board's lock, so two writes at
once never both pass the check, and each gets a version of its own; an agent is refused with the page where its
person sets them."""

import asyncio
import dataclasses
import uuid
from collections.abc import Collection, Mapping

import pytest

from baton_protocol.ids import encode
from baton_server.shared.kernel.errors import PersonRequired, StaleVersion
from baton_server.work.application.board import BoardDeps, BoardFilters, BoardService
from baton_server.work.application.ports import BoardScopeKind, WipLimit
from baton_server.work.domain.items import ItemState
from baton_server.work.domain.plans import Plan
from packages.server.tests.unit.work.test_plan_work import Plans
from packages.server.tests.unit.work.test_work_services import ANA, ANAS_AGENT, SESSION_TOKEN, TEAM, Harness, principal


@pytest.fixture
async def board() -> tuple[Harness, BoardService]:
    harness = Harness()
    await harness.setup()
    service = BoardService(
        BoardDeps(
            items=harness.items,
            work=harness.service,
            plans=Plans(harness).service,
            assignments=harness.assignments,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            clock=harness.clock,
            limits=harness.board_limits,
            load=harness.load,
            locks=harness.board_limits,
        )
    )
    return harness, service


async def _put(harness: Harness, service: BoardService, limit: int, based_on: int | None) -> int:
    limits = (WipLimit(ItemState.IN_PROGRESS, limit, None),)
    _, _, _, version = await service.put_limits(
        principal(ANA), kind=BoardScopeKind.PROJECT, scope_id=harness.project, limits=limits, based_on=based_on
    )
    return version


async def test_two_first_writes_at_once_each_get_a_version_of_their_own(board: tuple[Harness, BoardService]) -> None:
    harness, service = board
    versions = await asyncio.gather(_put(harness, service, 3, None), _put(harness, service, 4, None))
    assert sorted(versions) == [1, 2]


async def test_two_writes_from_the_same_read_at_once_let_one_through_and_refuse_the_other(
    board: tuple[Harness, BoardService],
) -> None:
    harness, service = board
    await _put(harness, service, 3, None)
    outcomes = await asyncio.gather(_put(harness, service, 4, 1), _put(harness, service, 5, 1), return_exceptions=True)
    assert sorted(type(outcome).__name__ for outcome in outcomes) == ["StaleVersion", "int"]
    assert [o for o in outcomes if isinstance(o, int)] == [2]
    assert all(o.extensions["current"]["version"] == 2 for o in outcomes if isinstance(o, StaleVersion))


async def test_an_agent_is_refused_with_the_page_of_the_board_whose_limits_its_person_sets(
    board: tuple[Harness, BoardService],
) -> None:
    harness, service = board
    agent = dataclasses.replace(principal(ANA), agent_id=ANAS_AGENT, token_kind=SESSION_TOKEN)
    limits = (WipLimit(ItemState.IN_PROGRESS, 3, None),)
    pages = []
    for kind, scope in ((BoardScopeKind.PROJECT, harness.project), (BoardScopeKind.TEAM, TEAM)):
        with pytest.raises(PersonRequired) as refused:
            await service.put_limits(agent, kind=kind, scope_id=scope, limits=limits, based_on=None)
        pages.append(refused.value.extensions["how"]["console_path"])
    assert pages == ["/projects/acme/payments/work", f"/org/teams/{encode('team', TEAM)}"]


async def test_a_board_by_plan_reads_the_plans_of_its_page_in_one_read(board: tuple[Harness, BoardService]) -> None:
    """The page's plans come in one batched read for the lanes and one for the cards shown, however many plans the
    page holds."""
    harness, service = board
    plans = Plans(harness)
    titles = ("Q1 close", "Q2 close", "Q3 close")
    for title in titles:
        plan = await plans.plan(title=title)
        item = await harness.new(f"Export for {title}", by=ANA)
        await plans.work.add_work(
            principal(ANA), plan, items=[item], runs=[], reason="the export belongs with the close"
        )
    reads: list[tuple[str, int]] = []
    one, many = harness.plans.get, harness.plans.many

    async def get(org_id: uuid.UUID, plan_id: uuid.UUID) -> Plan | None:
        reads.append(("get", 1))
        return await one(org_id, plan_id)

    async def batched(org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Plan]:
        reads.append(("many", len(plan_ids)))
        return await many(org_id, plan_ids)

    harness.plans.get, harness.plans.many = get, batched
    view = await service.board(principal(ANA), BoardFilters(project_id=harness.project, by="plan"))
    assert sorted(lane.label.partition(" ")[2] for lane in view.lanes if lane.kind == "plan") == list(titles)
    assert reads == [("many", 3), ("many", 3)]  # the lanes, then the cards shown: no read per plan
