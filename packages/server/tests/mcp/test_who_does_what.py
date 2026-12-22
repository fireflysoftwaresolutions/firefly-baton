"""Who does what against the running server, on PostgreSQL (contracts/mcp.md: ``baton_plan_work``, ``baton_take``,
``baton_take_answer``, ``baton_assign``, ``baton_distribute``, ``baton_distribute_apply``, ``baton_work_board``,
``baton_board_move``, ``baton_task_renew``).

The work is research and writing first: the EU fee study's plan, its desk research and the report's sections. Every
caller here is an agent at ``/mcp`` with a device token, which never counts as the person (D169): the person-only
writes answer ``session-not-eligible`` from a coding session, and nothing changes.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from pyfly.cqrs import CommandBus

from baton_protocol.ids import encode
from baton_server.identity.application.authentication import Authenticator
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Surface
from baton_server.work.application.commands import TakeItem
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import HOSTILE, connected, http, problem, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

MODERN = "2026-07-28"


def research(org: Organization, title: str, **more: Any) -> dict[str, Any]:
    return {"type": "research", "title": title, "project": encode("prj", org.project_id), **more}


async def join_team(baton: Any, org: Organization) -> None:
    """Ana joins the project's team, so work in the project may be hers (R54.1)."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member') "
            "ON CONFLICT DO NOTHING",
            org.id,
            org.team_id,
            org.member_id,
        )


async def new_plan(application: Running, token: str, org: Organization, title: str) -> str:
    """A plan of the project, created through the REST API as the console's plan form sends it."""
    async with http(token) as client:
        response = await client.post(
            f"{application.url}/v1/plans",
            json={
                "kind": "plan",
                "title": title,
                "body": "Desk research, then the report.",
                "reason": "The study needs a shared plan.",
                "project": encode("prj", org.project_id),
            },
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def add_to_plan(application: Running, token: str, plan: str, *items: str) -> None:
    """The items join the plan through the REST API, as the plan page's Add work sends it."""
    async with http(token) as client:
        response = await client.post(
            f"{application.url}/v1/plans/{plan}/work",
            json={"items": list(items), "reason": "Part of the study's desk research."},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    assert response.status_code == 200, response.text


async def take_as_person(application: Running, token: str, org: Organization, item: str, note: str) -> dict[str, Any]:
    """The token's person asks to take ``item`` from the console (a console session acts as the person)."""
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-mcp-suite")
    person = dataclasses.replace(
        principal,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        token_id=None,
        token_kind=None,
        device_id=None,
        console_session_id=uuid.uuid4(),
    )
    bus = application.bean(CommandBus)
    return await application.in_unit(
        org.id, person.member_id, lambda: bus.send(TakeItem(person, item, for_person=True, note=note))
    )


async def added(client: Any, arguments: dict[str, Any]) -> str:
    result = await client.call_tool("baton_task_add", arguments)
    assert not result.is_error, text_of(result)
    return str((result.structured_content or {})["id"])


async def session_of(client: Any) -> str:
    started = await client.call_tool("baton_session", {})
    assert not started.is_error, text_of(started)
    return str((started.structured_content or {})["session"]["id"])


async def test_free_work_is_taken_for_the_person_moved_on_the_board_and_its_lock_renewed(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    token = await issue(organization)
    async with connected(application.url, token, MODERN) as client:
        handle = await session_of(client)
        item = await added(client, research(organization, "Benchmark EU card fees", bucket="now"))
        taken = await client.call_tool("baton_take", {"session": handle, "unit": f"item:{item}", "for": "person"})
        board = await client.call_tool("baton_work_board", {"mine": True})
        moved = await client.call_tool("baton_board_move", {"session": handle, "item": item, "event": "start"})
        renewed = await client.call_tool("baton_task_renew", {"session": handle, "item": item})
        mine = await client.call_tool("baton_tasks", {})
    assert not taken.is_error, text_of(taken)
    took = taken.structured_content or {}
    assert took["outcome"] == "taken"
    assert took["unit"]["responsible"]["member"]["id"] == encode("mbr", organization.member_id)
    assert text_of(taken).startswith(f"Taken: {item} Benchmark EU card fees")
    assert not board.is_error, text_of(board)
    cards = [
        card["id"]
        for lane in (board.structured_content or {})["lanes"]
        for cell in lane["cells"]
        for card in cell["cards"]
    ]
    assert cards == [item]
    assert f"{item} Benchmark EU card fees" in text_of(board)
    assert not moved.is_error, text_of(moved)
    assert (moved.structured_content or {})["item"]["state"] == "in_progress"
    assert not renewed.is_error, text_of(renewed)
    assert (renewed.structured_content or {})["lock"] is not None
    assert text_of(renewed).startswith(f"Renewed your lock of {item}")
    assert [entry["id"] for entry in (mine.structured_content or {})["items"]] == [item]


async def test_a_plans_who_does_what_and_its_distribution_preview_change_nothing(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    token = await issue(organization)
    plan = await new_plan(application, token, organization, "EU fee study")
    async with connected(application.url, token, MODERN) as client:
        first = await added(client, research(organization, "Collect card fees by country"))
        second = await added(client, research(organization, "Draft the fees section"))
        await add_to_plan(application, token, plan, first, second)
        work = await client.call_tool("baton_plan_work", {"plan": plan})
        preview = await client.call_tool("baton_distribute", {"plan": plan, "by": "load"})
        past = await client.call_tool("baton_plan_work", {"plan": plan, "as_of": "1"})
        again = await client.call_tool("baton_plan_work", {"plan": plan})
    assert not work.is_error, text_of(work)
    body = work.structured_content or {}
    assert [unit["id"] for unit in body["units"]] == [first, second]
    assert body["totals"]["unassigned"] == 2
    assert text_of(work).startswith(f"Who does what in {plan} EU fee study: 2 units, 2 unassigned")
    assert not preview.is_error, text_of(preview)
    proposed = preview.structured_content or {}
    assert [unit["unit"]["id"] for unit in proposed["units"]] == [first, second]
    assert "Changes nothing" in text_of(preview)
    assert problem(past)["slug"] == "validation"
    assert [error["pointer"] for error in problem(past)["errors"]] == ["/as_of"]
    assert (again.structured_content or {})["totals"] == body["totals"]


async def test_another_persons_work_is_not_reassigned_from_a_coding_session(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    ben = await add_member(baton, organization, "Ben")
    ana_token = await issue(organization)
    ben_token = await issue(organization, member=ben)
    async with connected(application.url, ben_token, MODERN) as bens:
        ben_handle = await session_of(bens)
        item = await added(bens, research(organization, "Fact check the DE fees"))
        taken = await bens.call_tool("baton_take", {"session": ben_handle, "unit": f"item:{item}", "for": "person"})
    assert not taken.is_error, text_of(taken)
    async with connected(application.url, ana_token, MODERN) as anas:
        handle = await session_of(anas)
        assigned = await anas.call_tool(
            "baton_assign",
            {
                "session": handle,
                "unit": f"item:{item}",
                "change": {"responsible": {"member": encode("mbr", organization.member_id)}, "reason": HOSTILE},
            },
        )
        moved = await anas.call_tool(
            "baton_board_move",
            {
                "session": handle,
                "item": item,
                "responsible": {"member": encode("mbr", organization.member_id)},
                "assignment_reason": "Ana has the time this week.",
            },
        )
        plan_view = await anas.call_tool("baton_tasks", {"q": "Fact check"})
    assert problem(assigned)["slug"] == "session-not-eligible"
    assert "rm -rf" not in text_of(assigned)
    assert problem(moved)["slug"] == "person-required"
    [still] = (plan_view.structured_content or {})["items"]
    assert still["assignee"]["member"]["id"] == encode("mbr", ben.member_id)


async def test_a_take_request_is_not_answered_from_a_coding_session_even_when_the_client_says_it_is_a_chat(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    ben = await add_member(baton, organization, "Ben")
    ana_token = await issue(organization)
    ben_token = await issue(organization, member=ben)
    # Ana maintains the project, so she decides who else takes its work once it is hers (R56.3).
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO project_grants (org_id, project_id, member_id, role, granted_by) "
            "VALUES ($1, $2, $3, 'maintainer', $3) ON CONFLICT DO NOTHING",
            organization.id,
            organization.project_id,
            organization.member_id,
        )
    async with connected(application.url, ana_token, MODERN) as anas:
        handle = await session_of(anas)
        item = await added(anas, research(organization, "Write the recommendation section"))
        taken = await anas.call_tool("baton_take", {"session": handle, "unit": f"item:{item}", "for": "person"})
        # Even on her own work, naming the accountable is Ana's own change, never her coding agent's (ADR 0044).
        accountable = await anas.call_tool(
            "baton_assign",
            {
                "session": handle,
                "unit": f"item:{item}",
                "change": {"accountable": encode("mbr", organization.member_id)},
            },
        )
    assert not taken.is_error, text_of(taken)
    assert problem(accountable)["slug"] == "session-not-eligible"
    async with connected(application.url, ben_token, MODERN) as bens:
        ben_handle = await session_of(bens)
        by_agent = await bens.call_tool(
            "baton_take", {"session": ben_handle, "unit": f"item:{item}", "for": "person", "note": HOSTILE}
        )
    # Asking to take another person's work is the person's own request (R56.3, R46.7): Ben opens it in the console.
    assert problem(by_agent)["slug"] == "person-required"
    assert problem(by_agent)["how"]["command"] == f"baton work take {item}"
    ask = await take_as_person(application, ben_token, organization, item, HOSTILE)
    assert ask["outcome"] == "requested"
    request = ask["request"]["id"]
    async with connected(application.url, ana_token, MODERN, client_name="claude-ai") as anas:
        handle = await session_of(anas)
        answered = await anas.call_tool("baton_take_answer", {"session": handle, "request": request, "accept": True})
        declined = await anas.call_tool(
            "baton_take_answer",
            {"session": handle, "request": request, "accept": False, "reason": "Ana is drafting it today."},
        )
        inbox = await anas.call_tool("baton_inbox", {})
    assert problem(answered)["slug"] == "session-not-eligible"
    assert problem(declined)["slug"] == "session-not-eligible"
    # Still open for Ana to answer as herself, from the console or her own chat.
    [waiting] = [entry for entry in (inbox.structured_content or {})["items"] if entry["ref"] == request]
    assert "answer" in waiting["actions"]


async def test_a_distribution_is_not_applied_from_a_coding_session(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    token = await issue(organization)
    plan = await new_plan(application, token, organization, "EU fee report")
    async with connected(application.url, token, MODERN) as client:
        handle = await session_of(client)
        item = await added(client, research(organization, "Size the EU card market"))
        await add_to_plan(application, token, plan, item)
        preview = await client.call_tool("baton_distribute", {"plan": plan, "by": "load"})
        basis = (preview.structured_content or {})["basis"]
        applied = await client.call_tool(
            "baton_distribute_apply",
            {
                "session": handle,
                "plan": plan,
                "basis": basis,
                "changes": [{"unit": f"item:{item}", "responsible": {"member": encode("mbr", organization.member_id)}}],
                "reason": "Spread the desk research by load.",
            },
        )
        work = await client.call_tool("baton_plan_work", {"plan": plan})
    assert problem(applied)["slug"] == "session-not-eligible"
    assert (work.structured_content or {})["totals"]["unassigned"] == 1


async def test_a_step_is_not_taken_through_baton_take_yet(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    token = await issue(organization)
    async with connected(application.url, token, MODERN) as client:
        handle = await session_of(client)
        refused = await client.call_tool(
            "baton_take", {"session": handle, "unit": "step:stp_01jfb0q4z6x8n2m4k6h8g0f2d4"}
        )
    assert problem(refused)["slug"] == "validation"
    assert [error["pointer"] for error in problem(refused)["errors"]] == ["/unit"]
