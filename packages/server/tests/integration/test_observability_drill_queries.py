"""The restore drill's queries on PostgreSQL 17: it verifies the state as an organization's active auditor, else its
active admin, and never as another member; an organization with neither answers no member, which stops the drill."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest

from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization
from tools.restore_drill import AUDITORS, PROJECTS


@pytest.fixture(scope="module")
def own_database(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    return database_factory("baton_drill_queries")


async def add_member(database: BatonDatabase, org: Organization, role: str, *, status: str = "active") -> uuid.UUID:
    member_id = uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', $3, $4, 'Someone', $5)",
            org.id,
            member_id,
            status,
            role,
            f"{member_id}@{org.slug}.test",
        )
    return member_id


async def chosen(database: BatonDatabase) -> dict[uuid.UUID, str | None]:
    async with database.connect() as connection:
        rows = await connection.fetch(AUDITORS)
    return {row[0]: row[1] for row in rows}


async def test_the_drill_verifies_as_an_auditor_before_an_admin_and_never_as_another_member(
    own_database: BatonDatabase,
) -> None:
    with_auditor = await create_organization(own_database)  # its first member is an admin
    auditor = await add_member(own_database, with_auditor, "auditor")
    await add_member(own_database, with_auditor, "auditor", status="deactivated")
    admin_only = await create_organization(own_database)
    await add_member(own_database, admin_only, "member")
    members_only = await create_organization(own_database)
    async with own_database.transaction("baton_app", members_only.id) as connection:
        await connection.execute(
            "UPDATE members SET org_role = 'member' WHERE org_id = $1 AND id = $2",
            members_only.id,
            members_only.member_id,
        )

    found = await chosen(own_database)
    assert found[with_auditor.id] == f"{auditor}|auditor"
    assert found[admin_only.id] == f"{admin_only.member_id}|admin"
    assert found[members_only.id] is None


async def test_the_drill_lists_each_organizations_projects(own_database: BatonDatabase) -> None:
    org = await create_organization(own_database)
    async with own_database.connect() as connection:
        rows = await connection.fetch(PROJECTS)
    assert [row["id"] for row in rows if row["org_id"] == org.id] == [org.project_id]
