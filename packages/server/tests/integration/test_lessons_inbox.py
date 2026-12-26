"""The Inbox's lessons ask (D493, console.md D69) through the whole server on PostgreSQL 17: agents record lessons in
a project, and each contributor and maintainer of the project reads one item over REST, **Confirm N agent lessons
for <project>**, dated when the earliest still-waiting lesson began to wait, with ``open`` as its only action. It
follows confirmations and the retirement of the last lesson, reaches a viewer raised to contributor and a team viewer
raised to member, and a replayed change keeps one item per member. Viewers, auditors and an admin outside the
project's team are not asked.

The refresh runs among the last statements of the unit that changed a lesson or a role, so the items commit with
their cause.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.identity.application.people import MemberService
from baton_server.identity.application.teams import TeamService
from baton_server.identity.domain.teams import TeamRole
from baton_server.knowledge.application.asks import LessonAsks
from baton_server.knowledge.application.lessons import LessonService, LessonText
from baton_server.knowledge.domain.lessons import Lesson, LessonAnchors
from baton_server.portfolio.application.services import PortfolioService
from baton_server.portfolio.domain.events import ProjectAccessChanged
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

GRANT_WHY = "Joins the survey analysis for the winter wave"


def person(org: Organization, member_id: uuid.UUID, role: OrgRole = OrgRole.MEMBER) -> Principal:
    """A person signed in to the console."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member_id,
        org_role=role,
        console_session_id=uuid.uuid4(),
    )


def agent(org: Organization, member: Member) -> Principal:
    """The member's agent, on their device: what it records waits for a person (D47)."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.MCP_DEVICE,
        surface=Surface.LOCAL,
        member_id=member.member_id,
        agent_id=member.agent_id,
        device_id=member.device_id,
        org_role=OrgRole.MEMBER,
    )


class Project:
    """The organization's project and the server's beans the scenario drives."""

    def __init__(self, baton: Any, application: Running, org: Organization) -> None:  # noqa: F811
        self.baton, self.application, self.org = baton, application, org
        self.ref = f"lessons:{encode('prj', org.project_id)}"

    async def member(self, name: str, *, team_role: str | None = "member", org_role: str = "member") -> Member:
        added = await add_member(self.baton, self.org, name)
        async with self.baton.transaction("baton_app", self.org.id) as connection:
            if team_role is None:
                await connection.execute(
                    "DELETE FROM team_members WHERE org_id = $1 AND member_id = $2", self.org.id, added.member_id
                )
            else:
                await connection.execute(
                    "UPDATE team_members SET role = $3 WHERE org_id = $1 AND member_id = $2",
                    self.org.id,
                    added.member_id,
                    team_role,
                )
            await connection.execute(
                "UPDATE members SET org_role = $3 WHERE org_id = $1 AND id = $2", self.org.id, added.member_id, org_role
            )
        return added

    async def unit(self, work: Callable[[], Any]) -> Any:
        return await self.application.in_unit(self.org.id, self.org.member_id, work)

    async def lesson(self, by: Member, title: str) -> Lesson:
        lessons = self.application.bean(LessonService)
        return await self.unit(
            lambda: lessons.create_lesson(
                agent(self.org, by),
                scope_kind="project",
                project_id=self.org.project_id,
                initiative_id=None,
                title=title,
                kind="mistake",
                severity="medium",
                texts=LessonText(prevention="Check the sample's date range before you chart it."),
                anchors=LessonAnchors.of(activities=["data analysis"]),
            )
        )

    async def grant(self, member: Member, role: str) -> None:
        portfolio = self.application.bean(PortfolioService)
        await self.unit(
            lambda: portfolio.put_grant(
                person(self.org, self.org.member_id, OrgRole.ADMIN),
                self.org.project_id,
                member.member_id,
                role=role,
                reason=GRANT_WHY,
            )
        )

    async def asked(self, token: str) -> list[tuple[str, str, list[str]]]:
        """The reader's open lessons asks, as ``(summary, created_at, actions)``."""
        async with http(token) as client:
            inbox = await client.get(f"{self.application.url}/v1/inbox", params={"done": "false"})
        assert inbox.status_code == 200, inbox.text
        found = [item for item in inbox.json()["items"] if item["ref"] == self.ref]
        for item in found:
            assert (item["kind"], item["project"]["id"]) == ("notice", encode("prj", self.org.project_id))
        return [(item["summary"], item["created_at"], item["actions"]) for item in found]

    async def open_items(self) -> dict[uuid.UUID, int]:
        async with self.baton.transaction("baton_app", self.org.id, journaled=False) as connection:
            rows = await connection.fetch(
                "SELECT member_id, count(*) AS open FROM inbox_items "
                "WHERE org_id = $1 AND ref_type = 'lessons' AND ref_id = $2 AND done_at IS NULL GROUP BY member_id",
                self.org.id,
                self.ref,
            )
        return {row["member_id"]: row["open"] for row in rows}


async def test_waiting_lessons_ask_the_maintainer_and_the_contributor_until_the_last_one_is_retired(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    project = Project(baton, application, organization)
    mia = await project.member("Mia", team_role="lead")
    ben = await project.member("Ben")
    vic = await project.member("Vic", team_role="viewer")
    aud = await project.member("Aud", org_role="auditor")
    tokens = {who: await issue(organization, member=who) for who in (mia, ben, vic, aud)}
    first = await project.lesson(ben, "Chart only the sampled weeks")
    second = await project.lesson(mia, "Name the source of every figure")

    waiting = [("Confirm 2 agent lessons for Repo", format_time(first.created_at), ["open"])]
    assert [await project.asked(tokens[who]) for who in (mia, ben)] == [waiting, waiting]
    assert [await project.asked(tokens[who]) for who in (vic, aud)] == [[], []]  # they may not confirm
    assert await project.asked(await issue(organization)) == []  # the admin is on no team of the project

    async with http(tokens[ben]) as client:
        listed = (await client.get(f"{application.url}/v1/inbox", params={"done": "false"})).json()["items"]
        (item_id,) = [item["id"] for item in listed if item["ref"] == project.ref]
        done = await client.post(
            f"{application.url}/v1/inbox/{item_id}:done", headers={"Idempotency-Key": uuid.uuid4().hex}
        )
    assert done.status_code == 409, done.text  # nobody marks it done: it closes when no lesson waits

    lessons = application.bean(LessonService)
    await project.unit(lambda: lessons.confirm_lesson(person(organization, mia.member_id), first.human_id, based_on=1))
    one = [("Confirm 1 agent lesson for Repo", format_time(second.created_at), ["open"])]
    assert [await project.asked(tokens[who]) for who in (mia, ben)] == [one, one]

    await project.unit(lambda: lessons.retire_lesson(agent(organization, ben), second.human_id, reason="Kept twice"))
    assert [await project.asked(tokens[who]) for who in (mia, ben)] == [[], []]
    assert await project.open_items() == {}


async def test_a_viewer_raised_to_contributor_is_asked_and_a_replayed_change_keeps_one_item_each(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    project = Project(baton, application, organization)
    ben = await project.member("Ben")
    vic = await project.member("Vic", team_role=None)
    await project.grant(vic, "viewer")
    recorded = await project.lesson(ben, "Check the survey weights")
    assert await project.asked(await issue(organization, member=vic)) == []

    await project.grant(vic, "contributor")
    one = [("Confirm 1 agent lesson for Repo", format_time(recorded.created_at), ["open"])]
    assert await project.asked(await issue(organization, member=vic)) == one

    facts, asks = application.bean(FactPublisher), application.bean(LessonAsks)
    changed = ProjectAccessChanged(organization.id, organization.project_id)

    async def replay() -> None:
        await facts.publish(changed)
        await facts.publish(changed)
        await asks.refresh(organization.id, [organization.project_id])

    for _ in range(2):
        await project.unit(replay)
    assert await project.open_items() == {ben.member_id: 1, vic.member_id: 1}
    assert await project.asked(await issue(organization, member=ben)) == one


async def stepped_up_admin(application: Running, org: Organization) -> Principal:  # noqa: F811
    """The organization's admin, signed in to the console under 15 minutes ago (run inside a unit)."""
    now = await application.bean(DatabaseClock).now()
    return dataclasses.replace(person(org, org.member_id, OrgRole.ADMIN), step_up_until=now + dt.timedelta(minutes=10))


async def test_a_person_added_to_the_projects_team_is_asked_as_its_members_are(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    project = Project(baton, application, organization)
    ben = await project.member("Ben")
    zoe = await project.member("Zoe", team_role=None)
    await project.lesson(ben, "Weigh the panel by region")
    bens, zoes = await issue(organization, member=ben), await issue(organization, member=zoe)
    assert await project.asked(zoes) == []

    async def add() -> None:
        admin = await stepped_up_admin(application, organization)
        await application.bean(TeamService).put_member(admin, organization.team_id, zoe.member_id, TeamRole.MEMBER)

    await project.unit(add)
    asked = await project.asked(bens)
    assert asked != []
    assert await project.asked(zoes) == asked


async def test_a_team_viewer_raised_to_member_is_asked_as_its_members_are(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    project = Project(baton, application, organization)
    ben = await project.member("Ben")
    vic = await project.member("Vic", team_role="viewer")
    await project.lesson(ben, "Check the weights after each wave")
    bens, vics = await issue(organization, member=ben), await issue(organization, member=vic)
    assert await project.asked(vics) == []

    async def raise_to_member() -> None:
        admin = await stepped_up_admin(application, organization)
        await application.bean(TeamService).put_member(admin, organization.team_id, vic.member_id, TeamRole.MEMBER)

    await project.unit(raise_to_member)
    asked = await project.asked(bens)
    assert asked != []
    assert await project.asked(vics) == asked


async def test_an_organization_role_change_asks_a_former_auditor_and_stops_asking_a_new_one(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    project = Project(baton, application, organization)
    ben = await project.member("Ben")
    aud = await project.member("Aud", org_role="auditor")
    await project.lesson(ben, "Date every survey export")
    bens, auds = await issue(organization, member=ben), await issue(organization, member=aud)
    people = application.bean(MemberService)

    async def make(role: OrgRole) -> None:
        admin = await stepped_up_admin(application, organization)
        member = await people.get(admin, aud.member_id)
        await people.update(admin, aud.member_id, based_on=member.version, org_role=role)

    assert await project.asked(auds) == []
    await project.unit(lambda: make(OrgRole.MEMBER))
    asked = await project.asked(bens)
    assert asked != []
    assert await project.asked(auds) == asked
    await project.unit(lambda: make(OrgRole.AUDITOR))
    assert await project.asked(auds) == []
