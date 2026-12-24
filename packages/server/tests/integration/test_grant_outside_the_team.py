"""A grant gives a member outside the team a project role (R2.10), through the running server on PostgreSQL 17: Cara
is in no team of Payments, whose visibility is organization; Lea, a maintainer, grants her contributor in the console
with a reason, Cara claims ``src/a.py`` from her agent, and Lea later revokes the grant.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from pyfly.cqrs import CommandBus

from baton_protocol.ids import encode
from baton_server.portfolio.application.commands import PutProjectGrant, RevokeProjectGrant
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_step_approval_follow_up import granted_maintainer, in_console
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
    start_session,
)
from packages.server.tests.mcp.support import connected, http, path_claim

pytestmark = pytest.mark.asyncio(loop_scope="module")

GRANTED = "helps with the refund tests"
REVOKED = "the refund tests are done"


async def claim(url: str, token: str, session: str, org: Organization, path: str) -> Any:
    async with connected(url, token, "2026-07-28") as client:
        return await client.call_tool("baton_claim", {**path_claim(org, path), "session": session})


async def test_a_grant_lets_cara_outside_the_team_claim_and_its_revocation_refuses_her_next_claim(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-138: Lea grants Cara contributor with a reason, Cara's claim on src/a.py is granted, Lea revokes the grant
    with a reason; the journal records both with Lea and the reasons, and Cara's next claim is refused with 403."""
    lea, cara = [await add_member(baton, organization, name) for name in ("Lea", "Cara")]
    await granted_maintainer(baton, organization, lea.member_id)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "DELETE FROM team_members WHERE org_id = $1 AND member_id = $2", organization.id, cara.member_id
        )
        await connection.execute(
            "UPDATE projects SET visibility = 'organization' WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.project_id,
        )
    url, project = application.url, organization.project_id
    caras_token = await issue(organization, member=cara)
    session = encode("ses", await start_session(caras_token, organization))
    commands = application.bean(CommandBus)

    async def as_lea(command: Any) -> None:
        await application.in_unit(organization.id, lea.member_id, lambda: commands.send(command))

    before = await claim(url, caras_token, session, organization, "src/a.py")
    assert (before.structured_content or {})["problem"]["status"] == 403  # outside the team, Cara only reads
    await as_lea(
        PutProjectGrant(in_console(organization, lea.member_id), project, cara.member_id, "contributor", GRANTED)
    )
    granted = await claim(url, caras_token, session, organization, "src/a.py")
    await as_lea(RevokeProjectGrant(in_console(organization, lea.member_id), project, cara.member_id, REVOKED))
    after = await claim(url, caras_token, session, organization, "src/b.py")
    lea_token = await issue(organization, member=lea, scopes=frozenset({Scope.READ, Scope.JOURNAL_READ}))
    async with http(lea_token) as rest:
        answer = await rest.get(
            f"{url}/v1/journal/entries", params={"project": encode("prj", project), "type": "project.", "limit": 100}
        )
    assert answer.status_code == 200, answer.text

    assert not granted.is_error, granted
    assert (granted.structured_content or {})["claim"]["state"] == "granted"
    assert after.is_error
    assert (after.structured_content or {})["problem"]["status"] == 403, after
    grants = [
        entry
        for entry in sorted(answer.json()["items"], key=lambda entry: entry["seq"])  # newest first: in order
        if entry["payload"].get("member") == encode("mbr", cara.member_id)
        or entry["payload"].get("member") == str(cara.member_id)
    ]
    assert [entry["type"] for entry in grants] == ["project.grant_set", "project.grant_removed"], grants
    assert {entry["attribution"]["member"]["id"] for entry in grants} == {encode("mbr", lea.member_id)}
    assert [entry["texts"][0]["text"]["text"] for entry in grants] == [GRANTED, REVOKED], grants
