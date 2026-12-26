"""Reading another member's older sessions, through the whole served application on PostgreSQL 17 (R16.11, D51,
AC-188): Ana's session S-4 ended 30 hours ago and S-9 two hours ago. Ida, an auditor, opens S-4 with a reason that
is too short, then with a real one; Lea, the team's lead but neither admin nor auditor, opens S-9 and S-4.

The 24-hour window is decided on the database clock, so the sessions end in the past by the database's own
``now()``. Ida and Lea call through console sessions (cookie), as the console does.
"""

from __future__ import annotations

import datetime as dt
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
from sqlalchemy import text

from baton_protocol.ids import encode
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    port,
)
from packages.server.tests.web.support import schema_named, validate

pytestmark = pytest.mark.asyncio(loop_scope="module")


@dataclass(frozen=True)
class Reader:
    member_id: uuid.UUID
    cookie: str

    def headers(self, **extra: str) -> dict[str, str]:
        return {"Cookie": f"baton_session={self.cookie}", **extra}


@dataclass(frozen=True)
class Payments:
    org_id: uuid.UUID
    ana: uuid.UUID
    ida: Reader
    lea: Reader
    s4: uuid.UUID
    s9: uuid.UUID


ORG = (
    "INSERT INTO baton.organizations (id, slug, name, default_team_id) VALUES (:org, :slug, 'Acme', :team)",
    "INSERT INTO baton.teams (org_id, id, name) VALUES (:org, :team, 'Payments')",
    "INSERT INTO baton.projects (org_id, id, key, name, team_id) VALUES (:org, :project, :key, 'Payments', :team)",
)
PERSON = (
    "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email) "
    "VALUES (:org, :member, 'person', 'active', :role, :name, :email)",
    "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES (:org, :team, :member, :team_role)",
    "INSERT INTO baton.agents (org_id, id, member_id, host_kind) VALUES (:org, :agent, :member, 'direct')",
)
CONSOLE = (
    "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, host_kind, liveness, trust, lease_end) "
    "VALUES (:org, :session, :member, :agent, 'direct', 'calls', 'console', now() + interval '12 hours')",
    "INSERT INTO baton.console_sessions (org_id, id, session_hash, csrf_hash, member_id, baton_session_id, "
    "expires_at, idle_expires_at, auth_time) VALUES (:org, :console, :cookie_hash, :csrf_hash, :member, :session, "
    "now() + interval '12 hours', now() + interval '8 hours', now())",
)
ENDED = (
    "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, project_id, host_kind, liveness, trust, lease_end, "
    "state, started_at, ended_at, end_reason) VALUES (:org, :session, :member, :agent, :project, 'claude-code', "
    "'heartbeat', 'device_hook', now() - CAST(:ago AS interval), 'ended', now() - CAST(:ago AS interval) - "
    "interval '1 hour', now() - CAST(:ago AS interval), 'host_end')"
)


def _hash(value: str) -> bytes:
    return hashlib.sha256(value.encode("ascii")).digest()


@pytest_asyncio.fixture(loop_scope="module")
async def payments(application: Running) -> Payments:  # noqa: F811 - the fixture imported above
    """Ana (a member) with two ended sessions in Payments; Ida (auditor) and Lea (the team's lead), each signed in to
    the console just now."""
    org_id, team, project = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    members = {name: uuid.uuid4() for name in ("ana", "ida", "lea")}
    agents = {name: uuid.uuid4() for name in members}
    cookies = {name: secrets.token_urlsafe(32) for name in ("ida", "lea")}
    s4, s9 = uuid.uuid4(), uuid.uuid4()
    journal = application.bean(Journal)

    async def seed() -> None:
        async with unit_session() as session:
            base = {"org": org_id, "team": team, "project": project, "slug": f"acme-{secrets.token_hex(4)}"}
            for statement in ORG:
                await session.execute(text(statement), {**base, "key": f"{base['slug']}/payments"})
            people = (("ana", "member", "member"), ("ida", "auditor", "member"), ("lea", "member", "lead"))
            for name, role, team_role in people:
                values = {
                    **base,
                    "member": members[name],
                    "role": role,
                    "team_role": team_role,
                    "name": {"ana": "Ana Ruiz", "ida": "Ida", "lea": "Lea"}[name],
                    "email": f"{name}@acme.test",
                    "agent": agents[name],
                }
                for statement in PERSON:
                    await session.execute(text(statement), values)
                if name in cookies:
                    console = {
                        **values,
                        "session": uuid.uuid4(),
                        "console": uuid.uuid4(),
                        "cookie_hash": _hash(cookies[name]),
                        "csrf_hash": _hash(secrets.token_urlsafe(16)),
                    }
                    for statement in CONSOLE:
                        await session.execute(text(statement), console)
            for session_id, ago in ((s4, dt.timedelta(hours=30)), (s9, dt.timedelta(hours=2))):
                ended = {**base, "session": session_id, "member": members["ana"], "agent": agents["ana"], "ago": ago}
                await session.execute(text(ENDED), ended)
        await journal.record(
            org_id,
            ChainRef.organization(org_id),
            [EntryDraft("org.created", "org", org_id, {"slug": base["slug"]})],
            Attribution.system(org_id),
        )

    await in_unit(TransactionSettings(org_id, None, "seed-payments"), seed)
    ida, lea = Reader(members["ida"], cookies["ida"]), Reader(members["lea"], cookies["lea"])
    return Payments(org_id, members["ana"], ida, lea, s4, s9)


@pytest_asyncio.fixture(loop_scope="module")
async def client(application: Running) -> AsyncIterator[httpx.AsyncClient]:  # noqa: F811
    async with httpx.AsyncClient(base_url=application.url, timeout=30) as http:
        yield http


def ok(response: httpx.Response, status: int) -> Any:
    assert response.status_code == status, f"{response.status_code}: {response.text[:500]}"
    return response.json() if response.content else None


async def history_reads(baton: Any, org_id: uuid.UUID) -> list[dict[str, Any]]:
    """The organization's ``access.member_history_read`` entries, committed, with their reason's text, in order."""
    async with baton.transaction("baton_app", org_id) as connection:
        rows = await connection.fetch(
            "SELECT e.subject_type, e.subject_id, e.member_id, e.payload, t.body AS reason "
            "FROM journal_entries e "
            "JOIN texts t ON t.org_id = e.org_id AND t.id = (e.text_refs -> 0 ->> 'text_id')::uuid "
            "JOIN baton.journal_transactions p ON p.org_id = e.org_id AND p.txn_id = e.txn_id "
            "WHERE e.org_id = $1 AND e.type = 'access.member_history_read' ORDER BY p.position",
            org_id,
        )
    return [dict(row) for row in rows]


async def test_an_auditor_reads_an_older_session_with_a_reason_and_a_lead_sees_only_the_last_24_hours(
    baton: Any, payments: Payments, client: httpx.AsyncClient
) -> None:
    s4, s9 = f"/v1/sessions/{encode('ses', payments.s4)}", f"/v1/sessions/{encode('ses', payments.s9)}"

    short = await client.get(s4, headers=payments.ida.headers(**{"X-Baton-Access-Reason": "too short"}))
    assert ok(short, 422)["slug"] == "reason-required", "9 characters: the reason needs 10"
    assert await history_reads(baton, payments.org_id) == [], "a refused read records nothing"

    read = await client.get(s4, headers=payments.ida.headers(**{"X-Baton-Access-Reason": "refund incident review"}))
    body = ok(read, 200)
    validate(body, schema_named("Session"))
    assert body["id"] == encode("ses", payments.s4)
    (entry,) = await history_reads(baton, payments.org_id)
    assert (entry["subject_type"], entry["subject_id"], entry["member_id"]) == (
        "member",
        str(payments.ana),
        payments.ida.member_id,
    )
    assert {key: value for key, value in _payload(entry).items() if key != "filters"} == {
        "operation": "getSession",
        "reader_role": "auditor",
    }
    assert entry["reason"] == "refund incident review"

    assert ok(await client.get(s9, headers=payments.lea.headers()), 200)["id"] == encode("ses", payments.s9)
    hidden = await client.get(s4, headers=payments.lea.headers(**{"X-Baton-Access-Reason": "refund incident review"}))
    assert ok(hidden, 404)["slug"] == "not-found", "a lead never sees another member's session past 24 hours"
    assert len(await history_reads(baton, payments.org_id)) == 1, "Lea's attempt records no read"


def _payload(entry: dict[str, Any]) -> dict[str, Any]:
    payload = entry["payload"]
    return json.loads(payload) if isinstance(payload, str) else payload
