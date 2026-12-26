"""A stale distribution through the served application on PostgreSQL 17 (R55.4): the apply of a preview whose inputs
changed since is refused with 412, a fresh preview and each difference read against the preview's journal position,
and nothing is assigned."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import Organization, journal_unit
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

STAFFING = "Interim readout staffing"


def written() -> dict[str, str]:
    return {"Idempotency-Key": uuid.uuid4().hex}


async def test_a_stale_preview_is_refused_naming_the_agents_capacity_change_and_nothing_applies(
    baton: Any,
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    """AC-299: Ana Ruiz works in the project with her Claude Cowork agent at capacity 4. After the preview of P-7 by
    load, she sets her agent's capacity to 1; the apply of that preview answers 412 with a fresh preview that names
    "Ana Ruiz · Claude Cowork agent: capacity 4 → 1", and the item is still nobody's."""
    org = organization
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
            org.id,
            org.team_id,
            org.member_id,
        )
        await connection.execute(
            "UPDATE members SET display_name = 'Ana Ruiz' WHERE org_id = $1 AND id = $2", org.id, org.member_id
        )
        await connection.execute(
            "UPDATE agents SET capacity = 4, label = 'Claude Cowork' WHERE org_id = $1 AND id = $2",
            org.id,
            org.agent_id,
        )
        await journal_unit(connection, org.id)
    url, project = application.url, encode("prj", org.project_id)
    async with http(await issue(org, kind=TokenKind.ADMIN, scopes=frozenset(Scope))) as rest:
        made = await rest.post(
            f"{url}/v1/plans",
            json={"kind": "plan", "title": "Interim readout", "body": "## R1 Sources\nTwo rounds.", "project": project},
            headers=written(),
        )
        assert made.status_code == 201, made.text
        plan = made.json()["id"]
        item = await rest.post(
            f"{url}/v1/items",
            json={"type": "task", "title": "Collect sources", "project": project},
            headers=written(),
        )
        assert item.status_code == 201, item.text
        added = await rest.post(
            f"{url}/v1/plans/{plan}/work", json={"items": [item.json()["id"]], "reason": STAFFING}, headers=written()
        )
        assert added.status_code == 200, added.text
        preview = await rest.get(f"{url}/v1/plans/{plan}/distribution", params={"by": "load"})
        assert preview.status_code == 200, preview.text
        async with baton.transaction("baton_app", org.id) as connection:
            await connection.execute(
                "UPDATE agents SET capacity = 1 WHERE org_id = $1 AND id = $2", org.id, org.agent_id
            )
            await journal_unit(connection, org.id)
        [unit] = preview.json()["units"]
        apply = {
            "basis": preview.json()["basis"],
            "changes": [{"unit": unit["unit"]["unit"], "responsible": {"member": encode("mbr", org.member_id)}}],
            "reason": STAFFING,
        }
        refused = await rest.post(f"{url}/v1/plans/{plan}/distribution", json=apply, headers=written())
        after = await rest.get(f"{url}/v1/items/{item.json()['id']}")
    assert refused.status_code == 412, refused.text
    assert (refused.json()["differences"], refused.json()["preview"]["plan"]) == (
        ["Ana Ruiz · Claude Cowork agent: capacity 4 → 1"],
        plan,
    )
    assert after.json()["assignee"] is None, after.json()["assignee"]
