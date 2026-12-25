"""A project whose visibility is team is invisible to everyone outside its owning team (R2.9, R1.5), in the whole
served application on PostgreSQL: it is not in their project list, and asking who holds a path in it answers as for a
project that does not exist."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def ledger_of_its_team(baton: Any, organization: Organization) -> tuple[uuid.UUID, uuid.UUID]:
    """The Ledger team and its project Ledger, visibility team, bound to a repository of its own."""
    team, project, source = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO teams (org_id, id, name) VALUES ($1, $2, 'Ledger')", organization.id, team
        )
        await connection.execute(
            "INSERT INTO sources (org_id, id, kind, normalized_url, display_url) VALUES ($1, $2, 'git', $3, $3)",
            organization.id,
            source,
            f"github.com/{organization.slug}/ledger",
        )
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id, visibility) "
            "VALUES ($1, $2, $3, 'Ledger', $4, 'team')",
            organization.id,
            project,
            f"{organization.slug}/ledger",
            team,
        )
        await connection.execute(
            "INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) "
            "VALUES ($1, $2, $3, $4, '', '(,)')",
            organization.id,
            uuid.uuid4(),
            project,
            source,
        )
    return team, project


async def test_ben_outside_the_ledger_team_does_not_list_ledger_and_lia_of_the_team_does(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-137: Ledger is owned by the Ledger team with visibility team, and Ben is in no Ledger team and has no
    grant; Ben lists projects and Ledger is not in his list, while Lia of the Ledger team lists it."""
    team, _ = await ledger_of_its_team(baton, organization)
    ben = await add_member(baton, organization, "Ben")
    lia = await add_member(baton, organization, "Lia")
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
            organization.id,
            team,
            lia.member_id,
        )

    async def keys(token: str) -> set[str]:
        async with http(token) as rest:
            listed = await rest.get(f"{application.url}/v1/projects")
        assert listed.status_code == 200, listed.text
        return {project["key"] for project in listed.json()["items"]}

    ben_keys = await keys(await issue(organization, member=ben))
    lia_keys = await keys(await issue(organization, member=lia))

    assert f"{organization.slug}/repo" in ben_keys
    assert f"{organization.slug}/ledger" not in ben_keys
    assert f"{organization.slug}/ledger" in lia_keys


async def test_ben_outside_the_ledger_team_asking_who_holds_a_path_in_ledger_gets_404_as_for_a_missing_project(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-137: Ledger is owned by the Ledger team with visibility team, and Ben is in no Ledger team and has no
    grant; Ben asks who holds src/a.py in Ledger and gets 404 not-found, the very answer for a project that does not
    exist, while Lia of the Ledger team gets the holders."""
    team, project = await ledger_of_its_team(baton, organization)
    ben = await add_member(baton, organization, "Ben")
    lia = await add_member(baton, organization, "Lia")
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
            organization.id,
            team,
            lia.member_id,
        )

    async def who_holds(token: str, project_id: uuid.UUID) -> Any:
        async with http(token) as rest:
            return await rest.post(
                f"{application.url}/v1/checks",
                json={"project": encode("prj", project_id), "branch": "main", "paths": ["src/a.py"]},
            )

    bens_token = await issue(organization, member=ben)
    hidden = await who_holds(bens_token, project)
    missing = await who_holds(bens_token, uuid.uuid4())
    of_the_team = await who_holds(await issue(organization, member=lia), project)

    assert (hidden.status_code, missing.status_code, of_the_team.status_code) == (404, 404, 200), hidden.text
    assert hidden.headers["content-type"].startswith("application/problem+json")
    assert hidden.json()["type"].endswith("/not-found"), hidden.text
    assert {k: v for k, v in hidden.json().items() if k != "instance"} == {
        k: v for k, v in missing.json().items() if k != "instance"
    }
    assert [(found["path"], found["status"]) for found in of_the_team.json()["results"]] == [("src/a.py", "ok")], (
        of_the_team.text
    )
