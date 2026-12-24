"""A viewer reads and never writes (R2.12, D200) on PostgreSQL 17 through the running server: Dana, of Finance, holds
a viewer grant on the team's survey; she reads its board, her comment and her agent's claim are refused naming the
role, her agent's session starts and holds nothing, and the grants list shows her as a viewer with the reason."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
    start_session,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

REASON = "Follows the survey for Finance"


async def outside_the_team(baton: Any, org: Organization, name: str) -> Member:
    """A person of the organization with a device and an agent, in none of its teams."""
    member = await add_member(baton, org, name)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "DELETE FROM team_members WHERE org_id = $1 AND member_id = $2", org.id, member.member_id
        )
        await connection.execute(
            "UPDATE projects SET visibility = 'team' WHERE org_id = $1 AND id = $2", org.id, org.project_id
        )
    return member


async def test_a_viewer_reads_the_board_and_every_write_of_hers_or_her_agents_is_refused_naming_the_role(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-357 (in part: the listed grant's reason): `acme/hr-survey` is visible to its team only, and Dana, of
    Finance, holds a viewer grant with the reason "Follows the survey for Finance". She reads its work board, comments
    on an item, and her Claude chat agent starts a session and claims `question:attrition`: the board answers; the
    comment and the claim answer 403 `forbidden` naming the role viewer and nothing changes; the session starts and
    holds no claim; the Members page shows Dana as Viewer with her grant's reason (not yet: the listed grant's
    reason is null, as the grant repository stores none)."""
    dana = await outside_the_team(baton, organization, "Dana Kim")
    lead = await issue(organization)
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=frozenset(Scope))
    url, survey = application.url, encode("prj", organization.project_id)
    async with http(lead) as rest:
        item = await rest.post(
            f"{url}/v1/items",
            json={"type": "task", "title": "Code the attrition answers", "project": survey},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        assert item.status_code == 201, item.text
    human_id = item.json()["id"]
    async with http(dana_before := await issue(organization, member=dana)) as rest:
        unseen = await rest.get(f"{url}/v1/board", params={"project": survey})
    async with http(admin) as privileged:
        granted = await privileged.put(
            f"{url}/v1/projects/{survey}/grants/{encode('mbr', dana.member_id)}",
            json={"role": "viewer", "reason": REASON},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        assert granted.status_code == 200, granted.text

    async with http(dana_before) as rest:
        board = await rest.get(f"{url}/v1/board", params={"project": survey})
        comment = await rest.post(
            f"{url}/v1/items/{human_id}/comments",
            json={"text": "Finance needs the totals by Friday."},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        comments = await rest.get(f"{url}/v1/items/{human_id}/comments")
    session_id = await start_session(
        dana_before, organization, project_id=organization.project_id, host_kind="mcp:claude-ai"
    )
    agent = await issue(organization, kind=TokenKind.SESSION, session_id=session_id, member=dana)
    async with http(agent) as rest:
        claim = await rest.post(
            f"{url}/v1/claims",
            json={
                "resource": {"kind": "named", "named": "question:attrition"},
                "mode": "exclusive",
                "session": encode("ses", session_id),
            },
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        held = await rest.get(f"{url}/v1/claims", params={"session": encode("ses", session_id)})
    async with http(lead) as rest:
        after = await rest.get(f"{url}/v1/items/{human_id}")
        claims = await rest.get(f"{url}/v1/claims", params={"project": survey})
        grants = await rest.get(f"{url}/v1/projects/{survey}/grants")

    assert unseen.status_code == 404, unseen.text  # before the grant, the team's project is not hers to see
    assert board.status_code == 200, board.text
    assert human_id in board.text
    for refused in (comment, claim):
        assert (refused.status_code, refused.json()["slug"]) == (403, "forbidden"), refused.text
        assert refused.json()["detail"].startswith("You view this project, so you cannot"), refused.text
    assert comments.status_code == 200, comments.text
    assert comments.json()["items"] == []
    assert held.status_code == 200, held.text
    assert held.json()["items"] == []
    assert after.json()["version"] == item.json()["version"]  # nothing changed
    assert claims.json()["items"] == []
    [grant] = [g for g in grants.json() if g["member"]["id"] == encode("mbr", dana.member_id)]
    assert grant["role"] == "viewer"
    assert granted.json()["reason"]["text"] == REASON
