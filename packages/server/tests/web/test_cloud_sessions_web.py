"""Cloud sessions at the hook endpoints (contracts/hooks.md "Cloud sessions"): a hook that starts its session on the
member's connector token, or that says it runs in a cloud (``host.cloud``), starts a cloud session. It runs on the
member's cloud device for its host, its trust is ``cloud_reported`` and it only advises: an edit inside another's
claim warns even in an enforce project, while the git hooks of the same environment still enforce.

The work is a refund change: Ana holds ``notes.txt`` in Payments, which enforces, and Ben's agent runs in a cloud.
"""

import dataclasses
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import decode, encode
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import Mode, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.execution.domain.sessions import Session
from baton_server.identity.domain.devices import DeviceKind
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.attribution import DeviceLabel, TrustLevel
from baton_server.shared.kernel.principal import Principal, Scope, Surface
from packages.server.tests.unit.coordination.builders import SOURCE
from packages.server.tests.unit.execution.slices import (
    EXECUTION_BEANS,
    HOOK_BEANS,
    ORG,
    Slice,
    device_caller,
    member,
)
from packages.server.tests.web.support import answer, bearer, web_client
from packages.server.tests.web.test_hooks_web import fixture_event

BEN_CONNECTOR = uuid.uuid5(uuid.NAMESPACE_URL, "device:ben-connector")
CONNECTOR = Principal(
    org_id=ORG,
    kind=device_caller("ben").kind,
    scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.LEDGER, Scope.INBOX}),
    trust=TrustLevel.MCP_CONNECTOR,
    surface=Surface.CLAUDE_CONNECTORS,
    member_id=member("ben"),
    device_id=BEN_CONNECTOR,
    device_label=DeviceLabel.CONNECTOR,
    token_id=uuid.uuid5(uuid.NAMESPACE_URL, "token:ben-connector"),
    token_kind=TokenKind.CONNECTOR.value,
)
"""Ben's connector token, made in the console under "Use a token instead", as identity resolves it."""


@pytest.fixture
def world() -> Slice:
    return Slice(policy=CoordinationPolicy(enforcement=Enforcement.ENFORCE))


@pytest.fixture
async def client(world: Slice) -> AsyncIterator[PyFlyTestClient]:
    callers = {"ana": device_caller("ana"), "ben": device_caller("ben"), "ben-connector": CONNECTOR}
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=callers, overrides=world.overrides()) as started:
        yield started


def start(client: PyFlyTestClient, who: str, *, cloud: bool | None, key: str) -> Any:
    event = fixture_event("SessionStart")
    event["host"]["session_id"] = f"{who}-host"
    if cloud is not None:
        event["host"]["cloud"] = cloud
    return client.post("/v1/sessions", json=event, headers=bearer(who, **{"Idempotency-Key": key}))


def stored(world: Slice, body: dict[str, Any]) -> Session:
    return world.state.sessions[decode(body["session"]["id"], "ses")]


@pytest.mark.parametrize("cloud", [True, None], ids=["says it runs in a cloud", "says nothing"])
def test_a_hook_start_on_a_connector_token_is_an_advising_session_on_the_members_cloud_device(
    client: PyFlyTestClient, world: Slice, cloud: bool | None
) -> None:
    body = answer(start(client, "ben-connector", cloud=cloud, key="start:ben"), "startSession", 201)

    session = stored(world, body)
    device = world.identity.known_devices[session.device_id or uuid.uuid4()]
    assert (session.trust, session.enforcement_cap) == (TrustLevel.CLOUD_REPORTED, "advise")
    assert (device.kind, device.runner_platform, device.member_id) == (
        DeviceKind.CLOUD,
        "claude-code-web",
        member("ben"),
    )
    assert body["session"]["device"]["name"] == "cloud · Claude Code on the web"
    assert body["session_token"]["token_info"]["session"] == body["session"]["id"]


def test_a_device_tokens_start_that_says_it_runs_in_a_cloud_is_a_cloud_session(
    client: PyFlyTestClient, world: Slice
) -> None:
    body = answer(start(client, "ben", cloud=True, key="start:ben"), "startSession", 201)

    session = stored(world, body)
    assert (session.trust, session.enforcement_cap) == (TrustLevel.CLOUD_REPORTED, "advise")
    assert body["session"]["device"]["name"] == "cloud · Claude Code on the web"


def test_a_device_tokens_start_outside_a_cloud_stays_on_its_device(client: PyFlyTestClient, world: Slice) -> None:
    body = answer(start(client, "ben", cloud=False, key="start:ben"), "startSession", 201)

    session = stored(world, body)
    assert (session.trust, session.enforcement_cap, session.device_id) == (
        TrustLevel.DEVICE_HOOK,
        "none",
        device_caller("ben").device_id,
    )


def test_the_second_cloud_start_reuses_the_members_cloud_device(client: PyFlyTestClient, world: Slice) -> None:
    first = answer(start(client, "ben-connector", cloud=True, key="start:1"), "startSession", 201)
    event = fixture_event("SessionStart")
    event["host"].update(session_id="ben-second-host", cloud=True)
    second = answer(
        client.post("/v1/sessions", json=event, headers=bearer("ben-connector", **{"Idempotency-Key": "start:2"})),
        "startSession",
        201,
    )

    assert stored(world, first).device_id == stored(world, second).device_id
    clouds = [d for d in world.identity.known_devices.values() if d.kind is DeviceKind.CLOUD]
    assert len(clouds) == 1


async def held_by_ana(client: PyFlyTestClient, world: Slice) -> str:
    """Ana's session holds ``notes.txt`` exclusively; answers the claim's wire id."""
    ana = decode(answer(start(client, "ana", cloud=None, key="start:ana"), "startSession", 201)["session"]["id"], "ses")
    caller = dataclasses.replace(device_caller("ana"), session_id=ana, token_kind=TokenKind.SESSION.value)
    claim = await world.coordination.claims.request(
        caller, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("notes.txt",), mode=Mode.EXCLUSIVE)
    )
    return encode("clm", claim.claim.id)


async def test_a_cloud_sessions_edit_inside_anothers_claim_warns_in_an_enforce_project(
    client: PyFlyTestClient, world: Slice
) -> None:
    claim = await held_by_ana(client, world)
    started = answer(start(client, "ben-connector", cloud=True, key="start:ben"), "startSession", 201)
    session = stored(world, started)
    callers = {"ben-cloud": dataclasses.replace(CONNECTOR, device_id=session.device_id, device_label=None)}
    callers["ben-cloud"] = dataclasses.replace(
        callers["ben-cloud"], trust=TrustLevel.CLOUD_REPORTED, session_id=session.id, token_kind=TokenKind.SESSION.value
    )
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=callers, overrides=world.overrides()) as cloud:
        response = cloud.post(
            f"/v1/sessions/{started['session']['id']}/events",
            json=fixture_event("PreToolUse.Edit"),
            headers=bearer("ben-cloud", **{"Idempotency-Key": "edit:1"}),
        )

    body = answer(response, "postSessionEvent", 200)
    assert body["decision"] == "warn"
    assert body["conflicts"][0]["claim"] == claim
    assert "notes.txt is held by Ana" in body["text"]
    assert "edit.inside_foreign_claim" not in world.types()


def commit_intent(session: str | None) -> dict[str, Any]:
    return {
        "v": 1,
        "event": "commit.intent",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
        "session_hint": {"session": session, "host_kind": "claude-code", "host_session_id": "ben-connector-host"},
        "paths": [{"path": "notes.txt", "op": "modify"}],
        "held_tokens": [],
        "commit": None,
        "batch": {"index": 0, "count": 1},
        "client": {"time": "2026-12-21T10:00:00Z", "idempotency_key": "git:1:0"},
    }


async def test_a_cloud_sessions_commit_inside_anothers_claim_is_stopped_in_an_enforce_project(
    client: PyFlyTestClient, world: Slice
) -> None:
    claim = await held_by_ana(client, world)
    started = answer(start(client, "ben-connector", cloud=True, key="start:ben"), "startSession", 201)
    session = stored(world, started)
    on_the_cloud_device = dataclasses.replace(
        CONNECTOR, device_id=session.device_id, device_label=None, trust=TrustLevel.CLOUD_REPORTED
    )
    async with web_client(
        *EXECUTION_BEANS, *HOOK_BEANS, callers={"ben-cloud": on_the_cloud_device}, overrides=world.overrides()
    ) as cloud:
        response = cloud.post(
            "/v1/git-events", json=commit_intent(started["session"]["id"]), headers=bearer("ben-cloud")
        )

    body = answer(response, "postGitEvent", 200)
    assert body["session"]["id"] == started["session"]["id"]  # the check ran in the advising cloud session
    assert body["decision"] == "deny"
    assert body["conflicts"][0]["claim"] == claim
