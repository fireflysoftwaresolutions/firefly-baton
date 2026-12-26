"""A cloud session on the member's connector token, through the served application on PostgreSQL 17
(contracts/hooks.md "Cloud sessions"; R38.8, D30): the hook's start creates the member's cloud device for its host
once and reuses it, the session reports with trust ``cloud_reported`` and only advises, and the session token the
start returns keeps that trust for the session's other calls.

Ben drafts a market study's sources chapter with Claude Code on the web."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from baton_protocol.ids import decode
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_handoff_accept_named_session import connector_of
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

FIXTURES = Path(__file__).resolve().parents[3] / "cli" / "tests" / "fixtures" / "hosts" / "claude-code-2.1.353"


def cloud_event(name: str, org: Organization, host_session: str, seq: int) -> dict[str, Any]:
    """The CLI's canonical event of a real Claude Code payload, in a cloud, in the organization's repository."""
    event = json.loads((FIXTURES / f"{name}.event.json").read_text(encoding="utf-8"))
    event["repo"]["remote"] = f"github.com/{org.slug}/repo"
    event["host"].update(session_id=host_session, cloud=True)
    event["client"].update(seq=seq, idempotency_key=f"{host_session}:{seq}")
    return event


async def post(served: Running, path: str, token: str, body: dict[str, Any]) -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": body["client"]["idempotency_key"]}
    async with httpx.AsyncClient(base_url=served.url) as client:
        return await client.post(path, json=body, headers=headers)


async def test_a_cloud_start_on_the_connector_token_runs_on_the_members_cloud_device_and_reports(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    ben = await connector_of(baton, organization, await add_member(baton, organization, "Ben"))
    connector = await issue(organization, kind=TokenKind.CONNECTOR, member=ben)

    started = await post(application, "/v1/sessions", connector, cloud_event("SessionStart", organization, "web-1", 1))
    again = await post(application, "/v1/sessions", connector, cloud_event("SessionStart", organization, "web-2", 1))

    assert (started.status_code, again.status_code) == (201, 201), started.text + again.text
    body = started.json()
    session_id = decode(body["session"]["id"], "ses")
    assert body["session"]["device"]["name"] == "cloud · Claude Code on the web"
    usage = cloud_event("Stop", organization, "web-1", 2)
    usage["usage"] = {"model": "claude-haiku-5-5", "input_tokens": 120, "output_tokens": 40}
    reported = await post(
        application, f"/v1/sessions/{body['session']['id']}/events", body["session_token"]["token"], usage
    )
    assert reported.status_code == 200, reported.text
    async with baton.transaction("baton_app", organization.id) as connection:
        clouds = await connection.fetch(
            "SELECT id, name, platform, runner_platform FROM devices WHERE org_id = $1 AND member_id = $2 "
            "AND kind = 'cloud'",
            organization.id,
            ben.member_id,
        )
        sessions = await connection.fetch(
            "SELECT id, device_id, trust, enforcement_cap FROM sessions WHERE org_id = $1 AND member_id = $2 "
            "ORDER BY started_at, id",
            organization.id,
            ben.member_id,
        )
        trusts = await connection.fetch(
            "SELECT type, trust FROM journal_entries WHERE org_id = $1 AND session_id = $2 ORDER BY seq",
            organization.id,
            session_id,
        )
    (cloud,) = clouds
    assert (cloud["name"], cloud["platform"], cloud["runner_platform"]) == (
        "cloud · Claude Code on the web",
        "cloud",
        "claude-code-web",
    )
    assert [(s["device_id"], s["trust"], s["enforcement_cap"]) for s in sessions] == [
        (cloud["id"], "cloud_reported", "advise"),
        (cloud["id"], "cloud_reported", "advise"),
    ]
    assert sessions[0]["id"] == session_id
    assert ("usage.reported", "cloud_reported") in [(t["type"], t["trust"]) for t in trusts]
    assert {t["trust"] for t in trusts} == {"cloud_reported"}
    assert uuid.UUID(str(cloud["id"])) != ben.device_id
