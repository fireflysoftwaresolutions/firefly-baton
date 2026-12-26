"""An accept that names another live session of the receiver, through the whole served application on PostgreSQL 17
(R35.12, AC-190): Ana's coding session holds ``src/api/**`` and hands it to Ben, who has a Claude Code session and a
Codex session live in the project and a claude.ai chat session. Ben's claude.ai agent accepts the handoff naming his
Codex session: the Codex session holds the claim with a new, larger token, Ana's token is refused, and the journal
names Ben's claude.ai chat session and its agent ``mcp:claude-ai`` for the acceptance, and the Codex session as the
one that got the claim. A chat agent that names a session its caller does not hold is refused, and nothing is accepted
or journaled. A call that leaves the session out acts in the session it resolves to, and the journal names that
session and its agent too. A service account's delegated token acting for Ana does not bind to her laptop session, so
an accept naming it answers like an unknown id and the handoff stays offered (D617); the person in the console still
accepts into any session of hers (D615).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from baton_protocol.ids import decode, encode
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.execution.domain.sessions import EndReason
from baton_server.handoffs.application.services import HandoffService
from baton_server.handoffs.domain.handoffs import HandoffState
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_delegated_session import delegated_token
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import MODERN, connected, path_claim, problem, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

CLAUDE_AI = "claude-ai"
"""The name claude.ai's MCP client introduces itself with (``clientInfo.name``)."""


async def connector_of(baton: Any, org: Organization, member: Member) -> Member:
    """The member's claude.ai connector device, as the console registers one, with Claude connectors switched on."""
    device_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE organizations SET surface_claude_connectors = true WHERE id = $1", org.id)
        await connection.execute(
            "INSERT INTO devices (org_id, id, member_id, kind, name, platform, connector_auth, connector_host) "
            "VALUES ($1, $2, $3, 'connector', 'Claude connector', 'connector', 'header_token', 'claude-ai')",
            org.id,
            device_id,
            member.member_id,
        )
    return Member(member.member_id, device_id, member.agent_id)


async def host_session(
    served: Running, token: str, org: Organization, host_kind: str, *, repository: str = "repo"
) -> str:
    """A coding session of ``host_kind`` in the organization's ``repository``, started by the server's own session
    service, as ``session.start`` does."""
    principal = await served.bean(Authenticator).authenticate_bearer(token, "req-accept-named")
    request = SessionStartRequest(
        host_kind=host_kind,
        host_session_id=uuid.uuid4().hex,
        branch="main",
        remote=f"github.com/{org.slug}/{repository}",
    )
    sessions = served.bean(SessionService)
    begun = await served.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return encode("ses", begun.session.id)


async def call(
    served: Running, token: str, tool: str, arguments: dict[str, Any], *, client_name: str | None = None
) -> Any:
    """One tool call over a fresh MCP connection; ``client_name`` is the client's ``clientInfo.name``."""
    async with connected(served.url, token, MODERN, client_name=client_name) as client:
        return await client.call_tool(tool, arguments)


async def test_a_chat_agent_accepts_a_handoff_for_its_members_codex_session(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    ana = await issue(organization)
    ana_session = await host_session(application, ana, organization, "claude-code")
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    codex = await host_session(application, ben, organization, "codex")
    await host_session(application, ben, organization, "claude-code")  # the latest: the default target
    chat = await issue(
        organization, kind=TokenKind.CONNECTOR, member=await connector_of(baton, organization, ben_member)
    )
    project = encode("prj", organization.project_id)
    opened = await call(application, chat, "baton_session", {"project": project}, client_name=CLAUDE_AI)
    assert not opened.is_error, text_of(opened)
    chat_session = (opened.structured_content or {})["session"]["id"]

    held = await call(
        application, ana, "baton_claim", {**path_claim(organization, "src/api/**"), "session": ana_session}
    )
    claim = (held.structured_content or {})["claim"]
    handed = await call(
        application,
        ana,
        "baton_handoff",
        {
            "session": ana_session,
            "receiver": {"kind": "member", "member": encode("mbr", ben_member.member_id)},
            "claims": [{"claim": claim["id"], "fencing_token": claim["fencing_token"]}],
            "context": {"current_state": "The refund endpoints are half done.", "next_steps": "Finish the tests."},
        },
    )
    assert not handed.is_error, text_of(handed)
    handoff = (handed.structured_content or {})["id"]

    accepted = await call(
        application,
        chat,
        "baton_handoff_respond",
        {"session": chat_session, "handoff": handoff, "action": "accept", "claims_session": codex},
        client_name=CLAUDE_AI,
    )
    assert not accepted.is_error, text_of(accepted)
    assert (accepted.structured_content or {})["state"] == "accepted"

    stale = await call(
        application, ana, "baton_release", {"claim": claim["id"], "fencing_token": claim["fencing_token"]}
    )
    assert stale.is_error
    assert problem(stale)["slug"] == "claim-no-longer-held", "Ana's old token is refused"

    async with baton.transaction("baton_app", organization.id) as connection:
        host = await connection.fetchval(
            "SELECT host_kind FROM sessions WHERE org_id = $1 AND id = $2", organization.id, decode(chat_session, "ses")
        )
        entry = await connection.fetchrow(
            "SELECT e.payload, e.member_id, e.trust, e.session_id, a.host_kind AS agent, d.connector_host "
            "FROM journal_entries e "
            "JOIN devices d ON d.org_id = e.org_id AND d.id = e.device_id "
            "LEFT JOIN agents a ON a.org_id = e.org_id AND a.id = e.agent_id "
            "WHERE e.org_id = $1 AND e.type = 'handoff.accepted'",
            organization.id,
        )
        assert entry is not None
        payload = json.loads(entry["payload"]) if isinstance(entry["payload"], str) else entry["payload"]
        (new_claim,) = payload["new_claims"]
        moved = await connection.fetchrow(
            "SELECT holder_session_id, state, fencing_token FROM claims WHERE org_id = $1 AND id = $2",
            organization.id,
            uuid.UUID(new_claim),
        )
    assert host == "mcp:claude-ai"
    assert (entry["member_id"], entry["trust"], entry["connector_host"]) == (
        ben_member.member_id,
        "mcp_connector",
        "claude-ai",
    ), "Ben accepted through his claude.ai connector"
    assert (entry["session_id"], entry["agent"]) == (
        decode(chat_session, "ses"),
        "mcp:claude-ai",
    ), "the journal names the chat session and its agent mcp:claude-ai for the acceptance"
    assert payload["session"] == str(decode(codex, "ses")), "the Codex session got the claim"
    assert moved is not None
    assert (encode("ses", moved["holder_session_id"]), moved["state"]) == (codex, "granted")
    assert moved["fencing_token"] > claim["fencing_token"]


async def test_a_chat_agent_naming_a_session_its_caller_does_not_hold_is_refused_and_journals_nothing(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-192 (in part: ended and other-project sessions): an accept naming another's session changes nothing."""
    ana = await issue(organization)
    ana_session = await host_session(application, ana, organization, "claude-code")
    ben_member = await add_member(baton, organization, "Ben")
    await host_session(application, await issue(organization, member=ben_member), organization, "codex")
    chat = await issue(
        organization, kind=TokenKind.CONNECTOR, member=await connector_of(baton, organization, ben_member)
    )
    held = await call(
        application, ana, "baton_claim", {**path_claim(organization, "docs/brief/**"), "session": ana_session}
    )
    claim = (held.structured_content or {})["claim"]
    handed = await call(
        application,
        ana,
        "baton_handoff",
        {
            "session": ana_session,
            "receiver": {"kind": "member", "member": encode("mbr", ben_member.member_id)},
            "claims": [{"claim": claim["id"], "fencing_token": claim["fencing_token"]}],
            "context": {"current_state": "The brief's outline is agreed.", "next_steps": "Write the summary."},
        },
    )
    assert not handed.is_error, text_of(handed)
    handoff = (handed.structured_content or {})["id"]

    refused = await call(
        application,
        chat,
        "baton_handoff_respond",
        {"session": ana_session, "handoff": handoff, "action": "accept"},
        client_name=CLAUDE_AI,
    )

    assert refused.is_error
    assert (problem(refused)["slug"], problem(refused)["detail"]) == ("not-found", "No such session."), (
        "Ana's session answers exactly like an unknown one"
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        accepted = await connection.fetchval(
            "SELECT count(*) FROM journal_entries WHERE org_id = $1 AND type = 'handoff.accepted'", organization.id
        )
        in_her_session = await connection.fetchval(
            "SELECT count(*) FROM journal_entries WHERE org_id = $1 AND session_id = $2 AND member_id = $3",
            organization.id,
            decode(ana_session, "ses"),
            ben_member.member_id,
        )
        holder = await connection.fetchrow(
            "SELECT holder_session_id, state FROM claims WHERE org_id = $1 AND id = $2",
            organization.id,
            decode(claim["id"], "clm"),
        )
    assert (accepted, in_her_session) == (0, 0), "nothing accepted, nothing attributed to Ana's session"
    assert holder is not None
    assert (encode("ses", holder["holder_session_id"]), holder["state"]) == (ana_session, "granted")


async def ledger_project(baton: Any, org: Organization) -> None:
    """A second project, Ledger, with its own repository bound to it as a whole."""
    source_id, project_id = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sources (org_id, id, kind, normalized_url, display_url) VALUES ($1, $2, 'git', $3, $3)",
            org.id,
            source_id,
            f"github.com/{org.slug}/ledger",
        )
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Ledger', $4)",
            org.id,
            project_id,
            f"{org.slug}/ledger",
            org.team_id,
        )
        await connection.execute(
            "INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) "
            "VALUES ($1, $2, $3, $4, '', '(,)')",
            org.id,
            uuid.uuid4(),
            project_id,
            source_id,
        )


async def test_an_accept_naming_another_persons_an_ended_or_another_projects_session_changes_nothing(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-192 (R35.12): Ana's handoff carrying ``src/a.py`` is proposed to Ben; Cara's session is live in Payments,
    Ben's S-2 ended and his S-3 is live in Ledger. Ben's claude.ai agent accepts naming Cara's session, then S-2, then
    S-3: each is refused as a session that cannot receive the claims, the handoff stays proposed, and Ana still holds
    ``src/a.py`` with her token."""
    await ledger_project(baton, organization)
    ana = await issue(organization)
    ana_session = await host_session(application, ana, organization, "claude-code")
    cara = await issue(organization, member=await add_member(baton, organization, "Cara"))
    caras = await host_session(application, cara, organization, "codex")
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    ended = await host_session(application, ben, organization, "claude-code")
    principal = await application.bean(Authenticator).authenticate_bearer(ben, "req-end-s2")
    sessions = application.bean(SessionService)
    await application.in_unit(
        organization.id,
        ben_member.member_id,
        lambda: sessions.end(principal, decode(ended, "ses"), reason=EndReason.HOST_END),
    )
    in_ledger = await host_session(application, ben, organization, "codex", repository="ledger")
    chat = await issue(
        organization, kind=TokenKind.CONNECTOR, member=await connector_of(baton, organization, ben_member)
    )
    opened = await call(
        application, chat, "baton_session", {"project": encode("prj", organization.project_id)}, client_name=CLAUDE_AI
    )
    assert not opened.is_error, text_of(opened)
    chat_session = (opened.structured_content or {})["session"]["id"]
    held = await call(application, ana, "baton_claim", {**path_claim(organization, "src/a.py"), "session": ana_session})
    claim = (held.structured_content or {})["claim"]
    handed = await call(
        application,
        ana,
        "baton_handoff",
        {
            "session": ana_session,
            "receiver": {"kind": "member", "member": encode("mbr", ben_member.member_id)},
            "claims": [{"claim": claim["id"], "fencing_token": claim["fencing_token"]}],
            "context": {"current_state": "The refund module is half done.", "next_steps": "Finish its tests."},
        },
    )
    assert not handed.is_error, text_of(handed)
    handoff = (handed.structured_content or {})["id"]

    answers = []
    for named in (caras, ended, in_ledger):
        refused = await call(
            application,
            chat,
            "baton_handoff_respond",
            {"session": chat_session, "handoff": handoff, "action": "accept", "claims_session": named},
            client_name=CLAUDE_AI,
        )
        answers.append((problem(refused)["slug"], problem(refused)["detail"]))

    assert answers == [("session-not-eligible", "That session cannot receive this handoff's claims.")] * 3, (
        "one answer for every reason, so the refusal never tells whether Cara's session exists"
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        state = await connection.fetchval(
            "SELECT state FROM handoffs WHERE org_id = $1 AND id = $2", organization.id, decode(handoff, "hof")
        )
        holder = await connection.fetchrow(
            "SELECT holder_session_id, state, fencing_token FROM claims WHERE org_id = $1 AND id = $2",
            organization.id,
            decode(claim["id"], "clm"),
        )
    assert state == "proposed"
    assert holder is not None
    assert (encode("ses", holder["holder_session_id"]), holder["state"], holder["fencing_token"]) == (
        ana_session,
        "granted",
        claim["fencing_token"],
    )


async def test_a_call_that_leaves_session_out_journals_the_session_it_resolves_to_and_its_agent(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """contracts/mcp.md "Sessions": Ana's device token has one live Codex session in the project, so a claim without
    ``session`` resolves to it, and the journal names that session and its agent ``codex`` for the grant, as it does
    when the call names the session."""
    ana = await issue(organization)
    codex = await host_session(application, ana, organization, "codex")

    held = await call(application, ana, "baton_claim", path_claim(organization, "src/refunds/**"))
    assert not held.is_error, text_of(held)

    async with baton.transaction("baton_app", organization.id) as connection:
        entry = await connection.fetchrow(
            "SELECT e.session_id, a.host_kind AS agent FROM journal_entries e "
            "LEFT JOIN agents a ON a.org_id = e.org_id AND a.id = e.agent_id "
            "WHERE e.org_id = $1 AND e.type = 'claim.granted'",
            organization.id,
        )
    assert entry is not None
    assert (entry["session_id"], entry["agent"]) == (decode(codex, "ses"), "codex"), (
        "the journal names the session the call resolved to and its agent codex"
    )


async def handed_to_ana(
    served: Running,
    org: Organization,
    issued: Callable[..., Any],
    baton: Any,
    resource: dict[str, Any] | None = None,
) -> tuple[str, str, dict[str, Any], str]:
    """Ben's research session holds ``resource`` (by default ``reports/quarterly/**``) and hands it to Ana, whose
    laptop session is live in the project: her laptop session, Ben's session, the claim and the handoff."""
    laptop = await host_session(served, await issued(org), org, "claude-code")
    ben_member = await add_member(baton, org, "Ben")
    ben = await issued(org, member=ben_member)
    ben_session = await host_session(served, ben, org, "claude-code")
    claiming = {"resource": resource, "mode": "exclusive"} if resource else path_claim(org, "reports/quarterly/**")
    held = await call(served, ben, "baton_claim", {**claiming, "session": ben_session})
    assert not held.is_error, text_of(held)
    claim = (held.structured_content or {})["claim"]
    handed = await call(
        served,
        ben,
        "baton_handoff",
        {
            "session": ben_session,
            "receiver": {"kind": "member", "member": encode("mbr", org.member_id)},
            "claims": [{"claim": claim["id"], "fencing_token": claim["fencing_token"]}],
            "context": {"current_state": "The survey answers are coded.", "next_steps": "Write the summary."},
        },
    )
    assert not handed.is_error, text_of(handed)
    return laptop, ben_session, claim, (handed.structured_content or {})["id"]


async def handoff_state(baton: Any, org: Organization, handoff: str, claim: str) -> tuple[Any, ...]:
    """The handoff's state, the count of ``handoff.accepted`` entries, and the claim's holder session and state."""
    async with baton.transaction("baton_app", org.id) as connection:
        state = await connection.fetchval(
            "SELECT state FROM handoffs WHERE org_id = $1 AND id = $2", org.id, decode(handoff, "hof")
        )
        accepted = await connection.fetchval(
            "SELECT count(*) FROM journal_entries WHERE org_id = $1 AND type = 'handoff.accepted'", org.id
        )
        holder = await connection.fetchrow(
            "SELECT holder_session_id, state FROM claims WHERE org_id = $1 AND id = $2", org.id, decode(claim, "clm")
        )
    assert holder is not None
    return (state, accepted, encode("ses", holder["holder_session_id"]), holder["state"])


async def test_a_delegated_token_accepting_into_its_members_laptop_session_is_refused_and_the_handoff_stays_offered(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """D617: the delegated token acts for Ana but does not bind to her laptop session, so naming it as the receiving
    session answers like an unknown id; the handoff stays proposed and Ben's session keeps the claim."""
    laptop, ben_session, claim, handoff = await handed_to_ana(application, organization, issue, baton)
    token = await delegated_token(
        application, baton, organization, frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.HANDOFFS})
    )
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {token}"}) as client:
        answer = await client.post(
            f"/v1/handoffs/{handoff}:accept", json={"session": laptop}, headers={"Idempotency-Key": uuid.uuid4().hex}
        )

    assert (answer.status_code, answer.json().get("detail")) == (404, "No such session."), answer.text
    assert await handoff_state(baton, organization, handoff, claim["id"]) == ("proposed", 0, ben_session, "granted")


async def test_the_console_still_accepts_a_handoff_into_its_members_laptop_session(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-147 (in part: preselection and journal attribution): D615: Ana in the console accepts the handoff naming her
    laptop session, which then holds the claim."""
    laptop, _, claim, handoff = await handed_to_ana(application, organization, issue, baton)
    console = Principal(
        org_id=organization.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.HANDOFFS, Scope.INBOX}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=organization.member_id,
        console_session_id=uuid.uuid4(),
        org_role=OrgRole.MEMBER,
    )
    handoffs = application.bean(HandoffService)
    accepted = await application.in_unit(
        organization.id,
        organization.member_id,
        lambda: handoffs.accept(console, decode(handoff, "hof"), decode(laptop, "ses")),
    )

    assert accepted.state is HandoffState.ACCEPTED
    async with baton.transaction("baton_app", organization.id) as connection:
        moved = await connection.fetchrow(
            "SELECT holder_session_id, state FROM claims WHERE org_id = $1 AND holder_session_id = $2 "
            "AND state = 'granted' AND id <> $3",
            organization.id,
            decode(laptop, "ses"),
            decode(claim["id"], "clm"),
        )
    assert moved is not None, "the laptop session holds the claim's successor"


async def test_a_delegated_token_accepts_a_handoff_into_the_session_it_opened(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """D617 refuses only a session the token does not act in: the session its own ``baton_session`` opened binds, so
    naming it accepts the handoff of a named question, and that session, not Ana's laptop session, holds the claim's
    successor. (A git path claim goes only to a coding session, so the question is what a chat session can take.)"""
    question = {"kind": "named", "named": "question:quarterly-churn"}
    laptop, _, claim, handoff = await handed_to_ana(application, organization, issue, baton, question)
    token = await delegated_token(
        application, baton, organization, frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.HANDOFFS})
    )
    opened = await call(application, token, "baton_session", {"project": f"{organization.slug}/repo"})
    assert not opened.is_error, text_of(opened)
    own = (opened.structured_content or {})["session"]["id"]
    assert (opened.structured_content or {})["session"]["project"]["id"] == encode("prj", organization.project_id)
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {token}"}) as client:
        answer = await client.post(
            f"/v1/handoffs/{handoff}:accept", json={"session": own}, headers={"Idempotency-Key": uuid.uuid4().hex}
        )

    assert answer.status_code == 200, answer.text
    async with baton.transaction("baton_app", organization.id) as connection:
        state = await connection.fetchval(
            "SELECT state FROM handoffs WHERE org_id = $1 AND id = $2", organization.id, decode(handoff, "hof")
        )
        holders = await connection.fetch(
            "SELECT holder_session_id FROM claims WHERE org_id = $1 AND state = 'granted' AND id <> $2",
            organization.id,
            decode(claim["id"], "clm"),
        )
    assert state == "accepted"
    assert [encode("ses", row["holder_session_id"]) for row in holders] == [own], f"not the laptop {laptop}"
