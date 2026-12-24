"""A person's direct record is the person herself, never an agent (ADR 0017 decision 4, D726), through the running
server on PostgreSQL 17.

The console sign-in and the CLI outside an agent each open a session whose agent has host kind ``direct``, so every
record keeps its attribution. No read or write treats that record as an agent: listAgents never answers it, to the
person, an admin or an auditor, and its pages skip it; updateAgent answers 404 for it as for an unknown id; a take
through the direct session's token answers 422 and names the member; a distribution never proposes it; a team's
view counts no agent for it; and getPresence and reportWho list a direct session only while it holds a claim.

The work is a retail churn study: Lea Park signs in to the console and claims its survey chapter from a terminal on
her laptop, beside her Claude Code there.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.application.ports import TokenStore
from baton_server.identity.domain.tokens import TokenKind, generate_token, new_token
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_assignments import Study, human
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import AGENT_SCOPES, Member, Running, add_member
from packages.server.tests.mcp.support import connected, http, path_claim, text_of
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue = served.port, served.application, served.organization, served.issue

MODERN = "2026-07-28"
PERSON_NOT_AGENT = "That is the person, not an agent: name the member."


@dataclass(frozen=True)
class Answered:
    """An HTTP answer of the running server in the shape the contract check reads."""

    status_code: int
    headers: Any
    body: bytes


def checked(response: Any, operation_id: str, status: int) -> Any:
    """The body of a served answer after checking it against ``operation_id``'s declared answer for ``status``."""
    return answer(Answered(response.status_code, response.headers, response.content), operation_id, status)


async def console_sign_in(application: Running, baton: Any, org: Organization, member_id: uuid.UUID) -> uuid.UUID:
    """A fresh console sign-in of the member, its execution session started as identity starts it; answers the
    session's direct record."""
    sessions = application.bean(SessionService)
    session_id = await application.in_unit(org.id, member_id, lambda: sessions.start_console_session(org.id, member_id))
    return await agent_of(baton, org, session_id)


async def agent_of(baton: Any, org: Organization, session_id: uuid.UUID) -> uuid.UUID:
    async with baton.transaction("baton_app", org.id) as connection:
        return await connection.fetchval(
            "SELECT agent_id FROM baton.sessions WHERE org_id = $1 AND id = $2", org.id, session_id
        )


async def started(application: Running, token: str, org: Organization, host_kind: str) -> uuid.UUID:
    """A session of the token's person in the study's project, started as ``session.start`` starts one: ``direct``
    is the CLI outside an agent (``baton claim`` in a terminal), ``claude-code`` her Claude Code on the same device."""
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-direct-record")
    sessions = application.bean(SessionService)
    request = SessionStartRequest(
        host_kind=host_kind,
        host_session_id=None if host_kind == "direct" else uuid.uuid4().hex,
        hooks_state="none" if host_kind == "direct" else "unknown",
        project_id=org.project_id,
    )
    begun = await application.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return begun.session.id


async def session_token(
    application: Running, baton: Any, org: Organization, member: Member, session_id: uuid.UUID
) -> str:
    """The token the CLI keeps for its direct session (and hands an MCP host as ``baton mcp-headers`` does): its
    actor is the direct record."""
    secret = generate_token(TokenKind.SESSION)
    agent = await agent_of(baton, org, session_id)
    store, clock = application.bean(TokenStore), application.bean(DatabaseClock)

    async def add() -> None:
        token = new_token(
            org_id=org.id,
            token_id=uuid7(),
            secret=secret,
            scopes=AGENT_SCOPES,
            now=await clock.now(),
            subject_member_id=member.member_id,
            device_id=member.device_id,
            session_id=session_id,
            actor_agent_id=agent,
        )
        await store.add(token)

    await application.in_unit(org.id, member.member_id, add)
    return secret.plaintext


async def every_agent(application: Running, token: str, **query: str) -> list[str]:
    """Every page of listAgents one agent at a time, following its cursors, each page checked against the
    contract."""
    listed: list[str] = []
    cursor: str | None = None
    async with http(token) as client:
        while True:
            params = {**query, "limit": "1", **({"cursor": cursor} if cursor else {})}
            page = checked(await client.get(f"{application.url}/v1/agents", params=params), "listAgents", 200)
            listed.extend(agent["id"] for agent in page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                return listed


def agent_in(holder: Any) -> str | None:
    """The agent an ``AssigneeRef`` names, if any."""
    return ((holder or {}).get("agent") or {}).get("id")


async def auditor(baton: Any, org: Organization) -> Member:
    sam = await add_member(baton, org, "Sam Ortiz")
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE members SET org_role = 'auditor' WHERE org_id = $1 AND id = $2", org.id, sam.member_id
        )
    return sam


# -- agent reads and writes -------------------------------------------------------------------------------------------


async def test_a_fresh_console_sign_in_is_in_no_agent_page_for_its_person_an_admin_or_an_auditor(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    lea = await add_member(baton, organization, "Lea Park")
    sam = await auditor(baton, organization)
    direct = encode("agt", await console_sign_in(application, baton, organization, lea.member_id))
    readers = {
        "Lea herself": await issue(organization, member=lea),
        "the admin": await issue(organization),
        "the auditor": await issue(organization, member=sam),
    }

    for reader, token in readers.items():
        own_or_hers = await every_agent(application, token, member=encode("mbr", lea.member_id))
        assert own_or_hers == [encode("agt", lea.agent_id)], reader
    for reader in ("the admin", "the auditor"):
        everyone = await every_agent(application, readers[reader])
        assert direct not in everyone, reader
        assert encode("agt", lea.agent_id) in everyone, reader


async def test_changing_the_direct_record_answers_404_as_an_unknown_agent_does(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    lea = await add_member(baton, organization, "Lea Park")
    direct = await console_sign_in(application, baton, organization, lea.member_id)
    token = await issue(organization, member=lea)

    answers = []
    async with http(token) as client:
        for agent in (direct, uuid7()):
            response = await client.patch(
                f"{application.url}/v1/agents/{encode('agt', agent)}",
                json={"label": "Lea in the console"},
                headers={"Idempotency-Key": uuid.uuid4().hex, "If-Match": '"1"'},
            )
            answers.append(checked(response, "updateAgent", 404))
    record, unknown = answers
    assert (record["type"], record["title"], record["detail"]) == (unknown["type"], unknown["title"], unknown["detail"])
    async with baton.transaction("baton_app", organization.id) as connection:
        label = await connection.fetchval(
            "SELECT label FROM baton.agents WHERE org_id = $1 AND id = $2", organization.id, direct
        )
    assert label == ""


async def test_a_take_through_the_direct_sessions_token_names_the_member_and_takes_for_her(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """The CLI hands its direct session's token to an MCP host (``baton mcp-headers``): a take for the token's own
    agent would give the work to the person's direct record, which nobody sees as a holder."""
    lea = await add_member(baton, organization, "Lea Park")
    terminal = await started(application, await issue(organization, member=lea), organization, "direct")
    token = await session_token(application, baton, organization, lea, terminal)
    study = Study(application, organization, baton)
    await study.item(human("lea4"), "Survey the retail panel")
    url = f"{application.url}/v1/items/{human('lea4')}:take"

    async with http(token) as client:
        refused = await client.post(url, json={}, headers={"Idempotency-Key": uuid.uuid4().hex})
        problem = checked(refused, "takeItem", 422)
        assert problem["detail"] == PERSON_NOT_AGENT
        assert problem["errors"] == [{"pointer": "/responsible/agent", "message": "the person, not an agent"}]
        unassigned = await client.get(f"{application.url}/v1/items/{human('lea4')}")
        taken = await client.post(url, json={"for": "person"}, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert unassigned.json()["assignee"] is None
    result = checked(taken, "takeItem", 200)
    responsible = result["unit"]["responsible"]
    assert (result["outcome"], responsible["kind"]) == ("taken", "person")
    assert (responsible["member"]["id"], responsible.get("agent")) == (encode("mbr", lea.member_id), None)


async def test_a_distribution_never_proposes_the_direct_record_even_when_only_it_lists_the_capability(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    study = Study(application, organization, baton)
    await study.sql(
        "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES (:o, :t, :m, 'lead')",
        o=organization.id,
        t=organization.team_id,
        m=organization.member_id,
    )
    direct = await console_sign_in(application, baton, organization, organization.member_id)
    await study.sql(
        "INSERT INTO baton.agent_capabilities (org_id, agent_id, capability) VALUES (:o, :a, 'survey')",
        o=organization.id,
        a=direct,
    )
    token = await issue(organization)
    plan_human, plan = await study.plan(token, "Retail churn: the survey round")
    survey = await study.item(human("ana9"), "Field the churn survey", plan=plan)
    await study.sql(
        "UPDATE baton.work_items SET capability = 'survey' WHERE org_id = :o AND id = :i", o=organization.id, i=survey
    )

    previews = {}
    async with http(token) as client:
        for by in ("capability", "hand"):
            response = await client.get(f"{application.url}/v1/plans/{plan_human}/distribution", params={"by": by})
            previews[by] = checked(response, "previewDistribution", 200)
    for by, preview in previews.items():
        (unit,) = [unit for unit in preview["units"] if unit["unit"]["unit"] == f"item:{human('ana9')}"]
        offered = [agent_in(candidate["holder"]) for candidate in unit["candidates"]]
        assert encode("agt", direct) not in offered, by
        assert agent_in(unit["proposed"]) != encode("agt", direct), by
    (by_capability,) = [u for u in previews["capability"]["units"] if u["unit"]["unit"] == f"item:{human('ana9')}"]
    assert by_capability["proposed"] is None
    (by_hand,) = [u for u in previews["hand"]["units"] if u["unit"]["unit"] == f"item:{human('ana9')}"]
    assert encode("agt", organization.agent_id) in [agent_in(c["holder"]) for c in by_hand["candidates"]]


# -- the team view -----------------------------------------------------------------------------------------------------


async def test_the_team_view_counts_no_agent_for_a_terminal_session_in_the_teams_project_and_mcp_says_the_same(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    lea = await add_member(baton, organization, "Lea Park")
    lea_token = await issue(organization, member=lea)
    terminal = await started(application, lea_token, organization, "direct")
    await started(application, lea_token, organization, "claude-code")
    team = encode("team", organization.team_id)

    async with http(lea_token) as client:
        view = checked(await client.get(f"{application.url}/v1/reports/team", params={"team": team}), "reportTeam", 200)
    async with connected(application.url, lea_token, MODERN) as client:
        viewed = await client.call_tool("baton_team_view", {"team": team})

    (row,) = [row for row in view["rows"] if row["member"]["id"] == encode("mbr", lea.member_id)]
    assert [listed["agent"]["id"] for listed in row["agents"]] == [encode("agt", lea.agent_id)]
    assert encode("agt", await agent_of(baton, organization, terminal)) not in str(view)
    assert not viewed.is_error, text_of(viewed)
    assert viewed.structured_content == view


# -- presence and who --------------------------------------------------------------------------------------------------


async def presence_and_who(application: Running, token: str, org: Organization) -> tuple[Any, Any, Any]:
    """getPresence, reportWho of the study's project, and baton_who of it, each checked against its contract."""
    async with http(token) as client:
        presence = checked(await client.get(f"{application.url}/v1/presence"), "getPresence", 200)
        who = checked(
            await client.get(f"{application.url}/v1/reports/who", params={"project": encode("prj", org.project_id)}),
            "reportWho",
            200,
        )
    async with connected(application.url, token, MODERN) as client:
        mcp = await client.call_tool("baton_who", {"project": f"{org.slug}/repo"})
    assert not mcp.is_error, text_of(mcp)
    return presence, who, mcp.structured_content


def presence_sessions(presence: Any) -> list[str]:
    return [session["id"] for device in presence["devices"] for session in device["sessions"]]


def who_sessions(who: Any) -> list[str]:
    return [row["session"]["id"] for row in who["sessions"]]


async def test_a_fresh_console_sign_in_is_neither_presence_nor_someone_working(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    lea = await add_member(baton, organization, "Lea Park")
    token = await issue(organization, member=lea)
    sessions = application.bean(SessionService)
    console = await application.in_unit(
        organization.id, lea.member_id, lambda: sessions.start_console_session(organization.id, lea.member_id)
    )
    claude = encode("ses", await started(application, token, organization, "claude-code"))

    presence, who, mcp = await presence_and_who(application, token, organization)

    assert encode("ses", console) not in presence_sessions(presence)
    assert claude in presence_sessions(presence)
    assert all(device["sessions"] or device["locks"] for device in presence["devices"])
    assert encode("ses", console) not in who_sessions(who)
    assert who_sessions(mcp) == who_sessions(who)


async def test_a_terminal_session_is_presence_and_someone_working_only_while_it_holds_a_claim(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    lea = await add_member(baton, organization, "Lea Park")
    token = await issue(organization, member=lea)
    terminal = encode("ses", await started(application, token, organization, "direct"))
    laptop = encode("dev", lea.device_id)

    presence, who, mcp = await presence_and_who(application, token, organization)
    assert terminal not in presence_sessions(presence)
    assert laptop not in [device["device"]["id"] for device in presence["devices"]]  # nothing else runs there
    assert terminal not in who_sessions(who)
    assert terminal not in who_sessions(mcp)

    claim = path_claim(organization, "chapters/04-survey.md", session=terminal)
    async with http(token, **{"Idempotency-Key": uuid.uuid4().hex}) as client:
        claimed = await client.post(f"{application.url}/v1/claims", json=claim)
    assert claimed.status_code in (200, 201), claimed.text

    presence, who, mcp = await presence_and_who(application, token, organization)
    (device,) = [device for device in presence["devices"] if device["device"]["id"] == laptop]
    assert [(session["id"], session["claims_held"]) for session in device["sessions"]] == [(terminal, 1)]
    (row,) = [row for row in who["sessions"] if row["session"]["id"] == terminal]
    assert row["session"]["claims_held"] == 1
    assert who_sessions(mcp) == who_sessions(who)
    assert [row["session"] for row in mcp["sessions"]] == [row["session"] for row in who["sessions"]]
