"""D613 over HTTP: every write that acts in or for a named session (a heartbeat, a lane, a status block, an activity, a
run) answers 404 to a caller with no device naming its member's laptop session, a delegated token or the console,
exactly like an unknown id, and journals nothing; the laptop's own device token still writes there. Each answer is
checked against contracts/openapi.yaml."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.coordination.builders import ORG
from packages.server.tests.unit.execution.slices import (
    EXECUTION_BEANS,
    HOOK_BEANS,
    Slice,
    console_caller,
    device_caller,
    member,
)
from packages.server.tests.web.support import answer, bearer, web_client

ITEM = "T-ihu5cyodam75"
DELEGATED = Principal(
    org_id=ORG,
    kind=PrincipalKind.MEMBER,
    scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.LEDGER}),
    trust=TrustLevel.SERVICE,
    surface=Surface.API_TOKENS,
    member_id=member("ana"),
    service_account_id=uuid.uuid5(uuid.NAMESPACE_URL, "service-account:reporting"),
    on_behalf_of=member("ana"),
    token_kind=TokenKind.DELEGATED.value,
)
"""A service account's delegated token acting for Ana: no device and no session of its own."""
CALLERS = {"ana": device_caller("ana"), "reporting": DELEGATED, "ana-console": console_caller("ana", OrgRole.MEMBER)}
WRITES: dict[str, tuple[str, str, dict[str, Any], str, int]] = {
    "heartbeat": ("{s}/heartbeat", "heartbeatSession", {"activity": True}, "/v1/sessions/", 200),
    "lane": ("{s}/lanes", "startLane", {"label": "reviewer", "host_agent_id": "a-1"}, "/v1/sessions/", 201),
    "status": ("{s}/status", "postStatusBlock", {"text": "- **Done:** the survey"}, "/v1/sessions/", 201),
    "activity": ("", "startActivity", {"item": ITEM, "title": "survey", "session": "{s}"}, "/v1/activities", 201),
    "run": (
        "",
        "startRun",
        {"goal": "the survey", "mode": "auto", "kind_of_work": "research", "estimate_minutes": 30, "session": "{s}"},
        "/v1/runs",
        201,
    ),
}


@pytest.fixture
def world() -> Slice:
    world = Slice()
    world.items.add(ITEM)
    return world


@pytest.fixture
async def client(world: Slice) -> AsyncIterator[PyFlyTestClient]:
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=world.overrides()) as started:
        yield started


def laptop_session(client: PyFlyTestClient) -> str:
    request = {
        "host_kind": "claude-code",
        "host_session_id": "ana-laptop",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
    }
    started = answer(client.post("/v1/sessions", json=request, headers=bearer("ana")), "startSession", 201)
    return started["session"]["id"]


def post(client: PyFlyTestClient, write: str, session: str, caller: str) -> Any:
    suffix, _, body, prefix, _ = WRITES[write]
    filled = {key: value.format(s=session) if isinstance(value, str) else value for key, value in body.items()}
    path = prefix + suffix.format(s=session)
    return client.post(path, json=filled, headers=bearer(caller, **{"Idempotency-Key": f"{write}:{caller}"}))


@pytest.mark.parametrize("write", list(WRITES))
@pytest.mark.parametrize("caller", ["reporting", "ana-console"], ids=["delegated", "console"])
def test_a_caller_without_a_device_naming_the_laptop_session_gets_404_and_nothing_is_journaled(
    write: str, caller: str, client: PyFlyTestClient, world: Slice
) -> None:
    session = laptop_session(client)
    before = world.types()
    refused = post(client, write, session, caller)
    assert answer(refused, WRITES[write][1], 404)["slug"] == "not-found"
    assert world.types() == before


@pytest.mark.parametrize("write", list(WRITES))
def test_the_laptops_own_device_token_still_writes_in_its_session(write: str, client: PyFlyTestClient) -> None:
    session = laptop_session(client)
    _, operation, _, _, status = WRITES[write]
    answer(post(client, write, session, "ana"), operation, status)
