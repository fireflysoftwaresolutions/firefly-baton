# ruff: noqa: S608
# The SQL takes its fragments from the test itself, never from input.
"""The multipurpose schema enforced by the database whatever code writes the rows (ADR 0031 to ADR 0043): claims on
document parts and datasets with the connector lease, carried like any claim (ADR 0042 item 11); one kind of
evidence per approval; the widened human ids and note sections; the bootstrap invitation; and the migration step
that builds indexes concurrently and validates constraints after the revisions commit (decision D91).
"""

from __future__ import annotations

import importlib.util
import sys
import uuid
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import SERVER_PACKAGE

_spec = importlib.util.spec_from_file_location("baton_ddl", SERVER_PACKAGE / "migrations" / "baton_ddl.py")
assert _spec is not None
assert _spec.loader is not None
baton_ddl = sys.modules.setdefault("baton_ddl", importlib.util.module_from_spec(_spec))
_spec.loader.exec_module(baton_ddl)  # the migrations' helpers, as env.py runs them
ConcurrentIndex, Validation = baton_ddl.ConcurrentIndex, baton_ddl.Validation
build_concurrent_index, validate_constraint = baton_ddl.build_concurrent_index, baton_ddl.validate_constraint

CHECK_VIOLATION = asyncpg.exceptions.CheckViolationError


async def chat_session(connection: asyncpg.Connection, org: Any) -> uuid.UUID:
    """A Claude Desktop chat session through the connector."""
    session = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, host_kind, liveness, "
        "trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, 'mcp:claude-desktop', 'heartbeat', 'mcp_connector', "
        "now() + interval '10 minutes')",
        org.id,
        session,
        org.member_id,
        org.agent_id,
        org.device_id,
        org.project_id,
    )
    return session


async def part_claim(
    connection: asyncpg.Connection,
    org: Any,
    *,
    session: uuid.UUID | None,
    state: str = "granted",
    lease_end: str | None = "now() + interval '60 minutes'",
    carried_by: uuid.UUID | None = None,
    enforcement: str = "advisory",
    part_scheme: str | None = "heading",
) -> uuid.UUID:
    """A connector claim on the "Market sizing" section of a report."""
    claim = uuid.uuid4()
    scope = "doc:sharepoint.example/reports/market.docx"
    granted = state == "granted"
    await connection.execute(
        "INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, enforcement, "
        "holder_session_id, holder_member_id, mode, state, doc_uri, part_scheme, part_value, part_label, created_via, "
        "fencing_token, granted_at, hold_until, lease_end, queued_at, wait_until, carried_by_handoff_id) VALUES "
        "($1, $2, 'doc_part', $3, hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $3, 0), $4, "
        "'connector', $5, $6, $7, 'exclusive', $8, 'sharepoint.example/reports/market.docx', $9, 'market-sizing', "
        "'Market sizing', 'mcp', CASE WHEN $10 THEN nextval('baton.fencing_token_seq') END, "
        "CASE WHEN $10 THEN now() END, CASE WHEN $10 THEN now() + interval '8 hours' END, "
        f"{lease_end or 'NULL'}, CASE WHEN NOT $10 THEN now() END, "
        "CASE WHEN NOT $10 THEN now() + interval '1 hour' END, "
        "$11)",
        org.id,
        claim,
        scope,
        org.project_id,
        enforcement,
        session,
        org.member_id,
        state,
        part_scheme,
        granted,
        carried_by,
    )
    return claim


async def pending_handoff(connection: asyncpg.Connection, org: Any, session: uuid.UUID) -> uuid.UUID:
    handoff = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_session_id, sender_member_id, "
        "receiver_kind, receiver_member_id, context, expires_at) VALUES ($1, $2, $3, 'session', $4, $5, 'member', $5, "
        "'{}'::jsonb, now() + interval '1 day')",
        org.id,
        handoff,
        org.project_id,
        session,
        org.member_id,
    )
    return handoff


async def test_a_carried_connector_claim_is_accepted(baton: Any, organization: Any) -> None:
    """A chat session hands off its section like any claim: no check refuses the carrying handoff."""
    async with baton.transaction("baton_app", organization.id) as connection:
        session = await chat_session(connection, organization)
        handoff = await pending_handoff(connection, organization, session)
        claim = await part_claim(connection, organization, session=session, carried_by=handoff)
    async with baton.transaction("baton_app", organization.id) as connection:
        row = await connection.fetchrow(
            "SELECT lease_class, carried_by_handoff_id, part_scheme FROM baton.claims WHERE id = $1", claim
        )
    assert (row["lease_class"], row["carried_by_handoff_id"], row["part_scheme"]) == ("connector", handoff, "heading")


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        pytest.param({"session": None}, "claims_connector_ck", id="no holding session"),
        pytest.param({"lease_end": None}, "claims_connector_lease_ck", id="granted without its own lease end"),
        pytest.param({"enforcement": "enforced"}, "claims_enforcement_ck", id="a document part enforced"),
        pytest.param({"part_scheme": None}, "claims_doc_part_ck", id="a part without its scheme"),
    ],
)
async def test_a_connector_part_claim_is_refused_without_what_it_needs(
    baton: Any, organization: Any, changes: dict[str, Any], constraint: str
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        session = await chat_session(connection, organization)
        values: dict[str, Any] = {"session": session, **changes}
        with pytest.raises(CHECK_VIOLATION, match=constraint):
            await part_claim(connection, organization, **values)


async def test_a_waiting_connector_claim_has_no_lease_end_yet(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        session = await chat_session(connection, organization)
        claim = await part_claim(connection, organization, session=session, state="waiting", lease_end=None)
        assert await connection.fetchval("SELECT state FROM baton.claims WHERE id = $1", claim) == "waiting"


async def test_a_waiting_claim_ends_with_its_stale_connector_session(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        session = await chat_session(connection, organization)
        claim = await part_claim(connection, organization, session=session, state="waiting", lease_end=None)
        await connection.execute(
            "UPDATE baton.claims SET state = 'denied', ended_at = now(), ended_reason = 'session_stale', "
            "queued_at = NULL, wait_until = NULL WHERE id = $1",
            claim,
        )
        assert await connection.fetchval("SELECT ended_reason FROM baton.claims WHERE id = $1", claim) == (
            "session_stale"
        )


async def test_a_dataset_claim_names_its_dataset(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        session = await chat_session(connection, organization)
        with pytest.raises(CHECK_VIOLATION, match="claims_dataset_ck"):
            await connection.execute(
                "INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, lease_class, enforcement, "
                "holder_session_id, holder_member_id, mode, state, dataset_namespace, created_via, queued_at, "
                "wait_until) VALUES ($1, $2, 'dataset', 'dataset:x', "
                "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':dataset:x', 0), 'session', 'advisory', "
                "$3, $4, 'exclusive', 'waiting', 'postgres://warehouse', 'api', now(), now() + interval '1 hour')",
                organization.id,
                uuid.uuid4(),
                session,
                organization.member_id,
            )


async def test_an_approval_names_one_kind_of_evidence(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        with pytest.raises(CHECK_VIOLATION, match="approvals_one_evidence_kind_ck"):
            async with connection.transaction():
                await connection.execute(
                    "INSERT INTO baton.approvals (org_id, id, target_kind, target_id, verdict, evidence_check_ids, "
                    "evidence_result_ids, approver_member_id) VALUES ($1, $2, 'step', $3, 'approved', ARRAY[$4::uuid], "
                    "ARRAY[$5::uuid], $6)",
                    organization.id,
                    uuid.uuid4(),
                    uuid.uuid4(),
                    uuid.uuid4(),
                    uuid.uuid4(),
                    organization.member_id,
                )
        await connection.execute(
            "INSERT INTO baton.approvals (org_id, id, target_kind, target_id, verdict, evidence_result_ids, "
            "approver_member_id) VALUES ($1, $2, 'step', $3, 'approved', ARRAY[$4::uuid], $5)",
            organization.id,
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            organization.member_id,
        )


@pytest.mark.parametrize(
    ("table", "human_id", "accepted"),
    [
        pytest.param("work_items", "RS-ii8qnpn3ymm", True, id="research item, 11 characters"),
        pytest.param("work_items", "DEC-ii8qnpn3ymmqz", True, id="decision, 13 characters"),
        pytest.param("work_items", "T-ii8qnpn3ym", False, id="10 characters"),
        pytest.param("work_items", "DATA-ii8qnpn3ymm", False, id="four-letter prefix"),
        pytest.param("plans", "P-ii8qnpn3ymm", True, id="plan, 11 characters"),
    ],
)
async def test_human_ids_take_the_registry_prefixes_and_11_to_13_characters(
    baton: Any, organization: Any, table: str, human_id: str, accepted: bool
) -> None:
    statement = {
        "work_items": "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state) "
        "VALUES ($1, $2, $3, 'research', $4, 'Competitor pricing', 'ready')",
        "plans": "INSERT INTO baton.plans (org_id, id, human_id, kind, project_id, title, state, body_sha256) "
        "VALUES ($1, $2, $3, 'plan', $4, 'Survey plan', 'draft', sha256('body'::bytea))",
    }[table]
    async with baton.transaction("baton_app", organization.id) as connection:
        if accepted:
            await connection.execute(statement, organization.id, uuid.uuid4(), human_id, organization.project_id)
        else:
            with pytest.raises(CHECK_VIOLATION, match="human_id_check"):
                await connection.execute(statement, organization.id, uuid.uuid4(), human_id, organization.project_id)


async def test_a_note_section_of_kind_other_has_a_title_and_the_four_kinds_have_none(
    baton: Any, organization: Any
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        text = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'note', $3, 'Interview guide', substring(sha256('s'::bytea) FROM 1 FOR 16), "
            "sha256('c'::bytea))",
            organization.id,
            text,
            organization.member_id,
        )
        insert = (
            "INSERT INTO baton.note_sections (org_id, project_id, section, title, text_id) VALUES ($1, $2, $3, $4, $5)"
        )
        await connection.execute(
            insert, organization.id, organization.project_id, "other-interview-guide", "Guide", text
        )
        for section, title in (("other-no-title", None), ("links", "Links")):
            with pytest.raises(CHECK_VIOLATION, match="note_sections_title_ck"):
                async with connection.transaction():
                    await connection.execute(insert, organization.id, organization.project_id, section, title, text)


async def test_only_the_bootstrap_admin_binding_names_no_inviter(baton: Any, organization: Any) -> None:
    insert = (
        "INSERT INTO baton.invitations (org_id, id, email, oidc_issuer, oidc_subject, org_role, invited_by, "
        "expires_at) VALUES ($1, $2, $3, $4, $5, $6, NULL, now() + interval '1 day')"
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(insert, organization.id, uuid.uuid4(), None, "https://id.lab.test", "admin-1", "admin")
        with pytest.raises(CHECK_VIOLATION, match="invitations_inviter_ck"):
            await connection.execute(insert, organization.id, uuid.uuid4(), "guest@lab.test", None, None, "member")


# -- the concurrent step of the migrations (D91) -----------------------------------------------------------------
@pytest.fixture
def scratch(database_factory: Any) -> Any:
    """A database of its own: the tests below build and drop indexes as its owner."""
    return database_factory("baton_ddl")


async def test_an_interrupted_concurrent_build_is_dropped_and_built_again(scratch: Any) -> None:
    index = ConcurrentIndex("labels_color_uq", "labels", "(org_id, color)", unique=True)
    duplicate = [uuid.uuid4(), uuid.uuid4()]
    async with scratch.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")  # rows loaded as a restore loads
        org = uuid.uuid4()
        await connection.execute("SELECT set_config('baton.org_id', $1, false)", str(org))
        await connection.execute(
            "INSERT INTO baton.organizations (id, slug, name, default_team_id, sys_from_txn, sys_from_at) "
            "VALUES ($1, 'lab', 'Lab', $2, gen_random_uuid(), now())",
            org,
            uuid.uuid4(),
        )
        for label in duplicate:
            await connection.execute(
                "INSERT INTO baton.labels (org_id, id, name, color, sys_from_txn, sys_from_at) "
                "VALUES ($1, $2, $3, '#ff0000', gen_random_uuid(), now())",
                org,
                label,
                f"label {label}",
            )
    async with scratch.connect("baton_owner") as connection:
        with pytest.raises(asyncpg.UniqueViolationError):
            await connection.execute(index.create("labels", index.name, concurrently=True))
        assert (
            await connection.fetchval(
                "SELECT indisvalid FROM pg_index WHERE indexrelid = 'baton.labels_color_uq'::regclass"
            )
            is False
        )
    async with scratch.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        await connection.execute("DELETE FROM baton.labels WHERE id = $1", duplicate[1])
    async with scratch.connect("baton_owner") as connection:
        await build_concurrent_index(connection, index)
        assert (
            await connection.fetchval(
                "SELECT indisvalid FROM pg_index WHERE indexrelid = 'baton.labels_color_uq'::regclass"
            )
            is True
        )


async def test_a_partitioned_index_is_built_partition_by_partition_and_becomes_valid(scratch: Any) -> None:
    index = ConcurrentIndex("journal_entries_txn_ix", "journal_entries", "(org_id, txn_id, recorded_at)")
    async with scratch.connect("baton_owner") as connection:
        await connection.execute("SET search_path = baton, extensions, pg_catalog, pg_temp")
        partitions = await connection.fetchval(
            "SELECT count(*) FROM pg_inherits WHERE inhparent = 'baton.journal_entries'::regclass"
        )
        await connection.execute("DROP INDEX baton.journal_entries_txn_ix")
        await build_concurrent_index(connection, index)
        valid = await connection.fetchval(
            "SELECT indisvalid FROM pg_index WHERE indexrelid = 'baton.journal_entries_txn_ix'::regclass"
        )
        attached = await connection.fetchval(
            "SELECT count(*) FROM pg_inherits WHERE inhparent = 'baton.journal_entries_txn_ix'::regclass"
        )
    assert partitions >= 4
    assert (valid, attached) == (True, partitions)


async def test_a_constraint_added_not_valid_is_validated_after_the_commit(scratch: Any) -> None:
    async with scratch.connect("baton_owner") as connection:
        await connection.execute(
            "ALTER TABLE baton.labels ADD CONSTRAINT labels_probe_ck CHECK (char_length(name) < 60) NOT VALID"
        )
        await validate_constraint(connection, Validation("labels", "labels_probe_ck"))
        validated = await connection.fetchval(
            "SELECT convalidated FROM pg_constraint WHERE conname = 'labels_probe_ck'"
        )
        every = await connection.fetchval(
            "SELECT bool_and(convalidated) FROM pg_constraint WHERE connamespace = 'baton'::regnamespace "
            "AND conname <> 'claims_enforcement_ck'"
        )
    assert (validated, every) == (True, True)
