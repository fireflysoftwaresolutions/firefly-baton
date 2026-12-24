"""An agent reads the board and moves only its person's work (AC-316, R57.11, R46.7), against the running server on
PostgreSQL: Ana's agent reads the project's board through ``baton_work_board``, moves the research it holds with
``baton_board_move``, and is refused Ben's draft with 403 ``person-required``."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import connected, problem, text_of
from packages.server.tests.mcp.test_who_does_what import MODERN, added, join_team, research, session_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

# R11: a tool's text answer stays within its budget, so the board reads in a chat whatever its size.
BOARD_TEXT_BUDGET = 8000


async def test_an_agent_reads_the_board_as_text_moves_its_own_card_and_is_refused_another_persons(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-316 (R57.11, R46.7): Ana's agent holds RS-12, in progress, and Ben holds DOC-3; the agent reads the board
    by person through MCP and gets its columns and cards as text within the answer's budget, each card under its
    person and its responsible naming the person, then the agent; its move of RS-12 to In review goes through, and
    its move of DOC-3 to Blocked is refused with 403 person-required, leaving DOC-3 ready."""
    await join_team(baton, organization)
    ben = await add_member(baton, organization, "Ben")
    ana_token = await issue(organization)
    ben_token = await issue(organization, member=ben)
    async with connected(application.url, ben_token, MODERN) as bens:
        ben_handle = await session_of(bens)
        doc3 = await added(bens, research(organization, "Draft the pricing section"))
        bens_take = await bens.call_tool("baton_take", {"session": ben_handle, "unit": f"item:{doc3}", "for": "person"})
    assert not bens_take.is_error, text_of(bens_take)
    async with connected(application.url, ana_token, MODERN) as agent:
        handle = await session_of(agent)
        rs12 = await added(agent, research(organization, "Survey the EU fee schedules"))
        taken = await agent.call_tool("baton_take", {"session": handle, "unit": f"item:{rs12}", "for": "self"})
        started = await agent.call_tool("baton_board_move", {"session": handle, "item": rs12, "event": "start"})
        project = encode("prj", organization.project_id)
        board = await agent.call_tool("baton_work_board", {"project": project, "by": "person"})
        submitted = await agent.call_tool("baton_board_move", {"session": handle, "item": rs12, "event": "submit"})
        blocked = await agent.call_tool(
            "baton_board_move",
            {"session": handle, "item": doc3, "event": "block", "reason": "Waiting for the fee table"},
        )
        after = await agent.call_tool("baton_work_board", {"project": project})
    for answer in (taken, started, board, submitted):
        assert not answer.is_error, text_of(answer)

    cards = {
        card["id"]: card
        for lane in (board.structured_content or {})["lanes"]
        for cell in lane["cells"]
        for card in cell["cards"]
    }
    text = text_of(board)
    assert {rs12, doc3} <= set(cards)
    assert (text.startswith("Work board of "), len(text) <= BOARD_TEXT_BUDGET) == (True, True)
    ana = encode("mbr", organization.member_id)
    responsible = cards[rs12]["responsible"]
    assert (responsible["member"]["id"], responsible["agent"]["member"]["id"]) == (ana, ana)
    lines = text.splitlines()
    assert lines[lines.index(f"- {rs12} Survey the EU fee schedules (research, normal)") - 2].startswith("Ana (")
    assert lines[lines.index(f"- {doc3} Draft the pricing section (research, normal)") - 2].startswith("Ben (")
    assert (submitted.structured_content or {})["item"]["state"] == "in_review"
    assert problem(blocked)["slug"] == "person-required"
    states = {
        card["id"]: cell["state"]
        for lane in (after.structured_content or {})["lanes"]
        for cell in lane["cells"]
        for card in cell["cards"]
    }
    assert (states[rs12], states[doc3]) == ("in_review", "ready")
