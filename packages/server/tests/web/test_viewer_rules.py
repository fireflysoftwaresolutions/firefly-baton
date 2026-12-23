"""A viewer only reads (ADR 0048, D200): the project access check answers 403 to a member whose role in the project is
viewer, and to their agents, in every operation that refuses viewers, whatever role its handler asks for; the role is
the highest of team role, grant and visibility, read again on every request, so a demotion counts at once."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid

import pytest

from baton_server.identity.domain.tokens import TokenKind
from baton_server.portfolio.application.access import ProjectAccess
from baton_server.portfolio.domain.access import ProjectGrant
from baton_server.portfolio.domain.projects import Project, Visibility
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, NotFound
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, ProjectRole, Scope, Surface
from baton_server.shared.web.security import marked
from packages.server.tests.unit.portfolio.fakes import FakeDirectory, MemoryGrants, MemoryProjects

ORG = uuid.uuid4()
TEAM = uuid.uuid4()
BEA = uuid.uuid4()
NOW = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)
ITEM_WRITE = ("PATCH", "/v1/items/DOC-ihu5cyodam75")
ITEM_READ = ("GET", "/v1/items/DOC-ihu5cyodam75")


def access_with(visibility: Visibility = Visibility.TEAM) -> tuple[ProjectAccess, MemoryGrants, FakeDirectory, Project]:
    projects, grants, directory = MemoryProjects(), MemoryGrants(), FakeDirectory()
    project = Project(
        id=uuid.uuid4(), org_id=ORG, key="field-survey", name="Field survey", team_id=TEAM, visibility=visibility,
        created_at=NOW,
    )  # fmt: skip
    projects.rows[project.id] = project
    directory.person(BEA, "Bea")
    return ProjectAccess(projects, grants, directory), grants, directory, project


def bea(*, agent: bool = False, org_role: OrgRole = OrgRole.MEMBER) -> Principal:
    person = Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.WORK}),
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=BEA,
        org_role=org_role,
        console_session_id=uuid.uuid4(),
    )
    if agent:
        return dataclasses.replace(
            person, console_session_id=None, token_kind=TokenKind.SESSION.value, agent_id=uuid.uuid4()
        )
    return person


def grant(grants: MemoryGrants, project: Project, role: ProjectRole) -> None:
    grants.rows[(project.id, BEA)] = ProjectGrant(ORG, project.id, BEA, role, uuid.uuid4(), NOW)


@pytest.mark.parametrize("agent", [False, True], ids=["the viewer", "the viewer's agent"])
async def test_an_operation_that_refuses_viewers_refuses_one_whatever_role_its_handler_asks_for(agent: bool) -> None:
    access, grants, _, project = access_with()
    grant(grants, project, ProjectRole.VIEWER)
    writer = marked(bea(agent=agent), *ITEM_WRITE)

    with pytest.raises(Forbidden) as refused:
        await access.require(writer, project.id, ProjectRole.VIEWER)

    assert refused.value.extensions == {"role": "viewer"}
    _, role = await access.require(marked(bea(agent=agent), *ITEM_READ), project.id, ProjectRole.VIEWER)
    assert role is ProjectRole.VIEWER  # a read answers the viewer


async def test_the_highest_of_team_role_grant_and_visibility_counts_and_a_grant_never_lowers_it() -> None:
    access, grants, directory, project = access_with(Visibility.ORGANIZATION)
    writer = marked(bea(), *ITEM_WRITE)
    with pytest.raises(Forbidden):  # everyone views an organization project
        await access.require(writer, project.id, ProjectRole.VIEWER)

    directory.join(BEA, TEAM, "member")
    grant(grants, project, ProjectRole.VIEWER)
    assert (await access.require(writer, project.id, ProjectRole.CONTRIBUTOR))[1] is ProjectRole.CONTRIBUTOR
    grant(grants, project, ProjectRole.MAINTAINER)
    assert (await access.require(writer, project.id, ProjectRole.MAINTAINER))[1] is ProjectRole.MAINTAINER


async def test_a_demotion_to_viewer_counts_on_the_next_request() -> None:
    access, grants, _, project = access_with()
    grant(grants, project, ProjectRole.CONTRIBUTOR)
    writer = marked(bea(agent=True), *ITEM_WRITE)
    assert (await access.require(writer, project.id, ProjectRole.CONTRIBUTOR))[1] is ProjectRole.CONTRIBUTOR

    grant(grants, project, ProjectRole.VIEWER)  # a maintainer lowers Bea while her session runs

    with pytest.raises(Forbidden):
        await access.require(writer, project.id, ProjectRole.VIEWER)


async def test_an_auditor_views_every_project_and_changes_none_and_a_stranger_sees_nothing() -> None:
    access, _, _, project = access_with()
    with pytest.raises(Forbidden):
        await access.require(marked(bea(org_role=OrgRole.AUDITOR), *ITEM_WRITE), project.id, ProjectRole.VIEWER)
    with pytest.raises(NotFound):
        await access.require(marked(bea(), *ITEM_WRITE), project.id, ProjectRole.VIEWER)
