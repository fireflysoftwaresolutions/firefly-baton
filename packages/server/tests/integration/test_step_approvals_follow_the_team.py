# ruff: noqa: F811 - the running server's fixtures, imported by name
"""Who is asked to approve a run step that waits for its approvals follows the project's owning team, on PostgreSQL 17
through the running server: when a change of the team takes a role from the member a request went to, baton withdraws
it (``approver_ineligible``), asks who holds the role now, and tells the run's owner when no member does (R37.13,
D121, OQ-83). A lead made a member in the console, a lead taken out of the team, and a lead a group mapping makes a
member at sign-in all count, as does a new lead the console or a mapping names.

The work is the study's sign-off of ``test_step_approval_follow_up``: Ana starts the run and leads the project's team.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode
from baton_server.identity.adapters.persistence.sign_in import SqlGroupMappings
from baton_server.identity.application.ports import ProjectDirectory, StoredGroupMapping
from baton_server.identity.application.teams import TeamService
from baton_server.identity.domain.teams import TeamRole
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_sign_in_settings import World, now, on_provider, unit
from packages.server.tests.integration.test_sign_in_through_provider import (
    Notices,
    WorkSessions,
    attempt_for,
    claims_for,
    linked,
    sign_in,
    signs,
    work_session,
)
from packages.server.tests.integration.test_step_approval_follow_up import (
    approved,
    asked,
    in_console,
    in_team,
    notices,
    waiting_review,
)
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

NOBODY_AS_LEAD = "No member can approve step 1. Review and sign off as lead now."


async def as_lead(org: Organization) -> Principal:
    """Ana in the console with a sign-in under 15 minutes old, as a lead changes the members of her team."""
    return dataclasses.replace(in_console(org, org.member_id), step_up_until=await now(org) + dt.timedelta(minutes=10))


async def team_role(running: Running, org: Organization, member_id: uuid.UUID, role: TeamRole) -> None:
    """Ana gives ``member_id`` ``role`` in the project's owning team (addTeamMember)."""
    teams, lead = running.bean(TeamService), await as_lead(org)
    await running.in_unit(org.id, org.member_id, lambda: teams.put_member(lead, org.team_id, member_id, role))


async def taken_out(running: Running, org: Organization, member_id: uuid.UUID) -> None:
    """Ana takes ``member_id`` out of the project's owning team, their open work to her (removeTeamMember)."""
    teams, lead = running.bean(TeamService), await as_lead(org)
    await running.in_unit(
        org.id,
        org.member_id,
        lambda: teams.remove_member(lead, org.team_id, member_id, reason="moved to the data team in May"),
    )


async def withdrawn(baton: Any, org: Organization) -> dict[uuid.UUID, str]:
    """The reason of each request baton withdrew, by the request's id, as ``request.withdrawn`` names it."""
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT subject_id, payload->>'reason' AS reason FROM baton.journal_entries "
            "WHERE org_id = $1 AND type = 'request.withdrawn'",
            org.id,
        )
    return {uuid.UUID(row["subject_id"]): row["reason"] for row in rows}


def request_id(request: dict[str, Any]) -> uuid.UUID:
    return decode(request["id"], "req")


async def test_a_lead_made_a_member_is_no_longer_asked_and_the_new_lead_is(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """The review needs a lead's approval; Ana and Carl lead the team and Dan works in it. While the step waits, Ana
    makes Carl a member and Dan a lead: Carl's request is withdrawn as approver_ineligible and Dan is asked."""
    await in_team(baton, organization, organization.member_id, "lead")
    carl, dan = await add_member(baton, organization, "Carl"), await add_member(baton, organization, "Dan")
    await in_team(baton, organization, carl.member_id, "lead")
    carls, dans = await issue(organization, member=carl), await issue(organization, member=dan)
    work = await waiting_review(application, organization, issue, (1, "lead"))
    (carls_request,) = await asked(application, carls, work.step)
    assert await asked(application, dans, work.step) == []

    await team_role(application, organization, carl.member_id, TeamRole.MEMBER)
    await team_role(application, organization, dan.member_id, TeamRole.LEAD)

    assert await asked(application, carls, work.step) == []
    assert (await withdrawn(baton, organization)).get(request_id(carls_request)) == "approver_ineligible"
    assert len(await asked(application, dans, work.step)) == 1


async def test_a_lead_taken_out_of_the_team_is_no_longer_asked_and_the_owner_hears_that_nobody_can_give_lead(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """The review needs the requester's and a lead's approval; Ana and Carl lead the team. Ana's approval meets the
    requester, so Carl alone can still give lead. Ana takes him out of the team: his request is withdrawn as
    approver_ineligible, and she hears that no member can approve as lead now."""
    await in_team(baton, organization, organization.member_id, "lead")
    carl = await add_member(baton, organization, "Carl")
    await in_team(baton, organization, carl.member_id, "lead")
    carls = await issue(organization, member=carl)
    work = await waiting_review(application, organization, issue, (1, "requester"), (1, "lead"))
    await approved(application, organization, organization.member_id, work)
    (carls_request,) = await asked(application, carls, work.step)
    assert await notices(application, work.ana) == []

    await taken_out(application, organization, carl.member_id)

    assert (await withdrawn(baton, organization)).get(request_id(carls_request)) == "approver_ineligible"
    assert await notices(application, work.ana) == [NOBODY_AS_LEAD]


async def mapped(baton: Any, org: Organization, provider_id: uuid.UUID, group: str) -> uuid.UUID:
    """The id of the provider's mapping of ``group``."""
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        return await connection.fetchval(
            "SELECT id FROM baton.identity_group_mappings WHERE org_id = $1 AND provider_id = $2 AND group_value = $3",
            org.id,
            provider_id,
            group,
        )


async def lead_through(baton: Any, org: Organization, member_id: uuid.UUID, mapping_id: uuid.UUID) -> None:
    """``member_id`` leads the project's owning team through the mapping ``mapping_id``."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.team_members SET role = 'lead', source = 'mapping', mapping_id = $4 "
            "WHERE org_id = $1 AND team_id = $2 AND member_id = $3",
            org.id,
            org.team_id,
            member_id,
            mapping_id,
        )


async def in_no_team(baton: Any, org: Organization, member_id: uuid.UUID) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "DELETE FROM baton.team_members WHERE org_id = $1 AND member_id = $2", org.id, member_id
        )


async def test_a_group_mapping_that_makes_a_lead_a_member_moves_the_request_to_the_lead_a_mapping_names(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """The organization's provider maps the group leads to the team's leads and writers to its members. Ana leads the
    team, Carl leads it through leads, and Dan is in no team. While the review waits for a lead's approval, Carl
    signs in with writers only, which makes him a member, and Dan with leads, which makes him a lead: Carl's request
    is withdrawn as approver_ineligible and Dan is asked."""
    world = World()
    _, provider_id = await on_provider(baton, world, organization)
    groups = [
        StoredGroupMapping(uuid.uuid4(), provider_id, group, organization.team_id, role)
        for group, role in (("leads", TeamRole.LEAD), ("writers", TeamRole.MEMBER))
    ]
    await in_unit(
        unit(organization), lambda: SqlGroupMappings().replace(organization.id, provider_id, groups, based_on=1)
    )
    await in_team(baton, organization, organization.member_id, "lead")
    carl, dan = await add_member(baton, organization, "Carl"), await add_member(baton, organization, "Dan")
    await lead_through(baton, organization, carl.member_id, await mapped(baton, organization, provider_id, "leads"))
    await in_no_team(baton, organization, dan.member_id)
    for member_id, subject in ((carl.member_id, "carl-sub"), (dan.member_id, "dan-sub")):
        await linked(baton, organization, provider_id, member_id, subject)
    carls, dans = await issue(organization, member=carl), await issue(organization, member=dan)
    work = await waiting_review(application, organization, issue, (1, "lead"))
    (carls_request,) = await asked(application, carls, work.step)
    sessions = WorkSessions()
    service = signs(
        world,
        Notices(),
        sessions,
        projects=application.bean(ProjectDirectory),
        facts=application.bean(FactPublisher),
    )
    issuer = f"https://login.{organization.slug}.test"

    for subject, sent in (("carl-sub", ["writers"]), ("dan-sub", ["leads"])):
        await work_session(baton, organization, sessions)
        attempt = attempt_for(organization, provider_id, await now(organization))
        claims = await claims_for(organization, attempt, issuer, sub=subject, email=f"{subject}@x.test", groups=sent)
        await sign_in(service, organization, attempt, claims)

    assert await asked(application, carls, work.step) == []
    assert (await withdrawn(baton, organization)).get(request_id(carls_request)) == "approver_ineligible"
    assert len(await asked(application, dans, work.step)) == 1
