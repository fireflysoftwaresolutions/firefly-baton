"""A new organization works with no setup, and a project has one owning team (R2.8, R2.11, R8.1).

Omar's organization is made by ``baton-server bootstrap`` (``organizations.small_organization``; the bootstrap names
every scenario organization Acme, under a slug of its own, where the criterion says Initech). Omar signs in to the
console and binds the API project to the default team the organization came with, then tries a web project with no
team and with two.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from e2e.harness.keycloak import ConsoleRealm, Keycloak
from e2e.harness.server import ServerSettings
from e2e.harness.world import Acme
from e2e.scenarios.organizations import SmallOrganization, small_organization


@pytest.fixture
def initech(
    acme: Acme, baton_settings: ServerSettings, keycloak_server: Keycloak, console_realm: ConsoleRealm
) -> Iterator[SmallOrganization]:
    world = small_organization(
        baton_settings, keycloak_server, console_realm.name, {"omar": ("Omar Haddad", "admin")}, first_admin="omar"
    )
    yield world
    for console in world.consoles.values():
        console.client.close()


@pytest.mark.criteria("AC-139")
def test_a_new_organizations_default_team_owns_its_first_project_and_a_project_needs_exactly_one_team(
    initech: SmallOrganization,
) -> None:
    omar = initech.api("omar")
    [team] = omar.call("listTeams").expect(200).json()["items"]
    api = omar.call(
        "createProject", body={"key": "initech/api", "name": "API", "team": team["id"], "visibility": "organization"}
    )
    no_team = omar.call("createProject", body={"key": "initech/web", "name": "Web"})
    two_teams = omar.call("createProject", body={"key": "initech/web", "name": "Web", "team": [team["id"], team["id"]]})

    project = api.expect(201).json()
    assert [(m["member"]["id"], m["role"]) for m in team["members"]] == [(initech.member_ids["omar"], "lead")], team
    assert project["team"]["id"] == team["id"]
    assert project["your_role"] == "maintainer"
    assert [lead["id"] for lead in project["team_leads"]] == [initech.member_ids["omar"]]
    policy = omar.call("getProjectPolicy", path={"projectId": project["id"]}).expect(200).json()
    effective = policy["effective"]
    assert policy["version"] == 1
    assert (
        effective["enforcement"],
        effective["lease_minutes"],
        effective["max_hold_minutes"],
        effective["wait_minutes"],
        effective["lock_hours"],
        effective["handoff_window_hours"],
    ) == ("advise", 10, 480, 30, 8, 16)
    assert (no_team.status, two_teams.status) == (422, 422)
