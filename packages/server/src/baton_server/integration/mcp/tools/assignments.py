"""Who does what (contracts/mcp.md: ``baton_plan_work``, ``baton_assignments``, ``baton_take``,
``baton_take_answer``, ``baton_assign``, ``baton_distribute``, ``baton_distribute_apply``), on the work, execution
and inbox contexts' commands and queries (``getPlanWork``, ``listAssignments``, ``takeItem`` and ``takeStep``,
``answerRequest`` and ``declineRequest`` of a take request, ``assignItem`` and ``assignStep``,
``previewDistribution``, ``applyDistribution``). Every change goes through the assignment rule in the handlers
(ADR 0044); this module only decides which channel a call speaks for:

- ``baton_take_answer`` is always the person's answer: host-confirmed (``confirmed_tool``), it counts only from the
  person's own chat or Cowork session (``own_chat_session``); from any other session the handler answers 409
  ``session-not-eligible`` and nothing changes.
- ``baton_assign`` and ``baton_distribute_apply`` change the caller's own work, their run's steps and unassigned work
  as the agent; another person's work is the person's change, confirmed by the host only from the person's own chat
  or Cowork session. From any other session the rule's 403 ``person-required`` answers 409 ``session-not-eligible``,
  as the tools' descriptions say, with the console path the person uses instead.

A device token at ``/mcp`` never counts as the person (D169): ``own_chat_session`` is false for it, whatever the
client calls itself. Text a person or agent wrote (a take note, a reason) reaches the model framed.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, cast

from pyfly.container import component

from baton_protocol.problems import ProblemType
from baton_server.execution.adapters.web.controller import role_change as step_role_change
from baton_server.execution.adapters.web.models import AssignmentChangeBody
from baton_server.execution.application.commands import AssignStep, ListRuns, TakeStep
from baton_server.inbox.application.commands import AnswerRequest, DeclineRequest, GetRequest
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, assignee_name, member_name, name, quoted
from baton_server.integration.mcp.tools.chat import own_chat_session
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.support import model
from baton_server.shared.kernel.errors import Conflict, DomainError, NotFound, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.web.representation import body_id
from baton_server.work.adapters.web.controller import holder_spec, role_change
from baton_server.work.adapters.web.models import AssigneeWrite, AssignmentChange
from baton_server.work.application.board import AssignmentFilters, parse_holder, parse_role
from baton_server.work.application.commands import (
    ApplyDistribution,
    AssignItem,
    GetPlanWork,
    ListAssignments,
    PreviewDistribution,
    TakeItem,
)
from baton_server.work.application.distribution import parse_by

ITEM = "item:"
STEP = "step:"
PERSON = "person"
TAKE = "take"
NOT_ELIGIBLE = (
    "Another person's work changes only as that person's own answer, from their chat or Cowork session where the "
    "host asks them to confirm; nothing changed."
)


def unit_of(call: ToolCall) -> tuple[str, str]:
    """The ``unit`` argument as (``item`` or ``step``, the item's id or the step's ``stp_`` id); the input schema's
    pattern already holds."""
    unit = str(call.get("unit"))
    if unit.startswith(ITEM):
        return "item", unit.removeprefix(ITEM)
    return "step", unit.removeprefix(STEP)


def counted(count: int, noun: str) -> str:
    """``count`` of ``noun`` in plain English: "1 unit", "3 units"."""
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def unit_line(unit: Mapping[str, Any]) -> str:
    """One unit of work: an item, or a step with what it is for (its run's item, else its run's goal, quoted as the
    author's text) and the open step it waits for (R57.15)."""
    accountable = unit.get("accountable")
    line = (
        f"- {name(unit.get('id'))} {name(unit.get('title'), 160)} ({name(unit.get('state'))}; responsible "
        f"{assignee_name(unit.get('responsible'))}"
        + (f"; accountable {member_name(accountable)}" if accountable else "")
        + (f"; due {name(unit.get('due_date'), 20)}" if unit.get("due_date") else "")
        + ("; overdue" if unit.get("overdue") else "")
        + (f"; {counted(unit['take_requests_open'], 'take request')}" if unit.get("take_requests_open") else "")
        + _purpose(unit)
        + ")"
    )
    return line


def _purpose(unit: Mapping[str, Any]) -> str:
    item = cast("Mapping[str, Any] | None", unit.get("item"))
    waits = cast("Mapping[str, Any] | None", unit.get("waits_for"))
    text = ""
    if item:
        text += f"; for {name(item.get('id'))} {name(item.get('title'), 160)}"
    elif unit.get("run_goal"):
        text += f"; run goal {quoted(unit['run_goal'], 200)}"
    if waits:
        text += f"; waits for {name(waits.get('number'))} {name(waits.get('name'), 120)}"
    return text


def warning_lines(body: Mapping[str, Any]) -> list[str]:
    return [f"Warning: {name(warning.get('text'), 300)}" for warning in body.get("warnings") or []]


def load_label(entry: Mapping[str, Any]) -> str:
    """One person's load as "Ana Ruiz 3 of 5" (R59.6): open work against capacity, never a ranking."""
    load = cast("Mapping[str, Any]", entry.get("load") or {})
    return f"{member_name(entry.get('person'))} {load.get('open', 0)} of {load.get('capacity', '-')}"


def plan_work_text(work: Mapping[str, Any], budget: int) -> str:
    plan = cast("Mapping[str, Any]", work.get("plan") or {})
    totals = cast("Mapping[str, Any]", work.get("totals") or {})
    units = cast("list[Mapping[str, Any]]", work.get("units") or [])
    owner = plan.get("owner")
    lines = Lines(budget).add(
        f"Who does what in {name(plan.get('id'))} {name(plan.get('title'), 160)}: {counted(len(units), 'unit')}, "
        f"{totals.get('unassigned', 0)} unassigned, {totals.get('overdue', 0)} overdue, {totals.get('blocked', 0)} "
        f"blocked, {counted(totals.get('take_requests_waiting', 0), 'take request')} waiting."
    )
    lines.add(
        (f"Owner {member_name(owner)}" if owner else "No owner")
        + ("; open to take." if plan.get("open_to_take") else "; taking asks the owner.")
    )
    loads = cast("list[Mapping[str, Any]]", totals.get("load") or [])
    if loads:
        lines.add("Load: " + ", ".join(load_label(entry) for entry in loads) + ".")
    lines.extend(unit_line(unit) for unit in units)
    if work.get("next_cursor"):
        lines.add(f"More: call baton_plan_work again with cursor {name(work['next_cursor'], 200)}.")
    return lines.text()


def assignments_text(page: Mapping[str, Any], budget: int, *, open_only: bool = True) -> str:
    """My work as one line per unit, in the server's order (items and steps together by due date, undated ones last,
    items before steps at one date), each title framed inline; an empty page says whether it looked at open work
    only."""
    units = cast("list[Mapping[str, Any]]", page.get("items") or [])
    lines = Lines(budget)
    if not units:
        which = "no open item or step" if open_only else "no item or step, open or done,"
        return lines.add(f"Nothing here: {which} holds this role for this holder.").text()
    lines.add(f"{counted(len(units), 'unit')}, by due date, undated last; items before steps at one date:")
    lines.extend(unit_line(unit) for unit in units)
    if page.get("next_cursor"):
        lines.add(f"More: call baton_assignments again with cursor {name(page['next_cursor'], 200)}.")
    return lines.text()


def take_text(result: Mapping[str, Any]) -> str:
    unit = cast("Mapping[str, Any]", result.get("unit") or {})
    lines = Lines(2000)
    if result.get("outcome") == "taken":
        lines.add(
            f"Taken: {name(unit.get('id'))} {name(unit.get('title'), 160)} is now "
            f"{assignee_name(unit.get('responsible'))}'s."
        )
    else:
        request = cast("Mapping[str, Any]", result.get("request") or {})
        said = [f"{member_name(result.get('decider'))} has your request."]
        # A decider passed over is away, or no longer holds the role that decides: the console's words for both.
        for skipped in cast("list[Mapping[str, Any]]", result.get("passed_over") or []):
            why = "is away" + (f" until {day_of(skipped['until'])}" if skipped.get("until") else "")
            said.append(
                f"{member_name(skipped.get('member'))} "
                f"{why if skipped.get('reason') == 'away' else 'no longer decides it'}."
            )
        lines.add(
            f"Asked to take {name(unit.get('id'))} {name(unit.get('title'), 160)} "
            f"(request {name(request.get('id'))}): " + " ".join(said)
        )
    lines.extend(warning_lines(result))
    return lines.text()


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
"""The months as a sentence names them, whatever the server's locale."""


def day_of(value: object) -> str:
    """A date as people read it in a sentence: ``2027-01-05`` is "Jan 5". A value that is no date keeps its slot."""
    try:
        day = dt.date.fromisoformat(str(value))
    except ValueError:
        return name(value, 20)
    return f"{MONTHS[day.month - 1]} {day.day}"


def request_answer_text(request: Mapping[str, Any]) -> str:
    take = cast("Mapping[str, Any]", request.get("take") or {})
    return (
        Lines(2000)
        .add(f"Take request {name(request.get('id'))} for {name(take.get('unit'), 120)}: {name(request.get('state'))}.")
        .text()
    )


def assignment_text(result: Mapping[str, Any]) -> str:
    unit = cast("Mapping[str, Any]", result.get("item") or result.get("step") or {})
    title = unit.get("title") or unit.get("name")
    responsible = unit.get("responsible") or unit.get("assignee")
    lines = Lines(2000).add(
        f"Assigned: {name(unit.get('id'))} {name(title, 160)}, responsible {assignee_name(responsible)}"
        + (f", accountable {member_name(unit['accountable'])}" if unit.get("accountable") else "")
        + "."
    )
    return lines.extend(warning_lines(result)).text()


def preview_text(preview: Mapping[str, Any], budget: int) -> str:
    units = cast("list[Mapping[str, Any]]", preview.get("units") or [])
    lines = Lines(budget)
    if preview.get("message"):
        return lines.add(name(preview["message"], 300)).text()
    proposed = [entry for entry in units if entry.get("proposed")]
    lines.add(
        f"Distribution of {name(preview.get('plan'))}: {len(proposed)} of {len(units)} units get a proposal. Changes "
        "nothing; "
        + (
            "apply it as previewed with baton_distribute_apply, passing basis as it is."
            if preview.get("can_apply")
            else "you may not apply it: your person applies it from the console."
        )
    )
    for entry in units:
        unit = cast("Mapping[str, Any]", entry.get("unit") or {})
        target = assignee_name(entry.get("proposed")) if entry.get("proposed") else "stays as it is"
        lines.add(f"- {name(unit.get('id'))} {name(unit.get('title'), 120)}: {target} ({name(entry.get('why'), 300)})")
    if preview.get("remaining"):
        lines.add(f"{preview['remaining']} more units wait for the next preview.")
    return lines.text()


def distribution_text(result: Mapping[str, Any]) -> str:
    lines = Lines(2000).add(
        f"Applied distribution {name(result.get('distribution'))}: {result.get('applied', 0)} units."
    )
    lines.extend(unit_line(unit) for unit in cast("list[Mapping[str, Any]]", result.get("units") or []))
    return lines.extend(warning_lines(result)).text()


async def as_person_or_agent[R](own_chat: bool, change: Callable[[bool], Awaitable[R]]) -> R:
    """Run ``change`` as the person when the call comes from their own chat or Cowork session, else as the agent;
    a change only the person may make answers 409 ``session-not-eligible`` from any other session."""
    try:
        return await change(own_chat)
    except DomainError as refused:
        if own_chat or refused.slug is not ProblemType.PERSON_REQUIRED:
            raise
        raise Conflict(ProblemType.SESSION_NOT_ELIGIBLE, NOT_ELIGIBLE, extensions=refused.extensions) from refused


@component
class AssignmentTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {
            "baton_plan_work": self.plan_work,
            "baton_assignments": self.assignments,
            "baton_take": self.take,
            "baton_take_answer": self.take_answer,
            "baton_assign": self.assign,
            "baton_distribute": self.distribute,
            "baton_distribute_apply": self.distribute_apply,
        }

    async def _own_chat(self, call: ToolCall) -> bool:
        session = await self._kit.optional_session(call)
        return session is not None and await own_chat_session(self._kit, call, session)

    async def plan_work(self, call: ToolCall) -> ToolAnswer:
        query = GetPlanWork(call.principal, str(call.get("plan")), limit=call.get("limit"), cursor=call.text("cursor"))
        work = await self._kit.ask(query)
        return ToolAnswer(work, plan_work_text(work, call.spec.text_budget), position_meta())

    async def assignments(self, call: ToolCall) -> ToolAnswer:
        """My work: ``holder`` me is the calling agent, or the person and their agents (``listAssignments``)."""
        filters = AssignmentFilters(
            holder=parse_holder(call.text("holder"), "/holder"),
            role=parse_role(call.text("role"), "/role"),
            project_id=call.id("project", "prj"),
            plan=call.text("plan"),
            open=call.get("open") is not False,
        )
        query = ListAssignments(call.principal, filters, limit=call.get("limit"), cursor=call.text("cursor"))
        page = await self._kit.ask(query)
        text = assignments_text(page, call.spec.text_budget, open_only=filters.open)
        return ToolAnswer(page, text, position_meta())

    async def take(self, call: ToolCall) -> ToolAnswer:
        kind, ref = unit_of(call)
        await self._kit.optional_session(call)
        for_person, note = call.get("for") == PERSON, call.text("note")
        command: Any
        if kind == "item":
            command = TakeItem(call.principal, ref, for_person=for_person, note=note)
        else:
            step_id = body_id(ref, "stp", "/unit")
            assert step_id is not None  # noqa: S101 - the input schema's pattern requires the id
            run_id = await self._run_of(call, step_id)
            command = TakeStep(call.principal, run_id, step_id, for_person=for_person, note=note)
        result = await self._kit.send(call, command)
        return ToolAnswer(result, take_text(result), position_meta())

    async def take_answer(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        own_chat = await own_chat_session(self._kit, call, session)
        request_id = call.required_id("request", "req")
        read = cast("Mapping[str, Any]", await self._kit.ask(GetRequest(call.principal, request_id)))
        if read.get("kind") != TAKE:
            raise ValidationFailed(
                "baton_take_answer answers a take request; answer this one with baton_answer.",
                errors=[("/request", "not a take request")],
            )
        if call.get("accept") is True:
            command: Any = AnswerRequest(
                call.principal,
                request_id,
                None,
                accept=True,
                confirmed_tool=True,
                session_is_own_chat=own_chat,
                session_id=session,
            )
        else:
            reason = call.text("reason")
            if reason is None:
                raise ValidationFailed(
                    "Declining a take request needs a reason of 10 to 500 characters.", errors=[("/reason", "required")]
                )
            command = DeclineRequest(
                call.principal, request_id, reason, confirmed_tool=True, session_is_own_chat=own_chat
            )
        request = await self._kit.send(call, command)
        return ToolAnswer(request, request_answer_text(request), position_meta())

    async def assign(self, call: ToolCall) -> ToolAnswer:
        own_chat = await self._own_chat(call)
        kind, ref = unit_of(call)
        change = call.mapping("change")
        if kind == "item":
            body = model(AssignmentChange, change, "/change")
            roles = role_change(body)

            async def assign_item(confirmed: bool) -> dict[str, Any]:
                command = AssignItem(
                    call.principal,
                    ref,
                    roles,
                    based_on=body.base_version,
                    confirmed_tool=confirmed,
                    session_is_own_chat=confirmed,
                )
                return await self._kit.send(call, command)

            result = await as_person_or_agent(own_chat, assign_item)
        else:
            step_body = model(AssignmentChangeBody, change, "/change")
            step_id = body_id(ref, "stp", "/unit")
            assert step_id is not None  # noqa: S101 - the input schema's pattern requires the id
            run_id = await self._run_of(call, step_id)
            step_roles = step_role_change(step_body)

            async def assign_step(confirmed: bool) -> dict[str, Any]:
                command = AssignStep(
                    call.principal,
                    run_id,
                    step_id,
                    step_roles,
                    base_version=step_body.base_version,
                    confirmed_tool=confirmed,
                    session_is_own_chat=confirmed,
                )
                return await self._kit.send(call, command)

            result = await as_person_or_agent(own_chat, assign_step)
        return ToolAnswer(result, assignment_text(result), position_meta())

    async def _run_of(self, call: ToolCall, step_id: uuid.UUID) -> uuid.UUID:
        page = cast(
            "Mapping[str, Any]", await self._kit.ask(ListRuns(call.principal, PageRequest.of(1, None), step_id=step_id))
        )
        runs = cast("list[Mapping[str, Any]]", page.get("items") or [])
        found = body_id(str(runs[0].get("id")), "run", "/unit") if runs else None
        if found is None:
            raise NotFound("step")
        return found

    async def distribute(self, call: ToolCall) -> ToolAnswer:
        query = PreviewDistribution(
            call.principal,
            str(call.get("plan")),
            parse_by(call.text("by")),
            reassign_not_started=call.get("reassign_not_started") is True,
        )
        preview = await self._kit.ask(query)
        return ToolAnswer(preview, preview_text(preview, call.spec.text_budget), position_meta())

    async def distribute_apply(self, call: ToolCall) -> ToolAnswer:
        own_chat = await self._own_chat(call)
        basis = call.mapping("basis")
        changes = tuple(
            (
                str(cast("Mapping[str, Any]", change)["unit"]),
                holder_spec(
                    model(
                        AssigneeWrite, cast("Mapping[str, Any]", change)["responsible"], f"/changes/{index}/responsible"
                    ),
                    f"/changes/{index}/responsible",
                ),
            )
            for index, change in enumerate(cast("list[Any]", call.get("changes") or []))
        )

        async def apply(confirmed: bool) -> dict[str, Any]:
            command = ApplyDistribution(
                call.principal,
                str(call.get("plan")),
                tuple(sorted({str(part) for part in cast("list[Any]", basis.get("by") or [])})),
                basis.get("reassign_not_started") is True,
                str(basis.get("inputs_sha256")),
                changes,
                str(call.get("reason")),
                confirmed_tool=confirmed,
                session_is_own_chat=confirmed,
            )
            return await self._kit.send(call, command)

        result = await as_person_or_agent(own_chat, apply)
        return ToolAnswer(result, distribution_text(result), position_meta())
