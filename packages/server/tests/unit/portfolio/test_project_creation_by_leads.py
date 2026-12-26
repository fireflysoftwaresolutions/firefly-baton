"""Team leads create projects for their teams (AC-319, R58.1): a lead creates a project for a team she leads and
maintains it; a member who does not lead the team, and a lead of another team, are refused naming who may; an admin
creates one for any team."""

# ruff: noqa: F811  (each test takes the imported ``harness`` fixture as its argument)

import uuid

import pytest

from baton_server.portfolio.application.services import ProjectRegistration, ProjectView
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.principal import OrgRole, Principal, ProjectRole
from packages.server.tests.unit.portfolio.test_portfolio_services import (
    ANA,
    BEN,
    PAYMENTS_TEAM,
    ROOT,
    WEB_TEAM,
    Harness,
    harness,  # noqa: F401  (the portfolio fixture)
    principal,
)

WHO_MAY = "An admin or a lead of the owning team registers a project."


async def test_a_lead_creates_a_project_for_her_team_and_only_an_admin_for_a_team_she_does_not_lead(
    harness: Harness,
) -> None:
    """AC-319 (R58.1) and AC-350's server part, the lead maintaining the project she creates: Ana leads Payments and
    not Web and is no admin; Ben is a member of Payments; Root is an admin. Ana creates `acme/market-study-eu` for
    Payments with no source, owned by Payments, with Ana a maintainer; Ben's `acme/fee-notes` for Payments and Ana's
    `acme/web-copy` for Web are refused with 403 naming who may; Root's `acme/web-copy` for Web is created, owned by
    Web."""

    async def create(by: Principal, key: str, team: uuid.UUID) -> ProjectView:
        return await harness.service.register_project(by, ProjectRegistration(key=key, name=key, team_id=team))

    study = await create(principal(ANA), "acme/market-study-eu", PAYMENTS_TEAM)
    refusals: list[tuple[int, str]] = []
    for by, key, team in ((BEN, "acme/fee-notes", PAYMENTS_TEAM), (ANA, "acme/web-copy", WEB_TEAM)):
        with pytest.raises(Forbidden) as refused:
            await create(principal(by), key, team)
        refusals.append((refused.value.status, refused.value.detail))
    web_copy = await create(principal(ROOT, role=OrgRole.ADMIN), "acme/web-copy", WEB_TEAM)

    assert (study.project.team_id, study.role) == (PAYMENTS_TEAM, ProjectRole.MAINTAINER)
    assert (await harness.service.project(principal(ANA), study.project.id)).role is ProjectRole.MAINTAINER
    assert refusals == [(403, WHO_MAY)] * 2
    assert web_copy.project.team_id == WEB_TEAM
    assert [entry.attribution.member_id for entry in harness.entries("project.registered")] == [ANA, ROOT]
