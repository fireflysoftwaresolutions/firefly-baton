"""Take requests (D139, R56.2 to R56.8): requests of kind ``take`` that the context holding the unit opens when the
assignment rule does not let the requester take it at once.

The unit's context (work for ``item:<id>``, execution for ``step:<stp_ id>``) chooses the decider with
``choose_decider`` (the work's accountable, else the plan's owner, else a maintainer, skipping whoever is away or
holds no role) and checks the limits (``require_take_limits``); this service stores and journals the request, puts it
in the decider's inbox, and answers it: the current decider accepts (``TakeAccepted``, which the unit's context turns
into an assignment through the rule, the other open take requests of the unit withdrawn) or declines with a reason.
An agent answers only through the host-confirmed ``baton_take_answer`` from its person's own chat or Cowork session.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Final

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.inbox.application.ports import DuplicateTakeRequest
from baton_server.inbox.application.services import InboxDeps, InboxService, RequestView
from baton_server.inbox.domain.events import TakeAccepted
from baton_server.inbox.domain.inbox import InboxKind
from baton_server.inbox.domain.requests import Decider, Request, RequestState, TakeFor
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.assignment import Channel, channel_of
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import NotFound, RateLimited
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.text import sanitize_inline

TAKE_DUE: Final = dt.timedelta(days=7)
NOTE_LIMIT: Final = 2_000
DEFAULT_NOTE: Final = "Asked to take this work."
PAGE: Final = 500
WORDS: Final = {
    "taken_by_other": "someone else took the work.",
    "unit_closed": "the work is closed.",
    "plan_superseded": "its plan was superseded.",
    "requester_ineligible": "you may no longer work in the project.",
    "project_archived": "the project was archived.",
}
"""What a requester is told when baton withdraws their take request for a reason, unless the caller names it."""


def _ref(request_id: uuid.UUID) -> str:
    return encode("req", request_id)


@service
class TakeRequests:
    def __init__(self, deps: InboxDeps, inbox: InboxService) -> None:
        self._d = deps
        self._inbox = inbox

    async def open(
        self,
        principal: Principal,
        *,
        unit: str,
        title: str,
        project_id: uuid.UUID | None,
        decider: Decider,
        take_for: TakeFor,
        note: str | None,
    ) -> Request:
        """Open a take request to ``decider``; it reaches the decider's inbox with the unit's title (R56.2)."""
        text = await self._d.journal.store_text(
            principal.org_id, "text", note or DEFAULT_NOTE, author_member_id=principal.member_id, limit=NOTE_LIMIT
        )
        now = await self._d.clock.now()
        request, events = Request.ask_take(
            id=uuid7(),
            org_id=principal.org_id,
            project_id=project_id,
            unit=unit,
            sender=principal.attribution(),
            decider=decider.member_id,
            basis=decider.basis,
            take_for=take_for,
            text=text,
            due_at=now + TAKE_DUE,
            now=now,
            passed_over=decider.passed_over,
        )
        try:
            await self._d.requests.add(request)
        except DuplicateTakeRequest:
            mine = [
                r.id
                for r in await self.open_about(principal.org_id, unit)
                if r.from_member_id == principal.member_id and r.from_agent_id == principal.agent_id
            ]
            raise RateLimited(
                open_requests=mine, detail="You already asked to take this work; that request is open."
            ) from None
        await self._inbox.record_request(request, events, principal.attribution())
        await self._inbox.notify(
            principal.org_id,
            member_ids=[decider.member_id],
            kind=InboxKind.REQUEST.value,
            ref_type="request",
            ref_id=_ref(request.id),
            summary=f"Asked to take {sanitize_inline(title, 200)}",
            project_id=project_id,
            ends_at=request.due_at,
        )
        return request

    async def open_about(self, org_id: uuid.UUID, unit: str, *, moment: AsOf | None = None) -> Sequence[Request]:
        """The unit's open take requests, oldest first: now, or as of ``moment``."""
        found = (
            await self._d.requests.open_about(org_id, unit)
            if moment is None
            else await self._inbox.history().open_about(org_id, unit, moment=moment)
        )
        return [request for request in found if request.is_take]

    async def open_counts(
        self, org_id: uuid.UUID, units: Collection[str], *, moment: AsOf | None = None
    ) -> Mapping[str, int]:
        """How many open take requests each unit has, now or as of ``moment``, in one statement."""
        if moment is None:
            return await self._d.requests.open_take_counts(org_id, units)
        return await self._inbox.history().open_take_counts(org_id, units, moment=moment)

    async def open_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Request]:
        """Every open take request of a project, oldest first."""
        return await self._d.requests.open_takes_in_project(org_id, project_id)

    async def open_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> Sequence[uuid.UUID]:
        """The open take requests of one requester (a person, or an agent) in a project, for the limits (R56.7)."""
        found = await self._d.requests.open_takes_of(org_id, project_id, member_id, agent_id)
        return [request.id for request in found]

    async def _withdraw(self, request: Request, reason: str, words: str | None, now: dt.datetime) -> None:
        """baton withdraws one open take request with ``reason`` and tells its requester why, in ``words`` or the
        reason's own (R56.5, R56.8)."""
        stored = request.version
        events = request.withdraw_by_baton(reason)
        await self._d.requests.save(request, based_on=stored)
        await self._inbox.record_request(request, events, Attribution.system(request.org_id))
        await self._inbox.close_copies(request, now)
        await self._inbox.tell_sender(request, f"withdrawn: {words or WORDS.get(reason, reason)}")

    async def withdraw(
        self,
        org_id: uuid.UUID,
        unit: str,
        *,
        reason: str,
        keep: uuid.UUID | None = None,
        words: str | None = None,
    ) -> int:
        """baton withdraws the unit's open take requests (taken by someone else, the unit closed, the project
        archived, the plan superseded, the requester no longer eligible: R56.5, R56.8), each requester told why in
        ``words`` ("DOC-3 is done.", "taken by Ben Okafor") or the reason's own; answers how many."""
        now = await self._d.clock.now()
        withdrawn = 0
        for request in await self.open_about(org_id, unit):
            if request.id == keep:
                continue
            await self._withdraw(request, reason, words, now)
            withdrawn += 1
        return withdrawn

    async def open_by(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[Request]:
        """Every open take request the member, or one of their agents, sent in the projects (every project when
        None; none for an empty collection), oldest first."""
        return list(await self._d.requests.open_takes_by(org_id, member_id, project_ids))

    async def withdraw_of(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None, *, reason: str
    ) -> int:
        """Every open take request the member, or one of their agents, sent in the projects (every project when None):
        a removal withdraws them (D190, R56.8); answers how many."""
        found = await self.open_by(org_id, member_id, project_ids)
        now = await self._d.clock.now()
        for request in found:
            await self._withdraw(request, reason, None, now)
        return len(found)

    async def withdraw_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID, *, reason: str) -> int:
        """Every open take request of a project (an archive): answers how many."""
        now = await self._d.clock.now()
        withdrawn = 0
        for request in await self._d.requests.open_takes_in_project(org_id, project_id):
            await self._withdraw(request, reason, None, now)
            withdrawn += 1
        return withdrawn

    def _as_person(self, principal: Principal, *, confirmed_tool: bool, session_is_own_chat: bool) -> bool:
        """The decider answers as the person from the console or the device CLI, or through the host-confirmed
        ``baton_take_answer`` from their own chat or Cowork session (409 ``session-not-eligible`` elsewhere)."""
        channel = channel_of(principal, confirmed_tool=confirmed_tool, session_is_own_chat=session_is_own_chat)
        return channel is not Channel.AGENT

    async def accept(
        self,
        principal: Principal,
        request: Request,
        *,
        note: str | None,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
    ) -> RequestView:
        """The current decider accepts: the unit's context assigns the work through the rule in this unit (a
        refusal there undoes the answer), and the unit's other open take requests are withdrawn (R56.4, R56.5)."""
        as_person = self._as_person(principal, confirmed_tool=confirmed_tool, session_is_own_chat=session_is_own_chat)
        text = (
            await self._d.journal.store_text(
                principal.org_id, "answer", note, author_member_id=principal.member_id, limit=NOTE_LIMIT
            )
            if note
            else None
        )
        stored = request.version
        now = await self._d.clock.now()
        events = request.accept_take(text, by=principal.attribution(), as_person=as_person, now=now)
        await self._inbox.require_working(principal, request.project_id)
        await self._d.requests.save(request, based_on=stored)
        await self._inbox.record_request(request, events, principal.attribution())
        await self._inbox.close_copies(request, now)
        await self._d.bus.publish(
            TakeAccepted(
                org_id=principal.org_id,
                request_id=request.id,
                unit=request.subject_ref or "",
                project_id=request.project_id,
                take_for=(request.take_for or TakeFor.PERSON).value,
                requester=request.sender,
                decider=principal.attribution(),
                decider_principal=principal,
                confirmed_tool=confirmed_tool,
                session_is_own_chat=session_is_own_chat,
            )
        )
        requester = request.from_member_id
        taker = (await self._d.directory.members(principal.org_id, [requester])).get(requester)
        await self.withdraw(
            principal.org_id,
            request.subject_ref or "",
            reason="taken_by_other",
            keep=request.id,
            words=f"taken by {sanitize_inline(taker.display_name)}" if taker is not None else None,
        )
        await self._inbox.tell_sender(request, "accepted")
        return await self._inbox.request_view(request)

    async def decline(
        self,
        principal: Principal,
        request: Request,
        *,
        reason: str,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
    ) -> RequestView:
        """The current decider declines with a reason of 10 to 500 characters (R56.4)."""
        as_person = self._as_person(principal, confirmed_tool=confirmed_tool, session_is_own_chat=session_is_own_chat)
        why = await self._d.journal.store_text(
            principal.org_id, "reason", reason, author_member_id=principal.member_id, limit=NOTE_LIMIT
        )
        stored = request.version
        now = await self._d.clock.now()
        events = request.decline_take(why, by=principal.attribution(), as_person=as_person, now=now)
        await self._d.requests.save(request, based_on=stored)
        await self._inbox.record_request(request, events, principal.attribution())
        await self._inbox.close_copies(request, now)
        await self._inbox.tell_sender(request, "declined")
        return await self._inbox.request_view(request)

    async def pass_on(self, org_id: uuid.UUID, request_id: uuid.UUID, decider: Decider) -> Request:
        """baton passes an open take request to the next decider (its decider went away or lost the role)."""
        request = await self._d.requests.get(org_id, request_id)
        if request is None or not request.is_take or request.state is not RequestState.OPEN:
            raise NotFound("take request")
        passed = decider.passed_over[-1] if decider.passed_over else None
        if passed is None:
            raise ValueError("a request passes on past the decider it passed over")
        stored = request.version
        events = request.pass_on(decider.member_id, passed, basis=decider.basis)
        await self._d.requests.save(request, based_on=stored)
        await self._inbox.record_request(request, events, Attribution.system(org_id))
        await self._inbox.close_copies(request, await self._d.clock.now())
        await self._inbox.notify(
            org_id,
            member_ids=[decider.member_id],
            kind=InboxKind.REQUEST.value,
            ref_type="request",
            ref_id=_ref(request.id),
            summary="A take request was passed on to you",
            project_id=request.project_id,
            ends_at=request.due_at,
        )
        return request
