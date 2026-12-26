"""What a person does with their data, through the whole served application on PostgreSQL 17 (ADR 0016 decision 7,
D55): Ana asks for a copy of her data in the console, the job prepares it, she downloads it once with the one-time
link (a second download answers 404); then she asks for her erasure, Ada (an admin who just signed in) approves it,
the job erases her, and her name, email, sign-in identity and texts are gone while the organization's journal still
verifies.

The job's take holds an export with a lease past its snapshot's limit and counts the try there (D661): two replicas
never read one export, and a replica that dies during the read has counted its try.

The organization is seeded in one unit that journals a real ``org.created`` entry, so its chain holds only sealed
entries and ``verifyJournal`` can walk it whole. Ana and Ada call through console sessions (cookie and CSRF), as the
console does.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
import pytest_asyncio
from pyfly.core import PyFlyApplication
from sqlalchemy import text

from baton_protocol.ids import encode
from baton_server.app import BatonApplication, configuration_path, create_application
from baton_server.journal.application.api import Journal
from baton_server.privacy.adapters.persistence.sources import DeviceRecords
from baton_server.privacy.application.jobs import RUN_REQUEST_ID, DataRequestJobs
from baton_server.privacy.application.work import ExportDue, Outcome
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.conftest import Running, environment
from packages.server.tests.mcp.support import free_port, serving
from packages.server.tests.web.support import schema_named, validate

ISSUER = "https://id.baton.test/realms/acme"
pytestmark = pytest.mark.asyncio(loop_scope="module")


@dataclass(frozen=True)
class Person:
    member_id: uuid.UUID
    cookie: str
    csrf: str

    def headers(self, **extra: str) -> dict[str, str]:
        return {"Cookie": f"baton_session={self.cookie}; baton_csrf={self.csrf}", "X-Baton-CSRF": self.csrf, **extra}


@dataclass(frozen=True)
class Acme:
    org_id: uuid.UUID
    ana: Person
    ada: Person


def _hash(value: str) -> bytes:
    return hashlib.sha256(value.encode("ascii")).digest()


SEED = (
    "INSERT INTO baton.organizations (id, slug, name, default_team_id) VALUES (:org, :slug, 'Acme', :team)",
    "INSERT INTO baton.teams (org_id, id, name) VALUES (:org, :team, 'Core')",
)
PERSON = (
    "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email) "
    "VALUES (:org, :member, 'person', 'active', :role, :name, :email)",
    "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES (:org, :team, :member, 'member')",
    "INSERT INTO baton.agents (org_id, id, member_id, host_kind) VALUES (:org, :agent, :member, 'direct')",
    "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, host_kind, liveness, trust, lease_end) "
    "VALUES (:org, :session, :member, :agent, 'direct', 'calls', 'console', now() + interval '12 hours')",
    "INSERT INTO baton.console_sessions (org_id, id, session_hash, csrf_hash, member_id, baton_session_id, "
    "expires_at, idle_expires_at, auth_time) VALUES (:org, :console, :cookie_hash, :csrf_hash, :member, :session, "
    "now() + interval '12 hours', now() + interval '8 hours', now())",
)
IDENTITY = (
    "INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, "
    "linked_via) VALUES (:org, :identity, :member, NULL, :issuer, 'ana-sub', :subject_hash, 'sign_in')"
)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def application(baton: Any, tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[Running]:
    """The whole server, as the MCP suite starts it, with a directory checkpoint sink: ``verifyJournal`` reads the
    chain's external checkpoints from it (without one it answers ``sink_unreadable``)."""
    port = free_port()
    values = {
        "PYFLY_PROFILES_ACTIVE": "test",
        "PYFLY_DATA_RELATIONAL_URL": baton.url("baton_app", driver="asyncpg"),
        "PYFLY_BATON_PUBLIC_URL": f"http://127.0.0.1:{port}",
        "PYFLY_BATON_CHECKPOINT_SINK_KIND": "directory",
        "PYFLY_BATON_CHECKPOINT_SINK_DIRECTORY": str(tmp_path_factory.mktemp("checkpoints")),
    }
    with environment(values):
        pyfly = PyFlyApplication(BatonApplication, config_path=configuration_path())
        served = serving(create_application(pyfly), port)
        url = await served.__aenter__()
    try:
        yield Running(url, pyfly)
    finally:
        await served.__aexit__(None, None, None)


@pytest_asyncio.fixture(loop_scope="module")
async def acme(application: Running) -> Acme:
    """Ana (a member with a sign-in identity) and Ada (an admin), each signed in to the console just now."""
    org_id, team = uuid.uuid4(), uuid.uuid4()
    people = {
        name: Person(uuid.uuid4(), secrets.token_urlsafe(32), secrets.token_urlsafe(16)) for name in ("ana", "ada")
    }
    journal = application.bean(Journal)

    async def seed() -> None:
        async with unit_session() as session:
            base = {"org": org_id, "team": team, "slug": f"acme-{secrets.token_hex(4)}"}
            for statement in SEED:
                await session.execute(text(statement), base)
            for name, role in (("ana", "member"), ("ada", "admin")):
                person = people[name]
                values = {
                    **base,
                    "member": person.member_id,
                    "role": role,
                    "name": name.title(),
                    "email": f"{name}@acme.test",
                    "agent": uuid.uuid4(),
                    "session": uuid.uuid4(),
                    "console": uuid.uuid4(),
                    "cookie_hash": _hash(person.cookie),
                    "csrf_hash": _hash(person.csrf),
                }
                for statement in PERSON:
                    await session.execute(text(statement), values)
            await session.execute(
                text(IDENTITY),
                {
                    "org": org_id,
                    "identity": uuid.uuid4(),
                    "member": people["ana"].member_id,
                    "issuer": ISSUER,
                    "subject_hash": hashlib.sha256(ISSUER.encode() + b"\x00ana-sub").digest(),
                },
            )
        await journal.record(
            org_id,
            ChainRef.organization(org_id),
            [EntryDraft("org.created", "org", org_id, {"slug": base["slug"]})],
            Attribution.system(org_id),
        )

    await in_unit(TransactionSettings(org_id, None, "seed-acme"), seed)
    return Acme(org_id, people["ana"], people["ada"])


@pytest_asyncio.fixture(loop_scope="module")
async def client(application: Running) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=application.url, timeout=30) as http:
        yield http


def ok(response: httpx.Response, status: int) -> Any:
    assert response.status_code == status, f"{response.status_code}: {response.text[:500]}"
    return response.json() if response.content else None


async def run_jobs(application: Running) -> None:
    await application.bean(DataRequestJobs).run()


async def test_a_person_downloads_their_data_once_and_an_approved_erasure_leaves_a_verified_journal(
    baton: Any,
    application: Running,
    acme: Acme,
    client: httpx.AsyncClient,
) -> None:
    ana, ada = acme.ana, acme.ada
    asked = ok(
        await client.post(
            "/v1/data-requests", json={"kind": "export", "reason": "for my records"}, headers=ana.headers()
        ),
        201,
    )
    assert (asked["state"], asked["member"]["display_name"]) == ("requested", "Ana")

    await run_jobs(application)

    read = ok(await client.get(f"/v1/data-requests/{asked['id']}", headers=ana.headers()), 200)
    assert read["state"] == "completed"
    assert read["download_until"] is not None
    link = ok(await client.post(f"/v1/data-requests/{asked['id']}:link", headers=ana.headers()), 200)
    downloaded = await client.get(link["url"], headers=ana.headers())
    document = ok(downloaded, 200)
    assert downloaded.headers["cache-control"] == "no-store"
    validate(document, schema_named("MemberDataExport"))
    assert document["member"]["id"] == encode("mbr", ana.member_id)
    assert [row["body"] for row in document["data"]["texts"]] == ["for my records"]
    assert [row["issuer"] for row in document["data"]["identity"] if row["record"] == "sign_in_identity"] == [ISSUER]
    ok(await client.get(link["url"], headers=ana.headers()), 404)
    after = ok(await client.get(f"/v1/data-requests/{asked['id']}", headers=ana.headers()), 200)
    assert (after["download_until"], after["downloaded_at"] is not None) == (None, True)

    erasure = ok(
        await client.post("/v1/data-requests", json={"kind": "erasure", "reason": "I left"}, headers=ana.headers()),
        201,
    )
    waiting = ok(await client.get("/v1/data-requests", headers=ada.headers()), 200)
    assert waiting["items"][0]["id"] == erasure["id"], "the admin lists the erasure that waits, newest first"
    ok(  # an erasure is approved only for a member who is no longer active (UC-22, D579)
        await client.post(
            f"/v1/members/{encode('mbr', ana.member_id)}:deactivate",
            json={"successor": encode("mbr", ada.member_id), "reason": "Ana left Acme and asked to be erased."},
            headers=ada.headers(),
        ),
        200,
    )
    approved = ok(
        await client.post(f"/v1/data-requests/{erasure['id']}:approve", json={"approve": True}, headers=ada.headers()),
        200,
    )
    assert approved["state"] == "approved"

    await run_jobs(application)

    done = ok(await client.get(f"/v1/data-requests/{erasure['id']}", headers=ada.headers()), 200)
    assert done["state"] == "completed"
    assert done["member"]["former"] is True
    async with baton.transaction("baton_owner", acme.org_id, journaled=False) as connection:
        member = await connection.fetchrow(
            "SELECT display_name, email, status FROM baton.members WHERE org_id = $1 AND id = $2",
            acme.org_id,
            ana.member_id,
        )
        bodies = await connection.fetch(
            "SELECT body FROM baton.texts WHERE org_id = $1 AND author_member_id = $2", acme.org_id, ana.member_id
        )
        identities = await connection.fetch(
            "SELECT issuer, subject FROM baton.member_identities WHERE org_id = $1 AND member_id = $2",
            acme.org_id,
            ana.member_id,
        )
        artifacts = await connection.fetchval(
            "SELECT count(*) FROM baton.data_requests WHERE org_id = $1 AND artifact IS NOT NULL", acme.org_id
        )
        chain_id = await connection.fetchval(
            "SELECT id FROM baton.journal_chains WHERE org_id = $1 AND kind = 'organization'", acme.org_id
        )
        types = [
            row["type"]
            for row in await connection.fetch(
                "SELECT type FROM baton.journal_entries WHERE org_id = $1 ORDER BY seq", acme.org_id
            )
        ]
    assert member["display_name"].startswith("former member ")
    assert (member["email"], member["status"]) == (None, "erased")
    assert len(bodies) == 2
    assert all(row["body"] is None for row in bodies)
    assert [(row["issuer"], row["subject"]) for row in identities] == [(None, None)]
    assert artifacts == 0
    assert types[-3:] == ["member.identity_unlinked", "member.erased", "data_request.completed"]
    assert "data_request.downloaded" in types

    verified = ok(
        await client.post("/v1/journal/verifications", json={"chain": encode("chn", chain_id)}, headers=ada.headers()),
        200,
    )
    assert (verified["verified"], verified["failure"], verified["entries"]) == (True, None, len(types))


async def test_an_export_not_downloaded_in_its_window_expires_with_its_artifact(
    baton: Any,
    application: Running,
    acme: Acme,
    client: httpx.AsyncClient,
) -> None:
    asked = ok(await client.post("/v1/data-requests", json={"kind": "export"}, headers=acme.ada.headers()), 201)
    await run_jobs(application)
    async with baton.transaction("baton_owner", acme.org_id, journaled=False) as connection:
        await connection.execute(
            "UPDATE baton.data_requests SET download_until = now() - interval '1 second' WHERE org_id = $1",
            acme.org_id,
        )

    await run_jobs(application)

    expired = ok(await client.get(f"/v1/data-requests/{asked['id']}", headers=acme.ada.headers()), 200)
    assert (expired["state"], expired["download_until"], expired["downloaded_at"]) == ("completed", None, None)
    ok(await client.post(f"/v1/data-requests/{asked['id']}:link", headers=acme.ada.headers()), 404)
    async with baton.transaction("baton_owner", acme.org_id, journaled=False) as connection:
        artifact = await connection.fetchval(
            "SELECT artifact IS NOT NULL FROM baton.data_requests WHERE org_id = $1", acme.org_id
        )
        last = await connection.fetchval(
            "SELECT type FROM baton.journal_entries WHERE org_id = $1 ORDER BY seq DESC LIMIT 1", acme.org_id
        )
    assert (artifact, last) == (False, "data_request.expired")


async def test_an_export_reads_every_category_in_one_read_only_snapshot_with_its_timeouts_raised(
    baton: Any,
    application: Running,
    acme: Acme,
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    devices = application.bean(DeviceRecords)
    read_devices = devices.records
    late = uuid.uuid4()
    seen: list[tuple[str, ...]] = []

    async def devices_then_a_new_session(org_id: uuid.UUID, member_id: uuid.UUID) -> list[dict[str, Any]]:
        """The devices category, then a session of the member that another unit commits before the export reads
        its sessions."""
        found = await read_devices(org_id, member_id)
        settings = await devices._require_session().execute(
            text(
                "SELECT current_setting('transaction_isolation'), current_setting('transaction_read_only'), "
                "current_setting('statement_timeout'), current_setting('transaction_timeout')"
            )
        )
        seen.append(tuple(settings.one()))
        async with baton.transaction("baton_app", org_id) as connection:
            agent = await connection.fetchval(
                "SELECT id FROM baton.agents WHERE org_id = $1 AND member_id = $2", org_id, member_id
            )
            await connection.execute(
                "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, host_kind, liveness, trust, lease_end) "
                "VALUES ($1, $2, $3, $4, 'direct', 'calls', 'console', now() + interval '1 hour')",
                org_id,
                late,
                member_id,
                agent,
            )
        return found

    monkeypatch.setattr(devices, "records", devices_then_a_new_session)
    asked = ok(await client.post("/v1/data-requests", json={"kind": "export"}, headers=acme.ana.headers()), 201)

    await run_jobs(application)

    assert seen == [("repeatable read", "on", "2min", "10min")]
    link = ok(await client.post(f"/v1/data-requests/{asked['id']}:link", headers=acme.ana.headers()), 200)
    document = ok(await client.get(link["url"], headers=acme.ana.headers()), 200)
    sessions = [row["id"] for row in document["data"]["sessions"]]
    assert sessions, "the member's console session is exported"
    assert encode("ses", late) not in sessions, "a session committed during the export is not in its snapshot"


async def test_an_export_that_fails_five_passes_ends_failed_and_the_member_may_ask_again(
    baton: Any,
    application: Running,
    acme: Acme,
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-463: A data export that keeps failing ends failed, and the member is told."""
    devices = application.bean(DeviceRecords)

    async def unreadable(org_id: uuid.UUID, member_id: uuid.UUID) -> list[dict[str, Any]]:
        raise RuntimeError("the devices category cannot be read")

    monkeypatch.setattr(devices, "records", unreadable)
    asked = ok(await client.post("/v1/data-requests", json={"kind": "export"}, headers=acme.ana.headers()), 201)

    for _ in range(4):
        await run_jobs(application)
    waiting = ok(await client.get(f"/v1/data-requests/{asked['id']}", headers=acme.ana.headers()), 200)
    assert waiting["state"] == "requested"
    await run_jobs(application)

    failed = ok(await client.get(f"/v1/data-requests/{asked['id']}", headers=acme.ana.headers()), 200)
    assert (failed["state"], failed["completed_at"], failed["download_until"]) == ("failed", None, None)
    async with baton.transaction("baton_owner", acme.org_id, journaled=False) as connection:
        stored = await connection.fetchrow(
            "SELECT attempts, artifact IS NULL AS empty FROM baton.data_requests WHERE org_id = $1", acme.org_id
        )
        entries = await connection.fetch(
            "SELECT type, payload FROM baton.journal_entries WHERE org_id = $1 AND type = 'data_request.failed'",
            acme.org_id,
        )
        notices = await connection.fetch(
            "SELECT summary FROM baton.inbox_items WHERE org_id = $1 AND member_id = $2",
            acme.org_id,
            acme.ana.member_id,
        )
    assert (stored["attempts"], stored["empty"]) == (5, True)
    payloads = [json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"] for row in entries]
    assert payloads == [{"kind": "export", "member": str(acme.ana.member_id)}]
    assert [row["summary"] for row in notices] == [
        "Your copy of your data could not be prepared: ask for a new one from Your data."
    ]
    await run_jobs(application)
    assert ok(await client.get(f"/v1/data-requests/{asked['id']}", headers=acme.ana.headers()), 200)["state"] == (
        "failed"
    )

    again = ok(await client.post("/v1/data-requests", json={"kind": "export"}, headers=acme.ana.headers()), 201)
    assert (again["state"], again["id"] != asked["id"]) == ("requested", True)


async def asked_export(baton: Any, acme: Acme, client: httpx.AsyncClient) -> uuid.UUID:
    ok(await client.post("/v1/data-requests", json={"kind": "export"}, headers=acme.ana.headers()), 201)
    async with baton.transaction("baton_owner", acme.org_id, journaled=False) as connection:
        found: uuid.UUID = await connection.fetchval(
            "SELECT id FROM baton.data_requests WHERE org_id = $1 AND kind = 'export'", acme.org_id
        )
    return found


async def take(application: Running, org_id: uuid.UUID, request_id: uuid.UUID) -> Outcome | ExportDue:
    """One replica's take of the request, in the job's own unit."""
    with bind_transaction_settings(TransactionSettings.system(org_id, RUN_REQUEST_ID)):
        return await application.bean(DataRequestJobs)._take(org_id, request_id)


async def due(application: Running, org_id: uuid.UUID) -> list[uuid.UUID]:
    with bind_transaction_settings(TransactionSettings.system(org_id, RUN_REQUEST_ID)):
        return await application.bean(DataRequestJobs)._due(org_id)


async def lease_of(baton: Any, org_id: uuid.UUID) -> Any:
    """The export's state, tries, and its lease's seconds from now (None without a lease)."""
    async with baton.transaction("baton_owner", org_id, journaled=False) as connection:
        return await connection.fetchrow(
            "SELECT state, attempts, extract(epoch FROM lease_end - now()) AS lease_left "
            "FROM baton.data_requests WHERE org_id = $1 AND kind = 'export'",
            org_id,
        )


async def end_lease(baton: Any, org_id: uuid.UUID) -> None:
    """The replica that holds the export died during its read: its lease ends."""
    async with baton.transaction("baton_owner", org_id, journaled=False) as connection:
        await connection.execute(
            "UPDATE baton.data_requests SET lease_end = now() - interval '1 second' "
            "WHERE org_id = $1 AND kind = 'export'",
            org_id,
        )


async def test_of_concurrent_takes_of_an_export_one_holds_it_and_counts_the_one_try(
    baton: Any, application: Running, acme: Acme, client: httpx.AsyncClient
) -> None:
    request_id = await asked_export(baton, acme, client)

    takes = list(await asyncio.gather(*(take(application, acme.org_id, request_id) for _ in range(2))))
    takes.append(await take(application, acme.org_id, request_id))

    assert [isinstance(step, ExportDue) for step in takes].count(True) == 1, takes
    assert [step for step in takes if not isinstance(step, ExportDue)] == [Outcome.NOTHING] * 2
    held = await lease_of(baton, acme.org_id)
    assert (held["state"], held["attempts"]) == ("requested", 1)
    assert 600 < held["lease_left"] <= 660, "the lease outlasts the snapshot's 600-second transaction timeout"


async def test_an_export_a_take_holds_is_not_due_and_a_pass_leaves_it_alone(
    baton: Any, application: Running, acme: Acme, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_id = await asked_export(baton, acme, client)
    assert isinstance(await take(application, acme.org_id, request_id), ExportDue)
    devices = application.bean(DeviceRecords)
    reads: list[uuid.UUID] = []
    read_devices = devices.records

    async def counted(org_id: uuid.UUID, member_id: uuid.UUID) -> list[dict[str, Any]]:
        """The devices category, counting the reads of this organization's export (the pass runs every one's)."""
        if org_id == acme.org_id:
            reads.append(member_id)
        return await read_devices(org_id, member_id)

    monkeypatch.setattr(devices, "records", counted)

    assert request_id not in await due(application, acme.org_id)
    await run_jobs(application)

    assert reads == []
    held = await lease_of(baton, acme.org_id)
    assert (held["state"], held["attempts"]) == ("requested", 1)


async def test_a_take_after_a_replica_died_during_the_read_counts_the_next_try_and_the_export_completes(
    baton: Any, application: Running, acme: Acme, client: httpx.AsyncClient
) -> None:
    request_id = await asked_export(baton, acme, client)
    assert isinstance(await take(application, acme.org_id, request_id), ExportDue)
    await end_lease(baton, acme.org_id)

    assert request_id in await due(application, acme.org_id)
    await run_jobs(application)

    done = await lease_of(baton, acme.org_id)
    assert (done["state"], done["attempts"], done["lease_left"]) == ("completed", 2, None)


async def test_a_take_that_finds_five_counted_tries_ends_the_export_failed(
    baton: Any, application: Running, acme: Acme, client: httpx.AsyncClient
) -> None:
    request_id = await asked_export(baton, acme, client)
    for _ in range(5):
        assert isinstance(await take(application, acme.org_id, request_id), ExportDue)
        await end_lease(baton, acme.org_id)

    assert await take(application, acme.org_id, request_id) is Outcome.FAILED

    failed = await lease_of(baton, acme.org_id)
    assert (failed["state"], failed["attempts"], failed["lease_left"]) == ("failed", 5, None)
    async with baton.transaction("baton_owner", acme.org_id, journaled=False) as connection:
        types = await connection.fetch(
            "SELECT type FROM baton.journal_entries WHERE org_id = $1 AND type = 'data_request.failed'", acme.org_id
        )
        notices = await connection.fetch(
            "SELECT summary FROM baton.inbox_items WHERE org_id = $1 AND member_id = $2",
            acme.org_id,
            acme.ana.member_id,
        )
    assert len(types) == 1
    assert [row["summary"] for row in notices] == [
        "Your copy of your data could not be prepared: ask for a new one from Your data."
    ]


async def held_for_a_moment(baton: Any, org_id: uuid.UUID, request_id: uuid.UUID, unit: Any) -> Any:
    """``unit`` runs while another replica's unit holds the request's row: the holder commits once ``unit`` waits for
    the lock (or has ended without waiting); answers what ``unit`` answered."""
    async with baton.connect() as holder:
        transaction = holder.transaction()
        await transaction.start()
        await holder.execute(
            "SELECT 1 FROM baton.data_requests WHERE org_id = $1 AND id = $2 FOR UPDATE", org_id, request_id
        )
        running = asyncio.ensure_future(unit())
        deadline = asyncio.get_running_loop().time() + 60
        async with baton.connect() as observer:
            while not running.done() and asyncio.get_running_loop().time() < deadline:
                if await observer.fetchval(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND usename = 'baton_app' AND wait_event_type = 'Lock'"
                ):
                    break
        await transaction.commit()
    return await running


async def test_a_read_export_waits_for_another_replicas_moment_on_its_row_and_is_stored(
    baton: Any, application: Running, acme: Acme, client: httpx.AsyncClient
) -> None:
    """The finish waits for the row another replica's unit holds for a moment, then stores the document read, rather
    than throwing it away and leaving the export to wait out its lease and use another try."""
    request_id = await asked_export(baton, acme, client)
    step = await take(application, acme.org_id, request_id)
    assert isinstance(step, ExportDue)
    jobs = application.bean(DataRequestJobs)
    with bind_transaction_settings(TransactionSettings.system(acme.org_id, RUN_REQUEST_ID)):
        document = await jobs._snapshot(acme.org_id, step.member_id)

        async def finish() -> Outcome:
            return await jobs._finish(acme.org_id, request_id, document)

        finished = await held_for_a_moment(baton, acme.org_id, request_id, finish)

    assert finished is Outcome.EXPORTED
    done = await lease_of(baton, acme.org_id)
    assert (done["state"], done["attempts"], done["lease_left"]) == ("completed", 1, None)


async def test_a_failed_try_waits_for_another_replicas_moment_on_its_row_and_releases_the_lease(
    baton: Any, application: Running, acme: Acme, client: httpx.AsyncClient
) -> None:
    """A failed try releases its lease once the row is free, so the next pass tries again at once rather than after
    the lease's 11 minutes."""
    request_id = await asked_export(baton, acme, client)
    step = await take(application, acme.org_id, request_id)
    assert isinstance(step, ExportDue)
    jobs = application.bean(DataRequestJobs)
    with bind_transaction_settings(TransactionSettings.system(acme.org_id, RUN_REQUEST_ID)):

        async def failed() -> Outcome:
            return await jobs._failed_try(acme.org_id, request_id, step.lease_end)

        released = await held_for_a_moment(baton, acme.org_id, request_id, failed)

    assert released is Outcome.RETRIED
    after = await lease_of(baton, acme.org_id)
    assert (after["state"], after["attempts"], after["lease_left"]) == ("requested", 1, None)
    assert request_id in await due(application, acme.org_id)
