"""A run step's approval from the person's own chat, end to end (ADR 0043, D115, D122, C-BE-36): Ana's coding agent
runs the market research playbook and closes its first step, which waits for a maintainer's approval; Ana approves it
in claude.ai through the Claude connector, and the approval counts: the step closes and the run moves on. In the same
chat Ana saves the study's plan and applies a distribution of its run's steps (R55.4, H6), which a coding session
cannot apply.

Every credential is real. The digest-pinned Keycloak of the OAuth suite issues both tokens through baton's broker and
the deployment provider's login form (``tests/oauth/conftest.py``): Claude Code's (``baton-claude-code``, a coding host)
and claude.ai's (``baton-claude``, a chat connector with its consent screen). The whole server runs on a PostgreSQL 17
database of its own with ``/mcp``'s authorization server set to that realm.

The abuse cases ride along: the same approval from the coding session, from a connector token in a session that
claims a chat host's name, and as a plain ``baton_answer`` all change nothing.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from pyfly.core import PyFlyApplication
from pyfly.cqrs import CommandBus, QueryBus

from baton_protocol.ids import decode, encode
from baton_server.configuration import BatonProperties
from baton_server.execution.application.takes import StepTakes
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.profiles import CHAT_CORE
from baton_server.registry.application.api import RegistryApi
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.work.application.commands import ChangePlanWork, ListPlanRevisions
from e2e.harness.keycloak import Person, browser, pkce_pair, sign_in
from packages.server.tests.integration.conftest import BatonDatabase, Organization
from packages.server.tests.integration.test_assignments import Study, human, step_unit
from packages.server.tests.mcp.conftest import Member, Running, add_member
from packages.server.tests.mcp.support import MODERN, connected, problem, text_of
from packages.server.tests.oauth.conftest import (  # noqa: F401 - the OAuth suite's fixtures, for this module
    PEOPLE,
    REALM,
    RealmUnderTest,
    ana_account,
    ana_person,
    application,
    context,
    deployment,
    environment,
    keycloak,
    organization,
    port,
    pyfly_application,
    sign_in_address,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

CLAUDE_CODE_REDIRECT = "http://localhost:33418/callback"
CLAUDE_REDIRECT = "https://claude.ai/api/mcp/auth_callback"
SCOPES = "openid baton.read baton.claims baton.work baton.inbox"
CHAT_SCOPES = SCOPES + " baton.ledger"  # an approval is recorded in the ledger
QUESTION = "How large is the EU market for refurbished phones in 2026, and who buys them?"
FRAMED = "Two questions (market size, buyer segments); scope: EU-27, consumer channel only."


# Every sign-in passes through the server, which serves on this module's event loop: the browser runs in a thread
# (``asyncio.to_thread``), so the loop keeps serving while a test waits for its token.


async def coding_token(keycloak: RealmUnderTest, person: Person) -> str:  # noqa: F811 - the imported fixture's name
    return await asyncio.to_thread(_coding_sign_in, keycloak, person)


async def chat_token(keycloak: RealmUnderTest, person: Person) -> str:  # noqa: F811
    return await asyncio.to_thread(_chat_sign_in, keycloak, person)


def _coding_sign_in(keycloak: RealmUnderTest, person: Person) -> str:  # noqa: F811
    tokens = keycloak.server.authorization_code(
        REALM,
        client_id="baton-claude-code",
        redirect_uri=CLAUDE_CODE_REDIRECT,
        person=person,
        scope=SCOPES,
        forwarded_for=sign_in_address(),
    )
    return tokens.access_token


def _chat_sign_in(keycloak: RealmUnderTest, person: Person) -> str:  # noqa: F811
    """claude.ai's sign-in as the person sees it: through the broker to the provider's login form, the consent screen
    (skipped when the person consented in an earlier sign-in), then the code exchange of the public client with
    PKCE."""
    verifier, challenge = pkce_pair()
    query = {
        "response_type": "code",
        "client_id": "baton-claude",
        "redirect_uri": CLAUDE_REDIRECT,
        "scope": CHAT_SCOPES,
        "state": "chat",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    with browser(headers={"X-Forwarded-For": sign_in_address()}) as client:
        authorize = f"{keycloak.issuer}/protocol/openid-connect/auth?{urlencode(query)}"
        arrival = sign_in(client, authorize, person, stop_at=CLAUDE_REDIRECT)
    code = parse_qs(urlsplit(arrival.headers["location"]).query)["code"][0]
    exchange = httpx.post(
        f"{keycloak.issuer}/protocol/openid-connect/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": CLAUDE_REDIRECT,
            "client_id": "baton-claude",
            "code_verifier": verifier,
        },
        timeout=30,
    )
    assert exchange.status_code == 200, exchange.text
    return str(exchange.json()["access_token"])


def body(result: Any) -> dict[str, Any]:
    assert not result.is_error, text_of(result)
    return dict(result.structured_content or {})


async def in_project_team(deployment: BatonDatabase, org: Organization) -> None:  # noqa: F811
    """The project's source bound as a whole, and Ana the lead of the project's team: the requester's step routes to
    her (R54.1), and as a lead she maintains the project, the role the playbook asks to approve it."""
    async with deployment.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) "
            "VALUES ($1, gen_random_uuid(), $2, $3, '', '(,)') ON CONFLICT DO NOTHING",
            org.id,
            org.project_id,
            org.source_id,
        )
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'lead') "
            "ON CONFLICT DO NOTHING",
            org.id,
            org.team_id,
            org.member_id,
        )


async def approval_request(deployment: BatonDatabase, org: Organization, step: str) -> str:  # noqa: F811
    async with deployment.transaction("baton_app", org.id) as connection:
        found = await connection.fetchval(
            "SELECT id FROM requests WHERE org_id = $1 AND subject_ref = $2 AND state = 'open'", org.id, f"step:{step}"
        )
    assert found is not None, "the approval request of the step"
    return encode("req", found)


async def approvals_of(deployment: BatonDatabase, org: Organization, step: str) -> list[Any]:  # noqa: F811
    """The step's approvals as the ledger recorded them: approver, the session they approved from, and verdict."""
    async with deployment.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT approver_member_id, approver_session_id, verdict FROM approvals "
            "WHERE org_id = $1 AND target_kind = 'step' AND target_id = $2 ORDER BY created_at, id",
            org.id,
            decode(step, "stp"),
        )
    return [(row["approver_member_id"], row["approver_session_id"], row["verdict"]) for row in rows]


async def test_the_persons_approval_from_their_own_chat_closes_the_step_and_the_coding_session_cannot_give_it(
    keycloak: RealmUnderTest,  # noqa: F811
    ana_account: Person,  # noqa: F811
    application: str,  # noqa: F811
    organization: Organization,  # noqa: F811
    deployment: BatonDatabase,  # noqa: F811
    pyfly_application: PyFlyApplication,  # noqa: F811
) -> None:
    registry = pyfly_application.context.get_bean(RegistryApi)
    server = Running(application, pyfly_application)
    await server.in_unit(organization.id, None, lambda: registry.load_built_ins(organization.id))
    await in_project_team(deployment, organization)
    project = f"{organization.slug}/repo"
    async with connected(
        application, await coding_token(keycloak, ana_account), MODERN, client_name="claude-code"
    ) as code:
        coding = body(await code.call_tool("baton_session", {"project": project}))["session"]["id"]
        run = body(
            await code.call_tool(
                "baton_playbook_start",
                {"session": coding, "name": "market-research", "project": project, "inputs": {"question": QUESTION}},
            )
        )
        frame = next(step for step in run["steps"] if step["definition_key"] == "frame")["id"]
        moves = {"session": coding, "run": run["id"], "step": frame}
        body(await code.call_tool("baton_step", {**moves, "action": "start"}))
        waiting = body(await code.call_tool("baton_step", {**moves, "action": "close", "glyph": "✓", "text": FRAMED}))
        request = await approval_request(deployment, organization, frame)
        from_coding = await code.call_tool(
            "baton_step_approve", {"session": coding, "request": request, "approve": True}
        )
        as_answer = await code.call_tool("baton_answer", {"session": coding, "request": request, "approve": True})
    disguised_token = await coding_token(keycloak, ana_account)
    async with connected(application, disguised_token, MODERN, client_name="claude-ai") as disguised:
        claimed = body(await disguised.call_tool("baton_session", {"project": project}))["session"]
        from_disguised = await disguised.call_tool(
            "baton_step_approve", {"session": claimed["id"], "request": request, "approve": True}
        )
    assert waiting["state"] == "running"
    assert problem(from_coding)["slug"] == "session-not-eligible"
    assert problem(as_answer)["slug"] == "confirmation-required"
    assert problem(from_disguised)["slug"] == "session-not-eligible"

    async with connected(application, await chat_token(keycloak, ana_account), MODERN, client_name="claude-ai") as chat:
        own_chat = body(await chat.call_tool("baton_session", {"project": project}))["session"]
        approved = await chat.call_tool(
            "baton_step_approve", {"session": own_chat["id"], "request": request, "approve": True}
        )
        after = body(await chat.call_tool("baton_run", {"run": run["id"]}))
    assert own_chat["host_kind"] == "mcp:claude-ai"
    assert body(approved)["state"] == "answered"
    closed = next(step for step in after["steps"] if step["id"] == frame)
    assert closed["state"] == "done"
    assert closed["outcome"] == "done"
    assert frame not in after["approvals_missing"]
    # The approval names the chat session it was given from, the one the host confirmed it in.
    assert await approvals_of(deployment, organization, frame) == [
        (organization.member_id, decode(own_chat["id"], "ses"), "approved")
    ]


def console_of(org: Organization, member_id: uuid.UUID | None = None) -> Principal:
    """Ana, or ``member_id``, in the console (a console session acts as the person), as the plan page sends it."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(Scope) - {Scope.ADMIN},
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member_id or org.member_id,
        console_session_id=uuid.uuid4(),
        org_role=OrgRole.MEMBER,
    )


async def test_the_person_saves_a_plan_and_applies_a_distribution_of_its_runs_steps_from_their_own_chat(
    keycloak: RealmUnderTest,  # noqa: F811
    ana_account: Person,  # noqa: F811
    application: str,  # noqa: F811
    organization: Organization,  # noqa: F811
    deployment: BatonDatabase,  # noqa: F811
    pyfly_application: PyFlyApplication,  # noqa: F811
) -> None:
    registry = pyfly_application.context.get_bean(RegistryApi)
    server = Running(application, pyfly_application)
    await server.in_unit(organization.id, None, lambda: registry.load_built_ins(organization.id))
    await in_project_team(deployment, organization)
    project = f"{organization.slug}/repo"
    ana_chat = await chat_token(keycloak, ana_account)
    async with connected(application, ana_chat, MODERN, client_name="claude-ai") as chat:
        plan = body(
            await chat.call_tool(
                "baton_plan_new",
                {
                    "kind": "plan",
                    "title": "EU refurbished phones: market study",
                    "body": "Desk research, then the report.",
                    "project": encode("prj", organization.project_id),
                },
            )
        )["id"]
    async with connected(
        application, await coding_token(keycloak, ana_account), MODERN, client_name="claude-code"
    ) as code:
        coding = body(await code.call_tool("baton_session", {"project": project}))["session"]["id"]
        run = body(
            await code.call_tool(
                "baton_playbook_start",
                {"session": coding, "name": "market-research", "project": project, "inputs": {"question": QUESTION}},
            )
        )
    bus = pyfly_application.context.get_bean(CommandBus)
    adding = ChangePlanWork(console_of(organization), plan, (), (decode(run["id"], "run"),), "The study's run.")
    await server.in_unit(organization.id, organization.member_id, lambda: bus.send(adding))
    async with connected(
        application, await coding_token(keycloak, ana_account), MODERN, client_name="claude-code"
    ) as code:
        preview = body(await code.call_tool("baton_distribute", {"plan": plan, "by": "load"}))
        offered = [entry for entry in preview["units"] if entry.get("proposed")]
        assert offered, preview
        change = {
            "unit": f"step:{offered[0]['unit']['id']}",
            "responsible": {"member": encode("mbr", organization.member_id)},
        }
        arguments = {
            "plan": plan,
            "basis": preview["basis"],
            "changes": [change],
            "reason": "Spread the desk research.",
        }
        from_coding = await code.call_tool("baton_distribute_apply", {"session": coding, **arguments})
    assert problem(from_coding)["slug"] == "session-not-eligible"
    async with connected(application, ana_chat, MODERN, client_name="claude-ai") as chat:
        own_chat = body(await chat.call_tool("baton_session", {"project": project}))["session"]["id"]
        applied = body(await chat.call_tool("baton_distribute_apply", {"session": own_chat, **arguments}))
        work = body(await chat.call_tool("baton_plan_work", {"plan": plan}))
    step = offered[0]["unit"]["id"]
    assert applied["applied"] == 1
    [unit] = [entry for entry in work["units"] if entry["id"] == step]
    assert unit["kind"] == "step"
    assert unit["responsible"]["member"]["id"] == encode("mbr", organization.member_id)
    assert unit["run"] == run["id"]


async def signing_in(
    keycloak: RealmUnderTest,  # noqa: F811
    deployment: BatonDatabase,  # noqa: F811
    org: Organization,
    person: Person,
) -> tuple[Person, Member]:
    """Another member of ``org`` with an account at the deployment's provider, so their connectors sign in as them."""
    account = await asyncio.to_thread(keycloak.server.create_person, PEOPLE, person)
    member = await add_member(deployment, org, person.display_name.split(" ")[0])
    async with deployment.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE members SET oidc_issuer = $3, oidc_subject = $4 WHERE org_id = $1 AND id = $2",
            org.id,
            member.member_id,
            keycloak.people_issuer,
            account.subject,
        )
    return account, member


async def test_a_chat_lists_the_core_set_and_saves_a_plan_without_a_reason_in_its_agents_and_surfaces_name(
    keycloak: RealmUnderTest,  # noqa: F811
    ana_account: Person,  # noqa: F811
    application: str,  # noqa: F811
    organization: Organization,  # noqa: F811
    deployment: BatonDatabase,  # noqa: F811
    pyfly_application: PyFlyApplication,  # noqa: F811
) -> None:
    """AC-359 (in part: the criterion counts 58 tools, the contract 59): Ana works only in claude.ai, connected through
    the Claude connector, and Ben's Claude Code is connected to MCP, each with the token its sign-in gave it. Ana's chat
    lists the 21 tools of the core set, baton_plan_new among them; Ben's Claude Code session and a connector at /mcp/all
    list every tool of the contract. Ana's chat saves the plan "DE fee sources" with a body and no reason: it is at
    version 1 with Ana as its owner, and the first line of its changelog names Ana with the chat's agent and surface; a
    write without a session records none yet."""
    server = Running(application, pyfly_application)
    contract = [tool.name for tool in Catalog.load(server.bean(BatonProperties).contracts_dir).tools]
    ben, _ = await signing_in(keycloak, deployment, organization, Person("ben", "Ben Okafor", "ben@acme.test"))
    ana_chat = await chat_token(keycloak, ana_account)
    async with connected(application, ana_chat, MODERN, client_name="claude-ai") as chat:
        core = [tool.name for tool in (await chat.list_tools()).tools]
        own_chat = body(await chat.call_tool("baton_session", {}))["session"]
        plan = body(
            await chat.call_tool(
                "baton_plan_new",
                {
                    "kind": "plan",
                    "title": "DE fee sources",
                    "body": "## Sources to use\n\nThe Bundesbank fee tables and two retailer surveys.",
                    "project": encode("prj", organization.project_id),
                },
            )
        )
    async with connected(application, ana_chat, MODERN, client_name="claude-ai", path="/mcp/all") as full:
        every = [tool.name for tool in (await full.list_tools()).tools]
    async with connected(application, await coding_token(keycloak, ben), MODERN, client_name="claude-code") as code:
        bens = [tool.name for tool in (await code.list_tools()).tools]
    queries = server.bean(QueryBus)
    changelog = await server.in_unit(
        organization.id,
        organization.member_id,
        lambda: queries.query(ListPlanRevisions(console_of(organization), plan["id"])),
    )

    assert len(core) == 21
    assert "baton_plan_new" in core
    assert core == [name for name in contract if name in CHAT_CORE]
    assert every == contract
    assert bens == contract
    assert own_chat["host_kind"] == "mcp:claude-ai"
    assert (plan["title"], plan["version"]) == ("DE fee sources", 1)
    assert plan["owner"]["id"] == encode("mbr", organization.member_id)
    first = changelog["items"][-1]
    assert first["version"] == 1
    assert first["attribution"]["member"]["id"] == encode("mbr", organization.member_id)
    assert first["attribution"]["agent"]["id"] == own_chat["agent"]["id"]
    assert first["attribution"]["surface"] == "claude.ai"


async def journal_of(deployment: BatonDatabase, org: Organization, session: str) -> list[Any]:  # noqa: F811
    """What the journal recorded from ``session``: each entry's type, member and agent."""
    async with deployment.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT type, member_id, agent_id FROM journal_entries WHERE org_id = $1 AND session_id = $2 "
            "ORDER BY recorded_at, seq",
            org.id,
            decode(session, "ses"),
        )
    return [(row["type"], row["member_id"], row["agent_id"]) for row in rows]


async def test_the_persons_claude_desktop_chat_answers_a_take_request_and_reassigns_work_her_agent_cannot(
    keycloak: RealmUnderTest,  # noqa: F811
    application: str,  # noqa: F811
    organization: Organization,  # noqa: F811
    deployment: BatonDatabase,  # noqa: F811
    pyfly_application: PyFlyApplication,  # noqa: F811
) -> None:
    """AC-348 (in part: the chat reads claude.ai, as D791 decides): Ben asks to take the step "draft the DE
    section", whose accountable is Lea, and Lea has a Claude Code session and a Claude Desktop chat, each signed in
    through the deployment's provider. Her Claude Code agent's acceptance through baton_take_answer answers 409 session-
    not-eligible and changes nothing; her chat's acceptance, which Claude Desktop confirms with her, makes Ben
    responsible for the step; and her chat's baton_assign, confirmed too, gives RS-12 from Ana to Cara with the reason
    "Cara has the fee tables". Every journal entry of those two changes names Lea with the chat's agent, in the chat's
    session, whose surface is Claude Desktop."""
    server = Running(application, pyfly_application)
    study = Study(server, organization, deployment)
    lea_account, lea = await signing_in(keycloak, deployment, organization, Person("lea", "Lea Park", "lea@acme.test"))
    ben = await add_member(deployment, organization, "Ben")
    cara = await add_member(deployment, organization, "Cara")
    ana = organization.member_id
    async with deployment.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO project_grants (org_id, project_id, member_id, role, granted_by) "
            "VALUES ($1, $2, $3, 'maintainer', $4) ON CONFLICT DO NOTHING",
            organization.id,
            organization.project_id,
            lea.member_id,
            ana,
        )
    run = await study.run(ana, organization.agent_id, goal_text="EU fee study")
    draft = await study.step(run, 4, "draft the DE section", member=ana, accountable=lea.member_id)
    fee_tables = await study.item(human("rs12"), "Collect the DE fee tables", member=ana)

    async def ask() -> Any:
        return await server.bean(StepTakes).take(
            console_of(organization, ben.member_id), run, draft, for_person=True, note=None, based_on=None
        )

    await server.in_unit(organization.id, ben.member_id, ask)
    async with deployment.transaction("baton_app", organization.id) as connection:
        found = await connection.fetchval(
            "SELECT id FROM requests WHERE org_id = $1 AND kind = 'take' AND subject_ref = $2 AND state = 'open'",
            organization.id,
            step_unit(draft),
        )
    assert found is not None, "Ben's take request, in Lea's Inbox"
    request = encode("req", found)
    project = f"{organization.slug}/repo"
    async with connected(
        application, await coding_token(keycloak, lea_account), MODERN, client_name="claude-code"
    ) as code:
        coding = body(await code.call_tool("baton_session", {"project": project}))["session"]["id"]
        from_coding = await code.call_tool("baton_take_answer", {"session": coding, "request": request, "accept": True})
    async with deployment.transaction("baton_app", organization.id) as connection:
        untouched = await connection.fetchval(
            "SELECT assignee_member_id FROM run_steps WHERE org_id = $1 AND id = $2", organization.id, draft
        )
    async with connected(
        application, await chat_token(keycloak, lea_account), MODERN, client_name="Claude Desktop"
    ) as chat:
        own_chat = body(await chat.call_tool("baton_session", {"project": project}))["session"]
        accepted = body(
            await chat.call_tool("baton_take_answer", {"session": own_chat["id"], "request": request, "accept": True})
        )
        given = body(
            await chat.call_tool(
                "baton_assign",
                {
                    "session": own_chat["id"],
                    "unit": f"item:{human('rs12')}",
                    "change": {
                        "responsible": {"member": encode("mbr", cara.member_id)},
                        "reason": "Cara has the fee tables",
                    },
                },
            )
        )
    async with deployment.transaction("baton_app", organization.id) as connection:
        step_holder = await connection.fetchval(
            "SELECT assignee_member_id FROM run_steps WHERE org_id = $1 AND id = $2", organization.id, draft
        )
        item_holder = await connection.fetchval(
            "SELECT assignee_member_id FROM work_items WHERE org_id = $1 AND id = $2", organization.id, fee_tables
        )
    entries = await journal_of(deployment, organization, own_chat["id"])

    assert problem(from_coding)["slug"] == "session-not-eligible"
    assert untouched == ana
    assert (accepted, given) != ({}, {})
    assert step_holder == ben.member_id
    assert item_holder == cara.member_id
    chat_agent = decode(own_chat["agent"]["id"], "agt")
    assert entries, "the chat's changes are journaled"
    assert {(member, agent) for _, member, agent in entries} == {(lea.member_id, chat_agent)}, entries
    assert own_chat["host_kind"] == "mcp:claude-ai"  # Claude Desktop through the Claude connector (D791)
