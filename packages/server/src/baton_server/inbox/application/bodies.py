"""The inbox's records as the contract writes them (``Request``, ``InboxItem``), shared by REST and MCP.

Each page is rendered with one batch read of the references it names (``References.book``), one of the team names
and one of the project keys, never one per row. Free text comes as ``AuthoredText``: the text as written, its
author, and the frame agents receive.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import decode, encode
from baton_server.inbox.application.ports import (
    Directory,
    PersonLoad,
    RequesterLoads,
    RequestSubject,
    RequestSubjects,
    StepLedger,
    StepMarks,
    StepRuns,
)
from baton_server.inbox.application.services import REASON_LIMIT, InboxItemView, RequestView
from baton_server.inbox.domain.inbox import InboxKind
from baton_server.inbox.domain.requests import TEXT_LIMIT, DeciderBasis, Request, TakeFor
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.kernel.text import frame

type Body = dict[str, Any]


def _time(moment: dt.datetime | None) -> str | None:
    return format_time(moment) if moment is not None else None


def _id(prefix: str, value: uuid.UUID | None) -> str | None:
    return encode(prefix, value) if value is not None else None


def authored(text: TextField, book: ReferenceBook, limit: int) -> Body:
    author = book.member(text.author_member_id)
    name = str(author["display_name"]) if author is not None else "unknown"
    return {"text": text.text, "author": author, "framed": frame(text.text, name, None, limit)}


@service
class InboxBodies:
    def __init__(
        self,
        references: References,
        directory: Directory,
        loads: RequesterLoads | None = None,
        marks: StepMarks | None = None,
        subjects: RequestSubjects | None = None,
        runs: StepRuns | None = None,
        ledger: StepLedger | None = None,
    ) -> None:
        """``runs`` names each step approval request's run (``Request.run``); a page of such requests needs it.
        ``ledger`` answers the approver's inputs a step approval request shows when read alone."""
        self._references = references
        self._directory = directory
        self._loads = loads
        self._marks = marks
        self._subjects = subjects
        self._runs = runs
        self._ledger = ledger

    async def _step_runs(self, org_id: uuid.UUID, requests: Sequence[Request]) -> dict[uuid.UUID, uuid.UUID]:
        """Each step approval request's run, in one read for the page: request id to run id."""
        steps = {request.id: step for request in requests if (step := _approved_step(request)) is not None}
        if not steps:
            return {}
        if self._runs is None:
            raise RuntimeError("the inbox was built without the runs of run steps")
        runs = await self._runs.step_runs(org_id, set(steps.values()))
        return {request_id: runs[step] for request_id, step in steps.items() if step in runs}

    async def request(
        self, view: RequestView, reader: Principal | None = None, *, approver_inputs: bool = False
    ) -> Body:
        """One request; with ``approver_inputs`` (getRequest, read in the present) it adds ``approver_inputs``: for a
        step approval request to a member, what the step uses that they wrote and what it approves that they
        produced (D435), as ``reader`` may see the run's project now; null for every other request, without a
        reader, and to a reader who can no longer see the project."""
        body = (await self.requests(view.request.org_id, [view], reader))[0]
        if approver_inputs:
            body["approver_inputs"] = await self._approver_inputs(view.request, body, reader)
        return body

    async def _approver_inputs(self, request: Request, body: Body, reader: Principal | None) -> Body | None:
        step = _approved_step(request)
        member = request.to.member_id
        if step is None or member is None or reader is None:
            return None
        if self._ledger is None:
            raise RuntimeError("the inbox was built without the ledger's step approvals")
        found = await self._ledger.approver_inputs(reader, step, request.project_id, member)
        return {"member": body["to"]["member"], **found} if found is not None else None

    async def requests(
        self, org_id: uuid.UUID, views: Sequence[RequestView], reader: Principal | None = None
    ) -> list[Body]:
        """The requests of one page; a take request shows its requester's load as ``reader`` may see it (R56.9),
        in one read for the page, and null without a reader. A page never carries ``approver_inputs``."""
        requests = [view.request for view in views]
        takers = {r.from_member_id for r in requests if r.is_take}
        loads = await self._loads.loads(reader, takers) if reader and self._loads is not None and takers else {}
        attributions = [r.sender for r in requests] + [r.answered_by for r in requests if r.answered_by is not None]
        book = await self._references.book(
            org_id,
            attributions=attributions,
            members=[r.to.member_id for r in requests if r.to.member_id is not None]
            + [passed.member_id for r in requests for passed in r.passed_over]
            + [t.author_member_id for r in requests for t in (r.text, r.answer_text) if t and t.author_member_id],
            agents=[r.to.agent_id for r in requests if r.to.agent_id is not None],
        )
        teams = await self._directory.team_names(org_id, {r.to.team_id for r in requests if r.to.team_id})
        runs = await self._step_runs(org_id, requests)
        bodies: list[Body] = []
        for request in requests:
            team = request.to.team_id
            bodies.append(
                {
                    "id": encode("req", request.id),
                    "kind": request.kind.value,
                    "project": _id("prj", request.project_id),
                    "subject": request.subject_ref,
                    "run": _id("run", runs.get(request.id)),
                    "from": book.attribution(request.sender, request.created_at),
                    "to": {
                        "member": book.member(request.to.member_id),
                        "team": {"id": encode("team", team), "name": teams[team]}
                        if team is not None and team in teams
                        else None,
                        "agent": book.agent(request.to.agent_id),
                    },
                    "text": authored(request.text, book, TEXT_LIMIT),
                    "due_at": format_time(request.due_at),
                    "state": request.state.value,
                    "answer": authored(request.answer_text, book, TEXT_LIMIT) if request.answer_text else None,
                    "answered_by": book.attribution(request.answered_by, request.answered_at or request.created_at)
                    if request.answered_by is not None
                    else None,
                    "answered_at": _time(request.answered_at),
                    "created_at": format_time(request.created_at),
                    "version": request.version,
                    "take": _take(request, book, loads.get(request.from_member_id)) if request.is_take else None,
                }
            )
        return bodies

    async def request_page(self, org_id: uuid.UUID, page: Page[RequestView], reader: Principal | None = None) -> Body:
        return {"items": await self.requests(org_id, page.items, reader), "next_cursor": page.next_cursor}

    async def inbox_items(self, org_id: uuid.UUID, views: Sequence[InboxItemView]) -> list[Body]:
        takers = [v.item.taken_by_member_id for v in views if v.item.taken_by_member_id is not None]
        authors = [v.item.reason.author_member_id for v in views if v.item.reason and v.item.reason.author_member_id]
        book = await self._references.book(org_id, members=[*takers, *authors])
        subjects = await self._approval_subjects(org_id, views)
        marks = await self._step_marks(org_id, subjects)
        bodies = [
            {
                "id": encode("inb", view.item.id),
                "kind": view.item.kind.value,
                "ref": _item_ref(view.item.ref_id, subjects.get(view.item.id)),
                "project": {"id": encode("prj", view.item.project_id), "key": view.project_key}
                if view.item.project_id is not None and view.project_key is not None
                else None,
                "initiative": {
                    "id": encode("ini", view.initiative.id),
                    "slug": view.initiative.slug,
                    "name": view.initiative.name,
                }
                if view.initiative is not None
                else None,
                "summary": view.item.summary,
                "reason": authored(view.item.reason, book, REASON_LIMIT) if view.item.reason is not None else None,
                "created_at": format_time(view.item.created_at),
                "waiting_since": _time(view.item.waiting_since),
                "ends_at": _time(view.item.ends_at),
                "taken_by": book.member(view.item.taken_by_member_id),
                "done_at": _time(view.item.done_at),
                "actions": view.item.actions(),
            }
            for view in views
        ]
        for body, view in zip(bodies, views, strict=True):
            if view.item.id in marks:
                body["marks"] = marks[view.item.id]
        return bodies

    async def _approval_subjects(
        self, org_id: uuid.UUID, views: Sequence[InboxItemView]
    ) -> dict[uuid.UUID, RequestSubject]:
        """What the approval items of a page approve, by the item's id: an approval item is stored under its request
        (the request its actions answer), so one read of those requests' subjects serves the whole page."""
        approvals = {
            view.item.id: decode(view.item.ref_id, "req")
            for view in views
            if view.item.kind is InboxKind.APPROVAL
            and view.item.ref_type == REQUEST
            and view.item.ref_id.startswith(REQUEST_PREFIX)
        }
        if not approvals:
            return {}
        if self._subjects is None:
            raise RuntimeError("the inbox was built without its requests' subjects")
        found = await self._subjects.subjects(org_id, set(approvals.values()))
        return {item: found[request] for item, request in approvals.items() if request in found}

    async def _step_marks(
        self, org_id: uuid.UUID, subjects: Mapping[uuid.UUID, RequestSubject]
    ) -> dict[uuid.UUID, list[Any]]:
        """``InboxItem.marks`` of the approval items of run steps, by the item's id: one read of the steps' marks for
        the whole page; no other item has the key."""
        steps: dict[uuid.UUID, uuid.UUID] = {}
        projects: dict[uuid.UUID, uuid.UUID | None] = {}
        for item, found in subjects.items():
            step = _step_of(found.subject_ref)
            if step is not None:
                steps[item] = step
                projects[step] = found.project_id
        if not steps:
            return {}
        if self._marks is None:
            raise RuntimeError("the inbox was built without the marks of run steps")
        marks = await self._marks.steps_marks(org_id, projects)
        return {item: list(marks.get(step, [])) for item, step in steps.items()}

    async def inbox_item(self, view: InboxItemView) -> Body:
        return (await self.inbox_items(view.item.org_id, [view]))[0]

    async def inbox_page(self, org_id: uuid.UUID, page: Page[InboxItemView]) -> Body:
        return {"items": await self.inbox_items(org_id, page.items), "next_cursor": page.next_cursor}


REQUEST = "request"
REQUEST_PREFIX = "req_"
STEP_SUBJECT = "step:"
RESULT_SUBJECT = "result:"


def _item_ref(stored: str, subject: RequestSubject | None) -> str:
    """``InboxItem.ref``, what the item is about: an approval item names what its request approves,
    ``step:<stp_ id>`` for a run step and the result's ``res_`` id for a result; any other item, or an approval of
    anything else, names what it was stored under."""
    about = subject.subject_ref if subject is not None else None
    if about is not None and about.startswith(STEP_SUBJECT):
        return about
    if about is not None and about.startswith(RESULT_SUBJECT):
        return about.removeprefix(RESULT_SUBJECT)
    return stored


def _approved_step(request: Request) -> uuid.UUID | None:
    """The run step a step approval request is about; None for every other request."""
    return _step_of(request.subject_ref) if request.is_step_approval else None


def _step_of(subject: str | None) -> uuid.UUID | None:
    """The run step a request's subject names (``step:<stp_ id>``), else None."""
    if subject is None or not subject.startswith(STEP_SUBJECT):
        return None
    return decode(subject.removeprefix(STEP_SUBJECT), "stp")


def _take(request: Request, book: ReferenceBook, load: PersonLoad | None) -> Body:
    """A take request's unit, for whom, the requester's load, why baton chose its decider and whom it passed over
    (R56)."""
    passed = []
    for over in request.passed_over:
        member = book.member(over.member_id)
        if member is not None:
            passed.append({"member": member, "reason": over.reason.value, "until": _date(over.until)})
    return {
        "unit": request.subject_ref or "",
        "for": (request.take_for or TakeFor.PERSON).value,
        "requester_load": {"open": load.open, "capacity": load.capacity} if load is not None else None,
        "decider_basis": (request.decider_basis or DeciderBasis.MAINTAINER).value,
        "passed_over": passed,
    }


def _date(value: dt.date | None) -> str | None:
    return value.isoformat() if value is not None else None
