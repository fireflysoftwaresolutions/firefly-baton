"""What blocks a reader's waiting claims (the status tool's ``conflicts_for_me``, the board's ``my_waits``): the
granted claims of each waiting claim's scope that conflict with it, whatever their kind or source, so a waiting path
claim of a folder that syncs a library is blocked by a granted document claim of that library (D75); the granted
claims of a project the reader may not see are left out (D185)."""

import dataclasses
import datetime as dt

from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry

from baton_server.coordination.application.commands import BlockingClaims
from baton_server.coordination.application.handlers import (
    GRANTED_PER_SCOPE,
    GRANTED_READ_LIMIT,
    BlockingClaimsHandler,
)
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import Claim, ClaimState, Mode
from packages.server.tests.unit.coordination.builders import START, path_claim, session
from packages.server.tests.unit.coordination.fakes import MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import ANA, World
from packages.server.tests.unit.coordination.test_waiting_behind import by
from packages.server.tests.unit.coordination.test_waiting_queue_index import (
    HIDDEN,
    LIBRARY,
    OTHER_FOLDER,
    REPORT,
    document,
)
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager
from packages.server.tests.web.support import FakeReferences


def granted(claim: Claim, at: int) -> Claim:
    moment = START + dt.timedelta(seconds=at)
    return dataclasses.replace(
        claim, state=ClaimState.GRANTED, queued_at=None, wait_until=None, granted_at=moment, fencing_token=at + 1
    )


async def blocking(world: World, waiting: Claim) -> list[Claim]:
    views = ClaimViews(FakeReferences(), world.store, MemoryItems(), world.clock, projects=world.store)
    registry = TransactionManagerRegistry()
    registry.register(MemoryTransactionManager(), default=True)
    with bind_registry(registry):
        found = await BlockingClaimsHandler(views, world.store).do_handle(BlockingClaims(ANA, (waiting,)))
    return [view.claim for view in found.get(waiting.id, [])]


async def test_a_waiting_synced_folder_claim_is_blocked_by_its_librarys_granted_document_claim() -> None:
    world = World()
    waiting = by(
        "ana",
        dataclasses.replace(
            path_claim(session("ana"), "report.docx", state=ClaimState.WAITING), source_id=OTHER_FOLDER, doc_uri=LIBRARY
        ),
    )
    ben = by("ben", granted(document(REPORT), at=1))
    elsewhere = by("dia", granted(document(LIBRARY + "plan.docx"), at=3))
    hidden = dataclasses.replace(by("eva", granted(document(REPORT), at=4)), project_id=HIDDEN)
    world.store.hidden_projects.add(HIDDEN)
    for claim in (waiting, ben, elsewhere, hidden):
        world.store.rows[claim.id] = claim

    assert [claim.id for claim in await blocking(world, waiting)] == [ben.id]


async def test_a_shared_waiter_is_not_blocked_by_a_shared_claim_it_overlaps() -> None:
    world = World()
    waiting = path_claim(session("ana"), "chapters/01.md", mode=Mode.SHARED, state=ClaimState.WAITING)
    shared = path_claim(session("ben"), "chapters/**", mode=Mode.SHARED)
    exclusive = path_claim(session("cai"), "chapters/01.md", at=START + dt.timedelta(minutes=1))
    for claim in (waiting, shared, exclusive):
        world.store.rows[claim.id] = claim

    assert [claim.id for claim in await blocking(world, waiting)] == [exclusive.id]


def unrelated(count: int) -> list[Claim]:
    """Granted claims of the scope, one second apart, on paths no waiting claim of these tests names."""
    return [granted(path_claim(session("ben"), f"notes/{n}.md"), at=n) for n in range(count)]


async def test_a_blocker_granted_after_the_first_page_of_its_scope_is_found() -> None:
    world = World()
    waiting = path_claim(session("ana"), "chapters/01.md", state=ClaimState.WAITING)
    blocker = granted(path_claim(session("cai"), "chapters/**"), at=900)
    for claim in (waiting, *unrelated(250), blocker):
        world.store.rows[claim.id] = claim

    assert [claim.id for claim in await blocking(world, waiting)] == [blocker.id]


async def test_a_waiting_claim_nothing_blocks_reads_a_bounded_number_of_granted_claims() -> None:
    world = World()
    waiting = path_claim(session("ana"), "chapters/01.md", state=ClaimState.WAITING)
    for claim in (waiting, *unrelated(GRANTED_READ_LIMIT + 300)):
        world.store.rows[claim.id] = claim

    assert await blocking(world, waiting) == []
    assert world.store.granted_read == GRANTED_READ_LIMIT


async def test_reading_stops_once_every_waiting_claim_of_the_scope_has_a_blocker() -> None:
    world = World()
    waiting = path_claim(session("ana"), "chapters/01.md", state=ClaimState.WAITING)
    blocker = granted(path_claim(session("cai"), "chapters/**"), at=-1)
    for claim in (waiting, blocker, *unrelated(600)):
        world.store.rows[claim.id] = claim

    assert [claim.id for claim in await blocking(world, waiting)] == [blocker.id]
    assert world.store.granted_read == GRANTED_PER_SCOPE
