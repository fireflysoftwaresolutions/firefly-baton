"""Data requests and what the export and the erasure read and change, on PostgreSQL 17 with row-level security on.

The repository keeps one open request of each kind per member (the schema's unique index), lists newest first with
cursors, hands the job only what is due and only a row no other unit holds, and gives the artifact out once. Every
personal-data source reads only the member's rows (and no hash); the profile is the contract's ``Member``; the
erasure sweep removes the member's search documents and idempotency rows and pseudonymizes their identities in import
maps, leaving everyone else's alone.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.ids import encode
from baton_server.identity.domain.history import HistoryOperation, HistoryRead
from baton_server.journal.adapters.persistence import JournalRepository
from baton_server.journal.application.api import Journal
from baton_server.privacy.adapters.persistence.requests import SqlDataRequests
from baton_server.privacy.adapters.persistence.sources import (
    AccountingRecords,
    AgentRecords,
    CoordinationRecords,
    DataRequestRecords,
    DeviceRecords,
    DeviceRequestRecords,
    IdentityRecords,
    ImportedRecords,
    InboxRecords,
    NamedInWorkRecords,
    PersonConfirmationRecords,
    SessionRecords,
    SignInRecords,
    SqlMemberProfiles,
    TextRecords,
    TokenRecords,
)
from baton_server.privacy.adapters.persistence.sweep import SqlErasureSweep
from baton_server.privacy.domain.processing import CATEGORIES
from baton_server.privacy.domain.requests import DataRequest, RequestKind, RequestState
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import TransitionNotAllowed
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.web.support import schema_named, validate

SOURCES = (
    IdentityRecords,
    DeviceRecords,
    DeviceRequestRecords,
    PersonConfirmationRecords,
    AgentRecords,
    TokenRecords,
    SessionRecords,
    CoordinationRecords,
    AccountingRecords,
    TextRecords,
    InboxRecords,
    ImportedRecords,
    SignInRecords,
    DataRequestRecords,
    NamedInWorkRecords,
)
T0 = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(
        baton, SqlDataRequests, SqlMemberProfiles, SqlErasureSweep, JournalRepository, *SOURCES, pool_size=3
    ) as started:
        yield started


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, None, "data-request-store")


def asked(org: Any, member_id: uuid.UUID, kind: RequestKind, at: dt.datetime = T0) -> DataRequest:
    request, _ = DataRequest.ask(
        id=uuid.uuid4(), org_id=org.id, kind=kind, member_id=member_id, requested_by_member_id=member_id, now=at
    )
    return request


async def add_ben(baton: Any, org: Any) -> uuid.UUID:
    ben = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Ben', 'ben@example.test')",
            org.id,
            ben,
        )
    return ben


async def test_a_second_open_request_of_a_member_and_kind_is_refused_and_another_kind_is_not(
    baton: Any, context: Any, organization: Any
) -> None:
    store = SqlDataRequests()
    await in_unit(
        settings(organization), lambda: store.add(asked(organization, organization.member_id, RequestKind.EXPORT))
    )
    with pytest.raises(TransitionNotAllowed):
        await in_unit(
            settings(organization), lambda: store.add(asked(organization, organization.member_id, RequestKind.EXPORT))
        )
    await in_unit(
        settings(organization), lambda: store.add(asked(organization, organization.member_id, RequestKind.ERASURE))
    )
    found = await in_unit(
        settings(organization), lambda: store.open_of(organization.id, organization.member_id, RequestKind.EXPORT)
    )
    assert found is not None
    assert found.state is RequestState.REQUESTED


async def test_lists_are_newest_first_per_member_or_for_everyone_with_cursors(
    baton: Any, context: Any, organization: Any
) -> None:
    store = SqlDataRequests()
    ben = await add_ben(baton, organization)
    rows = [
        asked(organization, organization.member_id, RequestKind.EXPORT, T0),
        asked(organization, ben, RequestKind.EXPORT, T0 + dt.timedelta(minutes=1)),
        asked(organization, organization.member_id, RequestKind.ERASURE, T0 + dt.timedelta(minutes=2)),
    ]
    for row in rows:
        await in_unit(settings(organization), lambda row=row: store.add(row))

    first = await in_unit(settings(organization), lambda: store.list(organization.id, None, PageRequest.of(2, None)))
    rest = await in_unit(
        settings(organization), lambda: store.list(organization.id, None, PageRequest.of(2, first.next_cursor))
    )
    mine = await in_unit(
        settings(organization), lambda: store.list(organization.id, organization.member_id, PageRequest.of(50, None))
    )
    assert [r.id for r in first.items] == [rows[2].id, rows[1].id]
    assert ([r.id for r in rest.items], rest.next_cursor) == ([rows[0].id], None)
    assert [r.id for r in mine.items] == [rows[2].id, rows[0].id]


async def test_the_job_gets_what_is_due_and_passes_a_row_another_unit_holds(
    baton: Any, context: Any, organization: Any
) -> None:
    store = SqlDataRequests()
    export = asked(organization, organization.member_id, RequestKind.EXPORT)
    erasure = asked(organization, organization.member_id, RequestKind.ERASURE)
    for row in (export, erasure):
        await in_unit(settings(organization), lambda row=row: store.add(row))

    due = await in_unit(settings(organization), lambda: store.due(organization.id, T0, 50), read_only=True)
    assert due == [export.id], "a requested erasure waits for its approval"

    async with baton.transaction("baton_app", organization.id, journaled=False) as holder:
        await holder.execute(
            "SELECT 1 FROM baton.data_requests WHERE org_id = $1 AND id = $2 FOR UPDATE", organization.id, export.id
        )
        passed = await in_unit(
            settings(organization), lambda: store.lock(organization.id, export.id, skip_locked=True), journal=False
        )
    taken = await in_unit(
        settings(organization), lambda: store.lock(organization.id, export.id, skip_locked=True), journal=False
    )
    assert passed is None
    assert taken is not None
    assert taken.id == export.id


async def test_an_artifact_is_given_out_once_and_an_ended_window_is_due(
    baton: Any, context: Any, organization: Any
) -> None:
    store = SqlDataRequests()
    export = asked(organization, organization.member_id, RequestKind.EXPORT)
    await in_unit(settings(organization), lambda: store.add(export))
    export.start()
    export.complete(T0)

    async def completed() -> None:
        await store.put_artifact(organization.id, export.id, b'{"format":"baton-member-export"}')
        await store.save(export)

    await in_unit(settings(organization), completed)
    assert await in_unit(settings(organization), lambda: store.due(organization.id, T0, 50), read_only=True) == []
    ended = T0 + dt.timedelta(hours=24)
    assert await in_unit(settings(organization), lambda: store.due(organization.id, ended, 50), read_only=True) == [
        export.id
    ]
    first = await in_unit(settings(organization), lambda: store.take_artifact(organization.id, export.id))
    second = await in_unit(settings(organization), lambda: store.take_artifact(organization.id, export.id))
    stored = await in_unit(settings(organization), lambda: store.get(organization.id, export.id), read_only=True)
    assert (first, second) == (b'{"format":"baton-member-export"}', None)
    assert stored is not None
    assert (stored.state, stored.download_until) == (RequestState.COMPLETED, T0 + dt.timedelta(hours=24))


async def test_an_erasure_drops_the_members_artifacts_and_retention_deletes_finished_requests(
    baton: Any, context: Any, organization: Any
) -> None:
    store = SqlDataRequests()
    ben = await add_ben(baton, organization)
    mine, bens = (
        asked(organization, organization.member_id, RequestKind.EXPORT),
        asked(organization, ben, RequestKind.EXPORT),
    )
    for row in (mine, bens):
        row.start()
        row.complete(T0)

        async def done(row: DataRequest = row) -> None:
            await store.add(row)
            await store.put_artifact(organization.id, row.id, b"{}")

        await in_unit(settings(organization), done)
    dropped = await in_unit(
        settings(organization), lambda: store.drop_artifacts_of(organization.id, organization.member_id)
    )
    assert dropped == 1
    assert await in_unit(settings(organization), lambda: store.take_artifact(organization.id, mine.id)) is None
    assert await in_unit(settings(organization), lambda: store.take_artifact(organization.id, bens.id)) == b"{}"

    open_export = asked(organization, organization.member_id, RequestKind.EXPORT, T0 - dt.timedelta(days=900))
    await in_unit(settings(organization), lambda: store.add(open_export))
    failed = asked(organization, ben, RequestKind.EXPORT, T0 - dt.timedelta(days=900))
    for _ in range(5):
        failed.take_export(T0)
        failed.fail_try()
    await in_unit(settings(organization), lambda: store.add(failed))
    kept = await in_unit(settings(organization), lambda: store.get(organization.id, failed.id))
    assert kept is not None
    assert (kept.state, kept.attempts) == (RequestState.FAILED, 5)
    removed = await in_unit(
        settings(organization), lambda: store.delete_finished_before(organization.id, T0 + dt.timedelta(seconds=1))
    )
    left = await in_unit(settings(organization), lambda: store.list(organization.id, None, PageRequest.of(50, None)))
    assert removed == 3
    assert [row.id for row in left.items] == [open_export.id], "an open request is never removed"


async def seed_personal_data(baton: Any, org: Any, ben: uuid.UUID) -> dict[str, uuid.UUID]:
    """Ana's and Ben's rows in the tables the export reads."""
    ids = {name: uuid.uuid4() for name in ("token", "text", "ben_text", "inbox", "ben_inbox", "session", "import")}
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'lead')",
            org.id,
            org.team_id,
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO baton.tokens (org_id, id, kind, token_hash, subject_member_id, actor_agent_id, device_id, "
            "scopes, family_id, expires_at) VALUES ($1, $2, 'device', sha256(uuid_send($2::uuid)), $3, $4, $5, "
            "ARRAY['read'], $2, now() + interval '1 day')",
            org.id,
            ids["token"],
            org.member_id,
            org.agent_id,
            org.device_id,
        )
        for text_id, author, body in ((ids["text"], org.member_id, "Ana's note"), (ids["ben_text"], ben, "Ben's note")):
            await connection.execute(
                "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
                "VALUES ($1, $2, 'note', $3, $4::text, substring(sha256(convert_to($4::text, 'UTF8')) FROM 1 FOR 16), "
                "sha256(convert_to($4::text, 'UTF8')))",
                org.id,
                text_id,
                author,
                body,
            )
        for inbox_id, owner in ((ids["inbox"], org.member_id), (ids["ben_inbox"], ben)):
            await connection.execute(
                "INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, summary) "
                "VALUES ($1, $2, $3, 'notice', 'device', 'dev_x', 'A new device was registered')",
                org.id,
                inbox_id,
                owner,
            )
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, host_kind, liveness, trust, "
            "lease_end) VALUES ($1, $2, $3, $4, $5, 'claude-code', 'heartbeat', 'device_hook', "
            "now() + interval '1 hour')",
            org.id,
            ids["session"],
            org.member_id,
            org.agent_id,
            org.device_id,
        )
        identity_map = {
            "ana@laptop": {"member": encode("mbr", org.member_id)},
            "ben@desk": {"member": encode("mbr", ben)},
        }
        await connection.execute(
            "INSERT INTO baton.imports (org_id, id, source_system, source_ref, dry_run, identity_map, report, "
            "started_by_member_id) VALUES ($1, $2, 'devkit', 'fingerprint', false, $3::jsonb, $4::jsonb, $5)",
            org.id,
            ids["import"],
            json.dumps(identity_map),
            json.dumps({"unmapped_identities": ["ana@laptop", "eve@nas"], "counts": {}}),
            ben,
        )
    return ids


async def test_every_category_reads_only_the_members_records_and_no_hash(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_personal_data(baton, organization, ben)
    sources = [context.get_bean(source) for source in SOURCES]
    assert sorted(source.category for source in sources) == sorted(CATEGORIES)

    async def read() -> dict[str, list[dict[str, Any]]]:
        return {source.category: await source.records(organization.id, organization.member_id) for source in sources}

    data = await in_unit(settings(organization), read, read_only=True)
    assert [row["body"] for row in data["texts"]] == ["Ana's note"]
    assert [row["id"] for row in data["inbox"]] == [encode("inb", ids["inbox"])]
    assert [row["name"] for row in data["devices"]] == ["ana-mbp"]
    assert [row["host_kind"] for row in data["agents"]] == ["claude-code"]
    assert [row["host_kind"] for row in data["sessions"]] == ["claude-code"]
    (token,) = [row for row in data["tokens"] if row["record"] == "token"]
    assert (token["id"], token["scopes"]) == (encode("tok", ids["token"]), ["read"])
    assert not any("hash" in name for rows in data.values() for row in rows for name in row)
    teams = [row for row in data["identity"] if row["record"] == "team_membership"]
    assert [(row["team_name"], row["role"]) for row in teams] == [("Core", "lead")]
    (imported,) = data["imported"]
    assert imported["identities"] == ["ana@laptop"], "the map's other people stay out of Ana's export"
    assert data["coordination"] == [], "the organization's journal names no member yet"


async def test_her_inbox_items_carry_the_reason_a_person_gave_with_its_body_until_it_is_erased(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ana = organization.member_id
    ids = {name: uuid.uuid4() for name in ("break", "reassigned", "plain", "bens")}
    async with baton.transaction("baton_app", organization.id) as connection:
        given = await stored_text(connection, organization, ben, "Ben is away, so the review moves to Ana")
        erased = await stored_text(connection, organization, ben, "Ana takes the survey over", erased=True)
        bens = await stored_text(connection, organization, ben, "The coding moves to Ben")
        for minutes, (name, owner, kind, reason) in enumerate(
            (
                ("break", ana, "break", given),
                ("reassigned", ana, "delegated_item", erased),
                ("plain", ana, "notice", None),
                ("bens", ben, "handoff", bens),
            )
        ):
            await connection.execute(
                "INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, summary, "
                "reason_text_id, created_at) VALUES ($1, $2, $3, $4, 'item', 'itm_x', 'Work moved to you', $5, $6)",
                organization.id,
                ids[name],
                owner,
                kind,
                reason,
                T0 + dt.timedelta(minutes=minutes),
            )

    data = await every_category(context, organization, ana)

    assert [(row["id"], row["reason"]) for row in data["inbox"]] == [
        (
            encode("inb", ids["break"]),
            {"text_id": encode("txt", given), "body": "Ben is away, so the review moves to Ana"},
        ),
        (encode("inb", ids["reassigned"]), {"text_id": encode("txt", erased), "body": None}),
        (encode("inb", ids["plain"]), None),
    ], "whoever wrote the reason; its body null once erased; Ben's item and its reason are his"
    assert "The coding moves to Ben" not in json.dumps(data, default=str)


async def confirmation(
    baton: Any, org: Any, member_id: uuid.UUID, summary: str, path: str = "/v1/items/itm_x:transition"
) -> uuid.UUID:
    """A person confirmation the member approved, with its summary text and its query and body digests."""
    confirmation_id, summary_id = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'confirmation_summary', $3, $4::text, "
            "substring(sha256(convert_to($4::text, 'UTF8')) FROM 1 FOR 16), sha256(convert_to($4::text, 'UTF8')))",
            org.id,
            summary_id,
            member_id,
            summary,
        )
        await connection.execute(
            "INSERT INTO baton.person_confirmations (org_id, id, member_id, device_id, operation, method, path, "
            "query_sha256, body_sha256, summary_text_id, state, expires_at, decided_at) VALUES ($1, $2, $3, $4, "
            "'transitionItem', 'POST', $6, sha256(''::bytea), sha256('{}'::bytea), $5, "
            "'approved', now() + interval '5 minutes', now())",
            org.id,
            confirmation_id,
            member_id,
            org.device_id,
            summary_id,
            path,
        )
    return confirmation_id


async def test_a_members_export_lists_their_person_confirmations_without_the_digests(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    anas = await confirmation(baton, organization, organization.member_id, "Move the survey item to done")
    await confirmation(baton, organization, ben, "Close Ben's plan")
    source = context.get_bean(PersonConfirmationRecords)

    records = await in_unit(
        settings(organization), lambda: source.records(organization.id, organization.member_id), read_only=True
    )

    (record,) = records
    assert (record["id"], record["device_id"], record["operation"], record["method"], record["state"]) == (
        encode("pcf", anas),
        encode("dev", organization.device_id),
        "transitionItem",
        "POST",
        "approved",
    )
    assert record["summary_text_id"].startswith("txt_")
    assert sorted(record) == [
        "created_at",
        "decided_at",
        "device_id",
        "expires_at",
        "id",
        "method",
        "operation",
        "path",
        "state",
        "summary",
        "summary_text_id",
        "used_at",
    ], "the query's and the body's digests stay out"


async def test_her_confirmations_carry_their_summary_until_a_member_their_path_names_is_erased(
    baton: Any, context: Any, organization: Any
) -> None:
    """The summary is baton's words for the change, as getPersonConfirmation showed them to her; one that names a
    member erased since (her deactivation of Ben, whose id its path holds) loses its body at his erasure, so neither
    her copy nor the console reads his name any more."""
    ben = await add_ben(baton, organization)
    own = await confirmation(baton, organization, organization.member_id, "Move the survey item to done")
    about_ben = await confirmation(
        baton,
        organization,
        organization.member_id,
        "Deactivate Ben",
        path=f"/v1/members/{encode('mbr', ben)}:deactivate",
    )
    sweep = context.get_bean(SqlErasureSweep)
    await in_unit(settings(organization), lambda: sweep.sweep(organization.id, ben, "former member 1"))
    source = context.get_bean(PersonConfirmationRecords)

    records = await in_unit(
        settings(organization), lambda: source.records(organization.id, organization.member_id), read_only=True
    )

    summaries = {record["id"]: record["summary"] for record in records}
    assert summaries == {encode("pcf", own): "Move the survey item to done", encode("pcf", about_ben): None}


async def add_text(connection: Any, org: Any, text_id: uuid.UUID, author: uuid.UUID, body: str) -> None:
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'reason', $3, $4::text, substring(sha256(convert_to($4::text, 'UTF8')) FROM 1 FOR 16), "
        "sha256(convert_to($4::text, 'UTF8')))",
        org.id,
        text_id,
        author,
        body,
    )


async def seed_sign_in_and_work_records(baton: Any, org: Any, ben: uuid.UUID) -> dict[str, uuid.UUID]:
    """Ana's and Ben's sign-in records, delegations, away periods and runner subjects. Ben, an admin too, made the
    link that moves Ana's sign-in; Ana made the one that moves Ben's."""
    ana = org.member_id
    names = ("provider", "link", "bens_link", "link_ana_made", "test", "bens_test", "account", "delegation")
    ids = {name: uuid.uuid4() for name in (*names, "bens_delegation", "away", "bens_away", "environment")}
    texts = {name: uuid.uuid4() for name in ("reason", "bens_reason", "ana_made", "note", "bens_note")}
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET org_role = 'admin' WHERE org_id = $1 AND id = $2", org.id, ben
        )
        await connection.execute(
            "INSERT INTO baton.identity_providers (org_id, id, kind, name, status, issuer, client_id, "
            "secret_ciphertext, secret_nonce, secret_key_id, secret_last4, secret_ends_on, secret_set_at, groups_from, "
            "created_by_member_id) VALUES ($1, $2, 'oidc', 'Company sign-in', 'off', $3, 'baton-console', "
            "$4, $5, 'k1', 'wxyz', current_date + 365, now(), 'none', $6)",
            org.id,
            ids["provider"],
            f"https://login.{org.slug}.test/oidc",
            b"ciphertext",
            b"n" * 12,
            ana,
        )
        for name, author, body in (
            ("reason", ben, "Ana's laptop moves to the company sign-in"),
            ("bens_reason", ben, "Ben's account moves to the company sign-in"),
            ("ana_made", ana, "Ben moves to the company sign-in"),
            ("note", ben, "Ana is at the field interviews"),
            ("bens_note", ben, "Ben is away"),
        ):
            await add_text(connection, org, texts[name], author, body)
        for minutes, link, member_id, made_by, reason, state in (
            (1, "link", ana, ben, "reason", "open"),
            (2, "bens_link", ben, ben, "bens_reason", "revoked"),
            (3, "link_ana_made", ben, ana, "ana_made", "open"),
        ):
            await connection.execute(
                "INSERT INTO baton.identity_links (org_id, id, member_id, provider_id, state, created_by_member_id, "
                "reason_text_id, created_at, expires_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8::timestamptz, "
                "$8::timestamptz + interval '7 days')",
                org.id,
                ids[link],
                member_id,
                ids["provider"],
                state,
                made_by,
                texts[reason],
                T0 + dt.timedelta(minutes=minutes),
            )
        for test, started_by, email in (("test", ana, f"ana@{org.slug}.test"), ("bens_test", ben, "ben@example.test")):
            await connection.execute(
                "INSERT INTO baton.identity_provider_tests (org_id, id, provider_id, of_settings, provider_version, "
                "state, arrived, started_by_member_id, ended_at) VALUES ($1, $2, $3, 'live', 1, 'passed', "
                "jsonb_build_object('email', $4::text), $5, now())",
                org.id,
                ids[test],
                ids["provider"],
                email,
                started_by,
            )
        for minutes, purpose, org_id, member_id, target, hint in (
            (1, "link", org.id, ana, ids["link"], None),
            (2, "sign_in", org.id, None, None, f"ANA@{org.slug}.test"),  # the email as she typed it
            (3, "sign_in", org.id, None, None, "ben@example.test"),
            (4, "sign_in", None, None, None, f"ana@{org.slug}.test"),  # no organization yet
            (5, "test", org.id, ben, ids["bens_test"], None),
        ):
            await connection.execute(
                "INSERT INTO baton.console_login_attempts (state_hash, nonce, code_verifier, purpose, org_id, "
                "member_id, target_id, login_hint, created_at) VALUES (sha256(uuid_send(gen_random_uuid())), "
                "repeat('n', 22), repeat('v', 43), $1, $2, $3, $4, $5, $6)",
                purpose,
                org_id,
                member_id,
                target,
                hint,
                T0 + dt.timedelta(minutes=minutes),
            )
        await connection.execute(
            "INSERT INTO baton.service_accounts (org_id, id, name, created_by) VALUES ($1, $2, 'survey-bot', $3)",
            org.id,
            ids["account"],
            ana,
        )
        for delegation, member_id in (("delegation", ana), ("bens_delegation", ben)):
            await connection.execute(
                "INSERT INTO baton.delegations (org_id, id, member_id, service_account_id, scopes, project_ids, "
                "expires_at) VALUES ($1, $2, $3, $4, ARRAY['read'], ARRAY[$5::uuid], now() + interval '1 day')",
                org.id,
                ids[delegation],
                member_id,
                ids["account"],
                org.project_id,
            )
        for away, member_id, note in (("away", ana, "note"), ("bens_away", ben, "bens_note")):
            await connection.execute(
                "INSERT INTO baton.member_away_periods (org_id, id, member_id, starts_on, ends_on, note_text_id) "
                "VALUES ($1, $2, $3, DATE '2027-01-04', DATE '2027-01-08', $4)",
                org.id,
                ids[away],
                member_id,
                texts[note],
            )
        await connection.execute(
            "INSERT INTO baton.runner_environments (org_id, id, platform, name, issuer, audience, jwks_uri, "
            "environment_claim, environment_value, member_claim, created_by_member_id) VALUES ($1, $2, "
            "'codex-cloud', 'Runners', 'https://issuer.example', 'baton', 'https://issuer.example/jwks', 'env', "
            "'research', 'sub', $3)",
            org.id,
            ids["environment"],
            ana,
        )
        for subject, member_id in (("ana-workload", ana), ("ben-workload", ben)):
            await connection.execute(
                "INSERT INTO baton.runner_member_subjects (org_id, environment_id, subject, member_id) "
                "VALUES ($1, $2, $3, $4)",
                org.id,
                ids["environment"],
                subject,
                member_id,
            )
    return ids


async def test_the_sign_in_records_delegations_away_periods_and_runner_subjects_of_the_member_are_hers_alone(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_sign_in_and_work_records(baton, organization, ben)
    sources = {source.category: context.get_bean(source) for source in SOURCES}

    async def read() -> dict[str, list[dict[str, Any]]]:
        return {name: await source.records(organization.id, organization.member_id) for name, source in sources.items()}

    data = await in_unit(settings(organization), read, read_only=True)

    def kind(category: str, record: str) -> list[dict[str, Any]]:
        return [row for row in data[category] if row["record"] == record]

    assert [
        (row["id"], row["created_by_member_id"], row["reason"]) for row in kind("sign_in_records", "identity_link")
    ] == [
        (encode("lnk", ids["link"]), encode("mbr", ben), "Ana's laptop moves to the company sign-in"),
        (
            encode("lnk", ids["link_ana_made"]),
            encode("mbr", organization.member_id),
            "Ben moves to the company sign-in",
        ),
    ]
    (test,) = kind("sign_in_records", "provider_test")
    assert (test["id"], test["arrived"]) == (encode("ipt", ids["test"]), {"email": f"ana@{organization.slug}.test"})
    attempts = kind("sign_in_records", "login_attempt")
    assert [(row["purpose"], row["identity_link_id"], row["login_hint"]) for row in attempts] == [
        ("link", encode("lnk", ids["link"]), None),
        ("sign_in", None, f"ANA@{organization.slug}.test"),
    ]
    (delegation,) = kind("tokens", "delegation")
    assert (delegation["id"], delegation["service_account_id"], delegation["project_ids"]) == (
        encode("dlg", ids["delegation"]),
        encode("sva", ids["account"]),
        [encode("prj", organization.project_id)],
    )
    (away,) = kind("identity", "away_period")
    assert (away["id"], away["starts_on"], away["ends_on"], away["note"]) == (
        encode("awy", ids["away"]),
        dt.date(2027, 1, 4),
        dt.date(2027, 1, 8),
        "Ana is at the field interviews",
    )
    (runner,) = kind("identity", "runner_subject")
    assert (runner["runner_environment_id"], runner["issuer"], runner["subject"]) == (
        encode("rne", ids["environment"]),
        "https://issuer.example",
        "ana-workload",
    )
    secrets = {"state_hash", "nonce", "code_verifier", "browser_hash", "broker_request"}
    assert not any(name in secrets for rows in data.values() for row in rows for name in row)


async def test_a_login_attempt_whose_hint_has_her_emails_key_is_hers_however_she_typed_it(
    baton: Any, context: Any, organization: Any
) -> None:
    """The hint compares as joining compares emails: trimmed, NFC and case-folded, so ``ß`` folds to ``ss``."""
    ana = organization.member_id
    slug = organization.slug
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET email = $3 WHERE org_id = $1 AND id = $2",
            organization.id,
            ana,
            f"ana.strauß@{slug}.test",
        )
        for minutes, hint in enumerate(
            (
                f"  ANA.STRAUSS@{slug.upper()}.TEST ",  # spaced, in capitals, and ß as SS
                f"ana.strausz@{slug}.test",  # another person
                f"ana.strauß@other-{slug}.test",  # another domain
            )
        ):
            await connection.execute(
                "INSERT INTO baton.console_login_attempts (state_hash, nonce, code_verifier, purpose, org_id, "
                "login_hint, created_at) VALUES (sha256(uuid_send(gen_random_uuid())), repeat('n', 22), "
                "repeat('v', 43), 'sign_in', $1, $2, $3)",
                organization.id,
                hint,
                T0 + dt.timedelta(minutes=minutes),
            )

    data = await every_category(context, organization, ana)

    assert [row["login_hint"] for row in records_of(data, "sign_in_records", "login_attempt")] == [
        f"  ANA.STRAUSS@{slug.upper()}.TEST "
    ]


async def test_a_session_of_the_member_or_on_their_behalf_is_exported_once(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    own, for_ana, bens = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        for session_id, member_id, on_behalf, started in (
            (own, organization.member_id, organization.member_id, T0),
            (for_ana, ben, organization.member_id, T0 + dt.timedelta(minutes=1)),
            (bens, ben, None, T0 + dt.timedelta(minutes=2)),
        ):
            await connection.execute(
                "INSERT INTO baton.sessions (org_id, id, member_id, on_behalf_member_id, agent_id, device_id, "
                "host_kind, liveness, trust, lease_end, started_at) VALUES ($1, $2, $3, $4, $5, $6, 'claude-code', "
                "'heartbeat', 'device_hook', now() + interval '1 hour', $7)",
                organization.id,
                session_id,
                member_id,
                on_behalf,
                organization.agent_id,
                organization.device_id,
                started,
            )
    source = context.get_bean(SessionRecords)
    rows = await in_unit(
        settings(organization),
        lambda: source.records(organization.id, organization.member_id),
        read_only=True,
    )
    assert [row["id"] for row in rows] == [encode("ses", own), encode("ses", for_ana)]


async def test_a_journal_entry_of_the_member_or_on_their_behalf_is_exported_once(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ana = organization.member_id
    journal = Journal(JournalRepository(), PostgresDatabaseClock())
    recorded: list[uuid.UUID] = []
    for member_id, on_behalf in ((ana, None), (ben, ana), (ana, ana), (ben, None)):
        attribution = Attribution(organization.id, TrustLevel.CONSOLE, member_id=member_id, on_behalf_of=on_behalf)

        async def record(attribution: Attribution = attribution) -> None:
            draft = EntryDraft("operation.reported", "org", organization.id, {"kind": "cleanup"})
            (entry,) = await journal.record(
                organization.id, ChainRef.organization(organization.id), [draft], attribution
            )
            recorded.append(entry.id)

        await in_unit(settings(organization), record)
    own, for_ana, both, _bens = recorded
    source = context.get_bean(CoordinationRecords)
    rows = await in_unit(settings(organization), lambda: source.records(organization.id, ana), read_only=True)
    entries = [row["id"] for row in rows if row["record"] == "journal_entry"]
    assert entries == [encode("jre", own), encode("jre", for_ana), encode("jre", both)]


async def test_the_profile_is_the_contracts_member_with_teams_capacity_and_capabilities(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
            organization.id,
            organization.team_id,
            organization.member_id,
        )
        await connection.execute(
            "UPDATE baton.members SET capacity = 7 WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.member_id,
        )
        for member_id, capability in (
            (organization.member_id, "writing"),
            (organization.member_id, "research"),
            (ben, "data"),
        ):
            await connection.execute(
                "INSERT INTO baton.member_capabilities (org_id, member_id, capability) VALUES ($1, $2, $3)",
                organization.id,
                member_id,
                capability,
            )
    profiles = context.get_bean(SqlMemberProfiles)
    profile = await in_unit(
        settings(organization), lambda: profiles.profile(organization.id, organization.member_id), read_only=True
    )
    hosts = await in_unit(
        settings(organization), lambda: profiles.host_kinds(organization.id, organization.member_id), read_only=True
    )
    assert profile is not None
    validate(json.loads(json.dumps(profile, default=lambda moment: moment.isoformat())), schema_named("Member"))
    assert (profile["display_name"], profile["teams"][0]["team"]["name"]) == ("Ana", "Core")
    assert (profile["capacity"], profile["capabilities"]) == (7, ["research", "writing"])
    assert hosts == frozenset({"claude-code"})
    assert await in_unit(settings(organization), lambda: profiles.profile(organization.id, uuid.uuid4())) is None


async def test_the_sweep_takes_the_members_search_and_idempotency_rows_and_renames_them_in_imports(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_personal_data(baton, organization, ben)
    async with baton.transaction("baton_app", organization.id) as connection:
        for author, title in ((organization.member_id, "Ana's item"), (ben, "Ben's item")):
            await connection.execute(
                "INSERT INTO baton.search_documents (org_id, kind, record_id, project_id, title, author_member_id) "
                "VALUES ($1, 'comment', $2, $3, $4, $5)",
                organization.id,
                uuid.uuid4(),
                organization.project_id,
                title,
                author,
            )
        for principal in (ids["token"], uuid.uuid4()):
            await connection.execute(
                "INSERT INTO baton.idempotency_keys (org_id, principal_id, key, method, route, body_sha256) "
                "VALUES ($1, $2, 'k1', 'POST', '/v1/data-requests', sha256('body'::bytea))",
                organization.id,
                principal,
            )
    sweep = context.get_bean(SqlErasureSweep)
    swept = await in_unit(
        settings(organization), lambda: sweep.sweep(organization.id, organization.member_id, "former member 4")
    )

    async with baton.transaction("baton_owner", organization.id, journaled=False) as connection:
        titles = await connection.fetch("SELECT title FROM baton.search_documents WHERE org_id = $1", organization.id)
        keys = await connection.fetch(
            "SELECT principal_id FROM baton.idempotency_keys WHERE org_id = $1", organization.id
        )
        row = await connection.fetchrow(
            "SELECT identity_map::text AS identity_map, report::text AS report FROM baton.imports WHERE id = $1",
            ids["import"],
        )
    assert (swept.search_documents, swept.idempotency_keys, swept.imports) == (1, 1, 1)
    assert [r["title"] for r in titles] == ["Ben's item"]
    assert ids["token"] not in [r["principal_id"] for r in keys]
    assert len(keys) == 1
    identity_map = json.loads(row["identity_map"])
    assert identity_map == {
        "former member 4": {"member": encode("mbr", organization.member_id)},
        "ben@desk": {"member": encode("mbr", ben)},
    }
    assert json.loads(row["report"])["unmapped_identities"] == ["former member 4", "eve@nas"]


# What the records of others say about her (D705, D708, D709): each kind below is in Ana's export and none of Ben's.


def records_of(data: dict[str, list[dict[str, Any]]], category: str, record: str) -> list[dict[str, Any]]:
    return [row for row in data[category] if row.get("record") == record]


def as_json(value: Any) -> Any:
    """A record as its export document holds it: times in ISO 8601."""
    return json.loads(json.dumps(value, default=lambda moment: moment.isoformat()))


async def every_category(context: Any, org: Any, member_id: uuid.UUID) -> dict[str, list[dict[str, Any]]]:
    sources = [context.get_bean(source) for source in SOURCES]

    async def read() -> dict[str, list[dict[str, Any]]]:
        return {source.category: await source.records(org.id, member_id) for source in sources}

    return await in_unit(settings(org), read, read_only=True)


async def stored_text(
    connection: Any, org: Any, author: uuid.UUID, body: str, field: str = "reason", *, erased: bool = False
) -> uuid.UUID:
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment, erased_at) "
        "VALUES ($1, $2, $3, $4, CASE WHEN NOT $6::boolean THEN $5::text END, CASE WHEN NOT $6::boolean THEN "
        "substring(sha256(convert_to($5::text, 'UTF8')) FROM 1 FOR 16) END, sha256(convert_to($5::text, 'UTF8')), "
        "CASE WHEN $6::boolean THEN now() END)",
        org.id,
        text_id,
        field,
        author,
        body,
        erased,
    )
    return text_id


async def team_of(connection: Any, org: Any, name: str, member_id: uuid.UUID) -> uuid.UUID:
    team_id = uuid.uuid4()
    await connection.execute("INSERT INTO baton.teams (org_id, id, name) VALUES ($1, $2, $3)", org.id, team_id, name)
    await connection.execute(
        "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
        org.id,
        team_id,
        member_id,
    )
    return team_id


async def team_project(connection: Any, org: Any, team_id: uuid.UUID, name: str) -> uuid.UUID:
    """A project that only its team sees."""
    project_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.projects (org_id, id, key, name, team_id, visibility) VALUES ($1, $2, $3, $4, $5, 'team')",
        org.id,
        project_id,
        f"seed-{project_id.hex[:8]}/{name}",
        name,
        team_id,
    )
    return project_id


async def work_item(
    connection: Any,
    org: Any,
    project_id: uuid.UUID,
    *,
    responsible: uuid.UUID | None = None,
    accountable: uuid.UUID | None = None,
    description: dict[str, uuid.UUID] | None = None,
    item_id: uuid.UUID | None = None,
    created_at: dt.datetime = T0,
) -> uuid.UUID:
    item_id = item_id or uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, assignee_member_id, "
        "accountable_member_id, description, created_at) VALUES ($1, $2, $3, 'task', $4, 'Interview round', 'ready', "
        "$5, $6, $7::jsonb, $8)",
        org.id,
        item_id,
        f"T-{item_id.hex[:12]}",
        project_id,
        responsible,
        accountable,
        json.dumps({name: str(text_id) for name, text_id in (description or {}).items()}),
        created_at,
    )
    return item_id


async def seed_identity_and_device_records(baton: Any, org: Any, ben: uuid.UUID) -> dict[str, uuid.UUID]:
    """Ana's and Ben's invitations, break-glass roles, project grants, connector revocations, and a login attempt of
    Ana's whose return page carries a device's user code."""
    ana = org.member_id
    ids = {name: uuid.uuid4() for name in ("accepted", "by_email", "bens_invitation")}
    async with baton.transaction("baton_app", org.id) as connection:
        ids["team"] = await team_of(connection, org, "Interviews", ben)
        ids["field"] = await team_project(connection, org, ids["team"], "field-study")
        ids["reason"] = await stored_text(connection, org, ben, "Ana reviews the interview guide")
        bens_reason = await stored_text(connection, org, ana, "Ben checks the survey data")
        for minutes, invitation, email, member_id in (
            (1, "accepted", f"ana@{org.slug}.test", ana),
            (2, "by_email", f"  Ana@{org.slug.upper()}.TEST ", None),  # her email in another case and spacing
            (3, "bens_invitation", "ben@example.test", ben),
        ):
            await connection.execute(
                "INSERT INTO baton.invitations (org_id, id, email, invited_by, team_id, team_role, expires_at, "
                "accepted_at, member_id, created_at) VALUES ($1, $2, $3, $4, $5, 'member', "
                "$6::timestamptz + interval '7 days', CASE WHEN $7::uuid IS NOT NULL THEN $6::timestamptz END, $7, $6)",
                org.id,
                ids[invitation],
                email,
                ben,
                ids["team"],
                T0 + dt.timedelta(minutes=minutes),
                member_id,
            )
        for member_id in (ana, ben):
            await connection.execute(
                "INSERT INTO baton.break_glass_admins (org_id, member_id) VALUES ($1, $2)", org.id, member_id
            )
        for project_id, member_id, granted_by, reason in (
            (ids["field"], ana, ben, ids["reason"]),
            (org.project_id, ben, ana, bens_reason),
        ):
            await connection.execute(
                "INSERT INTO baton.project_grants (org_id, project_id, member_id, role, granted_by, reason_text_id) "
                "VALUES ($1, $2, $3, 'viewer', $4, $5)",
                org.id,
                project_id,
                member_id,
                granted_by,
                reason,
            )
        for member_id, client in ((ana, "claude-ai"), (ben, "chatgpt")):
            await connection.execute(
                "INSERT INTO baton.connector_revocations (org_id, member_id, mcp_client_id, not_before) "
                "VALUES ($1, $2, $3, $4)",
                org.id,
                member_id,
                client,
                T0,
            )
        await connection.execute(
            "INSERT INTO baton.console_login_attempts (state_hash, nonce, code_verifier, purpose, org_id, member_id, "
            "return_to, created_at) VALUES (sha256(uuid_send(gen_random_uuid())), repeat('n', 22), repeat('v', 43), "
            "'sign_in', $1, $2, '/device?code=BCDF-GHJK#approve', $3)",
            org.id,
            ana,
            T0,
        )
    return ids


async def test_her_invitations_break_glass_role_grants_and_connector_revocations_are_hers_alone(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ana = organization.member_id
    ids = await seed_identity_and_device_records(baton, organization, ben)

    data = await every_category(context, organization, ana)

    invitations = records_of(data, "identity", "invitation")
    assert [(row["id"], row["email"], row["member_id"], row["invited_by"]) for row in invitations] == [
        (encode("inv", ids["accepted"]), f"ana@{organization.slug}.test", encode("mbr", ana), encode("mbr", ben)),
        (encode("inv", ids["by_email"]), f"  Ana@{organization.slug.upper()}.TEST ", None, encode("mbr", ben)),
    ], "the invitation she accepted, and one to her email in another case"
    assert sorted(invitations[0]) == [
        "accepted_at",
        "created_at",
        "email",
        "expires_at",
        "id",
        "invited_by",
        "member_id",
        "oidc_issuer",
        "oidc_subject",
        "org_role",
        "record",
        "team_id",
        "team_role",
    ]
    (glass,) = records_of(data, "identity", "break_glass_admin")
    assert sorted(glass) == ["named_at", "record"]
    assert isinstance(glass["named_at"], dt.datetime)
    (grant,) = records_of(data, "identity", "project_grant")
    assert isinstance(grant.pop("granted_at"), dt.datetime)
    assert grant == {
        "record": "project_grant",
        "project_id": encode("prj", ids["field"]),
        "project_name": "field-study",
        "role": "viewer",
        "granted_by": encode("mbr", ben),
        "reason_text_id": encode("txt", ids["reason"]),
        "reason": "Ana reviews the interview guide",
    }
    assert [row["record"] for row in data["devices"]] == ["device", "connector_revocation"]
    (revocation,) = records_of(data, "devices", "connector_revocation")
    assert revocation == {"record": "connector_revocation", "mcp_client_id": "claude-ai", "not_before": T0}
    (attempt,) = records_of(data, "sign_in_records", "login_attempt")
    assert attempt["return_to"] == "/device", "the page she was opening, without its query"
    assert "BCDF-GHJK" not in json.dumps(data, default=str), "a device's user code never reaches the export"


async def seed_mentions(baton: Any, org: Any, ben: uuid.UUID) -> dict[str, uuid.UUID]:
    """Ben's texts that mention Ana in each kind of source: the organization's project, a project of a team she is
    in, one she is granted, and one of Ben's team she cannot see; plus a mention of Ben and one of a team."""
    ana = org.member_id
    ids: dict[str, uuid.UUID] = {}
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET org_role = 'member' WHERE org_id = $1 AND id = $2", org.id, ana
        )
        interviews = await team_of(connection, org, "Interviews", ben)
        coders = await team_of(connection, org, "Coders", ana)
        ids["private"] = await team_project(connection, org, interviews, "interview-notes")
        ids["coding"] = await team_project(connection, org, coders, "coding")
        ids["granted"] = await team_project(connection, org, interviews, "consent-forms")
        await connection.execute(
            "INSERT INTO baton.project_grants (org_id, project_id, member_id, role, granted_by) "
            "VALUES ($1, $2, $3, 'viewer', $4)",
            org.id,
            ids["granted"],
            ana,
            ben,
        )
        texts = {}
        for name, body, field in (
            ("comment", "Ana, can you check the guide?", "comment"),
            ("goal", "Interview ten ward leads", "description"),
            ("scope", "Ask Ana for the consent form", "description"),
            ("draft", "First draft of the survey", "plan_body"),
            ("plan", "Ana owns the survey", "plan_body"),
            ("purpose", "A field study with Ana", "note_section"),
            ("next", "Ana finishes the coding", "context"),
            ("team_comment", "Ana codes the next batch", "comment"),
            ("granted_comment", "Ana signs the consent forms", "comment"),
            ("hidden", "Ana may not read this", "comment"),
        ):
            texts[name] = await stored_text(connection, org, ben, body, field)
        erased = await stored_text(connection, org, ben, "Old risks", "note_section", erased=True)
        ids["item"] = await work_item(
            connection, org, org.project_id, description={"goal": texts["goal"], "scope": texts["scope"]}
        )
        items = {"comment": ids["item"]}
        for name, project in (("team_comment", "coding"), ("granted_comment", "granted"), ("hidden", "private")):
            items[name] = await work_item(connection, org, ids[project])
        for name, item_id in items.items():
            ids[name] = uuid.uuid4()
            await connection.execute(
                "INSERT INTO baton.comments (org_id, id, item_id, author_member_id, text_id) "
                "VALUES ($1, $2, $3, $4, $5)",
                org.id,
                ids[name],
                item_id,
                ben,
                texts[name],
            )
        ids["plan"] = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.plans (org_id, id, human_id, kind, project_id, title, state, body_sha256, "
            "current_version) VALUES ($1, $2, $3, 'plan', $4, 'Field survey', 'draft', sha256('plan'::bytea), 2)",
            org.id,
            ids["plan"],
            f"P-{ids['plan'].hex[:12]}",
            org.project_id,
        )
        revised = await stored_text(connection, org, ben, "Ana takes the survey over")
        for version, body, reason in ((1, "draft", None), (2, "plan", revised)):
            await connection.execute(
                "INSERT INTO baton.plan_revisions (org_id, plan_id, version, body_text_id, body_sha256, body_changed, "
                "reason_text_id) VALUES ($1, $2, $3, $4, sha256('plan'::bytea), true, $5)",
                org.id,
                ids["plan"],
                version,
                texts[body],
                reason,
            )
        for section, text_id in (("purpose", texts["purpose"]), ("current_state", erased)):
            await connection.execute(
                "INSERT INTO baton.note_sections (org_id, project_id, section, text_id) VALUES ($1, $2, $3, $4)",
                org.id,
                org.project_id,
                section,
                text_id,
            )
        ids["handoff"] = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, "
            "receiver_member_id, context, expires_at) VALUES ($1, $2, $3, 'member', $4, 'member', $5, $6::jsonb, "
            "now() + interval '16 hours')",
            org.id,
            ids["handoff"],
            org.project_id,
            ben,
            ana,
            json.dumps({"next_steps": str(texts["next"])}),
        )
        for minutes, source_type, source, member_id, team_id in (
            (1, "comment", ids["comment"], ana, None),
            (2, "item", ids["item"], ana, None),
            (3, "plan_revision", ids["plan"], ana, None),
            (4, "note_section", org.project_id, ana, None),
            (5, "handoff", ids["handoff"], ana, None),
            (6, "comment", ids["team_comment"], ana, None),
            (7, "comment", ids["granted_comment"], ana, None),
            (8, "comment", ids["hidden"], ana, None),
            (9, "comment", ids["comment"], ben, None),
            (10, "comment", ids["comment"], None, coders),
        ):
            await connection.execute(
                "INSERT INTO baton.mentions (org_id, id, source_type, source_id, member_id, team_id, created_at) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7)",
                org.id,
                uuid.uuid4(),
                source_type,
                source,
                member_id,
                team_id,
                T0 + dt.timedelta(minutes=minutes),
            )
    return ids


def mention_rows(data: dict[str, list[dict[str, Any]]]) -> list[tuple[Any, ...]]:
    return [
        (
            row["source_type"],
            row["source_id"],
            row["project_id"],
            row["withheld"],
            None if row["source_texts"] is None else [(text["field"], text["body"]) for text in row["source_texts"]],
        )
        for row in records_of(data, "texts", "mention")
    ]


async def test_each_mention_of_her_holds_its_sources_texts_unless_she_may_not_read_its_project(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ana = organization.member_id
    ids = await seed_mentions(baton, organization, ben)
    project = encode("prj", organization.project_id)

    data = await every_category(context, organization, ana)

    assert mention_rows(data) == [
        ("comment", encode("cmt", ids["comment"]), project, None, [("comment", "Ana, can you check the guide?")]),
        (
            "item",
            encode("itm", ids["item"]),
            project,
            None,
            [("description", "Interview ten ward leads"), ("description", "Ask Ana for the consent form")],
        ),
        ("plan_revision", encode("pln", ids["plan"]), project, None, [("plan_body", "Ana owns the survey")]),
        (
            "note_section",
            project,
            project,
            None,
            [("note_section", None), ("note_section", "A field study with Ana")],
        ),
        ("handoff", encode("hof", ids["handoff"]), project, None, [("context", "Ana finishes the coding")]),
        (
            "comment",
            encode("cmt", ids["team_comment"]),
            encode("prj", ids["coding"]),
            None,
            [("comment", "Ana codes the next batch")],
        ),
        (
            "comment",
            encode("cmt", ids["granted_comment"]),
            encode("prj", ids["granted"]),
            None,
            [("comment", "Ana signs the consent forms")],
        ),
        ("comment", encode("cmt", ids["hidden"]), encode("prj", ids["private"]), "project_access", None),
    ]
    mentions = records_of(data, "texts", "mention")
    assert sorted(mentions[0]) == [
        "created_at",
        "project_id",
        "record",
        "source_id",
        "source_texts",
        "source_type",
        "withheld",
    ]
    assert all(
        text["text_id"].startswith("txt_") for row in mentions if row["source_texts"] for text in row["source_texts"]
    )
    assert "Ana may not read this" not in json.dumps(data, default=str)
    assert all(row["record"] in {"text", "mention"} for row in data["texts"])

    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET status = 'deactivated' WHERE org_id = $1 AND id = $2", organization.id, ana
        )
    former = await every_category(context, organization, ana)
    assert {row[3] for row in mention_rows(former)} == {"project_access"}, "a former member reads no project"
    assert {row[4] for row in mention_rows(former)} == {None}


# Mentions whose source has no project, or that only some of the project's readers read (D718): an initiative's
# item, comment and plan, which her projects in the initiative open; handoffs, which only their parties read; and
# sources that are gone.


async def add_initiative(connection: Any, org: Any, slug: str, *members: tuple[uuid.UUID, bool]) -> uuid.UUID:
    """An initiative whose workstreams are ``members``: each a project and whether it left the initiative."""
    initiative_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.initiatives (org_id, id, slug, name) VALUES ($1, $2, $3, $3)", org.id, initiative_id, slug
    )
    for project_id, left in members:
        await connection.execute(
            "INSERT INTO baton.initiative_projects (org_id, initiative_id, project_id, left_at) "
            "VALUES ($1, $2, $3, CASE WHEN $4::boolean THEN now() END)",
            org.id,
            initiative_id,
            project_id,
            left,
        )
    return initiative_id


async def seed_withheld_mentions(baton: Any, org: Any, ben: uuid.UUID) -> dict[str, uuid.UUID]:
    """Ben's texts that mention Ana, a member who reads the organization's project and her team's ``coding``, never
    Ben's ``interview-notes``: items, a comment and a plan of initiatives; handoffs between others, to her, decided
    by her and to teams she is in; and mentions whose sources are gone."""
    ana = org.member_id
    ids: dict[str, uuid.UUID] = {}
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET org_role = 'member' WHERE org_id = $1 AND id = $2", org.id, ana
        )
        interviews = await team_of(connection, org, "Interviews", ben)
        coders = await team_of(connection, org, "Coders", ana)
        reviewers = await team_of(connection, org, "Reviewers", ben)
        await connection.execute(
            "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'viewer')",
            org.id,
            reviewers,
            ana,
        )
        private = await team_project(connection, org, interviews, "interview-notes")
        coding = await team_project(connection, org, coders, "coding")
        inquiry = await add_initiative(connection, org, "inquiry", (private, False))
        survey = await add_initiative(connection, org, "survey", (private, False), (coding, False))
        archive = await add_initiative(connection, org, "archive", (private, False), (coding, True))
        for name, project, initiative, body in (
            ("inquiry_item", None, inquiry, "Ana is on the inquiry shortlist"),
            ("survey_item", None, survey, "Ana runs the survey kickoff"),
            ("archive_item", None, archive, "Ana archived the old survey"),
            ("mixed_item", org.project_id, inquiry, "Ana drafts the brief"),
        ):
            goal = await stored_text(connection, org, ben, body, "description")
            ids[name] = uuid.uuid4()
            await connection.execute(
                "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, initiative_id, title, state, "
                "description) VALUES ($1, $2, $3, 'task', $4, $5, 'Inquiry work', 'ready', $6::jsonb)",
                org.id,
                ids[name],
                f"T-{ids[name].hex[:12]}",
                project,
                initiative,
                json.dumps({"goal": str(goal)}),
            )
        remark = await stored_text(connection, org, ben, "Ana tops the inquiry list", "comment")
        ids["inquiry_comment"] = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.comments (org_id, id, item_id, author_member_id, text_id) VALUES ($1, $2, $3, $4, $5)",
            org.id,
            ids["inquiry_comment"],
            ids["inquiry_item"],
            ben,
            remark,
        )
        plan_body = await stored_text(connection, org, ben, "Ana leads the inquiry plan", "plan_body")
        ids["inquiry_plan"] = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.plans (org_id, id, human_id, kind, initiative_id, title, state, body_sha256, "
            "current_version) VALUES ($1, $2, $3, 'plan', $4, 'Inquiry plan', 'draft', sha256('plan'::bytea), 1)",
            org.id,
            ids["inquiry_plan"],
            f"P-{ids['inquiry_plan'].hex[:12]}",
            inquiry,
        )
        await connection.execute(
            "INSERT INTO baton.plan_revisions (org_id, plan_id, version, body_text_id, body_sha256, body_changed) "
            "VALUES ($1, $2, 1, $3, sha256('plan'::bytea), true)",
            org.id,
            ids["inquiry_plan"],
            plan_body,
        )
        for name, project, receiver, team, decided_by in (
            ("loose", None, ben, None, None),
            ("in_project", org.project_id, ben, None, None),
            ("to_her", org.project_id, ana, None, None),
            ("decided", org.project_id, ben, None, ana),
            ("to_coders", org.project_id, None, coders, None),
            ("to_reviewers", org.project_id, None, reviewers, None),
        ):
            body = await stored_text(connection, org, ben, f"Ana's contract ends in March ({name})", "context")
            ids[name] = uuid.uuid4()
            await connection.execute(
                "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, "
                "receiver_member_id, receiver_team_id, state, decided_at, decided_by_member_id, context, expires_at) "
                "VALUES ($1, $2, $3, 'member', $4, CASE WHEN $6::uuid IS NULL THEN 'member' ELSE 'team' END, $5, $6, "
                "CASE WHEN $7::uuid IS NULL THEN 'proposed' ELSE 'accepted' END, CASE WHEN $7::uuid IS NOT NULL "
                "THEN now() END, $7, $8::jsonb, now() + interval '16 hours')",
                org.id,
                ids[name],
                project,
                ben,
                receiver,
                team,
                decided_by,
                json.dumps({"next_steps": str(body)}),
            )
        ids["gone_comment"], ids["gone_project"] = uuid.uuid4(), uuid.uuid4()
        for minutes, (source_type, name) in enumerate(
            (
                ("item", "inquiry_item"),
                ("item", "survey_item"),
                ("item", "archive_item"),
                ("item", "mixed_item"),
                ("comment", "inquiry_comment"),
                ("plan_revision", "inquiry_plan"),
                ("handoff", "loose"),
                ("handoff", "in_project"),
                ("handoff", "to_her"),
                ("handoff", "decided"),
                ("handoff", "to_coders"),
                ("handoff", "to_reviewers"),
                ("comment", "gone_comment"),
                ("note_section", "gone_project"),
            ),
            start=1,
        ):
            await connection.execute(
                "INSERT INTO baton.mentions (org_id, id, source_type, source_id, member_id, created_at) "
                "VALUES ($1, $2, $3, $4, $5, $6)",
                org.id,
                uuid.uuid4(),
                source_type,
                ids[name],
                ana,
                T0 + dt.timedelta(minutes=minutes),
            )
    return ids


def mention_of(data: dict[str, list[dict[str, Any]]], prefix: str, source: uuid.UUID) -> tuple[Any, Any]:
    """The withheld reason and the texts, as field and body, of her mention in ``source``."""
    (row,) = [row for row in records_of(data, "texts", "mention") if row["source_id"] == encode(prefix, source)]
    texts = row["source_texts"]
    return row["withheld"], None if texts is None else [(text["field"], text["body"]) for text in texts]


async def test_an_initiative_item_she_may_not_read_is_withheld(baton: Any, context: Any, organization: Any) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_withheld_mentions(baton, organization, ben)

    data = await every_category(context, organization, organization.member_id)

    assert mention_of(data, "itm", ids["inquiry_item"]) == ("project_access", None)
    assert "inquiry shortlist" not in json.dumps(data, default=str)


async def test_a_comment_on_that_item_and_a_plan_of_that_initiative_are_withheld_too(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_withheld_mentions(baton, organization, ben)

    data = await every_category(context, organization, organization.member_id)

    assert mention_of(data, "cmt", ids["inquiry_comment"]) == ("project_access", None)
    assert mention_of(data, "pln", ids["inquiry_plan"]) == ("project_access", None)
    serialized = json.dumps(data, default=str)
    assert "inquiry list" not in serialized
    assert "inquiry plan" not in serialized


async def test_an_initiative_item_is_hers_when_she_reads_one_of_its_current_projects(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_withheld_mentions(baton, organization, ben)

    data = await every_category(context, organization, organization.member_id)

    assert mention_of(data, "itm", ids["survey_item"]) == (None, [("description", "Ana runs the survey kickoff")])


async def test_a_project_that_left_the_initiative_no_longer_opens_its_items(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_withheld_mentions(baton, organization, ben)

    data = await every_category(context, organization, organization.member_id)

    assert mention_of(data, "itm", ids["archive_item"]) == ("project_access", None)


async def test_an_item_with_a_project_she_reads_follows_its_project_not_its_initiative(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_withheld_mentions(baton, organization, ben)

    data = await every_category(context, organization, organization.member_id)

    assert mention_of(data, "itm", ids["mixed_item"]) == (None, [("description", "Ana drafts the brief")])


async def test_a_projectless_handoff_between_others_is_withheld(baton: Any, context: Any, organization: Any) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_withheld_mentions(baton, organization, ben)

    data = await every_category(context, organization, organization.member_id)

    assert mention_of(data, "hof", ids["loose"]) == ("parties_only", None)


async def test_a_handoff_between_others_in_a_project_she_reads_is_withheld(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_withheld_mentions(baton, organization, ben)

    data = await every_category(context, organization, organization.member_id)

    assert mention_of(data, "hof", ids["in_project"]) == ("parties_only", None)
    assert "(in_project)" not in json.dumps(data, default=str)


async def test_the_decider_and_the_members_of_a_receiving_team_read_a_handoff_and_its_viewers_do_not(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_withheld_mentions(baton, organization, ben)

    data = await every_category(context, organization, organization.member_id)

    assert mention_of(data, "hof", ids["to_her"]) == (None, [("context", "Ana's contract ends in March (to_her)")])
    assert mention_of(data, "hof", ids["decided"]) == (None, [("context", "Ana's contract ends in March (decided)")])
    assert mention_of(data, "hof", ids["to_coders"]) == (
        None,
        [("context", "Ana's contract ends in March (to_coders)")],
    )
    assert mention_of(data, "hof", ids["to_reviewers"]) == ("parties_only", None), "a viewer of the receiving team"


async def test_a_mention_whose_source_is_gone_is_withheld_as_source_missing(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_withheld_mentions(baton, organization, ben)

    data = await every_category(context, organization, organization.member_id)

    assert mention_of(data, "cmt", ids["gone_comment"]) == ("source_missing", None)
    assert mention_of(data, "prj", ids["gone_project"]) == ("source_missing", None)


async def test_a_former_member_reads_no_initiative_item(baton: Any, context: Any, organization: Any) -> None:
    ben = await add_ben(baton, organization)
    ids = await seed_withheld_mentions(baton, organization, ben)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET status = 'deactivated' WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.member_id,
        )

    data = await every_category(context, organization, organization.member_id)

    assert mention_of(data, "itm", ids["inquiry_item"]) == ("project_access", None)
    assert mention_of(data, "itm", ids["survey_item"]) == ("project_access", None)
    assert mention_of(data, "hof", ids["to_her"]) == ("project_access", None), "a handoff she was a party to too"


async def test_the_journal_entries_others_made_about_her_and_her_refused_sign_ins_are_hers_alone(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ana = organization.member_id
    async with baton.transaction("baton_app", organization.id) as connection:
        team = await team_of(connection, organization, "Interviews", ben)
    journal = Journal(JournalRepository(), PostgresDatabaseClock())
    provider = uuid.uuid4()
    unlinked_reason = TextField("reason", "Ana's old laptop identity is retired", ben)

    def refusal(attempt: str, member_id: uuid.UUID) -> EntryDraft:
        payload = {"attempt": attempt, "purpose": "sign_in", "provider": str(provider), "reason": "not_a_member"}
        return EntryDraft("sign_in.refused", "identity_provider", provider, payload | {"member": str(member_id)})

    drafts: list[tuple[uuid.UUID | None, EntryDraft]] = [
        (ben, EntryDraft("member.identity_unlinked", "member", ana, {"reason": "retired"}, (unlinked_reason,))),
        (ben, EntryDraft("team.member_added", "team", team, {"member": str(ana), "role": "member"})),
        (ben, EntryDraft("team.member_added", "team", team, {"member": str(ben), "role": "lead"})),
        (ana, EntryDraft("member.role_changed", "member", ana, {"org_role": "member"})),
        (None, refusal("attempt-1", ana)),
        (None, refusal("attempt-2", ben)),
    ]
    recorded: list[uuid.UUID] = []
    for by, draft in drafts:
        attribution = (
            Attribution.system(organization.id)
            if by is None
            else Attribution(organization.id, TrustLevel.CONSOLE, member_id=by)
        )

        async def record(draft: EntryDraft = draft, attribution: Attribution = attribution) -> None:
            (entry,) = await journal.record(
                organization.id, ChainRef.organization(organization.id), [draft], attribution
            )
            recorded.append(entry.id)

        await in_unit(settings(organization), record)
    unlinked, added, _, own, refused, _ = recorded

    data = await every_category(context, organization, ana)

    about = records_of(data, "coordination", "journal_entry_about")
    assert [(row["id"], row["type"], row["member_id"]) for row in about] == [
        (encode("jre", unlinked), "member.identity_unlinked", encode("mbr", ben)),
        (encode("jre", added), "team.member_added", encode("mbr", ben)),
    ], "by her member record and by payload.member, never a refused sign-in or what she made herself"
    assert sorted(about[0]) == [
        "id",
        "member_id",
        "on_behalf_member_id",
        "payload",
        "project_id",
        "record",
        "recorded_at",
        "subject_id",
        "subject_type",
        "texts",
        "trust",
        "type",
    ], "never the other person's agent, device or session"
    (text,) = about[0]["texts"]
    assert (text["field"], text["body"]) == ("reason", "Ana's old laptop identity is retired")
    assert text["text_id"].startswith("txt_")
    assert about[1]["texts"] == []
    assert [row["id"] for row in records_of(data, "coordination", "journal_entry")] == [encode("jre", own)]
    (refusal_record,) = records_of(data, "sign_in_records", "refused_sign_in")
    assert isinstance(refusal_record.pop("recorded_at"), dt.datetime)
    assert refusal_record == {
        "record": "refused_sign_in",
        "entry_id": encode("jre", refused),
        "attempt": "attempt-1",
        "purpose": "sign_in",
        "provider": encode("idp", provider),
        "reason": "not_a_member",
    }


async def test_an_admins_read_of_her_history_is_in_her_copy_with_the_reason_the_admin_gave(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    read = HistoryRead(
        subject_member_id=organization.member_id,
        operation=HistoryOperation.LIST_SESSIONS,
        filters=("member",),
        reader_role=OrgRole.ADMIN,
        reason="Checking Ana's sessions for the incident review",
        reader_member_id=ben,
    )
    journal = Journal(JournalRepository(), PostgresDatabaseClock())

    async def record() -> uuid.UUID:
        (entry,) = await journal.record(
            organization.id,
            ChainRef.organization(organization.id),
            [read.entry()],
            Attribution(organization.id, TrustLevel.CONSOLE, member_id=ben),
        )
        return entry.id

    entry_id = await in_unit(settings(organization), record)

    data = await every_category(context, organization, organization.member_id)

    (about,) = records_of(data, "coordination", "journal_entry_about")
    assert (about["id"], about["type"], about["member_id"]) == (
        encode("jre", entry_id),
        "access.member_history_read",
        encode("mbr", ben),
    )
    assert about["payload"]["reader_role"] == "admin"
    assert [(text["field"], text["body"]) for text in about["texts"]] == [
        ("reason", "Checking Ana's sessions for the incident review")
    ]


async def seed_data_requests(baton: Any, org: Any, ben: uuid.UUID) -> dict[str, uuid.UUID]:
    """Ana's completed export with its artifact, her erasure an admin refused, Ben's export, and an erasure Ana
    approved about Ben."""
    ana = org.member_id
    ids = {name: uuid.uuid4() for name in ("export", "erasure", "bens_export", "about_ben")}
    async with baton.transaction("baton_app", org.id) as connection:
        ids["refusal"] = await stored_text(connection, org, ben, "A legal hold covers the survey records")
        await connection.execute(
            "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, due_at, "
            "completed_at, artifact, artifact_ref_hash, download_until, attempts, created_at) "
            "VALUES ($1, $2, 'export', $3, $3, 'completed', $4, $5, "
            "convert_to('{\"copy\": \"artifact-body-7\"}', 'UTF8'), sha256('ref'::bytea), $6, 1, $7)",
            org.id,
            ids["export"],
            ana,
            T0 + dt.timedelta(hours=1),
            T0 + dt.timedelta(hours=2),
            T0 + dt.timedelta(hours=26),
            T0,
        )
        for minutes, name, member_id, requested_by, state, approved_by, refusal in (
            (1, "erasure", ana, ben, "refused", None, ids["refusal"]),
            (2, "bens_export", ben, ben, "requested", None, None),
            (3, "about_ben", ben, ana, "approved", ana, None),
        ):
            kind = "export" if name == "bens_export" else "erasure"
            await connection.execute(
                "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, "
                "approved_by_member_id, due_at, refusal_text_id, created_at) VALUES ($1, $2, $3, $4, $5, $6, $7, "
                "$8::timestamptz + interval '30 days', $9, $8)",
                org.id,
                ids[name],
                kind,
                member_id,
                requested_by,
                state,
                approved_by,
                T0 + dt.timedelta(minutes=minutes),
                refusal,
            )
    return ids


async def test_her_data_protection_requests_are_hers_alone_and_never_carry_the_artifact(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ana = organization.member_id
    ids = await seed_data_requests(baton, organization, ben)

    data = await every_category(context, organization, ana)

    assert data["data_requests"] == [
        {
            "id": encode("dsr", ids["export"]),
            "kind": "export",
            "state": "completed",
            "requested_by": encode("mbr", ana),
            "approved_by": None,
            "due_at": T0 + dt.timedelta(hours=1),
            "completed_at": T0 + dt.timedelta(hours=2),
            "download_until": T0 + dt.timedelta(hours=26),
            "downloaded_at": None,
            "attempts": 1,
            "created_at": T0,
            "refusal_reason": None,
        },
        {
            "id": encode("dsr", ids["erasure"]),
            "kind": "erasure",
            "state": "refused",
            "requested_by": encode("mbr", ben),
            "approved_by": None,
            "due_at": T0 + dt.timedelta(minutes=1, days=30),
            "completed_at": None,
            "download_until": None,
            "downloaded_at": None,
            "attempts": 0,
            "created_at": T0 + dt.timedelta(minutes=1),
            "refusal_reason": "A legal hold covers the survey records",
        },
    ], "a request she approved about Ben is his"
    for record in data["data_requests"]:
        validate(as_json(record), schema_named("MemberExportDataRequest"))
    assert "artifact-body-7" not in json.dumps(data, default=str)


async def test_the_work_that_names_her_now_is_listed_by_record_and_role_as_references_only(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    ana = organization.member_id
    project = organization.project_id
    names = ("item", "bens_item", "session", "step", "handoff", "request", "decision", "plan", "initiative", "lesson")
    ids = {name: uuid.uuid4() for name in names}
    ids["bens_run"], ids["run"] = sorted(uuid.uuid4() for _ in range(2))
    async with baton.transaction("baton_app", organization.id) as connection:
        team = await team_of(connection, organization, "Interviews", ben)
        words = await stored_text(connection, organization, ben, "Interview the ward leads")
        await work_item(connection, organization, project, responsible=ana, accountable=ana, item_id=ids["item"])
        await work_item(connection, organization, project, responsible=ben, accountable=ben, item_id=ids["bens_item"])
        for minutes, role, member_id, team_id in (
            (1, "consulted", ana, None),
            (2, "informed", None, team),
            (3, "informed", ben, None),
        ):
            await connection.execute(
                "INSERT INTO baton.work_item_roles (org_id, item_id, role, member_id, team_id, created_at) "
                "VALUES ($1, $2, $3, $4, $5, $6)",
                organization.id,
                ids["item"],
                role,
                member_id,
                team_id,
                T0 + dt.timedelta(minutes=minutes),
            )
        for member_id in (ana, ben):
            await connection.execute(
                "INSERT INTO baton.watchers (org_id, item_id, member_id, created_at) VALUES ($1, $2, $3, $4)",
                organization.id,
                ids["item"],
                member_id,
                T0 + dt.timedelta(minutes=4),
            )
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, host_kind, liveness, trust, "
            "lease_end) VALUES ($1, $2, $3, $4, $5, 'claude-code', 'heartbeat', 'device_hook', "
            "now() + interval '1 hour')",
            organization.id,
            ids["session"],
            ana,
            organization.agent_id,
            organization.device_id,
        )
        for run, owner, minutes, ended_by in (("run", ana, 5, None), ("bens_run", ben, 6, ana)):
            ended_at = T0 + dt.timedelta(minutes=7) if ended_by is not None else None
            await connection.execute(
                "INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, "
                "started_at, state, ended_at, ended_by_member_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
                organization.id,
                ids[run],
                ids["session"],
                owner,
                project,
                words,
                T0 + dt.timedelta(minutes=minutes),
                "running" if ended_at is None else "ended",
                ended_at,
                ended_by,
            )
        await connection.execute(
            "INSERT INTO baton.run_steps (org_id, id, run_id, number, name, assignee_member_id, accountable_member_id) "
            "VALUES ($1, $2, $3, 1, 'Code the interviews', $4, $4)",
            organization.id,
            ids["step"],
            ids["run"],
            ana,
        )
        for minutes, role, member_id in ((8, "informed", ana), (8, "consulted", ben)):
            await connection.execute(
                "INSERT INTO baton.run_step_roles (org_id, step_id, role, member_id, created_at) "
                "VALUES ($1, $2, $3, $4, $5)",
                organization.id,
                ids["step"],
                role,
                member_id,
                T0 + dt.timedelta(minutes=minutes),
            )
        await connection.execute(
            "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, "
            "receiver_member_id, context, expires_at, created_at) VALUES ($1, $2, $3, 'member', $4, 'member', $5, "
            "'{}'::jsonb, now() + interval '16 hours', $6)",
            organization.id,
            ids["handoff"],
            project,
            ben,
            ana,
            T0 + dt.timedelta(minutes=9),
        )
        await connection.execute(
            "INSERT INTO baton.requests (org_id, id, kind, project_id, from_member_id, to_member_id, text_id, due_at, "
            "from_trust, created_at) VALUES ($1, $2, 'question', $3, $4, $5, $6, now() + interval '2 days', 'console', "
            "$7)",
            organization.id,
            ids["request"],
            project,
            ben,
            ana,
            words,
            T0 + dt.timedelta(minutes=10),
        )
        await connection.execute(
            "INSERT INTO baton.decisions (org_id, id, project_id, question_text_id, options, recommended, mode, "
            "addressee_member_id, created_at) VALUES ($1, $2, $3, $4, "
            '\'[{"letter": "A", "text": "Go"}, {"letter": "B", "text": "Wait"}]\'::jsonb, \'A\', \'guided\', '
            "$5, $6)",
            organization.id,
            ids["decision"],
            project,
            words,
            ana,
            T0 + dt.timedelta(minutes=11),
        )
        await connection.execute(
            "INSERT INTO baton.plans (org_id, id, human_id, kind, project_id, title, state, body_sha256, "
            "owner_member_id, default_accountable_member_id, created_at) VALUES ($1, $2, $3, 'plan', $4, "
            "'Field survey', 'draft', sha256('plan'::bytea), $5, $5, $6)",
            organization.id,
            ids["plan"],
            f"P-{ids['plan'].hex[:12]}",
            project,
            ana,
            T0 + dt.timedelta(minutes=12),
        )
        await connection.execute(
            "INSERT INTO baton.initiatives (org_id, id, slug, name) VALUES ($1, $2, $3, 'Ward study')",
            organization.id,
            ids["initiative"],
            f"ward-{ids['initiative'].hex[:8]}",
        )
        await connection.execute(
            "INSERT INTO baton.initiative_projects (org_id, initiative_id, project_id, workstream_owner_member_id, "
            "joined_at) VALUES ($1, $2, $3, $4, $5)",
            organization.id,
            ids["initiative"],
            project,
            ana,
            T0 + dt.timedelta(minutes=13),
        )
        await connection.execute(
            "INSERT INTO baton.lessons (org_id, id, human_id, scope_kind, project_id, title, kind, severity, "
            "first_seen, last_seen, recorded_trust, confirmed_by_member_id, confirmed_at) VALUES ($1, $2, $3, "
            "'project', $4, 'Ask consent first', 'pitfall', 'low', DATE '2026-12-01', DATE '2026-12-02', 'console', "
            "$5, $6)",
            organization.id,
            ids["lesson"],
            f"L-{ids['lesson'].hex[:12]}",
            project,
            ana,
            T0 + dt.timedelta(minutes=14),
        )

    data = await every_category(context, organization, ana)

    def at(minutes: int) -> dt.datetime:
        return T0 + dt.timedelta(minutes=minutes)

    rows = data["named_in_work"]
    assert [(row["record"], row["id"], row["role"], row["named_at"]) for row in rows] == [
        ("decision", encode("dec", ids["decision"]), "addressee", at(11)),
        ("handoff", encode("hof", ids["handoff"]), "receiver", at(9)),
        ("item", encode("itm", ids["item"]), "accountable", T0),
        ("item", encode("itm", ids["item"]), "consulted", at(1)),
        ("item", encode("itm", ids["item"]), "responsible", T0),
        ("item", encode("itm", ids["item"]), "watcher", at(4)),
        ("lesson", encode("lsn", ids["lesson"]), "confirmed_by", at(14)),
        ("plan", encode("pln", ids["plan"]), "default_accountable", at(12)),
        ("plan", encode("pln", ids["plan"]), "owner", at(12)),
        ("progress_run", encode("run", ids["bens_run"]), "ended_by", at(7)),
        ("progress_run", encode("run", ids["run"]), "owner", at(5)),
        ("request", encode("req", ids["request"]), "receiver", at(10)),
        ("run_step", encode("stp", ids["step"]), "accountable", None),
        ("run_step", encode("stp", ids["step"]), "informed", at(8)),
        ("run_step", encode("stp", ids["step"]), "responsible", None),
        ("workstream", encode("ini", ids["initiative"]), "owner", at(13)),
    ], "every record that names her now, one per role; never Ben's, nor a team's"
    assert {row["project_id"] for row in rows} == {encode("prj", project)}
    for row in rows:
        validate(as_json(row), schema_named("MemberExportNamedRecord"))


async def test_the_whole_export_holds_every_category_as_the_contract_types_it_and_no_seeded_secret(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_ben(baton, organization)
    await seed_personal_data(baton, organization, ben)
    await seed_sign_in_and_work_records(baton, organization, ben)
    await seed_identity_and_device_records(baton, organization, ben)
    await seed_data_requests(baton, organization, ben)

    data = await every_category(context, organization, organization.member_id)

    assert list(data) == list(CATEGORIES)
    validate(as_json(data), {"$ref": "#/components/schemas/MemberDataExport/properties/data"})

    def leaves(value: Any) -> list[Any]:
        if isinstance(value, dict):
            return [leaf for item in value.values() for leaf in leaves(item)]
        if isinstance(value, list):
            return [leaf for item in value for leaf in leaves(item)]
        return [value]

    assert not [leaf for leaf in leaves(data) if isinstance(leaf, bytes | memoryview)], "no hash, cipher or artifact"
    serialized = json.dumps(data, default=str)
    for secret in ("BCDF-GHJK", "n" * 22, "v" * 43, "artifact-body-7"):
        assert secret not in serialized, secret
