"""A crowded session start through the running server on PostgreSQL 17 (R29.4, contracts/hooks.md "The briefing and
how it is cut"): the briefing puts the handoff waiting for the member first, shows five of her Now items and counts
the rest, recalls at most three lessons, and the hook's whole text, the session handle included, stays within
2,000 characters."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.knowledge.application.lessons import LessonService, LessonText
from baton_server.knowledge.domain.lessons import LessonAnchors
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import MODERN, connected
from packages.server.tests.mcp.test_briefing import hook_start
from packages.server.tests.mcp.test_playbook_runs import body
from packages.server.tests.mcp.test_who_does_what import join_team

pytestmark = pytest.mark.asyncio(loop_scope="module")

# Long enough that the briefing, uncut, is over 2,000 characters: the framed texts shrink before any list does.
LONG = "Check the currency's minor unit and the provider's rounding before you refund. " * 6


async def six_lessons_on_the_stack(application: Running, baton: Any, org: Organization) -> None:
    """The project's stack is Python, and Ana records six lessons anchored on it, which her briefing matches."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE projects SET stack = ARRAY['python'] WHERE id = $1", org.project_id)
    ana = Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        org_role=OrgRole.ADMIN,
        console_session_id=uuid.uuid4(),
    )
    lessons = application.bean(LessonService)
    for number in range(1, 7):
        await application.in_unit(
            org.id,
            org.member_id,
            lambda number=number: lessons.create_lesson(
                ana,
                scope_kind="project",
                project_id=org.project_id,
                initiative_id=None,
                title=f"Refund rule {number}",
                kind="mistake",
                severity="medium",
                texts=LessonText(prevention=f"Round refund {number} half up, per currency. " + LONG),
                anchors=LessonAnchors.of(stack=["Python"]),
            ),
        )


async def test_a_crowded_start_shows_the_handoff_first_five_now_items_and_7_more_and_three_lessons_in_2000(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-111: a pending handoff for Ana, 12 Now items, 8 items locked by others and 6 matching lessons; Ana's
    session starts. The briefing begins with the handoff, lists 5 Now items and "7 more", lists at most 3 lessons,
    and the whole text, the session handle included, is at most 2,000 characters. AC-127 (R35.4, with the reminder
    of test_handoff_service.py): the briefing's first line is its title and its first section names the handoff."""
    await join_team(baton, organization)
    ben = await add_member(baton, organization, "Ben")
    ana_token, ben_token = await issue(organization), await issue(organization, member=ben)
    project, ana = encode("prj", organization.project_id), encode("mbr", organization.member_id)
    async with connected(application.url, ana_token, MODERN) as client:
        for number in range(1, 13):
            now = {"type": "task", "title": f"Refund case {number}", "project": project, "bucket": "now"}
            body(await client.call_tool("baton_task_add", {**now, "assignee_member": ana}))
    session = (await hook_start(application, ben_token, organization))["session"]["id"]
    async with connected(application.url, ben_token, MODERN) as client:
        locked = []
        for number in range(1, 9):
            added = {"type": "task", "title": f"Ledger case {number}", "project": project}
            locked.append(body(await client.call_tool("baton_task_add", added))["id"])
            body(await client.call_tool("baton_task_start", {"item": locked[-1], "session": session}))
        handoff = {
            "session": session,
            "receiver": {"kind": "member", "member": ana},
            "items": [locked[-1]],
            "context": {
                "current_state": "The ledger cases are open.",
                "next_steps": "Close the last ledger case. " + LONG,
            },
        }
        body(await client.call_tool("baton_handoff", handoff))
    await six_lessons_on_the_stack(application, baton, organization)

    started = await hook_start(application, ana_token, organization)

    text = started["answer"]["text"]
    lines = text.splitlines()
    assert len(text) <= 2_000
    assert LONG.strip() not in text  # the framed texts were cut to fit
    assert lines[-2] == f"baton session: {started['session']['id']}"
    assert lines[0] == f"baton briefing for {organization.slug}/repo"
    titles = [line for line in lines if line.endswith(":") and not line.startswith(("-", " "))]
    assert titles[0] == "Pending handoffs for you:"
    assert lines[lines.index(titles[0]) + 1].startswith("- handoff from Ben ")
    first_now = lines.index("Your Now items:") + 1
    assert all(" Refund case " in line for line in lines[first_now : first_now + 5])
    assert lines[first_now + 5] == "  and 7 more"
    assert 1 <= len(started["answer"]["lessons"]) <= 3
    assert 1 <= len([line for line in lines if " Refund rule " in line]) <= 3
