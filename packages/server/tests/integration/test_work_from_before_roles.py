"""Work from before the roles (R54.10, R28.11, D793), through the upgrade and the served application on PostgreSQL 17:
a past release, at revision 0027, left the item T-1 assigned to Ben and watched by Ana and Cara, and Lea's run whose
step "api" is assigned to Ben's agent. After ``alembic upgrade head`` the server answers T-1 with Ben responsible,
Ana and Cara informed, nobody consulted and no accountable, and the step with Ben's agent responsible, nobody
consulted or informed, and the run's owner as its accountable.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import (
    BatonDatabase,
    Cluster,
    Organization,
    create_organization,
    drop_database,
    migrate,
)
from packages.server.tests.integration.test_plans_teams_backfill import text_in
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    application,
    issue,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

BEFORE = "0027"
"""The last revision before the roles: 0030 and 0031 add them, 0035 copies the watchers."""


@dataclasses.dataclass(frozen=True)
class Before:
    org: Organization
    ben: Member
    ana: Member
    cara: Member
    item: uuid.UUID
    run: uuid.UUID
    step: uuid.UUID


async def person_then(database: BatonDatabase, org: Organization, display_name: str) -> Member:
    """An active person of the team and their Claude Code agent, with the columns revision 0027 had."""
    member = Member(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', $3, $4)",
            org.id,
            member.member_id,
            display_name,
            f"{member.member_id.hex[:8]}@{org.slug}.test",
        )
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
            org.id,
            org.team_id,
            member.member_id,
        )
        await connection.execute(
            "INSERT INTO agents (org_id, id, member_id, host_kind) VALUES ($1, $2, $3, 'claude-code')",
            org.id,
            member.agent_id,
            member.member_id,
        )
    return member


async def seed(database: BatonDatabase) -> Before:
    """What the past release left: T-1 with its assignee and watchers, and Lea's run with Ben's agent on "api"."""
    org = await create_organization(database)  # its first member is Lea, the run's owner
    ben, ana, cara = [await person_then(database, org, name) for name in ("Ben", "Ana", "Cara")]
    item, session, run, step = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, priority, "
            "assignee_member_id) VALUES ($1, $2, $3, 'task', $4, 'Fee tables', 'ready', 'normal', $5)",
            org.id,
            item,
            human_id(item),
            org.project_id,
            ben.member_id,
        )
        for watcher in (ana, cara):
            await connection.execute(
                "INSERT INTO baton.watchers (org_id, item_id, member_id) VALUES ($1, $2, $3)",
                org.id,
                item,
                watcher.member_id,
            )
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, host_kind, liveness, "
            "trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, 'claude-code', 'heartbeat', 'device_hook', "
            "now() + interval '1 hour')",
            org.id,
            session,
            org.member_id,
            org.agent_id,
            org.device_id,
            org.project_id,
        )
        await connection.execute(
            "INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            org.id,
            run,
            session,
            org.member_id,
            org.project_id,
            await text_in(connection, org, "Ship the fee tables"),
        )
        await connection.execute(
            "INSERT INTO baton.run_steps (org_id, id, run_id, number, name, assignee_member_id, assignee_agent_id) "
            "VALUES ($1, $2, $3, 1, 'api', $4, $5)",
            org.id,
            step,
            run,
            ben.member_id,
            ben.agent_id,
        )
    return Before(org, ben, ana, cara, item, run, step)


@pytest.fixture(scope="module")
def upgraded(
    cluster: Cluster, database_factory: Callable[..., BatonDatabase]
) -> Iterator[tuple[BatonDatabase, Before]]:
    database = database_factory("baton_before_roles", BEFORE)
    before = database.run(seed(database))
    migrate(database)
    yield database, before
    drop_database(cluster, database)


@pytest.fixture(scope="module")
def baton(upgraded: tuple[BatonDatabase, Before]) -> BatonDatabase:
    """The served application's database: this file's, upgraded from the past release (overrides the suite's)."""
    return upgraded[0]


def human_id(item: uuid.UUID) -> str:
    """T-1's id as items had them then: ``T-`` and 12 characters."""
    return f"T-{item.hex[:12]}"


def person(member: Member) -> str:
    return encode("mbr", member.member_id)


async def test_work_from_before_the_roles_keeps_its_assignee_as_responsible_and_its_watchers_as_informed(
    application: Running,  # noqa: F811 - the fixture imported above
    issue: Callable[..., Any],  # noqa: F811
    upgraded: tuple[BatonDatabase, Before],
) -> None:
    """AC-511: the item T-1, created before version 11 with assignee Ben and watchers Ana and Cara, and the step
    "api" of a run assigned to Ben's agent; baton is upgraded. T-1's responsible is Ben, its informed are Ana and
    Cara, and it has no consulted and no accountable; the step's responsible is Ben's agent, with no consulted or
    informed, and its accountable is the run's owner, as R28.11 says of steps of runs from before version 11."""
    database, before = upgraded
    org = before.org
    token = await issue(org)

    async with http(token) as client:
        item = await client.get(f"{application.url}/v1/items/{human_id(before.item)}")
        run = await client.get(f"{application.url}/v1/runs/{encode('run', before.run)}")
    async with database.connect() as connection:
        stored = await connection.fetchrow(
            "SELECT i.accountable_member_id AS item_accountable, s.accountable_member_id AS step_accountable, "
            "(SELECT count(*) FROM baton.run_step_roles r WHERE r.org_id = s.org_id AND r.step_id = s.id) "
            "AS step_roles "
            "FROM baton.work_items i, baton.run_steps s WHERE i.org_id = $1 AND i.id = $2 AND s.org_id = $1 "
            "AND s.id = $3",
            org.id,
            before.item,
            before.step,
        )

    assert item.status_code == 200, item.text
    body = item.json()
    assert (body["assignee"]["kind"], body["assignee"]["member"]["id"]) == ("person", person(before.ben))
    assert sorted((ref["kind"], ref["member"]["id"]) for ref in body["informed"]) == sorted(
        [("person", person(before.ana)), ("person", person(before.cara))]
    )
    assert body["consulted"] == []
    assert body["accountable"] is None
    assert run.status_code == 200, run.text
    (step,) = run.json()["steps"]
    assert step["name"] == "api"
    assert (step["assignee"]["kind"], step["assignee"]["member"]["id"], step["assignee"]["agent"]["id"]) == (
        "agent",
        person(before.ben),
        encode("agt", before.ben.agent_id),
    )
    assert (step["consulted"], step["informed"]) == ([], [])
    assert step["accountable"]["id"] == encode("mbr", org.member_id)
    # the upgrade wrote no accountable and no role of the step: the read gives the run's owner
    assert stored is not None
    assert (stored["item_accountable"], stored["step_accountable"], stored["step_roles"]) == (None, None, 0)
