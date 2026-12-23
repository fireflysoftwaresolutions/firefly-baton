"""Execution's part of a handoff: an accepted handoff's carried runs change owner (R35.6), and a session start adopts
the claims parked for its member in its project inside the start, after the park key and the scope locks (P16)."""

import datetime as dt
import uuid

from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import ClaimState, LeaseClass, ResourceKind
from baton_server.execution.application.handoff_reactions import HandoffRuns, ParkedClaimAdoption
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.execution.domain.sessions import EndReason, Session
from baton_server.execution.domain.work import RunMode, RunState, Step
from baton_server.handoffs.domain.events import HandoffAccepted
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
from packages.server.tests.unit.execution.world import ANA, BEN, ORG, World, device_principal, session_principal
from packages.server.tests.unit.shared.clock import START


async def a_run(world: World) -> tuple[uuid.UUID, uuid.UUID]:
    session = (await world.start()).session
    run = await world.runs.start_run(
        session_principal(session.id),
        goal="ship refunds",
        mode=RunMode.AUTO,
        kind_of_work="backend",
        estimate_minutes=60,
        project_id=None,
        session_id=None,
    )
    return run.id, session.id


def accepted(run_id: uuid.UUID, session_id: uuid.UUID | None, *, sender: uuid.UUID = ANA) -> HandoffAccepted:
    return HandoffAccepted(
        org_id=ORG,
        handoff_id=uuid.uuid4(),
        project_id=None,
        from_member_id=sender,
        to_member_id=BEN,
        session_id=session_id,
        item_ids=(),
        run_ids=(run_id,),
        attribution=Attribution.system(ORG),
        principal=None,
        by_baton=True,
    )


def reactions(world: World) -> HandoffRuns:
    journal = Journal(world.journal_store, world.clock, text_writer=world.journal_store)
    return HandoffRuns(Runs(world.state), journal)


def carried_entries(world: World) -> list[dict[str, object]]:
    return [
        dict(entry.payload)
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "run.carried"
    ]


async def test_an_accepted_handoff_gives_its_run_to_the_receiver_and_the_session_that_got_the_claims() -> None:
    world = World()
    run_id, _ = await a_run(world)
    receiving = uuid.uuid4()
    await reactions(world).on_handoff_accepted(accepted(run_id, receiving))
    run = world.state.runs[run_id]
    assert (run.owner_member_id, run.session_id) == (BEN, receiving)
    (payload,) = carried_entries(world)
    assert (payload["to_session"], payload["via"]) == (str(receiving), "handoff")
    assert payload["after"]["owner"] == str(BEN)  # type: ignore[index]


def state_changes(world: World) -> list[dict[str, object]]:
    return [
        dict(entry.payload)
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "run.state_changed"
    ]


async def test_a_run_handed_over_without_a_session_waits_orphaned_for_the_receivers_next_session() -> None:
    world = World()
    run_id, _ = await a_run(world)
    version = world.state.runs[run_id].version
    await reactions(world).on_handoff_accepted(accepted(run_id, None))
    run = world.state.runs[run_id]
    assert (run.owner_member_id, run.state, run.version) == (BEN, RunState.ORPHANED, version + 1)
    (payload,) = carried_entries(world)
    assert (payload["to_session"], payload["after"]["state"]) == (None, "orphaned")  # type: ignore[index]
    (changed,) = state_changes(world)
    assert (changed["from"], changed["to"], changed["reason"]) == ("running", "orphaned", "handoff")
    assert changed["after"]["owner"] == str(BEN)  # type: ignore[index]


async def test_the_senders_session_end_leaves_a_run_handed_over_without_a_session_to_the_receiver() -> None:
    world = World()
    run_id, session_id = await a_run(world)
    await reactions(world).on_handoff_accepted(accepted(run_id, None))
    await world.sessions.end(session_principal(session_id), session_id, reason=EndReason.HOST_END)
    run = world.state.runs[run_id]
    assert (run.owner_member_id, run.state) == (BEN, RunState.ORPHANED)
    assert [change["reason"] for change in state_changes(world)] == ["handoff"]
    request = SessionStartRequest(host_kind="claude-code", remote="github.com/acme/payments")  # the run's project
    bens = (await world.sessions.start(device_principal(BEN), request)).session
    carried = await world.runs.carry_run(session_principal(bens.id, BEN), run_id, bens.id)
    assert (carried.session_id, carried.state) == (bens.id, RunState.RUNNING)


async def test_a_run_given_to_someone_else_meanwhile_stays_as_it_is() -> None:
    world = World()
    run_id, session_id = await a_run(world)
    await reactions(world).on_handoff_accepted(accepted(run_id, uuid.uuid4(), sender=uuid.uuid4()))
    run = world.state.runs[run_id]
    assert (run.owner_member_id, run.session_id) == (ANA, session_id)
    assert carried_entries(world) == []


async def test_a_run_ended_before_its_handoff_was_accepted_stays_as_it_is() -> None:
    """The handoff names a run its sender ended with a reason meanwhile: the accept leaves it ended and Ana's, and
    the accept still goes through."""
    world = World()
    run_id, session_id = await a_run(world)
    await world.runs.add_steps(session_principal(session_id), run_id, [Step(uuid.uuid4(), 0, "write the readout")])
    await world.runs.end_run(session_principal(session_id), run_id, reason="The readout moved to Q1", base_version=None)
    await reactions(world).on_handoff_accepted(accepted(run_id, uuid.uuid4()))
    run = world.state.runs[run_id]
    assert (run.state, run.owner_member_id, run.session_id) == (RunState.ENDED, ANA, session_id)
    assert carried_entries(world) == []


class Witnessed(Sessions):
    """The sessions fake, noting which locks coordination held when the session row was written."""

    def __init__(self, world: World, claims: ClaimWorld) -> None:
        super().__init__(world.state)
        self._claims = claims
        self.locks_at_write: list[list[str]] = []

    async def add(self, session: Session) -> None:
        self.locks_at_write = [list(locks) for locks in self._claims.store.locked]
        await super().add(session)


async def test_a_coding_session_start_adopts_the_parked_claims_after_the_park_key_and_their_scopes() -> None:
    world = World()
    world.projects.project = SessionProject(
        builders.PROJECT, builders.SOURCE, "acme/payments", dt.timedelta(minutes=10)
    )
    claims = ClaimWorld()
    held = await claims.service.request(
        CLAIMING_BEN, ClaimSpec(kind=ResourceKind.PATH, source_id=builders.SOURCE, patterns=("src/api/**",))
    )
    handoff = uuid.uuid4()
    await claims.service.carry(CLAIMING_BEN, [held.claim.id], handoff, START + dt.timedelta(hours=16))
    acceptance = await claims.service.accept(
        ORG,
        [held.claim.id],
        handoff,
        member_id=ANA,
        project_id=builders.PROJECT,
        calling_session_id=None,
        named_session_id=None,
        sender_session_id=CLAIMING_BEN.session_id,
        attribution=Attribution.system(ORG),
    )
    (parked,) = acceptance.parked
    claims.clock.advance(hours=1)
    sessions = Witnessed(world, claims)
    journal = Journal(world.journal_store, world.clock, text_writer=world.journal_store)
    service = SessionService(
        sessions,
        Lanes(world.state),
        Activities(world.state),
        Runs(world.state),
        Statuses(world.state),
        SessionLog(world.state),
        Notices(world.state),
        world.projects,
        world.identity,
        world.coordination,
        world.ledger,
        journal,
        world.clock,
        ParkedClaimAdoption(CoordinationApi(claims.service, claims.store, claims.clock)),
    )
    request = SessionStartRequest(host_kind="claude-code", host_session_id="h-2", remote="github.com/acme/payments")
    started = await service.start(device_principal(), request)
    assert started.adoption is not None
    (adopted,) = started.adoption.claims
    assert (adopted.holder.session_id, adopted.lease_class, adopted.state) == (
        started.session.id,
        LeaseClass.SESSION,
        ClaimState.GRANTED,
    )
    assert (adopted.fencing_token or 0) > (parked.fencing_token or 0)
    assert adopted.hold_until == parked.lease_end, "D68: the hold keeps the end set at the acceptance"
    assert claims.store.rows[parked.id].state is ClaimState.TRANSFERRED
    park_key = f"park:{ANA}:{builders.PROJECT}"
    assert sessions.locks_at_write[-2:] == [[park_key], [parked.scope]], "the row comes after every advisory lock"
    assert "handoff.claims_adopted" in claims.types()
    assert world.state.sessions[started.session.id].id == started.session.id
