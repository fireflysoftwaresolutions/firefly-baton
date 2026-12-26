"""A step approval answered from the approver's chat session in another project (R54.12, R37.10, D543, D122): Ana's
coding agent runs the market research playbook in the study's project and closes its first step, which waits for a
maintainer's approval; Ana's claude.ai chat works in Payments, another project of the organization. A session of
another project never runs a step of the run, but an approval is not running one: her approval from that chat counts,
the step closes and the run goes on to its next step.

Both tokens are real, issued by the digest-pinned Keycloak of the OAuth suite through baton's broker
(``tests/oauth/conftest.py``), and the whole server runs on a PostgreSQL 17 database of its own.
"""

from __future__ import annotations

import uuid

import pytest
from pyfly.core import PyFlyApplication

from baton_protocol.ids import decode
from baton_server.registry.application.api import RegistryApi
from e2e.harness.keycloak import Person
from packages.server.tests.integration.conftest import BatonDatabase, Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import MODERN, connected
from packages.server.tests.mcp.test_chat_approval import (
    FRAMED,
    QUESTION,
    approval_request,
    approvals_of,
    body,
    chat_token,
    coding_token,
    in_project_team,
)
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


async def payments(deployment: BatonDatabase, org: Organization) -> str:  # noqa: F811 - the imported fixture's name
    """Payments, a second project of the organization's team, with no run of its own; answers its key."""
    key = f"{org.slug}/payments"
    async with deployment.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Payments', $4)",
            org.id,
            uuid.uuid4(),
            key,
            org.team_id,
        )
    return key


async def test_an_approver_answers_a_step_approval_from_her_chat_session_in_another_project(
    keycloak: RealmUnderTest,  # noqa: F811
    ana_account: Person,  # noqa: F811
    application: str,  # noqa: F811
    organization: Organization,  # noqa: F811
    deployment: BatonDatabase,  # noqa: F811
    pyfly_application: PyFlyApplication,  # noqa: F811
) -> None:
    """AC-440: the step "Frame the question" of the study's run waits for a maintainer's approval, and Ana's chat
    session is active in Payments. She approves the step through baton_step_approve in that session: no 409; the
    ledger records her as the approver, from that chat session; the step closes and the run moves on to "Plan the
    sources", which now starts."""
    registry = pyfly_application.context.get_bean(RegistryApi)
    server = Running(application, pyfly_application)
    await server.in_unit(organization.id, None, lambda: registry.load_built_ins(organization.id))
    await in_project_team(deployment, organization)
    study = f"{organization.slug}/repo"
    elsewhere = await payments(deployment, organization)
    async with connected(
        application, await coding_token(keycloak, ana_account), MODERN, client_name="claude-code"
    ) as code:
        coding = body(await code.call_tool("baton_session", {"project": study}))["session"]["id"]
        run = body(
            await code.call_tool(
                "baton_playbook_start",
                {"session": coding, "name": "market-research", "project": study, "inputs": {"question": QUESTION}},
            )
        )
        frame = next(step for step in run["steps"] if step["definition_key"] == "frame")["id"]
        moves = {"session": coding, "run": run["id"], "step": frame}
        body(await code.call_tool("baton_step", {**moves, "action": "start"}))
        waiting = body(await code.call_tool("baton_step", {**moves, "action": "close", "glyph": "✓", "text": FRAMED}))
    request = await approval_request(deployment, organization, frame)

    async with connected(application, await chat_token(keycloak, ana_account), MODERN, client_name="claude-ai") as chat:
        in_payments = body(await chat.call_tool("baton_session", {"project": elsewhere}))["session"]
        approved = await chat.call_tool(
            "baton_step_approve", {"session": in_payments["id"], "request": request, "approve": True}
        )
        after = body(await chat.call_tool("baton_run", {"run": run["id"]}))

    assert waiting["state"] == "running"
    assert (in_payments["host_kind"], in_payments["project"]["key"]) == ("mcp:claude-ai", elsewhere)
    assert body(approved)["state"] == "answered"
    assert await approvals_of(deployment, organization, frame) == [
        (organization.member_id, decode(in_payments["id"], "ses"), "approved")
    ]
    steps = {step["definition_key"]: step for step in after["steps"]}
    assert (steps["frame"]["state"], steps["frame"]["outcome"]) == ("done", "done")
    assert frame not in after["approvals_missing"]
    async with connected(
        application, await coding_token(keycloak, ana_account), MODERN, client_name="claude-code"
    ) as code:
        nexts = {"session": coding, "run": run["id"], "step": steps["plan-sources"]["id"], "action": "start"}
        following = body(await code.call_tool("baton_step", nexts))
    assert following["state"] == "running"  # the transition "done" opened "Plan the sources"
