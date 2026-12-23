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
from pyfly.cqrs import CommandBus

from baton_protocol.ids import decode, encode
from baton_server.registry.application.api import RegistryApi
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.work.application.commands import ChangePlanWork
from e2e.harness.keycloak import Person, browser, pkce_pair, sign_in
from packages.server.tests.integration.conftest import BatonDatabase, Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import MODERN, connected, problem, text_of
from packages.server.tests.oauth.conftest import (  # noqa: F401 - the OAuth suite's fixtures, for this module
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


def console_of(org: Organization) -> Principal:
    """Ana in the console (a console session acts as the person), as the plan page's Add work sends it."""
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
