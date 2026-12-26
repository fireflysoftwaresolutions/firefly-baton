"""Which tools ``tools/list`` gives a host (D173): the chat core set on chat hosts, every tool elsewhere, and the full
set on a chat host whose connector URL asks for it; and what each profile costs the model on every turn."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from baton_server.integration.mcp.catalog import Catalog, ToolSpec
from baton_server.integration.mcp.profiles import CHAT_CORE, ToolProfile, profile_of, profiled
from baton_server.shared.kernel.principal import Scope, Surface
from packages.server.tests.mcp.support import caller

CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"
CATALOG = Catalog.load(CONTRACTS)


@pytest.mark.parametrize(
    ("client", "profile"),
    [
        ("claude-ai", ToolProfile.CHAT),
        ("Claude", ToolProfile.CHAT),
        ("ChatGPT", ToolProfile.CHAT),
        ("openai-mcp", ToolProfile.CHAT),
        ("claude-code", ToolProfile.ALL),
        ("codex-mcp-client", ToolProfile.ALL),
        ("Visual Studio Code", ToolProfile.ALL),
        ("my-research-agent", ToolProfile.ALL),
        (None, ToolProfile.ALL),
    ],
)
def test_a_chat_hosts_client_gets_the_core_set_and_every_other_client_every_tool(
    client: str | None, profile: ToolProfile
) -> None:
    assert profile_of(client, caller(Scope.READ), full=False) is profile


@pytest.mark.parametrize("surface", [Surface.CLAUDE_CONNECTORS, Surface.CHATGPT_APP])
def test_a_chat_connectors_credential_gets_the_core_set_whatever_the_client_calls_itself(surface: Surface) -> None:
    connector = dataclasses.replace(caller(Scope.READ), surface=surface)
    assert profile_of("claude-code", connector, full=False) is ToolProfile.CHAT


def test_a_chat_connector_on_the_full_sets_resource_gets_every_tool() -> None:
    connector = dataclasses.replace(caller(Scope.READ), surface=Surface.CLAUDE_CONNECTORS)
    assert profile_of("claude-ai", connector, full=True) is ToolProfile.ALL


# The jobs a person does in chat (D173), each with its tools.
CHAT_JOBS = {
    "status and who": {"baton_session", "baton_status", "baton_who"},
    "what happened since a time": {"baton_standup"},
    "the boards": {"baton_board", "baton_work_board"},
    "the inbox and a step's approval": {"baton_inbox", "baton_answer", "baton_step_approve"},
    "handoffs": {"baton_handoff", "baton_handoff_respond", "baton_request_handoff"},
    "claim and release": {"baton_claim", "baton_release"},
    "take and answer": {"baton_take", "baton_take_answer"},
    "a new plan": {"baton_plan_new"},
    "findings and citations": {"baton_finding_record", "baton_citation_check"},
    "search": {"baton_search", "search", "fetch"},
}


def test_the_core_set_is_the_chat_jobs_tools_in_the_contracts_order() -> None:
    names = [tool.name for tool in profiled(CATALOG.tools, ToolProfile.CHAT)]
    assert set(names) == set().union(*CHAT_JOBS.values())
    assert names == [name for name in CATALOG.names() if name in CHAT_CORE]
    assert [tool.name for tool in profiled(CATALOG.tools, ToolProfile.ALL)] == list(CATALOG.names())


def model_facing(tools: list[ToolSpec]) -> int:
    """The characters a host puts before the model for each listed tool: its name, description and input schema."""
    return sum(
        len(json.dumps({"name": tool.name, "description": tool.description, "input_schema": tool.input_schema}))
        for tool in tools
    )


def test_the_core_set_costs_a_chat_host_under_two_fifths_of_every_tool() -> None:
    chat = model_facing(profiled(CATALOG.tools, ToolProfile.CHAT))
    every = model_facing(profiled(CATALOG.tools, ToolProfile.ALL))
    assert chat < every * 2 / 5
