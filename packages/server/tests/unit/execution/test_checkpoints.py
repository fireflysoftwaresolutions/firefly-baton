"""Checkpoints of running steps and activities on every progress note, result and claim change (ADR 0037 decision
4, R52.7): execution reads the entries the run, the ledger and coordination journal and records a checkpoint of what
each running step or activity holds then."""

import uuid

from pyfly.container.ordering import get_order

from baton_server.execution.application.checkpoints import CheckpointRecorder
from baton_server.execution.domain.work import Activity, CheckpointCause, ProgressRun, RunMode, Step, StepCheckpoint
from baton_server.integration.live.components import JournalLiveObserver
from baton_server.ledger.application.api import EvidenceResult, StepEvidence
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.fakes import Activities, Checkpoints, Runs, Sessions
from packages.server.tests.unit.execution.world import ORG, PROJECT, World, session_principal
from packages.server.tests.unit.shared.clock import START


class Given[T]:
    """A ``Provider`` of one built object."""

    def __init__(self, value: T) -> None:
        self._value = value

    def get(self) -> T:
        return self._value


def recording(world: World | None = None, *, runs: Runs | None = None, activities: Activities | None = None) -> World:
    world = world or World()
    world.journal.add_observer(
        CheckpointRecorder(
            Given(world.journal),  # pyright: ignore[reportArgumentType] - a Provider's get() is all it uses
            Runs(world.state),
            runs or Runs(world.state),
            activities or Activities(world.state),
            Checkpoints(world.state),
            Sessions(world.state),
            world.coordination,
            world.ledger,
            world.clock,
        )
    )
    return world


async def running(world: World) -> tuple[Principal, uuid.UUID, Step, Step]:
    """A run of the session's with its first step running in that session and its second pending."""
    session = (await world.start()).session
    principal = session_principal(session.id)
    run = await world.runs.start_run(
        principal,
        goal="size the heat pump market",
        mode=RunMode.AUTO,
        kind_of_work="research",
        estimate_minutes=60,
        project_id=None,
        session_id=None,
        steps=[Step(uuid.uuid4(), 0, "desk research"), Step(uuid.uuid4(), 0, "interviews")],
    )
    first, second = run.steps
    await world.runs.transition_step(principal, run.id, first.id, "start")
    return principal, run.id, first, second


async def activity_of(world: World, session_id: uuid.UUID) -> Activity:
    activity = Activity(ORG, uuid.uuid4(), session_id, uuid.uuid4(), "Survey the grid operators", START)
    await Activities(world.state).add(activity)
    return activity


async def recorded(world: World, principal: Principal, *drafts: EntryDraft) -> None:
    """Entries as another context journals them, in the caller's chain."""
    await world.journal.record(ORG, ChainRef.project(PROJECT.project_id), drafts, principal.attribution())


def result_recorded(
    result: uuid.UUID, *, step: uuid.UUID | None = None, activity: uuid.UUID | None = None
) -> EntryDraft:
    return EntryDraft("result.recorded", "result", result, {"kind": "document", "step": step, "activity": activity})


def claim_entry(type_: str, holder: uuid.UUID, **payload: str) -> EntryDraft:
    return EntryDraft(
        type_, "claim", uuid.uuid4(), {**payload, "after": {"state": "granted", "holder_session": holder}}
    )


def of(world: World, cause: CheckpointCause) -> list[StepCheckpoint]:
    return [checkpoint for checkpoint in world.state.checkpoints if checkpoint.cause is cause]


async def test_a_progress_note_records_a_checkpoint_of_each_running_step_of_the_run_with_the_note() -> None:
    world = recording()
    principal, run_id, first, _ = await running(world)
    claim, earlier = uuid.uuid4(), uuid.uuid4()
    assert principal.session_id is not None
    world.coordination.claims[principal.session_id] = [(claim, "doc_part")]
    world.ledger.evidence[first.id] = StepEvidence((EvidenceResult(earlier, "document", "live"),))

    await world.runs.post_note(principal, run_id, "Four of nine reports read; the tariff tables are next.", None)

    (checkpoint,) = world.state.checkpoints  # the pending step records none
    assert (checkpoint.cause, checkpoint.step_id, checkpoint.run_id) == (CheckpointCause.NOTE, first.id, run_id)
    assert (checkpoint.result_ids, checkpoint.claim_ids) == ((earlier,), (claim,))
    assert checkpoint.note is not None
    assert checkpoint.note.text == "Four of nine reports read; the tariff tables are next."
    entries = world.journal_store.entries_by_chain
    note = next(e for chain in entries.values() for e in chain if e.type == "run.note_posted")
    entry = next(e for chain in entries.values() for e in chain if e.type == "step.checkpointed")
    assert entry.subject_id == str(first.id)
    assert entry.payload == {"cause": "note", "results": [str(earlier)], "claims": [str(claim)]}
    assert entry.text_refs == note.text_refs[:1]  # the note's own stored text, not a copy


async def test_a_result_of_a_running_step_records_a_checkpoint_of_the_steps_results() -> None:
    world = recording()
    principal, _, first, second = await running(world)
    earlier, result = uuid.uuid4(), uuid.uuid4()
    world.ledger.evidence[first.id] = StepEvidence((EvidenceResult(earlier, "document", "live"),))

    await recorded(world, principal, result_recorded(result, step=first.id))
    await recorded(world, principal, result_recorded(uuid.uuid4(), step=second.id))  # a pending step's: none

    (checkpoint,) = of(world, CheckpointCause.RESULT)
    assert (checkpoint.step_id, checkpoint.result_ids) == (first.id, (earlier, result))


async def test_a_result_of_a_running_activity_adds_to_the_results_of_its_last_checkpoint() -> None:
    world = recording()
    principal, *_ = await running(world)
    assert principal.session_id is not None
    activity = await activity_of(world, principal.session_id)
    first, second = uuid.uuid4(), uuid.uuid4()

    await recorded(world, principal, result_recorded(first, activity=activity.id))
    await recorded(world, principal, result_recorded(second, activity=activity.id))

    checkpoints = of(world, CheckpointCause.RESULT)
    assert [(c.activity_id, c.step_id, c.result_ids) for c in checkpoints] == [
        (activity.id, None, (first,)),
        (activity.id, None, (first, second)),
    ]
    assert checkpoints[1].session_id == principal.session_id


async def test_a_claim_change_of_a_session_records_one_checkpoint_of_each_of_its_running_steps_and_activities() -> None:
    world = recording()
    principal, _, first, _ = await running(world)
    session_id = principal.session_id
    assert session_id is not None
    activity = await activity_of(world, session_id)
    paused = await activity_of(world, session_id)
    paused.transition("pause", START)
    claim = uuid.uuid4()
    world.coordination.claims[session_id] = [(claim, "dataset")]

    await recorded(world, principal, claim_entry("claim.granted", session_id), claim_entry("claim.granted", session_id))

    checkpoints = of(world, CheckpointCause.CLAIM)
    assert [(c.step_id, c.activity_id) for c in checkpoints] == [(first.id, None), (None, activity.id)]
    assert all(c.claim_ids == (claim,) for c in checkpoints)


async def test_a_release_at_session_end_a_lease_renewal_and_another_sessions_claim_record_none() -> None:
    world = recording()
    principal, *_ = await running(world)
    session_id = principal.session_id
    assert session_id is not None

    await recorded(
        world,
        principal,
        claim_entry("claim.released", session_id, reason="session_end"),
        claim_entry("claim.renewed", session_id),
        claim_entry("claim.expired", uuid.uuid4(), reason="lease"),
    )

    assert of(world, CheckpointCause.CLAIM) == []


class CountedRuns(Runs):
    """The runs a session runs steps of, counting each read of them."""

    reads = 0

    async def running_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[ProgressRun]:
        self.reads += 1
        return await super().running_of_session(org_id, session_id)


class CountedActivities(Activities):
    """A session's open activities, counting each read of them."""

    reads = 0

    async def open_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Activity]:
        self.reads += 1
        return await super().open_of_session(org_id, session_id)


async def test_a_claim_change_of_a_session_that_runs_no_step_or_activity_reads_neither() -> None:
    """Coordination journals claims with the claim scope locks held (the hook path): a session that runs no step and
    no activity, the common case, costs the observer one read, not a read of its runs and one of its activities."""
    world = World()
    runs, activities = CountedRuns(world.state), CountedActivities(world.state)
    recording(world, runs=runs, activities=activities)
    principal = session_principal((await world.start()).session.id)
    assert principal.session_id is not None
    idle = await activity_of(world, principal.session_id)
    idle.transition("pause", START)  # a paused activity records no checkpoint either

    await recorded(world, principal, claim_entry("claim.granted", principal.session_id))

    assert (runs.reads, activities.reads, of(world, CheckpointCause.CLAIM)) == (0, 0, [])


def test_the_recorder_sees_each_batch_after_the_live_stream_so_its_entries_stream_after_their_cause() -> None:
    assert get_order(CheckpointRecorder) > get_order(JournalLiveObserver)
