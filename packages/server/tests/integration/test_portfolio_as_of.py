"""Portfolio's reads as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): the projects list
and the resolution of a key, a project's bindings and grants, and the initiatives, each as they were at a journal
position, with the position and its commit time in the headers; a record that did not exist yet answers 404.

The example is a pricing study: after the moment read, a second project for the field survey is registered, the
study's project gets a second source and a contributor, and an initiative joins the two projects.
"""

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
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def outside_member(baton: Any, org: Organization, name: str) -> uuid.UUID:
    """A person of the organization in none of its teams: a grant gives her a role in a project."""
    member = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', $3, $4)",
            org.id,
            member,
            name,
            f"{member.hex[:8]}@{org.slug}.test",
        )
    return member


async def sent(rest: Any, method: str, url: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = await rest.request(method, url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code in (200, 201), (url, answer.status_code, answer.text[:300])
    return dict(answer.json()) if answer.content else {}


async def test_projects_bindings_grants_and_initiatives_read_as_they_were(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    lea = await outside_member(baton, organization, "Lea Park")
    token = await issue(organization)
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=frozenset(Scope))
    url, study = application.url, encode("prj", organization.project_id)
    key = f"{organization.slug}/field-survey"
    async with http(token) as rest:
        moment = (await rest.get(f"{url}/v1/projects")).headers["Baton-Journal-Position"]
        field = await sent(
            rest,
            "POST",
            f"{url}/v1/projects",
            {"key": key, "name": "Field survey", "team": encode("team", organization.team_id)},
        )
        await sent(
            rest,
            "POST",
            f"{url}/v1/projects/{study}/sources",
            {"url": "urn:baton:folder:pricing-interviews", "kind": "folder"},
        )
        async with http(admin) as privileged:  # a grant is the person's change: an admin token makes it
            await sent(
                privileged,
                "PUT",
                f"{url}/v1/projects/{study}/grants/{encode('mbr', lea)}",
                {"role": "contributor", "reason": "Lea runs the interviews."},
            )
        initiative = await sent(
            rest,
            "POST",
            f"{url}/v1/initiatives",
            {
                "slug": f"pricing-{uuid.uuid4().hex[:6]}",
                "name": "Pricing review",
                "projects": [study, field["id"]],
            },
        )
        reads = {
            "projects": (f"{url}/v1/projects", {}),
            "resolve": (f"{url}/v1/projects:resolve", {"key": key}),
            "bindings": (f"{url}/v1/projects/{study}/sources", {}),
            "grants": (f"{url}/v1/projects/{study}/grants", {}),
            "initiatives": (f"{url}/v1/initiatives", {}),
        }
        now = {name: await rest.get(path, params=params) for name, (path, params) in reads.items()}
        then = {
            name: await rest.get(path, params={**params, "as_of": moment}) for name, (path, params) in reads.items()
        }
        not_yet = await rest.get(f"{url}/v1/initiatives/{initiative['id']}", params={"as_of": moment})
    assert {name: answer.status_code for name, answer in then.items()} == dict.fromkeys(reads, 200), then
    assert {name: answer.headers["Baton-Journal-Position"] for name, answer in then.items()} == dict.fromkeys(
        reads, moment
    )
    assert all(answer.headers.get("Baton-As-Of") for answer in then.values())
    keys = {
        name: [p["key"] for p in answer.json()["items"]]
        for name, answer in (("now", now["projects"]), ("then", then["projects"]))
    }
    assert key in keys["now"]
    assert key not in keys["then"]
    assert now["resolve"].json()["project"] is not None
    assert then["resolve"].json()["project"] is None
    assert len(now["bindings"].json()) == len(then["bindings"].json()) + 1
    members = {
        name: [g["member"]["id"] for g in answer.json()]
        for name, answer in (("now", now["grants"]), ("then", then["grants"]))
    }
    assert encode("mbr", lea) in members["now"]
    assert encode("mbr", lea) not in members["then"]
    assert initiative["id"] in [i["id"] for i in now["initiatives"].json()["items"]]
    assert then["initiatives"].json()["items"] == []
    assert not_yet.status_code == 404, not_yet.text
    assert "did_not_exist_as_of" in not_yet.json()
