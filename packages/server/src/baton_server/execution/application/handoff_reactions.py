"""Execution's part of a handoff: an accepted handoff's carried runs change owner (R35.6), and a session's start
adopts the claims parked for its member in its project (claims.md P16, ADR 0029, ADR 0040).

``HandoffRuns`` reacts to ``HandoffAccepted`` in the accept transaction: each carried run still owned by the sender
(not finished, not given to someone else meanwhile) is owned by the receiver and carried to the session that got the
claims; when every claim parked there is no such session, the run keeps its session and its owner changes, journaled
``run.carried`` with ``to_session`` null, and the receiver's next session carries it with ``carryRun``.

``ParkedClaimAdoption`` runs coordination's P16 inside the session start unit: the park key and the parked claims'
scopes first, then the session row (``write``, at the decision time), then the adoption.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Awaitable, Callable

from pyfly.container import service
from pyfly.context.events import app_event_listener

from baton_server.coordination.application.api import AdoptingSession, Adoption, CoordinationApi
from baton_server.execution.application.ports import RunRepository
from baton_server.execution.domain.sessions import Session
from baton_server.execution.domain.work import RunState
from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.events import ChainRef, EntryDraft


@service
class HandoffRuns:
    def __init__(self, runs: RunRepository, journal: Journal) -> None:
        self._runs = runs
        self._journal = journal

    @app_event_listener
    async def on_handoff_accepted(self, fact: HandoffAccepted) -> None:
        for run_id in fact.run_ids:
            run = await self._runs.get(fact.org_id, run_id)
            if run is None or run.state is RunState.DONE or run.owner_member_id != fact.from_member_id:
                continue  # finished, or no longer the sender's: it stays as it is
            based_on = run.version
            run.owner_member_id = fact.to_member_id
            if fact.session_id is not None:
                events = run.carry(to_session=fact.session_id, via="handoff")
            else:
                run.version += 1
                events = [
                    EntryDraft(
                        "run.carried", "run", run.id, {"to_session": None, "via": "handoff", "after": run.after()}
                    )
                ]
            await self._runs.save(run, based_on)
            chain = ChainRef.project(run.project_id) if run.project_id else ChainRef.organization(fact.org_id)
            await self._journal.record(fact.org_id, chain, events, fact.attribution, project_id=run.project_id)


@service
class ParkedClaimAdoption:
    def __init__(self, coordination: CoordinationApi) -> None:
        self._coordination = coordination

    async def adopt(
        self, session: Session, attribution: Attribution, write: Callable[[], Awaitable[None]]
    ) -> Adoption | None:
        """P16 for a session of a member in a project (a new or a resumed one): ``write`` stores the session row after
        the park key and the scope locks. A session of no member or no project adopts nothing, and ``write`` runs at
        once."""
        if session.member_id is None or session.project_id is None:
            await write()
            return None

        async def start(_: dt.datetime) -> None:
            await write()

        return await self._coordination.adopt_parked(
            session.org_id,
            session.member_id,
            session.project_id,
            AdoptingSession(session.id, session.host_kind, session.source_id),
            attribution=attribution,
            start=start,
        )

    async def adopt_rest(
        self,
        session: Session,
        attribution: Attribution,
        on_batch: Callable[[Adoption], Awaitable[None]] | None = None,
    ) -> Adoption | None:
        """P16 outside the start's unit, called after it commits: the scopes a start left beyond its 50, or every
        parked claim of a session back from stale, 50 scopes per unit of its own; ``on_batch`` runs in each batch's
        unit. A session of no member or no project adopts nothing."""
        if session.member_id is None or session.project_id is None:
            return None
        return await self._coordination.adopt_parked_in_batches(
            session.org_id,
            session.member_id,
            session.project_id,
            AdoptingSession(session.id, session.host_kind, session.source_id),
            attribution=attribution,
            on_batch=on_batch,
        )
