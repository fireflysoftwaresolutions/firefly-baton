"""Runs and their steps (contracts/mcp.md: ``baton_run``, ``baton_step``).

``baton_run`` sends ``getRun``: the run with its playbook version and every step's state, what it still needs, its
evidence, approvals and last checkpoint. ``baton_step`` sends ``transitionStep`` for ``start`` (entry criteria),
``close`` (exit criteria, with its glyph, text and results), ``block`` and ``skip`` (with the reason in ``text``), on
the step's ``base_version`` when given (R49.3, R49.4). A step is any part of the work: a literature search, a draft
section, a data cleaning pass or a code change.

``checkpoint`` and ``resume`` answer 422 ``validation`` at ``/action`` until execution serves ``postCheckpoint`` and
``resumeStep``, and a named ``outcome`` answers 422 at ``/outcome`` until ``transitionStep`` records it: an argument
the server cannot act on is refused, never dropped.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_server.execution.application.commands import GetRun, TransitionStep
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, member_name, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.shared.kernel.errors import ValidationFailed

TRANSITIONS = {"start": "start", "close": "close", "block": "block", "skip": "skip"}
NOT_SERVED = ("checkpoint", "resume")
REASONED = ("block", "skip")  # their text is the transition's reason; a close's is its evidence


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
        f"{name(run.get('approvals_missing') or 0)} approvals missing."
    )
    if run.get("goal"):
        lines.add(f"Goal: {quoted(run['goal'], 400)}")
    lines.extend(step_line(step) for step in steps)
    return lines.text()


def step_text(step: Mapping[str, Any]) -> str:
    return Lines(1500).add(f"Step {step_line(step).removeprefix('- ')}.").text()


@component
class RunTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"baton_run": self.run, "baton_step": self.step}

    async def run(self, call: ToolCall) -> ToolAnswer:
        run = await self._kit.ask(GetRun(call.principal, call.required_id("run", "run")))
        return ToolAnswer(run, run_text(run, call.spec.text_budget), position_meta())

    async def step(self, call: ToolCall) -> ToolAnswer:
        await self._kit.session(call)
        action = str(call.get("action"))
        if action in NOT_SERVED:
            raise ValidationFailed(
                f"{action} is not served yet; start, close, block or skip the step.", errors=[("/action", "not served")]
            )
        if call.get("outcome") is not None:
            raise ValidationFailed(
                "A step's named outcome is not recorded yet; close it with its glyph and text.",
                errors=[("/outcome", "not recorded")],
            )
        text = call.text("text")
        reasoned = action in REASONED
        command = TransitionStep(
            call.principal,
            call.required_id("run", "run"),
            call.required_id("step", "stp"),
            TRANSITIONS[action],
            glyph=call.text("glyph"),
            text=None if reasoned else text,
            results=call.ids("results", "res"),
            reason=text if reasoned else None,
            base_version=call.get("base_version"),
        )
        step = await self._kit.send(call, command)
        return ToolAnswer(step, step_text(step), position_meta())
