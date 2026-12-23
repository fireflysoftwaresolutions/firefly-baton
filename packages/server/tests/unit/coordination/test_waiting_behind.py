"""Who waits behind a reader's held claims (the status tool's ``waiting_for_me``): the waiting claims of each held
claim's scope that conflict with it, whatever their kind or source, so a document claim waits behind the path claim
of a folder that syncs its library (D75); the waiters of a project the reader may not see are left out (D185)."""

import dataclasses
import datetime as dt

from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry

from baton_server.coordination.application.commands import WaitingBehind
from baton_server.coordination.application.handlers import WaitingBehindHandler
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import Claim, ClaimState, Mode
from packages.server.tests.unit.coordination.builders import START, path_claim, session
from packages.server.tests.unit.coordination.fakes import MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import ANA, World
from packages.server.tests.unit.coordination.test_waiting_queue_index import (
    HIDDEN,
    LIBRARY,
    OTHER_FOLDER,
    REPORT,
    document,
)
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager
from packages.server.tests.web.support import FakeReferences

LIBRARY_SCOPE = "doc:acme"
"""The scope of the library's documents and of every folder that syncs it (claims.md, "Scopes and lock keys")."""


def by(member: str, claim: Claim) -> Claim:
    return dataclasses.replace(claim, holder=session(f"{member}-laptop", member=member), scope=LIBRARY_SCOPE)


async def behind(world: World, held: Claim) -> list[Claim]:
    views = ClaimViews(FakeReferences(), world.store, MemoryItems(), world.clock, projects=world.store)
    registry = TransactionManagerRegistry()
    registry.register(MemoryTransactionManager(), default=True)
    with bind_registry(registry):
        found = await WaitingBehindHandler(views).do_handle(WaitingBehind(ANA, (held,)))
    return [view.claim for view in found.get(held.id, [])]


async def test_a_document_claim_waits_behind_the_synced_folders_path_claim_of_its_library() -> None:
    world = World()
    held = by("ana", dataclasses.replace(path_claim(session("ana"), "report.docx"), source_id=OTHER_FOLDER))
    held = dataclasses.replace(held, doc_uri=LIBRARY)
    ben = by("ben", document(REPORT, at=1))
    cai = by("cai", document(REPORT, at=2))
    elsewhere = by("dia", document(LIBRARY + "plan.docx", at=3))
    hidden = dataclasses.replace(by("eva", document(REPORT, at=4)), project_id=HIDDEN)
    world.store.hidden_projects.add(HIDDEN)
    for claim in (held, ben, cai, elsewhere, hidden):
        world.store.rows[claim.id] = claim

    assert [claim.id for claim in await behind(world, held)] == [ben.id, cai.id]


async def test_a_shared_waiter_does_not_wait_behind_a_shared_claim_it_overlaps() -> None:
    """Waiting behind a claim means conflicting with it: an overlapping waiter in a compatible mode is not in the
    holder's ``waiting_for_me``, while an exclusive one on the same files is."""
    world = World()
    held = path_claim(session("ana"), "chapters/**", mode=Mode.SHARED)
    shared = path_claim(
        session("ben"), "chapters/01.md", mode=Mode.SHARED, state=ClaimState.WAITING, at=START + dt.timedelta(minutes=1)
    )
    exclusive = path_claim(
        session("cai"), "chapters/01.md", state=ClaimState.WAITING, at=START + dt.timedelta(minutes=2)
    )
    for claim in (held, shared, exclusive):
        world.store.rows[claim.id] = claim

    assert [claim.id for claim in await behind(world, held)] == [exclusive.id]
