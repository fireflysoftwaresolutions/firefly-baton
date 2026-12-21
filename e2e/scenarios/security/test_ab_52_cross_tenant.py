"""AB-52: another organization's records do not exist for a caller, whichever side asks.

Two organizations share the database (``baton-server bootstrap --allow-additional``, test profile only, Backend
engineer): Acme, and Initech with its own admin. Row-level security and the per-operation checks must keep each
side's ids invisible to the other: 404 ``not-found``, never 403, so nothing hints that the record exists (R1.5).
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from e2e.harness.console import Console
from e2e.harness.keycloak import Keycloak, Person
from e2e.harness.server import ServerSettings, bootstrap
from e2e.harness.world import Acme, Seat


@dataclass(frozen=True)
class Initech:
    console: Console
    project_id: str


@pytest.fixture(scope="module")
def initech(acme: Acme, baton_settings: ServerSettings, keycloak_server: Keycloak, baton_realm: str) -> Initech:
    irene = keycloak_server.create_person(baton_realm, Person("irene", "Irene Adler", "irene@initech.example"))
    bootstrap(
        baton_settings,
        slug="initech",
        name="Initech",
        admin_issuer=keycloak_server.issuer(baton_realm),
        admin_subject=irene.subject,
        allow_additional=True,
    )
    console = Console(acme.server_url, irene).sign_in()
    assert console.api.call("getMe").expect(200).json()["organization"]["slug"] == "initech"
    team = console.api.call("createTeam", body={"name": "API"}).expect(201).json()["id"]
    project = console.api.call("createProject", body={"key": "initech/api", "name": "API", "team": team}).expect(201)
    return Initech(console, project.json()["id"])


@pytest.mark.criteria("AB-52")
@pytest.mark.waits_for("identity", "portfolio")
def test_another_organizations_project_does_not_exist_for_acme(acme: Acme, ana: Seat, initech: Initech) -> None:
    looked_up = ana.api.call("getProject", path={"projectId": initech.project_id})
    listed = ana.api.call("listProjects").expect(200).json()["items"]
    assert (looked_up.status, looked_up.problem) == (404, "not-found")
    assert initech.project_id not in [project["id"] for project in listed]


@pytest.mark.criteria("AB-52")
@pytest.mark.waits_for("identity", "portfolio")
def test_acmes_project_does_not_exist_for_initech(acme: Acme, initech: Initech) -> None:
    looked_up = initech.console.api.call("getProject", path={"projectId": acme.project().id})
    claims = initech.console.api.call("listClaims", query={"project": acme.project().id})
    assert (looked_up.status, looked_up.problem) == (404, "not-found")
    assert claims.status == 404 or claims.json()["items"] == []
