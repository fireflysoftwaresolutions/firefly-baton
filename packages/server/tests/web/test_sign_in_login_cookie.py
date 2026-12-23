"""The login cookie of the sign-ins an organization's provider starts outside ``/auth/login``: a member's identity
link (``startMyIdentityLink``) and an admin's provider test (``testIdentityProvider``) bind their callback to the
browser that started them (login CSRF), through pyfly's controllers and the command gateway.

The cookie carries the browser secret of the attempt the committed command kept: a retried command (a transient
database failure) keeps only its last attempt, and a replay under the same ``Idempotency-Key`` starts no attempt and
sets no cookie."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator, Collection, Iterable
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient
from pyfly.testing.client import TestResponse

from baton_protocol.ids import encode
from baton_server.identity.adapters.web.links import MyIdentityLinkController
from baton_server.identity.adapters.web.sign_in import SignInSettingsController
from baton_server.identity.application.api import IdentityApi
from baton_server.identity.application.authentication import console_principal
from baton_server.identity.application.identity_links import IdentityLinkService, PreparedLink
from baton_server.identity.application.outbound import OrganizationProviderClient, ProviderStepFailed
from baton_server.identity.application.ports import ProviderTestState
from baton_server.identity.application.references import References
from baton_server.identity.application.sign_in_handlers import (
    PrepareIdentityProviderTestHandler,
    PrepareMyIdentityLinkHandler,
    StartIdentityProviderTestHandler,
    StartMyIdentityLinkHandler,
)
from baton_server.identity.application.sign_in_settings import PreparedTest, ProviderTestView, SignInSettingsService
from baton_server.identity.domain.console import ConsoleSession, LoginAttempt, LoginPurpose, LoginStart, secret_hash
from baton_server.identity.domain.providers import ProviderSettings
from baton_server.identity.domain.sign_in_policy import SettingsUnderTest
from baton_server.shared.kernel.idempotency import IdempotencyGate, IdempotencyRequest, StoredResponse
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.persistence.retryable import SerializationFailure
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.identity.fakes import active_member
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.web.support import MemoryIdempotency, answer, bearer, web_client
from packages.server.tests.web.test_sign_in_answers import entra, provider_test

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e70")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e71")
PROVIDER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e72")
LINK = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e73")
_COOKIE = re.compile(r"(?:^|, )([A-Za-z_][\w-]*)=([^;]*)((?:;[^,]*(?:, \d\d [A-Z][a-z]{2} [^;]*)?)*)")


def _authorization_url(attempt: LoginAttempt) -> str:
    return f"https://login.example.test/authorize?state={attempt.state}"


class Links:
    """``IdentityLinkService``'s start of a link: one attempt per run of the command, as the service keeps it."""

    def __init__(self) -> None:
        self.started: list[LoginAttempt] = []

    async def prepare_start(self, principal: Principal, link_id: uuid.UUID) -> PreparedLink:
        return PreparedLink(link_id, PROVIDER, entra())

    async def start(self, principal: Principal, prepared: PreparedLink) -> LoginStart:
        assert principal.member_id is not None
        attempt = LoginAttempt.start(
            return_to=None,
            now=START,
            purpose=LoginPurpose.LINK,
            org_id=principal.org_id,
            provider_id=prepared.provider_id,
            member_id=principal.member_id,
            target_id=prepared.link_id,
        )
        self.started.append(attempt)
        return attempt.started(_authorization_url(attempt))


class ProviderTests:
    """``SignInSettingsService``'s start of a provider test: one attempt per run of the command."""

    def __init__(self) -> None:
        self.started: list[LoginAttempt] = []

    async def prepare_test(self, principal: Principal, provider_id: uuid.UUID) -> PreparedTest:
        return PreparedTest(provider_id, SettingsUnderTest.LIVE, 1, entra())

    async def start_test(
        self, principal: Principal, prepared: PreparedTest, failure: ProviderStepFailed | None
    ) -> ProviderTestView:
        assert principal.member_id is not None
        test = provider_test(
            ProviderTestState.WAITING_FOR_SIGN_IN, org_id=principal.org_id, started_by_member_id=principal.member_id
        )
        attempt = LoginAttempt.start(
            return_to=None,
            now=START,
            max_age_seconds=0,
            purpose=LoginPurpose.TEST,
            org_id=principal.org_id,
            provider_id=prepared.provider_id,
            member_id=principal.member_id,
            target_id=test.id,
        )
        self.started.append(attempt)
        return ProviderTestView(test, _authorization_url(attempt), attempt.browser_secret)


class Client:
    """The organization's provider, prepared without a network call."""

    async def prepare(self, provider_id: uuid.UUID, settings: ProviderSettings) -> None:
        return None


class Directory:
    """What the settings controller asks of ``IdentityApi``: the member who started a test."""

    async def references(self, org_id: uuid.UUID, *, members: Collection[uuid.UUID] = (), **_: object) -> References:
        return References(members={member_id: active_member(org_id, member_id, START) for member_id in members})


class FlakyIdempotency(MemoryIdempotency):
    """The first ``complete`` loses a race (40001), so the gateway runs the command again from the start."""

    def __init__(self) -> None:
        super().__init__()
        self.failures = 0

    async def complete(
        self, request: IdempotencyRequest, response: StoredResponse, *, secret_fields: Iterable[str] = ()
    ) -> None:
        if self.failures == 0:
            self.failures += 1
            raise SerializationFailure
        await super().complete(request, response, secret_fields=secret_fields)


@dataclass
class Web:
    client: PyFlyTestClient
    links: Links
    tests: ProviderTests


def _principal(role: OrgRole) -> Principal:
    session, _, _ = ConsoleSession.open(
        org_id=ORG, session_id=uuid.uuid4(), member_id=ANA, baton_session_id=uuid.uuid4(), now=START, auth_time=START
    )
    return console_principal(session, role)


async def _web(gate: MemoryIdempotency) -> AsyncIterator[Web]:
    links, tests = Links(), ProviderTests()
    beans = (
        MyIdentityLinkController,
        SignInSettingsController,
        PrepareMyIdentityLinkHandler,
        StartMyIdentityLinkHandler,
        PrepareIdentityProviderTestHandler,
        StartIdentityProviderTestHandler,
    )
    overrides: dict[type, Any] = {
        IdentityLinkService: links,
        SignInSettingsService: tests,
        OrganizationProviderClient: Client(),
        IdentityApi: Directory(),
        StateReads: object(),
        IdempotencyGate: gate,
    }
    callers = {"ana": _principal(OrgRole.MEMBER), "ana-admin": _principal(OrgRole.ADMIN)}
    async with web_client(*beans, callers=callers, overrides=overrides) as client:
        yield Web(client, links, tests)


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    async for started in _web(MemoryIdempotency()):
        yield started


@pytest.fixture
async def flaky() -> AsyncIterator[Web]:
    async for started in _web(FlakyIdempotency()):
        yield started


def _cookies(response: TestResponse) -> dict[str, tuple[str, str]]:
    header = response.headers.get("set-cookie", "")
    return {name: (value, flags) for name, value, flags in _COOKIE.findall(header)}


def _start_link(web: Web, key: str) -> TestResponse:
    return web.client.post(
        f"/v1/me/identity-links/{encode('lnk', LINK)}:start", headers=bearer("ana", **{"Idempotency-Key": key})
    )


def _start_test(web: Web, key: str) -> TestResponse:
    return web.client.post(
        f"/v1/organization/identity-providers/{encode('idp', PROVIDER)}:test",
        headers=bearer("ana-admin", **{"Idempotency-Key": key}),
    )


START_OF = {"link": (_start_link, "startMyIdentityLink", 200), "test": (_start_test, "testIdentityProvider", 201)}


def _started(web: Web, kind: str) -> list[LoginAttempt]:
    return web.links.started if kind == "link" else web.tests.started


@pytest.mark.parametrize("kind", ["link", "test"])
def test_a_start_sets_an_http_only_lax_login_cookie_whose_hash_the_attempt_keeps(web: Web, kind: str) -> None:
    start, operation, status = START_OF[kind]

    response = start(web, "k-1")

    body = answer(response, operation, status)
    (attempt,) = _started(web, kind)
    assert body["authorization_url"] == _authorization_url(attempt)
    secret, flags = _cookies(response)["baton_login"]
    assert "HttpOnly" in flags
    assert "SameSite=lax" in flags
    assert "Path=/" in flags
    assert "Max-Age=600" in flags
    assert secret_hash(secret) == attempt.browser_hash


@pytest.mark.parametrize("kind", ["link", "test"])
def test_a_replay_under_the_same_key_starts_nothing_and_sets_no_login_cookie(web: Web, kind: str) -> None:
    start, _, status = START_OF[kind]
    start(web, "k-1")

    replay = start(web, "k-1")

    assert replay.status_code == status
    assert replay.headers["idempotency-replayed"] == "true"
    assert "authorization_url" not in replay.json()
    assert "baton_login" not in _cookies(replay)
    assert len(_started(web, kind)) == 1


@pytest.mark.parametrize("kind", ["link", "test"])
def test_a_retried_start_binds_the_browser_to_the_attempt_it_kept(flaky: Web, kind: str) -> None:
    start, operation, status = START_OF[kind]

    response = start(flaky, "k-1")

    answer(response, operation, status)
    first, kept = _started(flaky, kind)
    secret, _ = _cookies(response)["baton_login"]
    assert secret_hash(secret) == kept.browser_hash
    assert secret_hash(secret) != first.browser_hash
