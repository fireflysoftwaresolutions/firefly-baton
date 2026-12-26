# ruff: noqa: S608
# The SQL takes its lapse expression from the test itself, never from input.
"""Parked claims (ADR 0029) and the schema points of the build review, enforced by the database whatever code
writes the rows: the parked lease class and its checks, the parked handoff link, who closed a work item, the reason
of a changed plan body, the search snippet, one active cloud device per owner and environment, and the parked lapse
in the sweeper's list of due organizations.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import secrets
import uuid
from typing import Any

import asyncpg
import pytest

UNIQUE_VIOLATION = asyncpg.exceptions.UniqueViolationError
CHECK_VIOLATION = asyncpg.exceptions.CheckViolationError
FOREIGN_KEY_VIOLATION = asyncpg.exceptions.ForeignKeyViolationError


async def accepted_handoff(connection: asyncpg.Connection, org: Any, *, parked_until: bool = True) -> uuid.UUID:
    handoff = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, "
        "receiver_member_id, state, context, expires_at, decided_at, decided_by_member_id, claims_parked_until) "
        "VALUES ($1, $2, $3, 'member', $4, 'member', $4, 'accepted', '{}'::jsonb, now() + interval '1 day', now(), "
        "$4, CASE WHEN $5 THEN now() + interval '8 hours' END)",
        org.id,
        handoff,
        org.project_id,
        org.member_id,
        parked_until,
    )
    return handoff


async def insert_parked_claim(
    connection: asyncpg.Connection,
    org: Any,
    handoff: uuid.UUID | None,
    *,
    session: uuid.UUID | None = None,
    lease_end: str = "now() + interval '8 hours'",
) -> uuid.UUID:
    claim = uuid.uuid4()
    scope = f"path:{org.source_id}"
    await connection.execute(
        "INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, "
        "holder_member_id, mode, state, source_id, created_via, fencing_token, granted_at, lease_end, "
        "parked_from_handoff_id) VALUES ($1, $2, 'path', $3, "
        "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $3, 0), $4, 'parked', $5, $6, "
        "'exclusive', 'granted', $7, 'handoff', "
        f"nextval('baton.fencing_token_seq'), now(), {lease_end}, $8)",
        org.id,
        claim,
        scope,
        org.project_id,
        session,
        org.member_id,
        org.source_id,
        handoff,
    )
    return claim


async def coding_session(connection: asyncpg.Connection, org: Any) -> uuid.UUID:
    session = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, "
        "liveness, trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, $7, 'claude-code', 'heartbeat', 'device_hook', "
        "now() + interval '10 minutes')",
        org.id,
        session,
        org.member_id,
        org.agent_id,
        org.device_id,
        org.project_id,
        org.source_id,
    )
    return session


async def test_a_parked_claim_holds_its_member_and_lapse_and_counts_as_live(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        handoff = await accepted_handoff(connection, organization)
        claim = await insert_parked_claim(connection, organization, handoff)
        row = await connection.fetchrow(
            "SELECT lease_class, holder_member_id, parked_from_handoff_id FROM baton.claims WHERE id = $1", claim
        )
        adopted = await connection.fetchval(
            "SELECT count(*) FROM baton.claims WHERE org_id = $1 AND holder_member_id = $2 AND project_id = $3 "
            "AND state = 'granted' AND lease_class = 'parked'",
            organization.id,
            organization.member_id,
            organization.project_id,
        )
    assert (row["lease_class"], row["holder_member_id"], row["parked_from_handoff_id"]) == (
        "parked",
        organization.member_id,
        handoff,
    )
    assert adopted == 1


async def test_a_parked_claim_has_no_session(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        handoff = await accepted_handoff(connection, organization)
        session = await coding_session(connection, organization)
        with pytest.raises(CHECK_VIOLATION, match="claims_parked_holder_ck"):
            await insert_parked_claim(connection, organization, handoff, session=session)


async def test_a_parked_claim_names_the_handoff_that_parked_it(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        with pytest.raises(CHECK_VIOLATION, match="claims_parked_holder_ck"):
            await insert_parked_claim(connection, organization, None)
    async with baton.transaction("baton_app", organization.id) as connection:
        with pytest.raises(FOREIGN_KEY_VIOLATION, match="claims_parked_handoff_fk"):
            await insert_parked_claim(connection, organization, uuid.uuid4())


async def test_a_granted_parked_claim_has_a_lapse(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        handoff = await accepted_handoff(connection, organization)
        with pytest.raises(CHECK_VIOLATION, match="claims_parked_lease_end_ck"):
            await insert_parked_claim(connection, organization, handoff, lease_end="NULL")


async def test_only_a_parked_claim_points_at_the_handoff_that_parked_it(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        handoff = await accepted_handoff(connection, organization)
        session = await coding_session(connection, organization)
        with pytest.raises(CHECK_VIOLATION, match="claims_parked_handoff_ck"):
            await connection.execute(
                "INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, "
                "holder_session_id, holder_member_id, mode, state, source_id, created_via, fencing_token, granted_at, "
                "hold_until, parked_from_handoff_id) VALUES ($1, $2, 'path', $3, hashtextextended('baton:claim-scope:' "
                "|| $1::uuid::text || ':' || $3, 0), $4, 'session', $5, $6, 'exclusive', 'granted', $7, 'hook', "
                "nextval('baton.fencing_token_seq'), now(), now() + interval '8 hours', $8)",
                organization.id,
                uuid.uuid4(),
                f"path:{organization.source_id}",
                organization.project_id,
                session,
                organization.member_id,
                organization.source_id,
                handoff,
            )


async def test_only_an_accepted_handoff_records_parked_claims_even_when_a_chat_session_took_a_part(
    baton: Any, organization: Any
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        session = await coding_session(connection, organization)
        handoff = await accepted_handoff(connection, organization, parked_until=False)
        await connection.execute(  # a split accept: path claims park while a chat session takes a section
            "UPDATE baton.handoffs SET accepting_session_id = $2, claims_parked_until = now() WHERE id = $1",
            handoff,
            session,
        )
        with pytest.raises(CHECK_VIOLATION, match="handoffs_claims_parked_until_ck"):
            await connection.execute(
                "UPDATE baton.handoffs SET state = 'proposed', decided_at = NULL, decided_by_member_id = NULL "
                "WHERE id = $1",
                handoff,
            )


async def test_due_organizations_include_a_parked_claim_past_its_lapse(
    baton: Any, organization: Any, other_organization: Any
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        handoff = await accepted_handoff(connection, organization)
        await insert_parked_claim(connection, organization, handoff, lease_end="now() - interval '1 second'")
    async with baton.transaction("baton_app", other_organization.id) as connection:
        handoff = await accepted_handoff(connection, other_organization)
        await insert_parked_claim(connection, other_organization, handoff)
    async with baton.connect("baton_app") as connection:
        due = {row[0] for row in await connection.fetch("SELECT baton.baton_due_organizations()")}
    assert organization.id in due
    assert other_organization.id not in due


async def test_due_organizations_include_a_pending_handoff_whose_reminder_is_due(
    baton: Any, organization: Any, other_organization: Any
) -> None:
    pending = (
        "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, "
        "receiver_member_id, context, expires_at, next_reminder_at) VALUES ($1, $2, $3, 'member', $4, 'member', $4, "
        "'{}'::jsonb, now() + interval '1 day', now() + $5::interval)"
    )
    for org, remind in ((organization, dt.timedelta(minutes=-1)), (other_organization, dt.timedelta(hours=1))):
        async with baton.transaction("baton_app", org.id) as connection:
            await connection.execute(pending, org.id, uuid.uuid4(), org.project_id, org.member_id, remind)
    async with baton.connect("baton_app") as connection:
        due = {row[0] for row in await connection.fetch("SELECT baton.baton_due_organizations()")}
    assert organization.id in due
    assert other_organization.id not in due


async def test_only_a_closed_work_item_names_who_closed_it(baton: Any, organization: Any) -> None:
    insert = (
        "INSERT INTO baton.work_items (org_id, id, human_id, project_id, type, title, state, closed_at, "
        "closed_by_member_id) VALUES ($1, $2, $3, $4, 'task', 'Closed by', $5, "
        "CASE WHEN $5 IN ('done', 'canceled') THEN now() END, $6)"
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        for state in ("done", "canceled"):
            await connection.execute(
                insert,
                organization.id,
                uuid.uuid4(),
                f"T-{secrets.token_hex(6)}",
                organization.project_id,
                state,
                organization.member_id,
            )
        with pytest.raises(CHECK_VIOLATION, match="work_items_closed_by_ck"):
            await connection.execute(
                insert,
                organization.id,
                uuid.uuid4(),
                f"T-{secrets.token_hex(6)}",
                organization.project_id,
                "in_progress",
                organization.member_id,
            )


async def test_a_plan_revision_needs_a_reason_only_when_its_body_changed(baton: Any, organization: Any) -> None:
    digest = hashlib.sha256(b"plan body").digest()
    plan, body = uuid.uuid4(), uuid.uuid4()
    insert = (
        "INSERT INTO baton.plan_revisions (org_id, plan_id, version, body_text_id, body_sha256, body_changed) "
        "VALUES ($1, $2, $3, $4, $5, $6)"
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, body, salt, commitment) VALUES ($1, $2, 'plan_body', 'Body', "
            "$3, $4)",
            organization.id,
            body,
            secrets.token_bytes(16),
            digest,
        )
        await connection.execute(
            "INSERT INTO baton.plans (org_id, id, human_id, project_id, kind, title, state, body_sha256) "
            "VALUES ($1, $2, $3, $4, 'plan', 'Plan', 'draft', $5)",
            organization.id,
            plan,
            f"P-{secrets.token_hex(6)}",
            organization.project_id,
            digest,
        )
        await connection.execute(insert, organization.id, plan, 2, body, digest, False)
        with pytest.raises(CHECK_VIOLATION, match="plan_revisions_reason_ck"):
            await connection.execute(insert, organization.id, plan, 3, body, digest, True)


async def test_the_search_snippet_is_the_first_200_characters_after_the_title(baton: Any, organization: Any) -> None:
    body = "Refund " + "x" * 300
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.search_documents (org_id, kind, record_id, project_id, title, body) "
            "VALUES ($1, 'item', $2, $3, 'Refund flow', $4)",
            organization.id,
            uuid.uuid4(),
            organization.project_id,
            body,
        )
        rows = await connection.fetch(
            "SELECT * FROM baton.baton_search_documents('refund', $1, ARRAY['item'], 20)", [organization.project_id]
        )
    assert list(rows[0].keys()) == [
        "kind",
        "record_id",
        "project_id",
        "initiative_id",
        "title",
        "snippet",
        "updated_at",
        "rank",
    ]
    assert rows[0]["snippet"] == body[:200]


async def test_a_service_account_has_one_active_cloud_device_per_environment(baton: Any, organization: Any) -> None:
    account, environment = uuid.uuid4(), uuid.uuid4()
    insert = (
        "INSERT INTO baton.devices (org_id, id, service_account_id, kind, name, platform, runner_environment_id, "
        "runner_platform) VALUES ($1, $2, $3, 'cloud', 'runner', 'cloud', $4, 'codex-cloud')"
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.service_accounts (org_id, id, name, created_by) VALUES ($1, $2, 'ci', $3)",
            organization.id,
            account,
            organization.member_id,
        )
        await connection.execute(
            "INSERT INTO baton.runner_environments (org_id, id, platform, name, issuer, audience, jwks_uri, "
            "environment_claim, environment_value, created_by_member_id) VALUES ($1, $2, 'codex-cloud', 'Runners', "
            "'https://issuer.example', 'baton', 'https://issuer.example/jwks', 'env', $3, $4)",
            organization.id,
            environment,
            secrets.token_hex(4),
            organization.member_id,
        )
        await connection.execute(insert, organization.id, uuid.uuid4(), account, environment)
        with pytest.raises(UNIQUE_VIOLATION, match="devices_cloud_uq"):
            await connection.execute(insert, organization.id, uuid.uuid4(), account, environment)
