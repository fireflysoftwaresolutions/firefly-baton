"""Live's views as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): who works on what
reads the sessions live then and the claims they held then, with the position and its commit time in the headers.

The example is Lea's session claiming a chapter of a survey report, then letting it go.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.authentication import Authenticator
from packages.server.tests.integration.conftest import Organization, journal_unit
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http, path_claim

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def session_in_project(running: Running, token: str, org: Organization) -> str:
    """A Claude Code session of the token's person in the study's project, started as ``session.start`` starts one."""
    principal = await running.bean(Authenticator).authenticate_bearer(token, "req-live-as-of")
    sessions = running.bean(SessionService)
    request = SessionStartRequest(host_kind="claude-code", host_session_id=uuid.uuid4().hex, project_id=org.project_id)
    begun = await running.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return encode("ses", begun.session.id)


def sessions_of(who: dict[str, Any]) -> dict[str, list[str]]:
    """Each session the report lists, with the parts of the work its claims hold."""
    return {
        row["session"]["id"]: [pattern for claim in row["claims"] for pattern in claim["resource"]["patterns"]]
        for row in who["sessions"]
    }


async def test_who_works_on_what_reads_the_sessions_and_claims_as_they_were(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    lea = await add_member(baton, organization, "Lea Park")
    token = await issue(organization, member=lea)
    project = encode("prj", organization.project_id)
    who = f"{application.url}/v1/reports/who"
    async with http(token) as rest:
        before = (await rest.get(who, params={"project": project})).headers["Baton-Journal-Position"]
        session = await session_in_project(application, token, organization)
        claim = path_claim(organization, "chapters/04-survey.md", session=session)
        claimed = await rest.post(
            f"{application.url}/v1/claims", json=claim, headers={"Idempotency-Key": uuid.uuid4().hex}
        )
        assert claimed.status_code in (200, 201), claimed.text
        held = claimed.json()["claim"]
        holding = (await rest.get(who, params={"project": project})).headers["Baton-Journal-Position"]
        released = await rest.post(
            f"{application.url}/v1/claims/{held['id']}:release",
            json={"fencing_token": held["fencing_token"]},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        assert released.status_code == 200, released.text
        now = await rest.get(who, params={"project": project})
        then = await rest.get(who, params={"project": project, "as_of": holding})
        earlier = await rest.get(who, params={"project": project, "as_of": before})
    assert [answer.status_code for answer in (now, then, earlier)] == [200, 200, 200], then.text
    assert sessions_of(now.json()).get(session) == []
    assert sessions_of(then.json())[session] == ["chapters/04-survey.md"]
    assert session not in sessions_of(earlier.json())
    assert then.headers["Baton-Journal-Position"] == holding
    assert then.headers["Baton-As-Of"] == then.json()["generated_at"]
    assert "Baton-As-Of" not in now.headers


def present_sessions(presence: dict[str, Any]) -> dict[str, tuple[str, int]]:
    """The sessions presence lists, device by device, with each body's state and claims held."""
    return {
        session["id"]: (session["state"], session["claims_held"])
        for device in presence["devices"]
        for session in device["sessions"]
    }


def held_locks(presence: dict[str, Any]) -> list[str]:
    """The work item locks presence shows on the device entries."""
    return [lock["id"] for device in presence["devices"] for lock in device["locks"]]


LOCK = (
    "INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_member_id, item_id, "
    "mode, state, created_via, fencing_token, granted_at, lease_end) VALUES ($1, $2, 'item', 'item:' || $3::text, "
    "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':item:' || $3::text, 0), $4, 'member', $5, $3::uuid, "
    "'exclusive', 'granted', 'mcp', nextval('baton.fencing_token_seq'), now(), now() + interval '1 second')"
)
"""A lock whose lease runs out a second after it is granted: live at the moment read, gone by the read."""


async def item_locked_by(baton: Any, org: Organization, member: uuid.UUID) -> uuid.UUID:
    """A research item the member holds the lock of (a member-bound lock), written as a command writes it."""
    item, lock = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state) "
            "VALUES ($1, $2, $3, 'task', $4, 'Interview the installers', 'in_progress')",
            org.id,
            item,
            f"T-{item.hex[:12]}",
            org.project_id,
        )
        await connection.execute(LOCK, org.id, lock, str(item), org.project_id, member)
        await journal_unit(connection, org.id)
    return lock


async def lock_runs_out(baton: Any, org: Organization, lock: uuid.UUID) -> None:
    """Until the database clock passes the lock's lease end; then its lease end moves back a minute."""
    async with baton.connect() as observer:  # one statement that waits on the database clock until the lease end
        await observer.execute(
            "SELECT pg_sleep(greatest(0, extract(epoch FROM lease_end - clock_timestamp())) + 0.01) "
            "FROM baton.claims WHERE id = $1",
            lock,
        )
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.claims SET lease_end = now() - interval '1 minute' WHERE org_id = $1 AND id = $2",
            org.id,
            lock,
        )
        await journal_unit(connection, org.id)


async def test_presence_reads_the_sessions_live_at_the_moment(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    lea = await add_member(baton, organization, "Lea Park")
    token = await issue(organization, member=lea)
    project = encode("prj", organization.project_id)
    presence = f"{application.url}/v1/presence"
    async with http(token) as rest:
        session = await session_in_project(application, token, organization)
        claim = path_claim(organization, "chapters/05-pricing.md", session=session)
        claimed = await rest.post(
            f"{application.url}/v1/claims", json=claim, headers={"Idempotency-Key": uuid.uuid4().hex}
        )
        assert claimed.status_code in (200, 201), claimed.text
        lock = await item_locked_by(baton, organization, lea.member_id)
        live = (await rest.get(presence, params={"project": project})).headers["Baton-Journal-Position"]
        await lock_runs_out(baton, organization, lock)
        ended = await rest.post(
            f"{application.url}/v1/sessions/{session}:end",
            json={"outcome": "Drafted the survey chapter."},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        assert ended.status_code == 202, ended.text
        now = await rest.get(presence, params={"project": project})
        then = await rest.get(presence, params={"project": project, "as_of": live})
    assert [now.status_code, then.status_code] == [200, 200], then.text
    assert session not in present_sessions(now.json())
    assert present_sessions(then.json())[session] == ("active", 1)
    assert encode("clm", lock) not in held_locks(now.json())
    assert encode("clm", lock) in held_locks(then.json())
    assert then.headers["Baton-Journal-Position"] == live
    assert then.headers["Baton-As-Of"]
