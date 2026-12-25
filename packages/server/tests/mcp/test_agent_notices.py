"""An agent named consulted or informed on work sees its changes in its next briefing, never in its person's inbox
(R54.3, R37.6, ADR 0057), against the running server on PostgreSQL 17: Ana's laptop agent is informed of Ben's item;
Ben starts it and submits it for review; the agent's next session start (the ``session.start`` hook) and a read of
that briefing (``baton_briefing``) list both changes, Ana's inbox gets nothing for her agent, and the agent's
session after that lists neither again."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.work.application.api import WorkApi
from baton_server.work.application.assignments import AssigneeSpec, RoleChange
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import MODERN, connected
from packages.server.tests.mcp.test_briefing import hook_start
from packages.server.tests.mcp.test_playbook_runs import body, session_in
from packages.server.tests.mcp.test_who_does_what import added, join_team

pytestmark = pytest.mark.asyncio(loop_scope="module")

SECTION = "Changes of work you follow:"


def notices(briefing: dict[str, Any]) -> list[tuple[str, str, str]] | None:
    """A briefing's agent notices as (kind, ref, summary), in the order it lists them; None when it has no list."""
    if "agent_notices" not in briefing:
        return None
    return [(notice["kind"], notice["ref"], notice["summary"]) for notice in briefing["agent_notices"]]


def listed(text: str) -> list[str]:
    """The lines of the briefing text's section of agent notices, after its title."""
    lines = text.splitlines()
    if SECTION not in lines:
        return []
    entries: list[str] = []
    for line in lines[lines.index(SECTION) + 1 :]:
        if not line.startswith("- "):
            break
        entries.append(line)
    return entries


def console_of(org: Organization) -> Principal:
    """Ana in the console, where a change of roles is the person's own."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(Scope) - {Scope.ADMIN},
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        console_session_id=uuid.uuid4(),
        org_role=OrgRole.MEMBER,
    )


async def assigned(application: Running, baton: Any, org: Organization, item: str, change: RoleChange) -> None:
    """Ana, who maintains the project, changes the item's roles in the console (``assignItem``)."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO project_grants (org_id, project_id, member_id, role, granted_by) "
            "VALUES ($1, $2, $3, 'maintainer', $3) ON CONFLICT DO NOTHING",
            org.id,
            org.project_id,
            org.member_id,
        )
    service = application.bean(WorkApi).service
    await application.in_unit(
        org.id, org.member_id, lambda: service.assign_item(console_of(org), item, change, based_on=None)
    )


async def test_an_informed_agent_sees_the_state_changes_in_its_next_briefing_and_its_person_hears_nothing(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-293: Ana, who maintains the project, names her laptop agent informed of Ben's item; Ben starts it and
    submits it for review. The agent's next briefing lists both state changes, newest first, as the hook's start
    answers it and as ``baton_briefing`` reads it; Ana's inbox gets nothing for the agent; the agent's session after
    that does not repeat them."""
    await join_team(baton, organization)
    ana = await issue(organization)
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    first = await hook_start(application, ana, organization)
    work = {"type": "research", "title": "Size the EU market", "project": encode("prj", organization.project_id)}
    async with connected(application.url, ben, MODERN, client_name="claude-ai") as bens:
        item = await added(bens, {**work, "assignee_member": encode("mbr", ben_member.member_id)})
    agent = AssigneeSpec(agent_id=organization.agent_id)
    await assigned(application, baton, organization, item, RoleChange(informed_add=(agent,)))
    async with connected(application.url, ben, MODERN, client_name="claude-ai") as bens:
        session = await session_in(bens, organization)
        for event in ("start", "submit"):
            body(await bens.call_tool("baton_task_update", {"session": session, "item": item, "event": event}))
    second = await hook_start(application, ana, organization)
    async with connected(application.url, ana, MODERN, client_name="claude-ai") as anas:
        read = body(await anas.call_tool("baton_briefing", {"session": second["session"]["id"]}))
        inbox = body(await anas.call_tool("baton_inbox", {}))
    third = await hook_start(application, ana, organization)

    changes = [f"{item} moved to in review (Ben)", f"{item} moved to in progress (Ben)"]
    assert notices(first["briefing"]) == []  # the agent's first session
    assert notices(second["briefing"]) == [("informed", item, change) for change in changes]
    assert notices(read) == notices(second["briefing"])
    assert listed(second["answer"]["text"]) == [f"- {change}" for change in changes]
    assert listed(str(read["text"])) == [f"- {change}" for change in changes]
    assert [entry for entry in inbox["items"] if entry["ref"] == item] == []
    assert notices(third["briefing"]) == []
    assert listed(third["answer"]["text"]) == []


async def test_a_consulted_agent_hears_of_the_start_only_and_an_informed_one_of_a_new_responsible(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """R54.3: Ana's laptop agent is consulted on one of Ben's items and informed of another. Ben starts the first and
    submits it, and Ana takes the second over: the agent's next briefing lists the first one's start, as consulted,
    and not its review, and the second one's new responsible, as informed."""
    await join_team(baton, organization)
    ana = await issue(organization)
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    await hook_start(application, ana, organization)
    work = {"type": "research", "project": encode("prj", organization.project_id)}
    bens_work = {**work, "assignee_member": encode("mbr", ben_member.member_id)}
    async with connected(application.url, ben, MODERN, client_name="claude-ai") as bens:
        sizing = await added(bens, {**bens_work, "title": "Size the EU market"})
        survey = await added(bens, {**bens_work, "title": "Summarize the 2025 survey"})
    agent = AssigneeSpec(agent_id=organization.agent_id)
    await assigned(application, baton, organization, sizing, RoleChange(consulted_add=(agent,)))
    await assigned(application, baton, organization, survey, RoleChange(informed_add=(agent,)))
    async with connected(application.url, ben, MODERN, client_name="claude-ai") as bens:
        session = await session_in(bens, organization)
        for event in ("start", "submit"):
            body(await bens.call_tool("baton_task_update", {"session": session, "item": sizing, "event": event}))
    to_ana = RoleChange(responsible=AssigneeSpec(member_id=organization.member_id), reason="Ana writes the summary.")
    await assigned(application, baton, organization, survey, to_ana)
    second = await hook_start(application, ana, organization)

    assert notices(second["briefing"]) == [
        ("informed", survey, f"{survey} responsible changed to Ana (Ana)"),
        ("consulted", sizing, f"{sizing} started (Ben)"),
    ]
    assert second["briefing"]["counts"]["agent_notices"] == 0
