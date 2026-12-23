"""Revision 0067 on a database at 0066: the replica that takes a data export holds it by a lease on the request
(D661).

1. ``data_requests.lease_end`` is null on the requests that exist: no replica holds them.
2. Only an export is held: ``data_requests_lease_ck`` refuses a lease on an erasure, and is valid after the commit.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable

import asyncpg
import pytest

from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization, migrate

BEFORE = "0066"


@dataclasses.dataclass(frozen=True)
class Upgraded:
    database: BatonDatabase
    org: Organization
    export: uuid.UUID
    erasure: uuid.UUID


async def requests_before(database: BatonDatabase) -> Upgraded:
    """The export of her data that Ana asked for and the erasure of it, as revision 0066 left them."""
    org = await create_organization(database)
    export, erasure = uuid.uuid4(), uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        for request, kind in ((export, "export"), (erasure, "erasure")):
            await connection.execute(
                "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, due_at) "
                "VALUES ($1, $2, $3, $4, $4, now() + interval '30 days')",
                org.id,
                request,
                kind,
                org.member_id,
            )
    return Upgraded(database, org, export, erasure)


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> Upgraded:
    database = database_factory("baton_revision_0067", BEFORE)
    upgraded = database.run(requests_before(database))
    migrate(database, "0067")
    return upgraded


async def test_the_requests_the_previous_version_left_are_held_by_no_replica(upgraded: Upgraded) -> None:
    async with upgraded.database.transaction("baton_readonly", upgraded.org.id, journaled=False) as connection:
        leases = dict(
            await connection.fetch("SELECT id, lease_end FROM baton.data_requests WHERE org_id = $1", upgraded.org.id)
        )

    assert leases == {upgraded.export: None, upgraded.erasure: None}


async def test_an_erasure_takes_no_lease_and_the_check_is_valid(upgraded: Upgraded) -> None:
    async with upgraded.database.transaction("baton_app", upgraded.org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.CheckViolationError, match="data_requests_lease_ck"):
            await connection.execute(
                "UPDATE baton.data_requests SET lease_end = now() + interval '11 minutes' "
                "WHERE org_id = $1 AND id = $2",
                upgraded.org.id,
                upgraded.erasure,
            )
    async with upgraded.database.connect() as connection:
        check = await connection.fetchrow(
            "SELECT convalidated, pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid = 'baton.data_requests'::regclass AND conname = 'data_requests_lease_ck'"
        )

    assert check is not None
    assert (check["convalidated"], check["definition"]) == (
        True,
        "CHECK (((lease_end IS NULL) OR (kind = 'export'::text)))",
    )
