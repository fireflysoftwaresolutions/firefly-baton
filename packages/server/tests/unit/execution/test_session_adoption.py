"""P16 outside the start's own batch (claims.md P16): a session that comes back from stale adopts the claims parked for
its member after the beat commits, in a unit of its own, and is told so by a session notice; a start that finds more
than 50 scopes of parked claims adopts 50 and the rest after it commits, 50 scopes per unit."""

import datetime as dt
import uuid
from collections.abc import Callable, Coroutine
from typing import Any

from pyfly.data.transaction import TransactionTemplate

from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.claims import ADOPTION_BATCH, ClaimSpec
from baton_server.coordination.domain.claims import ClaimState, LeaseClass, ResourceKind
from baton_server.execution.application.handoff_reactions import ParkedClaimAdoption
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.sessions import SessionService
from baton_server.execution.domain.sessions import SessionState
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution
from packages.server.tests.unit.coordination import builders
from packages.server.tests.unit.coordination.test_claim_service import BEN as CLAIMING_BEN
from packages.server.tests.unit.coordination.test_claim_service import World as ClaimWorld
from packages.server.tests.unit.execution.fakes import (
    Activities,
    Lanes,
    Notices,
    Runs,
    SessionLog,
    Sessions,
    Statuses,
)
from packages.server.tests.unit.execution.world import ANA, ORG, World, session_principal
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.unit.shared.transactions import memory_transactions


class Adopting:
    """A session service on the execution fakes whose P16 runs on the real claim service."""

    def __init__(self) -> None:
        self.world = World()
        self.world.projects.project = SessionProject(
            builders.PROJECT, builders.SOURCE, "acme/field-study", dt.timedelta(minutes=10)
        )
        self.claims = ClaimWorld()
        journal = Journal(self.world.journal_store, self.world.clock, text_writer=self.world.journal_store)
        self.service = SessionService(
            Sessions(self.world.state),
            Lanes(self.world.state),
            Activities(self.world.state),
            Runs(self.world.state),
            Statuses(self.world.state),
            SessionLog(self.world.state),
            Notices(self.world.state),
            self.world.projects,
            self.world.identity,
            self.world.coordination,
            self.world.ledger,
            journal,
            self.world.clock,
            ParkedClaimAdoption(CoordinationApi(self.claims.service, self.claims.store, self.claims.clock)),
        )
        self.world.sessions = self.service

    async def park(self, count: int) -> list[uuid.UUID]:
        """``count`` deliverables Ben hands to Ana, each a scope of its own, parked for her next session."""
        specs = [
            ClaimSpec(
                kind=ResourceKind.NAMED,
                named_kind="deliverable",
                named_name=f"interview-{index:03d}",
                project_id=builders.PROJECT,
            )
            for index in range(count)
        ]
        held = [(await self.claims.service.request(CLAIMING_BEN, spec)).claim.id for spec in specs]
        handoff = uuid.uuid4()
        await self.claims.service.carry(CLAIMING_BEN, held, handoff, START + dt.timedelta(hours=16))
        acceptance = await self.claims.service.accept(
            ORG,
            held,
            handoff,
            member_id=ANA,
            project_id=builders.PROJECT,
            calling_session_id=None,
            named_session_id=None,
            sender_session_id=CLAIMING_BEN.session_id,
            attribution=Attribution.system(ORG),
        )
        return [claim.id for claim in acceptance.parked]

    def states(self, claim_ids: list[uuid.UUID]) -> set[ClaimState]:
        return {self.claims.store.rows[claim_id].state for claim_id in claim_ids}

    def adopted_by(self, session_id: uuid.UUID) -> list[uuid.UUID]:
        return [
            claim.id
            for claim in self.claims.store.rows.values()
            if claim.holder.session_id == session_id
            and claim.state is ClaimState.GRANTED
            and claim.lease_class is LeaseClass.SESSION
        ]


async def in_unit[T](work: Callable[[], Coroutine[Any, Any, T]]) -> T:
    return await TransactionTemplate().execute(work)


async def test_a_session_back_from_stale_adopts_its_parked_claims_after_the_beat_and_is_told() -> None:
    setup = Adopting()
    with memory_transactions() as units:
        session = (await in_unit(setup.world.start)).session
        setup.world.clock.advance(seconds=91)
        await in_unit(lambda: setup.service.sweep(ORG))
        assert setup.world.state.sessions[session.id].state is SessionState.STALE
        parked = await setup.park(2)
        beat = units.outcomes().count("commit")
        await in_unit(lambda: setup.service.heartbeat(session_principal(session.id), session.id, activity=True))
    assert setup.states(parked) == {ClaimState.TRANSFERRED}
    assert len(setup.adopted_by(session.id)) == 2
    assert units.outcomes()[beat:] == ["commit", "commit"], "the beat, then the adoption in a unit of its own"
    (notice,) = [n for n in setup.world.state.notices if n.session_id == session.id and n.kind == "handoff"]
    assert notice.summary == "baton: this session took over 2 claims parked for you after a handoff", "D413's word"


async def test_a_heartbeat_of_a_session_that_was_not_stale_adopts_nothing() -> None:
    setup = Adopting()
    with memory_transactions():
        session = (await in_unit(setup.world.start)).session
        parked = await setup.park(1)
        await in_unit(lambda: setup.service.heartbeat(session_principal(session.id), session.id, activity=True))
    assert setup.states(parked) == {ClaimState.GRANTED}
    assert setup.adopted_by(session.id) == []


async def test_a_start_with_more_than_fifty_scopes_adopts_the_rest_after_it_commits() -> None:
    setup = Adopting()
    parked = await setup.park(ADOPTION_BATCH + 3)
    with memory_transactions() as units:
        started = await in_unit(setup.world.start)
    assert started.adoption is not None
    assert (len(started.adoption.claims), started.adoption.remaining) == (ADOPTION_BATCH, 3)
    assert setup.states(parked) == {ClaimState.TRANSFERRED}
    assert len(setup.adopted_by(started.session.id)) == ADOPTION_BATCH + 3
    assert units.outcomes() == ["commit", "commit"]
    assert [n for n in setup.world.state.notices if n.kind == "handoff"] == [], "the start's briefing names them"
