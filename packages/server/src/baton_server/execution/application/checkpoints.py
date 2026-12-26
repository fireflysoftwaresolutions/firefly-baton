"""Checkpoints on every progress note, result and claim change (ADR 0037 decision 4, R52.7).

A running step or activity records what it holds at that moment: its results and claims, and the note of a progress
note. The note is the run's own entry (``run.note_posted``); results are the ledger's (``result.recorded``) and
claims coordination's (``claim.*``), so execution reads the entries those contexts already journal instead of
reaching into them: ``CheckpointRecorder`` is an ``EntryObserver`` that sees each sealed batch inside the appending
transaction and journals its ``step.checkpointed`` entries in that same transaction.

It observes after the live stream (``@order``), so the live events of a batch come before those of the checkpoints
it caused. A lease renewal (``claim.renewed``) changes no claim a step holds and records nothing; the release of a
session's claims at its end leaves the session-end checkpoint (``session_ended``) to name them.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Final

from pyfly.container import Provider, component, order

from baton_server.execution.application.ports import (
    ActivityRepository,
    CheckpointRepository,
    CoordinationGateway,
    LedgerGateway,
    RunRepository,
    SessionRepository,
    SessionStepRuns,
)
from baton_server.execution.domain.work import (
    CHECKPOINT_RECORDS,
    Activity,
    ActivityState,
    CheckpointCause,
    ProgressRun,
    Step,
    StepCheckpoint,
    StepState,
)
from baton_server.journal.application.api import Entry, EntryObserver, Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.ids import uuid7

CLAIM_CHANGES: Final = frozenset(
    {
        "claim.granted",
        "claim.released",
        "claim.expired",
        "claim.transferred",
        "claim.broken",
        "claim.upgraded",
        "claim.extended",
    }
)
"""The claim entries that change what a session holds or how; ``claim.renewed`` only moves a lease."""

AFTER_THE_LIVE_STREAM: Final = 100


@component
@order(AFTER_THE_LIVE_STREAM)
class CheckpointRecorder(EntryObserver):
    """One checkpoint per running step or activity a batch's notes, results and claim changes concern."""

    def __init__(
        self,
        journal: Provider[Journal],
        runs: RunRepository,
        step_runs: SessionStepRuns,
        activities: ActivityRepository,
        checkpoints: CheckpointRepository,
        sessions: SessionRepository,
        coordination: CoordinationGateway,
        ledger: LedgerGateway,
        clock: DatabaseClock,
    ) -> None:
        self._journal = journal
        self._runs = runs
        self._step_runs = step_runs
        self._activities = activities
        self._checkpoints = checkpoints
        self._sessions = sessions
        self._coordination = coordination
        self._ledger = ledger
        self._clock = clock

    async def observe(self, entries: Sequence[Entry]) -> None:
        sessions: dict[tuple[uuid.UUID, uuid.UUID], Entry] = {}
        for entry in entries:
            if entry.type == "run.note_posted":
                await self._on_note(entry)
            elif entry.type == "result.recorded":
                await self._on_result(entry)
            elif entry.type in CLAIM_CHANGES and entry.payload.get("reason") != "session_end":
                holder = _uuid(_after(entry).get("holder_session"))
                if holder is not None:
                    sessions.setdefault((entry.org_id, holder), entry)  # one checkpoint per session and batch
        for (org_id, session_id), entry in sessions.items():
            await self._on_claims(org_id, session_id, entry)

    # -- causes ------------------------------------------------------------------------------------------------------

    async def _on_note(self, entry: Entry) -> None:
        run_id = _uuid(entry.subject_id)
        note = await self._note(entry)
        run = await self._runs.get(entry.org_id, run_id) if run_id is not None else None
        if run is None or note is None:
            return
        for step in _running(run):
            await self._of_step(entry, run, step, CheckpointCause.NOTE, note=note)

    async def _on_result(self, entry: Entry) -> None:
        result_id = _uuid(entry.subject_id)
        step_id, activity_id = _uuid(entry.payload.get("step")), _uuid(entry.payload.get("activity"))
        added = (result_id,) if result_id is not None else ()
        if step_id is not None:
            site = (await self._runs.step_sites(entry.org_id, [step_id])).get(step_id)
            run = await self._runs.get(entry.org_id, site[0]) if site is not None else None
            step = next((step for step in run.steps if step.id == step_id), None) if run is not None else None
            if run is not None and step is not None and step.state is StepState.RUNNING:
                await self._of_step(entry, run, step, CheckpointCause.RESULT, added=added)
        if activity_id is not None:
            activity = await self._activities.get(entry.org_id, activity_id)
            if activity is not None and activity.state is ActivityState.RUNNING:
                await self._of_activity(entry, activity, CheckpointCause.RESULT, added=added)

    async def _on_claims(self, org_id: uuid.UUID, session_id: uuid.UUID, entry: Entry) -> None:
        """Coordination journals a claim change with the claim scope locks held: a session that runs no step and
        no activity, most of them, costs one read and records nothing."""
        if not await self._step_runs.at_work(org_id, session_id):
            return
        for run in await self._step_runs.running_of_session(org_id, session_id):
            for step in _running(run):
                if step.session_id == session_id:
                    await self._of_step(entry, run, step, CheckpointCause.CLAIM)
        for activity in await self._activities.open_of_session(org_id, session_id):
            if activity.state is ActivityState.RUNNING:
                await self._of_activity(entry, activity, CheckpointCause.CLAIM)

    # -- what a checkpoint holds -------------------------------------------------------------------------------------

    async def _of_step(
        self,
        cause_entry: Entry,
        run: ProgressRun,
        step: Step,
        cause: CheckpointCause,
        *,
        note: TextField | None = None,
        added: tuple[uuid.UUID, ...] = (),
    ) -> None:
        evidence = await self._ledger.step_evidence(run.org_id, step.id, run.project_id)
        results = [*(result.id for result in evidence.results), *added]
        checkpoint, drafted = StepCheckpoint.record(
            org_id=run.org_id,
            checkpoint_id=uuid7(),
            run=run,
            step=step,
            cause=cause,
            now=await self._clock.now(),
            note=note,
            result_ids=_newest(results),
            claim_ids=await self._claims(run.org_id, step.session_id),
            session_id=step.session_id,
        )
        await self._checkpoints.add(checkpoint)
        await self._record(cause_entry.attribution, run.project_id, drafted)

    async def _of_activity(
        self, cause_entry: Entry, activity: Activity, cause: CheckpointCause, *, added: tuple[uuid.UUID, ...] = ()
    ) -> None:
        """An activity's results are those of its last checkpoint and the new one: the ledger keeps no read of an
        activity's results."""
        last = (await self._checkpoints.latest_of_activities(activity.org_id, [activity.id])).get(activity.id)
        results = [*(last.result_ids if last is not None else ()), *added]
        checkpoint, drafted = StepCheckpoint.of_activity(
            org_id=activity.org_id,
            checkpoint_id=uuid7(),
            activity=activity,
            cause=cause,
            now=await self._clock.now(),
            result_ids=_newest(results),
            claim_ids=await self._claims(activity.org_id, activity.session_id),
            session_id=activity.session_id,
        )
        await self._checkpoints.add(checkpoint)
        session = await self._sessions.get(activity.org_id, activity.session_id)
        await self._record(cause_entry.attribution, session.project_id if session is not None else None, drafted)

    async def _claims(self, org_id: uuid.UUID, session_id: uuid.UUID | None) -> list[uuid.UUID]:
        if session_id is None:
            return []
        return _newest(await self._coordination.held_claim_ids(org_id, session_id))

    async def _note(self, entry: Entry) -> TextField | None:
        """The note's own stored text, so the checkpoint references the row the run's entry does."""
        ref = next(((text_id, digest) for field, text_id, digest in entry.text_refs if field == "note"), None)
        if ref is None:
            return None
        text_id, digest = ref
        stored = next((text for text in entry.texts if text.id == text_id), None)
        if stored is not None:
            body, author = stored.body, stored.author_member_id
        else:
            view = (await self._journal.get().texts(entry.org_id, [text_id])).get(text_id)
            if view is None or view.body is None:
                return None
            body, author = view.body, view.author_member_id
        return TextField("note", body, author, text_id=text_id, commitment=bytes.fromhex(digest))

    async def _record(self, attribution: Attribution, project_id: uuid.UUID | None, drafted: EntryDraft) -> None:
        org_id = attribution.org_id
        chain = ChainRef.project(project_id) if project_id else ChainRef.organization(org_id)
        await self._journal.get().record(org_id, chain, [drafted], attribution, project_id=project_id)


def _running(run: ProgressRun) -> list[Step]:
    return [step for step in run.steps if step.state is StepState.RUNNING]


def _newest(ids: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    """At most the newest ``CHECKPOINT_RECORDS`` distinct ids, in their order: a busy step never fails its cause."""
    distinct = list(dict.fromkeys(ids))
    return distinct[-CHECKPOINT_RECORDS:]


def _after(entry: Entry) -> Mapping[str, Any]:
    after = entry.payload.get("after")
    return after if isinstance(after, Mapping) else {}


def _uuid(value: object) -> uuid.UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None
