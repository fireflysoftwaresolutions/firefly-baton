"""Revisions 0038 and 0039 on a database a release before 0025 filled: a claim on a document written then kept the
column's default ``enforced``; the upgrade marks it advisory in place (no new version, no history row) and validates
``claims_enforcement_ck``, while claims of other kinds keep their enforcement.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import BatonDatabase, create_organization, migrate

BEFORE = "0024"
"""The last revision without ``claims.enforcement``."""


async def claim_before(connection: Any, org: Any, session: uuid.UUID, kind: str, scope: str) -> uuid.UUID:
    claim = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, lease_class, holder_session_id, "
        "holder_member_id, mode, state, doc_uri, named_key, created_via, fencing_token, granted_at, hold_until) "
        "VALUES ($1, $2, $3, $4, hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $4, 0), "
        "'session', $5, $6, 'exclusive', 'granted', $7, $8, 'mcp', nextval('baton.fencing_token_seq'), now(), "
        "now() + interval '8 hours')",
        org.id,
        claim,
        kind,
        scope,
        session,
        org.member_id,
        "sharepoint.example/reports/market.docx" if kind == "doc" else None,
        "lock:survey" if kind == "named" else None,
    )
    return claim


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, Any, dict[str, uuid.UUID]]:
    database = database_factory("baton_enforcement", BEFORE)

    async def before() -> tuple[Any, dict[str, uuid.UUID]]:
        org = await create_organization(database)
        session = uuid.uuid4()
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(
                "INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id) "
                "VALUES ($1, $2, $3, 'mcp:claude-desktop', 'heartbeat', 'mcp_connector', now() + interval '10 "
                "minutes', $4)",
                org.id,
                session,
                org.agent_id,
                org.member_id,
            )
            claims = {
                "doc": await claim_before(connection, org, session, "doc", "doc:sharepoint.example/reports"),
                "named": await claim_before(connection, org, session, "named", "named:lock:survey"),
            }
        return org, claims

    org, claims = database.run(before())
    migrate(database)
    return database, org, claims


async def test_a_document_claim_of_an_old_release_becomes_advisory_in_place(upgraded: Any) -> None:
    database, org, claims = upgraded
    async with database.connect() as connection:
        rows = {
            row["id"]: (row["enforcement"], row["version"])
            for row in await connection.fetch(
                "SELECT id, enforcement, version FROM baton.claims WHERE org_id = $1", org.id
            )
        }
        history = await connection.fetchval("SELECT count(*) FROM baton.claims_history WHERE org_id = $1", org.id)
    assert rows == {claims["doc"]: ("advisory", 1), claims["named"]: ("enforced", 1)}
    assert history == 0  # no version began: the claim was advisory in every version it had


async def test_the_enforcement_check_is_valid_after_the_upgrade(upgraded: Any) -> None:
    database, org, claims = upgraded
    async with database.connect() as connection:
        valid = await connection.fetchval(
            "SELECT convalidated FROM pg_constraint WHERE conname = 'claims_enforcement_ck' "
            "AND conrelid = 'baton.claims'::regclass"
        )
    assert valid is True
    with pytest.raises(asyncpg.exceptions.CheckViolationError, match="claims_enforcement_ck"):
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(
                "UPDATE baton.claims SET enforcement = 'enforced' WHERE org_id = $1 AND id = $2", org.id, claims["doc"]
            )
