"""A person's direct record is the person herself, never an agent (ADR 0017 decision 4, D726), through the running
server on PostgreSQL 17.

The console sign-in and the CLI outside an agent each open a session whose agent has host kind ``direct``, so every
record keeps its attribution. No read or write treats that record as an agent: listAgents never answers it, to the
person, an admin or an auditor, and its pages skip it; updateAgent answers 404 for it as for an unknown id; a take
through the direct session's token answers 422 and names the member; a request or a handoff addressed to it answers
422 and stores nothing; a distribution never proposes it; a team's view counts no agent for it; getPresence and
reportWho list a direct session only while it holds a claim; and ``/mcp`` refuses the direct session's token, so no
MCP host acts as the person, while REST keeps answering it in the terminal.

The work is a retail churn study: Lea Park signs in to the console and claims its survey chapter from a terminal on
her laptop, beside her Claude Code there.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from baton_protocol.ids import decode, encode
from baton_server.execution.application.ports import SessionRepository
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
from packages.server.tests.mcp.support import LEGACY, connected, http, path_claim, text_of
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue = served.port, served.application, served.organization, served.issue

MODERN = "2026-07-28"
PERSON_NOT_AGENT = "That is the person, not an agent: name the member."
DIRECT_AT_MCP = (
    "A direct session is the person's own, not an agent's: update the baton CLI and restart the agent, so it starts "
    "its own session."
)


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


# -- requests and handoffs ---------------------------------------------------------------------------------------------


async def every_request(application: Running, token: str) -> list[str]:
    """The ids listRequests answers the token's caller, sent and received, checked against the contract."""
    async with http(token) as client:
        listed = checked(await client.get(f"{application.url}/v1/requests"), "listRequests", 200)
    return [request["id"] for request in listed["items"]]


async def test_a_request_to_a_direct_record_answers_422_and_stores_nothing_while_one_to_her_agent_reaches_her(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    lea = await add_member(baton, organization, "Lea Park")
    lea_token, sender = await issue(organization, member=lea), await issue(organization)
    direct = await console_sign_in(application, baton, organization, lea.member_id)
    question = {"kind": "question", "text": "Which retail panel did the churn survey draw on?"}
    url = f"{application.url}/v1/requests"

    async with http(sender) as client:
        refused = await client.post(
            url, json={**question, "to_agent": encode("agt", direct)}, headers={"Idempotency-Key": uuid.uuid4().hex}
        )
    problem = checked(refused, "createRequest", 422)
    assert problem["detail"] == PERSON_NOT_AGENT
    assert problem["errors"] == [{"pointer": "/to_agent", "message": "the person, not an agent"}]
    assert await every_request(application, sender) == []
    assert await every_request(application, lea_token) == []
    async with http(lea_token) as client:
        inbox = checked(await client.get(f"{application.url}/v1/inbox"), "listInbox", 200)
    assert inbox["items"] == []

    async with http(sender) as client:
        sent = await client.post(
            url,
            json={**question, "to_agent": encode("agt", lea.agent_id)},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    request = checked(sent, "createRequest", 201)
    async with http(lea_token) as client:
        read = checked(await client.get(f"{url}/{request['id']}"), "getRequest", 200)
    assert read["id"] == request["id"]
    assert await every_request(application, lea_token) == [request["id"]]


async def every_handoff(application: Running, token: str) -> list[str]:
    """The ids listHandoffs answers the token's caller, sent and received, checked against the contract."""
    async with http(token) as client:
        listed = checked(await client.get(f"{application.url}/v1/handoffs"), "listHandoffs", 200)
    return [handoff["id"] for handoff in listed["items"]]


async def test_a_handoff_to_a_direct_record_answers_422_and_proposes_nothing_while_one_to_her_agent_reaches_her(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    lea = await add_member(baton, organization, "Lea Park")
    lea_token, sender = await issue(organization, member=lea), await issue(organization)
    direct = await console_sign_in(application, baton, organization, lea.member_id)
    context = {"current_state": "The survey chapter is drafted.", "next_steps": "Check the panel weights."}
    url = f"{application.url}/v1/handoffs"

    async with http(sender) as client:
        refused = await client.post(
            url,
            json={"receiver": {"kind": "agent", "agent": encode("agt", direct)}, "context": context},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    problem = checked(refused, "createHandoff", 422)
    assert problem["detail"] == PERSON_NOT_AGENT
    assert problem["errors"] == [{"pointer": "/receiver/agent", "message": "the person, not an agent"}]
    assert await every_handoff(application, sender) == []
    assert await every_handoff(application, lea_token) == []

    async with http(sender) as client:
        sent = await client.post(
            url,
            json={"receiver": {"kind": "agent", "agent": encode("agt", lea.agent_id)}, "context": context},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    handoff = checked(sent, "createHandoff", 201)
    async with http(lea_token) as client:
        read = checked(await client.get(f"{url}/{handoff['id']}"), "getHandoff", 200)
    assert read["receiver"]["agent"]["id"] == encode("agt", lea.agent_id)
    assert await every_handoff(application, lea_token) == [handoff["id"]]


# -- an MCP host acts in its own session, never in the person's --------------------------------------------------------


async def rest_session(application: Running, device_token: str, org: Organization, host_kind: str) -> tuple[str, str]:
    """A session started with the device token through startSession, as the CLI starts its direct session in a
    terminal and a Claude Code hook starts the host's: answers its id and its session token."""
    body: dict[str, Any] = {
        "host_kind": host_kind,
        "hooks": "none" if host_kind == "direct" else "active",
        "repo": {"remote": f"github.com/{org.slug}/repo", "branch": "main"},
    }
    if host_kind != "direct":
        body["host_session_id"] = uuid.uuid4().hex
    async with http(device_token) as client:
        response = await client.post(
            f"{application.url}/v1/sessions", json=body, headers={"Idempotency-Key": uuid.uuid4().hex}
        )
    started = checked(response, "startSession", 201)
    return started["session"]["id"], started["session_token"]["token"]


def mcp_messages(org: Organization) -> list[tuple[str, dict[str, Any]]]:
    """What a host sends to ``/mcp``, with the protocol version it sends it in: the 2025-11-25 handshake, then a
    2026-07-28 tool list and tool call."""
    return [
        (
            "2025-11-25",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "claude-code", "version": "2"},
                },
            },
        ),
        (MODERN, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        (
            MODERN,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "baton_who", "arguments": {"project": f"{org.slug}/repo"}},
            },
        ),
    ]


async def untouched(baton: Any, org: Organization, session: str) -> tuple[Any, ...]:
    """The organization's journal length and what a touch of the session would change."""
    async with baton.transaction("baton_app", org.id) as connection:
        entries = await connection.fetchval("SELECT count(*) FROM baton.journal_entries WHERE org_id = $1", org.id)
        row = await connection.fetchrow(
            "SELECT version, last_activity_at, last_heartbeat_at, lease_end FROM baton.sessions "
            "WHERE org_id = $1 AND id = $2",
            org.id,
            decode(session, "ses"),
        )
    return (entries, *row.values())


async def test_mcp_refuses_a_direct_sessions_token_with_no_challenge_while_rest_and_her_agents_session_answer(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """The CLI already installed hands an MCP host its direct session's token (``baton mcp-headers``): every request
    of the host at ``/mcp`` and ``/mcp/all`` is refused, journals nothing and touches no session, while the same token
    still reads REST in the terminal and the host's own session answers at ``/mcp``."""
    lea = await add_member(baton, organization, "Lea Park")
    device_token = await issue(organization, member=lea)
    terminal, terminal_token = await rest_session(application, device_token, organization, "direct")
    _, claude_token = await rest_session(application, device_token, organization, "claude-code")
    before = await untouched(baton, organization, terminal)

    refusals = []
    async with http(terminal_token, Accept="application/json, text/event-stream") as client:
        for path in ("/mcp", "/mcp/all"):
            for version, message in mcp_messages(organization):
                response = await client.post(
                    f"{application.url}{path}", json=message, headers={"MCP-Protocol-Version": version}
                )
                refusals.append((path, message["method"], response))

    for path, method, response in refusals:
        where = f"{method} at {path}"
        assert response.status_code == 403, (where, response.text)
        assert response.headers["content-type"].startswith("application/problem+json"), where
        assert "www-authenticate" not in response.headers, where
        problem = response.json()
        assert (problem["slug"], problem["detail"]) == ("forbidden", DIRECT_AT_MCP), where
        assert problem["type"].endswith("/problems/forbidden"), where
    assert await untouched(baton, organization, terminal) == before

    async with http(terminal_token) as client:
        own = checked(await client.get(f"{application.url}/v1/sessions/{terminal}"), "getSession", 200)
    assert own["id"] == terminal
    async with connected(application.url, claude_token, LEGACY) as client:
        who = await client.call_tool("baton_who", {"project": f"{organization.slug}/repo"})
    assert not who.is_error, text_of(who)


async def test_a_terminal_session_that_wrote_is_presence_and_someone_working_while_a_reading_sign_in_is_not(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """A direct session that writes with no claim (here a status) is listed by getPresence and reportWho within the
    organization's idle_after of that write; a console sign-in that only read is still in neither (D726, the rule
    getPresence states)."""
    lea = await add_member(baton, organization, "Lea Park")
    token = await issue(organization, member=lea)
    sessions = application.bean(SessionService)
    console = await application.in_unit(
        organization.id, lea.member_id, lambda: sessions.start_console_session(organization.id, lea.member_id)
    )
    terminal = await started(application, token, organization, "direct")
    handle = encode("ses", terminal)
    session_token = await issue(organization, kind=TokenKind.SESSION, session_id=terminal, member=lea)
    async with http(session_token, **{"Idempotency-Key": uuid.uuid4().hex}) as client:
        posted = await client.post(
            f"{application.url}/v1/sessions/{handle}/status", json={"text": "Reading the survey answers"}
        )
    assert posted.status_code in (200, 201), posted.text

    presence, who, mcp = await presence_and_who(application, token, organization)

    assert handle in presence_sessions(presence)
    assert handle in who_sessions(who)
    assert who_sessions(mcp) == who_sessions(who)
    assert encode("ses", console) not in presence_sessions(presence)
    assert encode("ses", console) not in who_sessions(who)


async def test_the_board_and_the_briefing_list_a_direct_session_only_as_presence_does(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """baton_board's sessions and the briefing's live_sessions follow getPresence's rule: a terminal session in the
    project that holds nothing, runs nothing and wrote nothing is in neither; one that holds a claim is in both."""
    lea = await add_member(baton, organization, "Lea Park")
    token = await issue(organization, member=lea)
    idle = encode("ses", await started(application, token, organization, "direct"))
    terminal = encode("ses", await started(application, token, organization, "direct"))
    claude = encode("ses", await started(application, token, organization, "claude-code"))
    claim = path_claim(organization, "chapters/05-pricing.md", session=terminal)
    async with http(token, **{"Idempotency-Key": uuid.uuid4().hex}) as client:
        claimed = await client.post(f"{application.url}/v1/claims", json=claim)
    assert claimed.status_code in (200, 201), claimed.text
    async with http(token) as client:
        briefing = checked(await client.get(f"{application.url}/v1/sessions/{claude}/briefing"), "getBriefing", 200)
    async with connected(application.url, token, MODERN) as client:
        board = await client.call_tool("baton_board", {"project": f"{organization.slug}/repo"})
    assert not board.is_error, text_of(board)

    listed = [session["id"] for session in (board.structured_content or {})["sessions"]]
    others = [session["id"] for session in briefing["live_sessions"]]
    assert (idle in listed, idle in others) == (False, False)
    assert (terminal in listed, terminal in others) == (True, True)


@contextlib.contextmanager
def journal_reads() -> Iterator[list[str]]:
    """The statements sent while the block runs that read journal entries."""
    sent: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        if "journal_entries" in statement:
            sent.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield sent
    finally:
        event.remove(Engine, "before_cursor_execute", record)


async def test_telling_which_direct_sessions_wrote_reads_the_journal_as_often_for_six_sessions_as_for_two(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """getPresence, reportWho, the briefing and the board ask which direct sessions wrote lately: one grouped read
    of the journal, however many direct sessions there are."""
    noor = await add_member(baton, organization, "Noor Haddad")
    token = await issue(organization, member=noor)
    terminals = [await started(application, token, organization, "direct") for _ in range(6)]
    repository, sessions = application.bean(SessionRepository), application.bean(SessionService)
    clock = application.bean(DatabaseClock)

    async def reads_for(ids: list[uuid.UUID]) -> int:
        async def read() -> int:
            found = [session for session in [await repository.get(organization.id, i) for i in ids] if session]
            now = await clock.now()
            with journal_reads() as sent:
                await sessions.direct_writers(organization.id, found, now)
            return len(sent)

        return await application.in_unit(organization.id, noor.member_id, read)

    assert await reads_for(terminals[:2]) == await reads_for(terminals)
