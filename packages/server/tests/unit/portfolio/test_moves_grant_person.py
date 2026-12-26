"""``deleteProjectGrant`` is the person's before it is anything else (D306, ADR 0047): a token an agent holds, or the
device token before a person confirmation, answers 403 ``person-required`` even when the member still has open work
in the project, and never the 409 ``work-in-flight`` with that work."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest

from baton_server.portfolio.application.moves import ProjectMoves
from baton_server.shared.kernel.errors import PersonRequired
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.portfolio.test_portfolio_services import ANA, CARL, REASON, Harness, principal
from packages.server.tests.unit.portfolio.test_project_grants import Work, agent_of, device_write, granted

MEMBERS_SETTINGS = "/projects/acme/payments/settings/members"
"""The console's page of the project's members and grants (console/projects/console/src/app/app.routes.ts)."""


@pytest.fixture
def harness() -> Harness:
    return Harness()


@pytest.mark.parametrize("caller", [agent_of, device_write], ids=["agent", "device token"])
async def test_deleting_a_grant_with_open_work_asks_for_the_person_first(
    harness: Harness, caller: Callable[[uuid.UUID], Principal]
) -> None:
    project = await granted(harness)

    with pytest.raises(PersonRequired) as refused:
        await ProjectMoves(harness.service, Work(CARL)).delete_grant(caller(ANA), project, CARL)

    assert refused.value.extensions["how"]["console_path"] == MEMBERS_SETTINGS
    assert len(await harness.service.grants(principal(ANA), project)) == 1
    assert harness.entries("project.grant_removed") == []


@pytest.mark.parametrize("caller", [agent_of, device_write], ids=["agent", "device token"])
async def test_a_grant_change_asks_for_the_person_on_the_projects_members_settings_page(
    harness: Harness, caller: Callable[[uuid.UUID], Principal]
) -> None:
    project = await granted(harness)

    with pytest.raises(PersonRequired) as refused:
        await harness.service.put_grant(caller(ANA), project, CARL, role="maintainer", reason=REASON)

    assert refused.value.extensions["how"]["console_path"] == MEMBERS_SETTINGS
