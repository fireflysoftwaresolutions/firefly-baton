"""The rules of data-model.md that the catalog can prove, checked on the migrated database (its "Migrations" test).

Each test reads PostgreSQL's catalog, so a migration that forgets a policy, a grant, a search path or a foreign key
fails here before any query depends on it.
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

import asyncpg
import pytest

INSTALLATION = Path(__file__).resolve().parents[4] / "deploy" / "postgres" / "install.sql"

TENANT_PREDICATE = "(org_id = (NULLIF(current_setting('baton.org_id'::text, true), ''::text))::uuid)"
ORGANIZATION_PREDICATE = "(id = (NULLIF(current_setting('baton.org_id'::text, true), ''::text))::uuid)"

# Tables without row-level security, each for its reason (data-model.md, "Session settings and row-level security").
NO_TENANT_POLICY = {
    "device_authorizations",  # rows exist before an organization is known
    "console_login_attempts",  # the same, for console sign-in
    "console_pending_sign_ins",  # a sign-in before its person chose an organization (D160)
    "broker_codes",  # Keycloak redeems a code before the organization is known (ADR 0049); ids and hashes only
    "alembic_version",  # the schema version, read at startup
}

# uuid columns ending in _id that name a row but have no foreign key (data-model.md, "Conventions", references rule).
REFERENCE_EXCEPTIONS = {
    # polymorphic
    ("approvals", "target_id"),
    ("mentions", "source_id"),
    ("handoff_items", "ref_id"),
    ("requests", "addressee_id"),  # generated from to_member_id, to_team_id and to_agent_id, each with its key
    ("work_item_roles", "holder_id"),  # generated from member_id, team_id and agent_id, each with its key
    ("run_step_roles", "holder_id"),  # the same, for a step
    ("board_wip_limits", "scope_id"),  # generated from project_id, plan_id and team_id, each with its key
    ("idempotency_keys", "principal_id"),
    ("console_login_attempts", "target_id"),  # a provider test or an identity link, by the attempt's purpose
    # an Entra ID tenant's id, not a row of baton
    ("identity_providers", "tenant_id"),
    # attribution of the journal, the trace graph, search documents and import records
    ("journal_entries", "activity_id"),
    ("journal_entries", "agent_id"),
    ("journal_entries", "device_id"),
    ("journal_entries", "item_id"),
    ("journal_entries", "lane_id"),
    ("journal_entries", "member_id"),
    ("journal_entries", "on_behalf_member_id"),
    ("journal_entries", "project_id"),
    ("journal_entries", "service_account_id"),
    ("journal_entries", "session_id"),
    ("journal_paths", "source_id"),
    ("trace_edges", "entry_id"),
    ("trace_edges", "project_id"),
    ("search_documents", "author_member_id"),
    ("search_documents", "initiative_id"),
    ("search_documents", "project_id"),
    ("search_documents", "record_id"),
    ("import_records", "import_id"),
    ("import_records", "target_id"),
    # rows that retention deletes
    ("results", "claim_id"),
    ("claims", "predecessor_claim_id"),
    ("claims", "successor_claim_id"),
    # Attribution columns: a record's whole principal, like the journal's (data-model.md, Conventions)
    ("handoffs", "sender_agent_id"),
    ("handoffs", "sender_device_id"),
    ("handoffs", "sender_lane_id"),
    ("handoffs", "sender_service_account_id"),
    ("handoffs", "sender_on_behalf_member_id"),
    ("requests", "from_device_id"),
    ("requests", "from_lane_id"),
    ("requests", "from_service_account_id"),
    ("requests", "from_on_behalf_member_id"),
    ("requests", "answered_by_device_id"),
    ("requests", "answered_by_session_id"),
    ("requests", "answered_by_lane_id"),
    ("requests", "answered_by_service_account_id"),
    ("requests", "answered_by_on_behalf_member_id"),
    ("comments", "device_id"),
    ("comments", "lane_id"),
    ("comments", "service_account_id"),
    ("comments", "on_behalf_member_id"),
    ("note_sections", "updated_by_agent_id"),
    ("note_sections", "updated_by_device_id"),
    ("note_sections", "updated_by_session_id"),
    ("note_sections", "updated_by_lane_id"),
    ("note_sections", "updated_by_service_account_id"),
    ("note_sections", "updated_by_on_behalf_member_id"),
    ("policies", "created_by_agent_id"),
    ("policies", "created_by_device_id"),
    ("policies", "created_by_session_id"),
    ("policies", "created_by_lane_id"),
    ("policies", "created_by_service_account_id"),
    ("policies", "created_by_on_behalf_member_id"),
    ("plan_revisions", "lane_id"),
    ("plan_revisions", "service_account_id"),
    ("plan_revisions", "on_behalf_member_id"),
    ("approvals", "approver_device_id"),
    ("approvals", "approver_lane_id"),
    ("approvals", "approver_service_account_id"),
    ("approvals", "approver_on_behalf_member_id"),
    ("checks", "ran_by_agent_id"),
    ("checks", "ran_by_device_id"),
    ("checks", "ran_by_lane_id"),
    ("checks", "ran_by_on_behalf_member_id"),
    ("results", "service_account_id"),
    ("results", "on_behalf_member_id"),
    ("initiative_sections", "updated_by_agent_id"),
    ("initiative_sections", "updated_by_device_id"),
    ("initiative_sections", "updated_by_session_id"),
    ("initiative_sections", "updated_by_lane_id"),
    ("initiative_sections", "updated_by_service_account_id"),
    ("initiative_sections", "updated_by_on_behalf_member_id"),
    ("document_aliases", "reported_by_agent_id"),
    ("document_aliases", "reported_by_device_id"),
    ("document_aliases", "reported_by_session_id"),
    ("document_aliases", "reported_by_lane_id"),
    ("document_aliases", "reported_by_service_account_id"),
    ("document_aliases", "reported_by_on_behalf_member_id"),
    ("corpus_entries", "added_by_agent_id"),
    ("corpus_entries", "added_by_device_id"),
    ("corpus_entries", "added_by_session_id"),
    ("corpus_entries", "added_by_lane_id"),
    ("corpus_entries", "added_by_service_account_id"),
    ("corpus_entries", "added_by_on_behalf_member_id"),
    ("projects", "archived_by_agent_id"),
    ("projects", "archived_by_device_id"),
    ("projects", "archived_by_session_id"),
    ("projects", "archived_by_lane_id"),
    ("projects", "archived_by_service_account_id"),
    ("projects", "archived_by_on_behalf_member_id"),
    ("lessons", "recorded_by_agent_id"),
    ("lessons", "recorded_by_device_id"),
    ("lessons", "recorded_by_session_id"),
    ("lessons", "recorded_by_lane_id"),
    ("lessons", "recorded_by_service_account_id"),
    ("lessons", "recorded_by_on_behalf_member_id"),
    # transactions, not rows: an entry names its transaction, whose position row retention prunes (ADR 0036)
    ("journal_entries", "txn_id"),
    ("journal_transactions", "txn_id"),
}
"""History tables (``<table>_history``) copy their table's columns without its constraints: an old version keeps
the ids it had, even of rows retention removed since (ADR 0036), so their references are not listed here."""

DEFINER_FUNCTIONS = {
    ("baton_resolve_token", "baton_resolver"),
    ("baton_resolve_console_session", "baton_resolver"),
    ("baton_organization_by_slug", "baton_resolver"),
    ("baton_organizations", "baton_resolver"),
    ("baton_sign_in_memberships", "baton_resolver"),
    ("baton_sign_in_route", "baton_resolver"),
    ("baton_memberships_for_identity", "baton_resolver"),
    ("baton_due_organizations", "baton_resolver"),
    ("baton_pushed_commit_organizations", "baton_resolver"),  # the recorder of pushed commits (0085)
    ("baton_search_documents", "baton_search"),
    ("baton_search_titles", "baton_search"),
    ("baton_journal_paths_containing", "baton_search"),
    ("baton_imported_checks", "baton_search"),
    ("baton_member_payload_entries", "baton_search"),
    ("journal_chains_create_head", "baton_owner"),
    ("journal_entries_chain_guard", "baton_owner"),
    ("baton_journal_lock_head", "baton_owner"),
    ("baton_journal_record_sink", "baton_owner"),
    ("baton_journal_ensure_partitions", "baton_owner"),
    ("baton_journal_apply_retention", "baton_owner"),
    ("baton_journal_drop_empty_partitions", "baton_owner"),
    ("baton_commit_position", "baton_owner"),
    ("baton_history_copy", "baton_owner"),
    ("baton_erase_member_history", "baton_owner"),
    ("baton_history_apply_retention", "baton_owner"),
    ("baton_sessions_apply_retention", "baton_owner"),  # ended sessions past the journal retention (0057)
}

JOURNAL_TABLES = ("journal_chains", "journal_heads", "journal_entries", "journal_paths", "journal_checkpoints")


async def tables(connection: asyncpg.Connection) -> list[asyncpg.Record]:
    return await connection.fetch(
        """
        SELECT c.oid, c.relname, c.relrowsecurity, c.relforcerowsecurity,
               EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'org_id'
                        AND NOT a.attisdropped) AS has_org
          FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'baton' AND c.relkind IN ('r', 'p') AND NOT c.relispartition
         ORDER BY c.relname
        """
    )


async def policy(connection: asyncpg.Connection, table_oid: int, name: str) -> asyncpg.Record | None:
    return await connection.fetchrow(
        "SELECT pg_get_expr(polqual, polrelid) AS using_expr, pg_get_expr(polwithcheck, polrelid) AS check_expr, "
        "polcmd, polroles::regrole[]::text[] AS roles FROM pg_policy WHERE polrelid = $1 AND polname = $2",
        table_oid,
        name,
    )


async def test_every_tenant_table_has_the_forced_tenant_policy(baton: Any) -> None:
    async with baton.connect() as connection:
        rows = await tables(connection)
        assert len(rows) >= 72, [row["relname"] for row in rows]
        without = {row["relname"] for row in rows if not row["relrowsecurity"]}
        assert without == NO_TENANT_POLICY
        for row in rows:
            if row["relname"] in NO_TENANT_POLICY:
                continue
            assert row["relforcerowsecurity"], f"{row['relname']}: RLS is not forced, so the owner skips it"
            found = await policy(connection, row["oid"], "tenant_isolation")
            assert found is not None, f"{row['relname']} has no tenant_isolation policy"
            keyed_by_id = row["relname"] in ("organizations", "organizations_history")
            expected = ORGANIZATION_PREDICATE if keyed_by_id else TENANT_PREDICATE
            assert (found["using_expr"], found["check_expr"]) == (expected, expected), row["relname"]
            assert row["has_org"] or keyed_by_id


async def test_lookup_roles_read_through_select_only_policies(baton: Any) -> None:
    expected = {
        "resolver_read": {
            "organizations",
            "tokens",
            "console_sessions",
            "sessions",
            "claims",
            "handoffs",
            "requests",
            "journal_heads",
            "journal_checkpoints",
            "members",  # a pending sign-in's memberships across organizations (baton_sign_in_memberships)
            "verified_domains",  # routing an email to its organization's provider (baton_sign_in_route)
            "identity_providers",  # the same, and each membership's provider state (baton_memberships_for_identity)
            "member_identities",  # the deployment provider identities the chooser lists
            "pushed_commits",  # the organizations with a queued commit (baton_pushed_commit_organizations)
        },
        "search_read": {"search_documents", "journal_paths", "journal_entries"},  # journal_entries: imported checks
    }
    async with baton.connect() as connection:
        for name, wanted in expected.items():
            rows = await connection.fetch(
                "SELECT c.relname, pg_get_expr(p.polqual, p.polrelid) AS using_expr, p.polcmd::text AS polcmd, "
                "p.polroles::regrole[]::text[] AS roles FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid "
                "WHERE p.polname = $1",
                name,
            )
            assert {row["relname"] for row in rows} == wanted
            role = "baton_resolver" if name == "resolver_read" else "baton_search"
            for row in rows:
                assert (row["using_expr"], row["polcmd"], row["roles"]) == ("true", "r", [role]), row["relname"]


async def test_journal_partitions_have_no_grants_and_their_own_forced_policy(baton: Any) -> None:
    async with baton.connect() as connection:
        partitions = await connection.fetch(
            "SELECT c.oid, c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_inherits i "
            "JOIN pg_class c ON c.oid = i.inhrelid JOIN pg_class p ON p.oid = i.inhparent "
            "WHERE p.relname IN ('journal_entries', 'journal_paths') ORDER BY c.relname"
        )
        assert len(partitions) >= 8  # this month and three ahead, for entries and paths
        for part in partitions:
            for role in ("baton_app", "baton_readonly", "baton_resolver", "baton_search"):
                granted = await connection.fetchval(
                    "SELECT has_table_privilege($1, $2::oid, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE')",
                    role,
                    part["oid"],
                )
                assert not granted, f"{role} may use {part['relname']} directly"
            assert part["relrowsecurity"], part["relname"]
            assert part["relforcerowsecurity"], part["relname"]
            found = await policy(connection, part["oid"], "tenant_isolation")
            assert found is not None, part["relname"]
            assert found["using_expr"] == TENANT_PREDICATE, part["relname"]
            truncate_guard = await connection.fetchval(
                "SELECT count(*) FROM pg_trigger WHERE tgrelid = $1 "
                "AND tgfoid = 'baton.baton_reject_truncate'::regproc",
                part["oid"],
            )
            assert truncate_guard == 1, part["relname"]


async def test_runtime_role_cannot_rewrite_the_journal_or_truncate_anything(baton: Any) -> None:
    async with baton.connect() as connection:
        for table in JOURNAL_TABLES:
            for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
                assert not await connection.fetchval(
                    "SELECT has_table_privilege('baton_app', $1, $2)", f"baton.{table}", privilege
                ), f"baton_app has {privilege} on {table}"
        for privilege in ("INSERT", "UPDATE", "DELETE"):
            assert not await connection.fetchval(
                "SELECT has_table_privilege('baton_app', 'baton.journal_heads', $1)", privilege
            )
        # the retention marks are the owner's: the runtime only reads them
        for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
            assert not await connection.fetchval(
                "SELECT has_table_privilege('baton_app', 'baton.history_retention_marks', $1)", privilege
            ), f"baton_app has {privilege} on history_retention_marks"
        assert await connection.fetchval(
            "SELECT has_table_privilege('baton_app', 'baton.history_retention_marks', 'SELECT')"
        )
        truncatable = await connection.fetch(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname IN ('baton', 'pyfly') AND c.relkind IN ('r', 'p') "
            "AND has_table_privilege('baton_app', c.oid, 'TRUNCATE')"
        )
        assert truncatable == []
        # texts: erasure may clear the body and the salt, nothing else
        columns = await connection.fetch(
            "SELECT attname FROM pg_attribute WHERE attrelid = 'baton.texts'::regclass AND attnum > 0 "
            "AND has_column_privilege('baton_app', 'baton.texts'::regclass, attnum, 'UPDATE') ORDER BY attname"
        )
        assert [row["attname"] for row in columns] == ["body", "erased_at", "salt"]


async def test_every_function_ends_its_search_path_with_pg_temp(baton: Any) -> None:
    async with baton.connect() as connection:
        rows = await connection.fetch(
            # SQL and PL/pgSQL functions; the range type's constructors are built in and run no query
            "SELECT p.proname, p.proconfig FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "JOIN pg_language l ON l.oid = p.prolang WHERE n.nspname = 'baton' AND l.lanname IN ('sql', 'plpgsql')"
        )
        assert rows
        for row in rows:
            paths = [item for item in row["proconfig"] or [] if item.startswith("search_path=")]
            assert len(paths) == 1, f"{row['proname']} sets no search_path"
            assert paths[0].replace(" ", "").endswith(",pg_temp"), f"{row['proname']}: {paths[0]}"


async def test_only_the_listed_functions_run_as_their_owner(baton: Any) -> None:
    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT p.proname, pg_get_userbyid(p.proowner) AS owner, "
            "EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
            "         WHERE a.grantee = 0) AS public_execute "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'baton' AND p.prosecdef"
        )
        assert {(row["proname"], row["owner"]) for row in rows} == DEFINER_FUNCTIONS
        assert [row["proname"] for row in rows if row["public_execute"]] == []


async def test_public_has_no_temporary_or_connect_on_the_database(baton: Any) -> None:
    async with baton.connect() as connection:
        public = await connection.fetchval(
            "SELECT count(*) FROM pg_database d, aclexplode(d.datacl) a WHERE d.datname = current_database() "
            "AND a.grantee = 0"
        )
        assert public == 0
    async with baton.connect("baton_app") as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.execute("CREATE TEMPORARY TABLE shadow (id int)")


async def test_every_reference_has_a_foreign_key_unless_listed(baton: Any) -> None:
    async with baton.connect() as connection:
        rows = await connection.fetch(
            """
            SELECT c.relname, a.attname
              FROM pg_attribute a
              JOIN pg_class c ON c.oid = a.attrelid
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'baton' AND c.relkind IN ('r', 'p') AND NOT c.relispartition
               AND a.attnum > 0 AND NOT a.attisdropped AND a.atttypid = 'uuid'::regtype
               AND a.attname LIKE '%\\_id' AND a.attname <> 'org_id' AND c.relname NOT LIKE '%\\_history'
               AND NOT EXISTS (SELECT 1 FROM pg_constraint k
                                WHERE k.conrelid = c.oid AND k.contype = 'f' AND a.attnum = ANY (k.conkey))
            """
        )
        assert {(row["relname"], row["attname"]) for row in rows} == REFERENCE_EXCEPTIONS


async def test_every_versioned_table_checks_its_version(baton: Any) -> None:
    async with baton.connect() as connection:
        rows = await connection.fetch(
            """
            SELECT c.relname,
                   EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conrelid = c.oid AND k.contype = 'c'
                            AND pg_get_constraintdef(k.oid) LIKE '%version >= 1%') AS checked
              FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
              JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
             WHERE n.nspname = 'baton' AND c.relkind = 'r' AND a.attname IN ('version', 'current_version')
               AND pg_get_expr(d.adbin, d.adrelid) = '1'
            """
        )
        assert len(rows) >= 24
        assert [row["relname"] for row in rows if not row["checked"]] == []


async def test_framework_tables_live_in_schema_pyfly_and_hold_no_credential(baton: Any) -> None:
    async with baton.connect() as connection:
        names = await connection.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'pyfly' ORDER BY 1")
        assert [row["tablename"] for row in names] == [
            "pyfly_mcp_session_admission",
            "pyfly_mcp_sessions",
            "pyfly_outbox_consumers",
            "pyfly_outbox_dead_letters",
            "pyfly_outbox_deliveries",
            "pyfly_outbox_events",
        ]
        suspicious = await connection.fetch(
            "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'pyfly' "
            "AND column_name ~* '(token|secret|authorization|password|bearer)'"
        )
        assert suspicious == []


async def test_roles_never_bypass_row_level_security(baton: Any) -> None:
    async with baton.connect() as connection:
        rows = {
            row["rolname"]: row
            for row in await connection.fetch(
                "SELECT rolname, rolsuper, rolbypassrls, rolcanlogin, rolcreaterole, rolcreatedb, rolconfig "
                "FROM pg_roles WHERE rolname LIKE 'baton\\_%'"
            )
        }
        for role in ("baton_owner", "baton_app", "baton_readonly", "baton_resolver", "baton_search"):
            assert not rows[role]["rolsuper"], role
            assert not rows[role]["rolbypassrls"], role
        assert not rows["baton_resolver"]["rolcanlogin"]
        assert not rows["baton_search"]["rolcanlogin"]
        for role in ("baton_owner", "baton_app", "baton_readonly"):
            path = next(item for item in rows[role]["rolconfig"] if item.startswith("search_path="))
            assert path.replace(" ", "").endswith(",pg_temp"), role
        assert {"statement_timeout=5s", "lock_timeout=2s", "idle_in_transaction_session_timeout=10s"} <= set(
            rows["baton_app"]["rolconfig"]
        )


async def test_the_runtime_role_plans_without_jit(baton: Any) -> None:
    async with baton.connect() as connection:
        config = await connection.fetchval("SELECT rolconfig FROM pg_roles WHERE rolname = 'baton_app'")
    async with baton.connect("baton_app") as connection:
        jit = await connection.fetchval("SELECT current_setting('jit')")
    assert "jit=off" in config
    assert jit == "off"


async def test_installation_is_repeatable_on_another_database_of_the_cluster(cluster: Any) -> None:
    name = f"baton_install_{secrets.token_hex(4)}"
    admin = await asyncpg.connect(cluster.dsn("postgres"))
    try:
        await admin.execute(f'CREATE DATABASE "{name}" TEMPLATE template0')
        connection = await asyncpg.connect(cluster.dsn(name))
        try:
            script = INSTALLATION.read_text(encoding="utf-8")
            await connection.execute(script)
            await connection.execute(script)
            schemas = await connection.fetch(
                "SELECT nspname, pg_get_userbyid(nspowner) AS owner FROM pg_namespace "
                "WHERE nspname IN ('baton', 'pyfly', 'extensions') ORDER BY 1"
            )
            assert [(row["nspname"], row["owner"]) for row in schemas] == [
                ("baton", "baton_owner"),
                ("extensions", cluster.superuser),
                ("pyfly", "baton_owner"),
            ]
            extensions = await connection.fetch(
                "SELECT e.extname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace "
                "WHERE n.nspname = 'extensions' ORDER BY 1"
            )
            assert [row["extname"] for row in extensions] == ["btree_gist", "pg_trgm", "unaccent"]
        finally:
            await connection.close()
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


async def test_the_deployment_check_flags_what_a_development_server_lacks_and_passes_the_installation(
    baton: Any,
) -> None:
    script = (INSTALLATION.parent / "verify.sql").read_text(encoding="utf-8")
    async with baton.connect() as connection:
        failed = {row["check_name"] for row in await connection.fetch(script)}
    # the test container runs without TLS, archiving or connection logging, with the image's pg_hba.conf
    assert {"ssl is on", "connections are logged (owner logins alert)", "WAL is archived"} <= failed
    assert "pg_hba.conf has hostssl and scram-sha-256 lines only" in failed
    # what install.sql and the migrations set up passes
    assert not failed & {
        "server is PostgreSQL 17",
        "PUBLIC has no privilege on the database",
        "no baton role bypasses row-level security or is a superuser",
        "the lookup and search roles cannot log in",
        "the schema is migrated",
        "passwords are SCRAM-SHA-256",
    }
