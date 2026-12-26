"""A tool guardrail and run hooks for the OpenAI Agents SDK: the CLI hooks' claim check, in process."""

from __future__ import annotations

import json
from typing import Any

import pytest

from baton_sdk.integrations.openai_agents import TOO_MANY_TEXT, UNREADABLE_TEXT, BatonAgentsHooks

DOC = "chapters/2/refunds.md"
CONFLICT = "baton: chapters/2/refunds.md is held by Ana (drafting agent on ana-mbp) since 10:02: refund chapter."
SECRET_TEXT = "Draft numbers nobody outside the team may see: 4,812 refunds."  # noqa: S105 (document text)


def hooks_for(baton: Any, clock: Any, workspace: Any) -> BatonAgentsHooks:
    return BatonAgentsHooks(
        baton.origin,
        baton.device_token,
        root=workspace,
        place={"source": "src_01jfb0q4z6x8n2m4k6h8g0f2d4", "part": {"kind": "folder", "label": "chapters"}},
        agent_label="research agent",
        transport=baton.transport(),
        monotonic=clock,
    )


def arguments(**fields: Any) -> str:
    return json.dumps(fields)


async def test_an_edit_inside_another_holders_claim_is_rejected_with_the_servers_text(
    baton: Any, clock: Any, workspace: Any
) -> None:
    async with hooks_for(baton, clock, workspace) as hooks:
        baton.answer_next(decision="deny", text=CONFLICT)
        reply = await hooks.check_tool_call(
            "write_section", "call_1", arguments(path=DOC, text=SECRET_TEXT), paths="path", kind="modify"
        )

    assert (reply.decision, reply.text) == ("deny", CONFLICT)
    sent = baton.events()[0]
    assert sent["event"] == "edit.intent"
    assert sent["tool"] == {"name": "write_section", "kind": "modify"}
    assert sent["paths"] == [{"path": DOC, "op": "modify", "is_dir": False}]
    assert sent["host"]["tool_use_id"] == "call_1"
    assert baton.sent[0].body["host_kind"] == "openai-agents-sdk"
    assert all(SECRET_TEXT.encode() not in request.raw for request in baton.sent)


async def test_paths_come_from_the_named_arguments_or_a_function(baton: Any, clock: Any, workspace: Any) -> None:
    async with hooks_for(baton, clock, workspace) as hooks:
        await hooks.check_tool_call(
            "move_section", "call_1", arguments(source=DOC, target="chapters/3.md"), paths=("source", "target")
        )
        await hooks.check_tool_call(
            "write_tables",
            "call_2",
            arguments(files=[{"name": "data/q1.csv"}, {"name": "data/q2.csv"}]),
            paths=lambda given: [item["name"] for item in given["files"]],
            kind="create",
        )

    first, second = baton.events()
    assert [entry["path"] for entry in first["paths"]] == [DOC, "chapters/3.md"]
    assert [(entry["path"], entry["op"]) for entry in second["paths"]] == [
        ("data/q1.csv", "create"),
        ("data/q2.csv", "create"),
    ]


async def test_arguments_without_a_readable_path_are_allowed_and_said_once(
    baton: Any, clock: Any, workspace: Any
) -> None:
    async with hooks_for(baton, clock, workspace) as hooks:
        first = await hooks.check_tool_call("write_section", "call_1", "{not json", paths="path")
        second = await hooks.check_tool_call("write_section", "call_2", arguments(text=SECRET_TEXT), paths="path")

    assert (first.decision, first.text) == ("allow", UNREADABLE_TEXT)
    assert (second.decision, second.text) == ("allow", "")
    assert baton.events() == []


async def test_a_checked_call_that_ran_is_recorded_once(baton: Any, clock: Any, workspace: Any) -> None:
    async with hooks_for(baton, clock, workspace) as hooks:
        await hooks.check_tool_call("write_section", "call_1", arguments(path=DOC), paths="path")
        await hooks.tool_finished("call_1")
        await hooks.tool_finished("call_1")
        await hooks.tool_finished("call_unknown")

    events = baton.events()
    assert [event["event"] for event in events] == ["edit.intent", "edit.done"]
    assert events[1]["paths"] == [{"path": DOC, "op": "modify", "is_dir": False}]
    assert events[1]["host"]["tool_use_id"] == "call_1"


async def test_a_rejected_call_is_never_recorded_as_done(baton: Any, clock: Any, workspace: Any) -> None:
    async with hooks_for(baton, clock, workspace) as hooks:
        baton.answer_next(decision="deny", text=CONFLICT)
        await hooks.check_tool_call("write_section", "call_1", arguments(path=DOC), paths="path")
        await hooks.tool_finished("call_1")

    assert [event["event"] for event in baton.events()] == ["edit.intent"]


async def test_a_real_agent_run_skips_a_rejected_tool_and_tells_the_model_why(
    baton: Any, clock: Any, workspace: Any
) -> None:
    agents = pytest.importorskip("agents", reason="the openai-agents extra is not installed")
    testing = pytest.importorskip("agents.testing", reason="the openai-agents extra is not installed")
    scripted_model, assistant_message, function_call = (
        testing.ScriptedModel,
        testing.assistant_message,
        testing.function_call,
    )

    written: list[str] = []
    baton.answer_next()  # turn.start, when the agent starts
    baton.answer_next(decision="deny", text=CONFLICT)
    async with hooks_for(baton, clock, workspace) as hooks:

        @agents.function_tool(tool_input_guardrails=[hooks.edit_guardrail("path")])
        def write_section(path: str, text: str) -> str:
            """Write one section of a chapter."""
            written.append(path)
            return "written"

        model = scripted_model(
            [
                [function_call("write_section", {"path": DOC, "text": SECRET_TEXT}, call_id="call_1")],
                [assistant_message("I will pick other work.")],
            ]
        )
        agent = agents.Agent(name="drafter", instructions=hooks.briefing or "", tools=[write_section], model=model)
        no_tracing = agents.RunConfig(tracing_disabled=True)
        result = await agents.Runner.run(
            agent, "Draft the refund chapter", hooks=hooks.run_hooks(), run_config=no_tracing
        )

    assert written == []
    assert result.final_output == "I will pick other work."
    assert CONFLICT in json.dumps(model.calls[1].input, default=str)
    assert [event["event"] for event in baton.events()] == ["turn.start", "edit.intent", "turn.end"]


async def test_a_real_agent_run_records_an_allowed_edit_after_the_tool_ran(
    baton: Any, clock: Any, workspace: Any
) -> None:
    agents = pytest.importorskip("agents", reason="the openai-agents extra is not installed")
    testing = pytest.importorskip("agents.testing", reason="the openai-agents extra is not installed")
    scripted_model, assistant_message, function_call = (
        testing.ScriptedModel,
        testing.assistant_message,
        testing.function_call,
    )

    written: list[str] = []
    async with hooks_for(baton, clock, workspace) as hooks:

        @agents.function_tool(tool_input_guardrails=[hooks.edit_guardrail("path")])
        def write_section(path: str, text: str) -> str:
            """Write one section of a chapter."""
            written.append(path)
            return "written"

        model = scripted_model(
            [
                [function_call("write_section", {"path": DOC, "text": SECRET_TEXT}, call_id="call_1")],
                [assistant_message("Done.")],
            ]
        )
        agent = agents.Agent(name="drafter", instructions="Draft.", tools=[write_section], model=model)
        no_tracing = agents.RunConfig(tracing_disabled=True)
        await agents.Runner.run(agent, "Draft the refund chapter", hooks=hooks.run_hooks(), run_config=no_tracing)

    assert written == [DOC]
    assert [event["event"] for event in baton.events()] == ["turn.start", "edit.intent", "edit.done", "turn.end"]
    assert all(SECRET_TEXT.encode() not in request.raw for request in baton.sent)


async def test_a_call_naming_more_paths_than_an_event_holds_is_refused(baton: Any, clock: Any, workspace: Any) -> None:
    many = [f"data/part-{index}.csv" for index in range(10_001)]
    async with hooks_for(baton, clock, workspace) as hooks:
        reply = await hooks.check_tool_call("write_tables", "call_1", arguments(files=many), paths="files")

    assert (reply.decision, reply.text) == ("deny", TOO_MANY_TEXT)
    assert baton.events() == []
