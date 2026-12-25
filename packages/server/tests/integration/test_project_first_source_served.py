"""A start that names only its project works in the project's oldest live binding, through the running server on
PostgreSQL 17 (D1150).

Ana's project first binds the finance team's document library under ``reports/q4/``, then, later, the refund
totals repository as a whole, whose empty path prefix sorts before the library's. Her reporting program's session
names only the project: it works in the document library, the binding ``listBindings`` lists first, never in the
one a path prefix order would put first.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from baton_protocol.ids import encode
from baton_server.identity.domain.tokens import TokenKind
from baton_server.registry.application.api import RegistryApi
from baton_server.shared.kernel.principal import ALL_SCOPES
from packages.server.tests.integration.conftest import create_organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, issue = served.port, served.application, served.issue

LIBRARY = {
    "url": "https://acme.sharepoint.com/sites/finance/Reports",
    "kind": "documents",
    "path_prefix": "reports/q4/",
}
REPOSITORY = {"url": "https://github.com/acme/refund-totals", "kind": "git", "path_prefix": ""}


class Served:
    """A served answer in the shape the contract check reads."""

    def __init__(self, response: httpx.Response) -> None:
        self.status_code, self.headers, self.body = response.status_code, response.headers, response.content


async def test_a_start_that_names_only_its_project_works_in_its_oldest_binding_not_its_shortest_prefix(
    application: Running, issue: Callable[..., Any], baton: Any
) -> None:
    """D1150: the library bound first under reports/q4/ is the session's source, though the repository bound later
    as a whole has the shorter path prefix."""
    org = await create_organization(baton)
    registry = application.bean(RegistryApi)
    await application.in_unit(org.id, None, lambda: registry.load_built_ins(org.id))
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE members SET org_role = 'admin' WHERE org_id = $1 AND id = $2", org.id, org.member_id
        )
    admin = await issue(org, kind=TokenKind.ADMIN, scopes=ALL_SCOPES)
    project = encode("prj", org.project_id)

    bound = []
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {admin}"}) as client:
        for body in (LIBRARY, REPOSITORY):
            made = await client.post(
                f"/v1/projects/{project}/sources", json=body, headers={"Idempotency-Key": uuid.uuid4().hex}
            )
            bound.append(answer(Served(made), "bindSource", 201))
        listed = answer(Served(await client.get(f"/v1/projects/{project}/sources")), "listBindings", 200)
    library, repository = (binding["source"]["id"] for binding in bound)
    assert [binding["source"]["id"] for binding in listed] == [library, repository]

    device = await issue(org)
    start = {"host_kind": "claude-agent-sdk", "host_session_id": uuid.uuid4().hex, "project": project}
    async with httpx.AsyncClient(base_url=application.url, headers={"Authorization": f"Bearer {device}"}) as client:
        started = answer(
            Served(await client.post("/v1/sessions", json=start, headers={"Idempotency-Key": uuid.uuid4().hex})),
            "startSession",
            201,
        )
        read = answer(Served(await client.get(f"/v1/sessions/{started['session']['id']}")), "getSession", 200)

    assert read["place"]["source"]["id"] == library
