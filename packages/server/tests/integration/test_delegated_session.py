"""An API or SDK client's session at ``/mcp``, through the whole served application on PostgreSQL 17
(contracts/mcp.md "Sessions": ``baton_session`` for API and SDK clients). A service account's delegated token acting
for Ana has no device, so the session it opens has none either and no session token: the token still acts in that
session, named or left out, and the journal names that session and its agent for what it does. Ana's laptop session,
live in the same project, is never the token's: naming it answers like an unknown id, and nothing is journaled.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from baton_protocol.ids import decode, encode
from baton_sdk.integrations.claude_agent_sdk import BatonClaudeHooks
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.application.ports import TokenStore
from baton_server.identity.domain.tokens import TokenKind, generate_token, new_token
from baton_server.knowledge.application.lessons import LessonService, LessonText
from baton_server.knowledge.domain.lessons import LessonAnchors
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import MODERN, connected, path_claim, problem, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def delegated_token(
    served: Running,
    baton: Any,
    org: Organization,
    scopes: frozenset[Scope] = frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK}),
) -> str:
    """A delegated token of the service account "Reporting" acting for the organization's member, Ana, in its
    project with ``scopes``, with API and SDK tokens switched on."""
    account, delegation = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE organizations SET surface_api_tokens = true WHERE id = $1", org.id)
        await connection.execute(
            "INSERT INTO service_accounts (org_id, id, name, created_by) VALUES ($1, $2, 'Reporting', $3)",
            org.id,
            account,
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO delegations (org_id, id, member_id, service_account_id, scopes, project_ids, expires_at) "
            "VALUES ($1, $2, $3, $4, $5::text[], ARRAY[$6::uuid], now() + interval '1 hour')",
            org.id,
            delegation,
            org.member_id,
            account,
            sorted(scope.value for scope in scopes),
            org.project_id,
        )
    secret = generate_token(TokenKind.DELEGATED)
    store, clock = served.bean(TokenStore), served.bean(DatabaseClock)

    async def add() -> None:
        token = new_token(
            org_id=org.id,
            token_id=uuid7(),
            secret=secret,
            scopes=scopes,
            now=await clock.now(),
            subject_member_id=org.member_id,
            actor_service_account_id=account,
            delegation_id=delegation,
            project_ids=frozenset({org.project_id}),
        )
        await store.add(token)

    await served.in_unit(org.id, None, add)
    return secret.plaintext


async def laptop_session(served: Running, token: str, org: Organization) -> uuid.UUID:
    """Ana's Claude Code session on her laptop in the project's repository, as ``session.start`` starts one."""
    principal = await served.bean(Authenticator).authenticate_bearer(token, "req-delegated-session")
    request = SessionStartRequest(
        host_kind="claude-code", host_session_id=uuid.uuid4().hex, branch="main", remote=f"github.com/{org.slug}/repo"
    )
    sessions = served.bean(SessionService)
    begun = await served.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return begun.session.id


async def grants(baton: Any, org: Organization) -> list[tuple[uuid.UUID | None, str | None]]:
    """Each ``claim.granted`` entry's session and the host kind of its agent."""
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT e.session_id, a.host_kind AS agent FROM journal_entries e "
            "LEFT JOIN agents a ON a.org_id = e.org_id AND a.id = e.agent_id "
            "WHERE e.org_id = $1 AND e.type = 'claim.granted' ORDER BY e.recorded_at, e.seq",
            org.id,
        )
    return [(row["session_id"], row["agent"]) for row in rows]


@pytest.mark.parametrize("named", [True, False], ids=["named", "left-out"])
async def test_a_delegated_token_claims_in_the_session_it_opened_and_the_journal_names_that_session(
    named: bool,
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    await laptop_session(application, await issue(organization), organization)
    token = await delegated_token(application, baton, organization)
    async with connected(application.url, token, MODERN) as client:
        opened = await client.call_tool("baton_session", {})
        assert not opened.is_error, text_of(opened)
        session = (opened.structured_content or {})["session"]
        arguments = path_claim(organization, "reports/quarterly/**")
        claimed = await client.call_tool("baton_claim", {**arguments, "session": session["id"]} if named else arguments)

    assert not claimed.is_error, text_of(claimed)
    assert await grants(baton, organization) == [(decode(session["id"], "ses"), session["host_kind"])], (
        "the journal names the delegated token's own session and its agent, never the laptop's"
    )


async def test_a_delegated_token_naming_its_members_laptop_session_is_refused_and_nothing_is_journaled(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    laptop = await laptop_session(application, await issue(organization), organization)
    token = await delegated_token(application, baton, organization)
    async with connected(application.url, token, MODERN) as client:
        claimed = await client.call_tool(
            "baton_claim", {**path_claim(organization, "reports/quarterly/**"), "session": encode("ses", laptop)}
        )

    assert problem(claimed)["slug"] == "not-found"
    assert await grants(baton, organization) == []


async def laptop_state(baton: Any, org: Organization, laptop: uuid.UUID) -> tuple[Any, ...]:
    """The laptop session's state, lease and heartbeat, and the types journaled in its name."""
    async with baton.transaction("baton_app", org.id) as connection:
        row = await connection.fetchrow(
            "SELECT state, lease_end, last_heartbeat_at FROM sessions WHERE org_id = $1 AND id = $2", org.id, laptop
        )
        entries = await connection.fetch(
            "SELECT type FROM journal_entries WHERE org_id = $1 AND session_id = $2 ORDER BY recorded_at, seq",
            org.id,
            laptop,
        )
    assert row is not None
    return (row["state"], row["lease_end"], row["last_heartbeat_at"], [entry["type"] for entry in entries])


async def test_a_delegated_token_cannot_resume_its_members_idle_laptop_session(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """``baton_session``'s ``resume`` names a session the dispatcher does not bind: the laptop's is not the token's,
    so the resume answers like an unknown id, the session stays idle with its lease, and nothing is journaled."""
    laptop = await laptop_session(application, await issue(organization), organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE sessions SET state = 'idle' WHERE org_id = $1 AND id = $2", organization.id, laptop
        )
    before = await laptop_state(baton, organization, laptop)
    token = await delegated_token(application, baton, organization)
    async with connected(application.url, token, MODERN) as client:
        resumed = await client.call_tool("baton_session", {"resume": encode("ses", laptop)})

    assert problem(resumed)["slug"] == "not-found"
    assert await laptop_state(baton, organization, laptop) == before


async def test_rest_session_writes_refuse_a_delegated_token_naming_the_laptop_session(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """D613, D617 and D623 on REST: a lane, a heartbeat, a status block, the end of Ana's laptop session and its
    forced stop with an admin's reason (Ana is an admin, and the token takes her role), each naming it, answer 404,
    and the laptop session stays live with its lease, heartbeat and journal as they were."""
    laptop = await laptop_session(application, await issue(organization), organization)
    before = await laptop_state(baton, organization, laptop)
    token = await delegated_token(application, baton, organization)
    handle = encode("ses", laptop)
    answers: dict[str, int] = {}
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {token}"}) as client:
        for name, path, body in [
            ("lanes", f"/v1/sessions/{handle}/lanes", {"label": "reviewer"}),
            ("heartbeat", f"/v1/sessions/{handle}/heartbeat", {"activity": True}),
            ("status", f"/v1/sessions/{handle}/status", {"text": "posted by a delegated token"}),
            ("end", f"/v1/sessions/{handle}:end", {"reason": "cli"}),
            (
                "admin-end",
                f"/v1/sessions/{handle}:end",
                {"reason": "admin", "admin_reason": "the reporting job cleans up sessions"},
            ),
        ]:
            answer = await client.post(path, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
            answers[name] = answer.status_code

    assert answers == {"lanes": 404, "heartbeat": 404, "status": 404, "end": 404, "admin-end": 404}
    assert await laptop_state(baton, organization, laptop) == before


async def test_rest_claims_and_checks_refuse_a_delegated_token_naming_the_laptop_session(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """D677 on REST: the token is bound to no session, so it may name one, but only one its own service account
    opened. A claim request and a check with ``auto_claim`` naming Ana's laptop session answer 404, nothing is
    granted, and the laptop keeps its lease, heartbeat and journal."""
    laptop = await laptop_session(application, await issue(organization), organization)
    before = await laptop_state(baton, organization, laptop)
    token = await delegated_token(application, baton, organization)
    handle = encode("ses", laptop)
    claim = {**path_claim(organization, "reports/quarterly/**"), "session": handle}
    check = {
        "source": encode("src", organization.source_id),
        "paths": ["reports/quarterly/q4.md"],
        "session": handle,
        "auto_claim": True,
    }
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {token}"}) as client:
        claimed = await client.post("/v1/claims", json=claim, headers={"Idempotency-Key": uuid.uuid4().hex})
        checked = await client.post("/v1/checks", json=check, headers={"Idempotency-Key": uuid.uuid4().hex})

    assert claimed.status_code == 404, claimed.text
    assert checked.status_code == 404, checked.text
    assert (claimed.json()["slug"], checked.json()["slug"]) == ("not-found", "not-found")
    assert await grants(baton, organization) == []
    assert await laptop_state(baton, organization, laptop) == before


async def test_rest_claims_name_the_session_the_delegated_tokens_own_account_opened(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """D677 narrows the naming to the token's own account: over REST the token is bound to no session, and naming the
    session its ``baton_session`` opened claims there, read from that session's ``service_account_id``."""
    token = await delegated_token(application, baton, organization)
    async with connected(application.url, token, MODERN) as client:
        opened = await client.call_tool("baton_session", {})
    assert not opened.is_error, text_of(opened)
    own = (opened.structured_content or {})["session"]
    claim = {**path_claim(organization, "reports/quarterly/**"), "session": own["id"]}
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {token}"}) as client:
        claimed = await client.post("/v1/claims", json=claim, headers={"Idempotency-Key": uuid.uuid4().hex})

    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["outcome"] == "granted"
    assert [session for session, _ in await grants(baton, organization)] == [decode(own["id"], "ses")]


async def test_a_claim_of_a_service_account_acting_for_ana_is_journaled_as_the_account_for_her(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-318 (in part: the integrating system), R46.6: the server's attribution of an integrating system's write
    names the service account and the member it acts for, which the console and the CLI read as "forge, for Ana Ruiz"
    (``attribution.spec.ts``, ``packages/cli/tests/test_attribution_names.py``)."""
    token = await delegated_token(application, baton, organization)
    async with connected(application.url, token, MODERN) as client:
        opened = await client.call_tool("baton_session", {})
        claimed = await client.call_tool(
            "baton_claim",
            {**path_claim(organization, "reports/q4/**"), "session": opened.structured_content["session"]["id"]},
        )
    assert not claimed.is_error, text_of(claimed)
    reader = await issue(organization, scopes=frozenset({Scope.READ, Scope.JOURNAL_READ}))
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {reader}"}) as client:
        page = await client.get("/v1/journal/entries", params={"limit": 200})
    assert page.status_code == 200, page.text
    (granted,) = [entry for entry in page.json()["items"] if entry["type"] == "claim.granted"]
    attribution = granted["attribution"]
    assert (attribution["service_account"]["name"], attribution["trust"]) == ("Reporting", "service")
    assert attribution["on_behalf_of"]["id"] == attribution["member"]["id"] == encode("mbr", organization.member_id)
    assert attribution["on_behalf_of"]["display_name"] == "Ana"


async def recalled_entries(baton: Any, org: Organization) -> list[tuple[str, str]]:
    """The session and the surface each ``lesson.recalled`` entry names."""
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT payload->>'session' AS session, payload->>'surface' AS surface FROM journal_entries "
            "WHERE org_id = $1 AND type = 'lesson.recalled' ORDER BY recorded_at, seq",
            org.id,
        )
    return [(row["session"], row["surface"]) for row in rows]


async def test_a_delegated_token_cannot_recall_lessons_for_its_members_laptop_session(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """D613 on ``POST /v1/lessons:recall``: a recall with a session marks the lessons shown to that session for an
    hour and journals ``lesson.recalled`` in its name, so it acts in the session, as ``baton_lessons_recall`` does at
    ``/mcp``. The delegated token naming Ana's laptop session answers 404 and marks nothing: the laptop's own recall
    still shows the lesson, and the journal names only the laptop's recall."""
    device = await issue(organization)
    laptop = await laptop_session(application, device, organization)
    ana = Principal(
        org_id=organization.id,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=organization.member_id,
        org_role=OrgRole.ADMIN,
        console_session_id=uuid.uuid4(),
    )
    lessons = application.bean(LessonService)
    lesson = await application.in_unit(
        organization.id,
        organization.member_id,
        lambda: lessons.create_lesson(
            ana,
            scope_kind="project",
            project_id=organization.project_id,
            initiative_id=None,
            title="Check the sample's date range",
            kind="mistake",
            severity="medium",
            texts=LessonText(prevention="Check the sample's date range before you chart it."),
            anchors=LessonAnchors.of(activities=["data analysis"]),
        ),
    )
    ask = {"session": encode("ses", laptop), "kind_of_work": "data analysis"}
    token = await delegated_token(application, baton, organization)
    async with httpx.AsyncClient(base_url=application.url) as client:
        refused = await client.post("/v1/lessons:recall", json=ask, headers={"Authorization": f"Bearer {token}"})
        own = await client.post("/v1/lessons:recall", json=ask, headers={"Authorization": f"Bearer {device}"})

    assert (refused.status_code, refused.json().get("slug")) == (404, "not-found")
    assert own.status_code == 200, own.text
    assert [entry["lesson"] for entry in own.json()["lessons"]] == [lesson.human_id]
    assert await recalled_entries(baton, organization) == [(str(laptop), "rest")]


async def test_a_delegated_token_whose_delegation_names_one_project_opens_its_session_there(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """A delegation limited to one project needs no project argument: baton_session opens the session in that
    project, in the project's first bound source."""
    token = await delegated_token(application, baton, organization)
    async with connected(application.url, token, MODERN) as client:
        opened = await client.call_tool("baton_session", {})
    assert not opened.is_error, text_of(opened)
    session = (opened.structured_content or {})["session"]
    assert session["project"]["id"] == encode("prj", organization.project_id)
    assert session["place"]["source"]["id"] == encode("src", organization.source_id)


async def edit_hook(hooks: BatonClaudeHooks, root: Any, document: str) -> dict[str, Any]:
    """The Claude Agent SDK's ``PreToolUse`` callback for an Edit of ``document`` under ``root``."""
    data = {
        "session_id": "eb6a40b4-c653-47cf-8c41-c0d38782d622",
        "transcript_path": "/home/reporting/.claude/projects/reports/eb6a40b4.jsonl",
        "cwd": str(root),
        "hook_event_name": "PreToolUse",
        "permission_mode": "default",
        "tool_name": "Edit",
        "tool_use_id": f"toolu_{uuid.uuid4().hex}",
        "tool_input": {"file_path": str(root / document), "old_string": "# Draft", "new_string": "# Final"},
    }
    return await hooks.callbacks()["PreToolUse"](data, data["tool_use_id"], {"signal": None})


async def claims_of(baton: Any, org: Organization, session_id: str) -> tuple[Any, list[tuple[Any, ...]]]:
    """How a session ended, and each claim journaled as granted in its name: its mode and patterns, then the state
    and end reason the claim has now."""
    session = decode(session_id, "ses")
    async with baton.transaction("baton_app", org.id) as connection:
        ended = await connection.fetchval(
            "SELECT end_reason FROM sessions WHERE org_id = $1 AND id = $2", org.id, session
        )
        rows = await connection.fetch(
            "SELECT e.payload->>'mode' AS mode, e.payload->'patterns' AS patterns, c.state, c.ended_reason "
            "FROM journal_entries e JOIN claims c ON c.org_id = e.org_id AND c.holder_session_id = e.session_id "
            "AND c.fencing_token = (e.payload->>'fencing_token')::bigint "
            "WHERE e.org_id = $1 AND e.session_id = $2 AND e.type = 'claim.granted' ORDER BY e.recorded_at, e.seq",
            org.id,
            session,
        )
    return ended, [(row["mode"], json.loads(row["patterns"]), row["state"], row["ended_reason"]) for row in rows]


async def test_a_program_with_a_delegated_token_has_its_claude_agent_sdk_edits_checked_in_its_session(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
    tmp_path: Any,
) -> None:
    """R17.10: a program authenticates with its delegated token, whose start issues no session token, and runs the
    Claude Agent SDK hooks through the session it opened. In this advising project its edit inside Ben's claim is
    warned about with Ben's claim and takes an intent claim, its edit of a free report is granted, and its end
    releases both: every event and the end act with the start token, so none is refused as unauthorized and let
    through unchecked."""
    ben = await add_member(baton, organization, "Ben")
    bens = await issue(organization, member=ben)
    ben_session = await laptop_session(application, bens, organization)
    held = {**path_claim(organization, "reports/quarterly/**"), "session": encode("ses", ben_session)}
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {bens}"}) as client:
        claimed = await client.post("/v1/claims", json=held, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert claimed.status_code == 200, claimed.text
    for document in ("reports/quarterly/q4.md", "reports/annual/summary.md"):
        (tmp_path / document).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / document).write_text("# Draft\n", encoding="utf-8")
    token = await delegated_token(application, baton, organization)

    hooks = BatonClaudeHooks(
        application.url,
        token,
        root=tmp_path,
        project=encode("prj", organization.project_id),
        place={"source": encode("src", organization.source_id), "part": {"kind": "folder", "label": "reports"}},
        agent_label="reporting",
    )
    async with hooks:
        inside = await edit_hook(hooks, tmp_path, "reports/quarterly/q4.md")
        await edit_hook(hooks, tmp_path, "reports/annual/summary.md")
    assert hooks.session.session_id is not None

    warning = inside["hookSpecificOutput"]
    assert warning["permissionDecision"] == "allow"
    assert "Ben" in warning["permissionDecisionReason"], warning
    assert await claims_of(baton, organization, hooks.session.session_id) == (
        "host_end",
        [
            ("intent", ["reports/quarterly/q4.md"], "released", "session_end"),
            ("exclusive", ["reports/annual/summary.md"], "released", "session_end"),
        ],
    )


async def test_an_sdk_session_that_names_only_its_project_works_in_the_projects_source_and_its_edits_are_checked(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
    tmp_path: Any,
) -> None:
    """A program's Claude Agent SDK session names its project and no place: startSession gives it the project's
    first bound source as baton_session does, so its edit inside Ben's claim there is warned about with Ben's claim
    instead of allowed with no word."""
    ben = await add_member(baton, organization, "Ben")
    bens = await issue(organization, member=ben)
    ben_session = await laptop_session(application, bens, organization)
    held = {**path_claim(organization, "reports/quarterly/**"), "session": encode("ses", ben_session)}
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {bens}"}) as client:
        claimed = await client.post("/v1/claims", json=held, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert claimed.status_code == 200, claimed.text
    (tmp_path / "reports/quarterly").mkdir(parents=True)
    (tmp_path / "reports/quarterly/q4.md").write_text("# Draft\n", encoding="utf-8")

    hooks = BatonClaudeHooks(
        application.url, await issue(organization), root=tmp_path, project=encode("prj", organization.project_id)
    )
    async with hooks:
        inside = await edit_hook(hooks, tmp_path, "reports/quarterly/q4.md")
        session_id = hooks.session.session_id
        assert session_id is not None
        async with httpx.AsyncClient(base_url=application.url) as client:
            read = await client.get(f"/v1/sessions/{session_id}", headers={"Authorization": f"Bearer {bens}"})

    warning = inside.get("hookSpecificOutput", {})
    assert warning.get("permissionDecision") == "allow", inside
    assert "Ben" in warning.get("permissionDecisionReason", ""), inside
    assert read.status_code == 200, read.text
    assert (read.json()["place"] or {}).get("source", {}).get("id") == encode("src", organization.source_id)
