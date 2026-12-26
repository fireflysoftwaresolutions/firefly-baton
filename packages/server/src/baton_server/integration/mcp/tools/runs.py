"""Runs and their steps (contracts/mcp.md: ``baton_playbook_start``, ``baton_run``, ``baton_run_carry``,
``baton_step``).

``baton_playbook_start`` sends ``startPlaybookRun`` in the caller's session of the project (a ``prj_`` id or a project
key): the run pinned to one playbook version, in the plan ``plan`` names when given, each step routed to the member
or agent named in ``assignments`` (``mbr_`` or ``agt_`` ids, decoded as the REST body's), else by capability
(R45.2, R46.3). ``baton_run`` sends
``getRun``: the run with its playbook version and every step's state, what it still needs, its evidence, approvals
and last checkpoint. ``baton_run_carry`` sends ``carryRun`` into the session the call names. ``baton_step`` sends
``transitionStep`` for ``start`` (entry criteria; ``parts`` names one instance per part of a step of instances many,
D761), ``close`` (exit criteria, with its glyph, text, results and named ``outcome``), ``block`` and ``skip`` (with
the reason in ``text``), on the step's ``base_version`` when given (R49.3, R49.4); ``checkpoint`` sends
``postCheckpoint`` with ``text`` as the resume note and answers the step with that checkpoint as its last; ``resume``
sends ``resumeStep`` in the caller's session (R52.7, R52.8). A step is any part of the work: a literature search, a
draft section, a data cleaning pass or a code change.

An argument the action cannot record (a glyph on a checkpoint, a text on a resume) is refused at its pointer, never
dropped. Text a person or agent wrote (a checkpoint's note, a playbook's criterion) reaches the model framed.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_protocol.ids import encode
from baton_server.execution.adapters.web.models import PlaybookStartBody
from baton_server.execution.adapters.web.playbooks import playbook_start
from baton_server.execution.application.commands import (
    CarryRun,
    GetRun,
    PostCheckpoint,
    ResumeStep,
    StartPlaybookRun,
    TransitionStep,
)
from baton_server.execution.domain.procedures import NO_APPROVER
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, member_name, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.projects import required_project
from baton_server.integration.mcp.tools.support import model, present
from baton_server.shared.kernel.errors import NotFound, ValidationFailed

TRANSITIONS = {"start": "start", "close": "close", "block": "block", "skip": "skip"}
REASONED = ("block", "skip")  # their text is the transition's reason; a close's is its evidence
# The arguments each action cannot record: given, they answer 422 at their pointer.
UNRECORDED = {
    "checkpoint": ("glyph", "outcome", "results", "base_version", "parts"),
    "resume": ("text", "glyph", "outcome", "results", "parts"),
}
PLAYBOOK = {"display_name": "the playbook"}
APPROVAL = "approval"
CRITERION = "criterion"


def assignee_name(step: Mapping[str, Any]) -> str:
    assignee = step.get("assignee")
    if not isinstance(assignee, Mapping):
        return "unassigned"
    held = cast("Mapping[str, Any]", assignee)
    agent = cast("Mapping[str, Any]", held.get("agent") or {})
    if agent:
        return (
            f"{name(agent.get('label') or agent.get('host_kind') or 'an agent')} of {member_name(agent.get('member'))}"
        )
    if held.get("team"):
        return f"team {name(cast('Mapping[str, Any]', held['team']).get('name'))}"
    return member_name(held.get("member") or held)


def step_line(step: Mapping[str, Any]) -> str:
    needs = cast("list[Any]", step.get("needs") or [])
    marks = cast("list[Any]", step.get("marks") or [])
    return (
        f"- {name(step.get('number'))}. {name(step.get('name'), 200)} {name(step.get('id'))} "
        f"({name(step.get('state'))}, {assignee_name(step)}, version {name(step.get('version'))})"
        + (f"; needs {len(needs)}" if needs else "")
        + (f"; marks {', '.join(name(mark, 40) for mark in marks)}" if marks else "")
    )


def run_text(run: Mapping[str, Any], budget: int) -> str:
    steps = cast("list[Mapping[str, Any]]", run.get("steps") or [])
    playbook = f", playbook {name(run['playbook'], 200)}" if run.get("playbook") else ""
    lines = Lines(budget).add(
        f"Run {name(run.get('id'))} ({name(run.get('state'))}{playbook}): {len(steps)} steps, "
        f"{name(run.get('decisions_waiting') or 0)} decisions waiting, "
        f"{len(cast('list[Any]', run.get('approvals_missing') or []))} approvals missing."
    )
    if run.get("goal"):
        lines.add(f"Goal: {quoted(run['goal'], 400)}")
    unassigned = cast("list[Any]", run.get("unassigned_steps") or [])
    if unassigned:
        lines.add(f"No one with the capability could take: {', '.join(name(key, 60) for key in unassigned)}.")
    lines.extend(step_line(step) for step in steps)
    return lines.text()


def need_label(need: Mapping[str, Any]) -> str:
    """One thing a step still needs; a criterion's text is the playbook author's, so it is framed."""
    kind = name(need.get("type"), 40)
    if need.get("type") == CRITERION:
        return f"{kind} {quoted(need.get('detail'), 300, author=PLAYBOOK)}"
    return f"{kind} ({name(need.get('detail'), 200)})"


def waits_for_approvals(step: Mapping[str, Any]) -> bool:
    """A close that kept the step running because only its approvals are missing: the requests are open."""
    needs = cast("list[Mapping[str, Any]]", step.get("needs") or [])
    return step.get("state") == "running" and bool(needs) and all(need.get("type") == APPROVAL for need in needs)


def nobody_approves(step: Mapping[str, Any]) -> bool:
    """Its approval need says that no member can give it now (D121): no request opened."""
    needs = cast("list[Mapping[str, Any]]", step.get("needs") or [])
    return any(need.get("type") == APPROVAL and str(need.get("detail")).endswith(NO_APPROVER) for need in needs)


def step_text(step: Mapping[str, Any], *, closing: bool = False) -> str:
    lines = Lines(1500).add(f"Step {step_line(step).removeprefix('- ')}.")
    needs = cast("list[Mapping[str, Any]]", step.get("needs") or [])
    if needs:
        lines.add("Needs: " + "; ".join(need_label(need) for need in needs) + ".")
    if closing and waits_for_approvals(step) and nobody_approves(step):
        lines.add(
            "No member can approve it now, so no request is open; a holder of the role in the project must approve "
            "it, and the run's owner was told."
        )
    elif closing and waits_for_approvals(step):
        lines.add("Approval requests are open to the members who may approve it; their approval closes it.")
    checkpoint = step.get("last_checkpoint")
    if isinstance(checkpoint, Mapping):
        last = cast("Mapping[str, Any]", checkpoint)
        if last.get("note"):
            lines.add(f"Last checkpoint: {quoted(last['note'], 400)}")
        else:
            lines.add(f"Last checkpoint: {name(last.get('cause'), 40)} at {name(last.get('recorded_at'), 40)}.")
    return lines.text()


def refuse_unrecorded(call: ToolCall, action: str) -> None:
    given = [key for key in UNRECORDED.get(action, ()) if call.get(key) is not None]
    if given:
        raise ValidationFailed(
            f"A {action} does not record {', '.join(given)}; leave {'them' if len(given) > 1 else 'it'} out.",
            errors=[(f"/{key}", f"not recorded by a {action}") for key in given],
        )


OPEN_STEPS = frozenset({"pending", "running", "blocked", "unverified"})


def carry_text(run: Mapping[str, Any]) -> str:
    """The carried run, its goal quoted as its author's text, the session it now lives in and its open steps."""
    steps = cast("list[Mapping[str, Any]]", run.get("steps") or [])
    still = sum(1 for step in steps if step.get("state") in OPEN_STEPS)
    return (
        f"Carried run {name(run.get('id'))} ({quoted(run.get('goal'), 400)}) into session "
        f"{name(run.get('session'))}: {still} open step{'' if still == 1 else 's'}."
    )


@component
class RunTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {
            "baton_playbook_start": self.playbook_start,
            "baton_run": self.run,
            "baton_run_carry": self.run_carry,
            "baton_step": self.step,
        }

    async def playbook_start(self, call: ToolCall) -> ToolAnswer:
        project_id = await required_project(self._kit, call)
        session_id = await self._kit.session(call, project_id=project_id)
        values = present(
            {
                "project": encode("prj", project_id),
                "session": encode("ses", session_id),
                "version": call.get("version"),
                "item": call.get("item"),
                "title": call.get("title"),
                "plan": call.get("plan"),
                "inputs": call.get("inputs"),
                "assignments": call.get("assignments"),
                "skip": call.get("skip"),
            }
        )
        body = model(PlaybookStartBody, values)
        start = playbook_start(str(call.get("namespace") or "baton"), str(call.get("name")), body)
        run = await self._kit.send(call, StartPlaybookRun(call.principal, start))
        return ToolAnswer(run, run_text(run, call.spec.text_budget), position_meta())

    async def run(self, call: ToolCall) -> ToolAnswer:
        run = await self._kit.ask(GetRun(call.principal, call.required_id("run", "run")))
        return ToolAnswer(run, run_text(run, call.spec.text_budget), position_meta())

    async def run_carry(self, call: ToolCall) -> ToolAnswer:
        """``carryRun``: the person's orphaned run, or one an accepted handoff left with no session, into the session
        the call names, with the member's reach as REST has it (D615, D759)."""
        session_id = await self._kit.session(call)
        run = await self._kit.send(call, CarryRun(call.principal, call.required_id("run", "run"), session_id))
        return ToolAnswer(run, carry_text(run), position_meta())

    async def step(self, call: ToolCall) -> ToolAnswer:
        action = str(call.get("action"))
        refuse_unrecorded(call, action)
        text = call.text("text")
        if action == "checkpoint" and text is None:
            raise ValidationFailed(
                "A checkpoint records its resume note: say in text where the work stands and what comes next.",
                errors=[("/text", "required")],
            )
        session_id = await self._kit.session(call)
        run_id, step_id = call.required_id("run", "run"), call.required_id("step", "stp")
        step: Mapping[str, Any]
        if action == "checkpoint":
            assert text is not None  # noqa: S101 - refused above
            await self._kit.send(call, PostCheckpoint(call.principal, run_id, step_id, text, session_id=session_id))
            step = await self._step_of(call, run_id, step_id)
        elif action == "resume":
            command = ResumeStep(call.principal, run_id, step_id, session_id, base_version=call.get("base_version"))
            step = await self._kit.send(call, command)
        else:
            reasoned = action in REASONED
            transition = TransitionStep(
                call.principal,
                run_id,
                step_id,
                TRANSITIONS[action],
                glyph=call.text("glyph"),
                text=None if reasoned else text,
                results=call.ids("results", "res"),
                reason=text if reasoned else None,
                base_version=call.get("base_version"),
                outcome=call.text("outcome"),
                parts=tuple(cast("list[str]", call.get("parts") or [])),
            )
            step = await self._kit.send(call, transition)
        return ToolAnswer(step, step_text(step, closing=action == "close"), position_meta())

    async def _step_of(self, call: ToolCall, run_id: uuid.UUID, step_id: uuid.UUID) -> Mapping[str, Any]:
        """The step as the run reads now, with the checkpoint just posted as its last."""
        run = cast("Mapping[str, Any]", await self._kit.ask(GetRun(call.principal, run_id)))
        wanted = encode("stp", step_id)
        found = next(
            (step for step in cast("list[Mapping[str, Any]]", run.get("steps") or []) if step.get("id") == wanted),
            None,
        )
        if found is None:
            raise NotFound("step")
        return found
