"""A revoked connector loses its sign-ins at the authorization server, and registered connector clients nobody uses
are cleaned up, against in-memory ports (contracts/mcp-auth.md "Revocation watermark" and "Client registration per
host"; C-SE-04, C-SE-06, TM-13, TM-26, AB-22, AB-23)."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Callable
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr

from baton_protocol.ids import encode
from baton_server.identity.adapters.oidc import keycloak
from baton_server.identity.adapters.oidc.keycloak import (
    UNUSED_SINCE,
    KeycloakClientDirectory,
    KeycloakProperties,
    registered_by_a_connector,
)
from baton_server.identity.application.connector_revocations import (
    NOT_REVOKED_KIND,
    REVOKED_KIND,
    ConnectorSessionRevocations,
)
from baton_server.identity.application.outbound import (
    AuthorizationServerRefusal,
    RealmClients,
    RegisteredClient,
    RevocationOutcome,
)
from baton_server.identity.application.registered_clients import DELETED_KIND, RegisteredClientCleanup, near_cap
from baton_server.identity.domain.devices import Device
from baton_server.identity.domain.events import DeviceRevoked, MemberDeactivated, MemberDeactivatedWithoutHandoff
from baton_server.identity.domain.organization import Organization
from baton_server.inbox.application.api import InboxApi
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.errors import Unavailable
from packages.server.tests.unit.identity.fakes import (
    Devices,
    Members,
    MemoryIdentity,
    Organizations,
    Watermarks,
    active_member,
)
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock
from packages.server.tests.unit.shared.transactions import active_transactions

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
# Ana's subject at the console's provider, which names no user of the baton realm.
PROVIDER_SUBJECT = "4b1f0000-0000-4000-8000-0000000000aa"
CHATGPT_CLIENT = "7c0e9f1a-2b3c-4d5e-8f60-718293a4b5c6"
CLAUDE_CLIENT = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
CHATGPT_REDIRECT = ("https://chatgpt.com/connector_platform_oauth_redirect",)
CLAUDE_REDIRECT = ("https://claude.ai/api/mcp/auth_callback",)


def _journal(store: MemoryJournal, clock: FixedClock) -> Journal:
    return Journal(store, clock, reader=store, texts=store, text_writer=store)


def _operations(store: MemoryJournal) -> list[tuple[str, str]]:
    return [
        (entry.payload["kind"], entry.payload["target"])
        for entries in store.entries_by_chain.values()
        for entry in entries
        if entry.type == "operation.reported"
    ]


# -- revoking a connector's sessions at the authorization server ------------------------------------------------------


class Revoker:
    """The authorization server's revocation: answers in order, then the last answer again."""

    def __init__(self, *answers: RevocationOutcome | Exception) -> None:
        self.answers = list(answers) or [RevocationOutcome.REVOKED]
        self.calls: list[tuple[uuid.UUID, str]] = []

    async def revoke_offline_sessions(self, member_id: uuid.UUID, client_id: str) -> RevocationOutcome:
        self.calls.append((member_id, client_id))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


class Revocations:
    def __init__(self, revoker: Revoker | None = None) -> None:
        self.state = MemoryIdentity()
        self.clock = FixedClock()
        self.transactions = active_transactions()
        self.store = MemoryJournal()
        ana = active_member(ORG, ANA, START)
        ana.oidc_issuer, ana.oidc_subject = "https://id.example/realms/console", PROVIDER_SUBJECT
        self.state.members[ANA] = ana
        self.revoker = revoker or Revoker()
        self.slept: list[float] = []
        self.service = ConnectorSessionRevocations(
            Devices(self.state),
            Watermarks(self.state),
            self.revoker,
            _journal(self.store, self.clock),
            self.clock,
            sleep=self._sleep,
        )

    async def _sleep(self, seconds: float) -> None:
        self.slept.append(seconds)

    def connector(self, client_id: str | None, member_id: uuid.UUID = ANA) -> Device:
        device, _ = Device.register_connector(
            org_id=ORG, device_id=uuid.uuid4(), member_id=member_id, host="chatgpt", now=START, client_id=client_id
        )
        self.state.devices[device.id] = device
        return device


async def test_a_revoked_oauth_connector_revokes_its_members_sessions_for_its_client_and_journals_it() -> None:
    world = Revocations()
    device = world.connector(CHATGPT_CLIENT)

    await world.service.after_device_revoked(DeviceRevoked(org_id=ORG, device_id=device.id, lost=False))

    # The member, never their subject at the console's provider, names the realm user (C-SE-04).
    assert world.revoker.calls == [(ANA, CHATGPT_CLIENT)]
    assert _operations(world.store) == [(REVOKED_KIND, CHATGPT_CLIENT)]


async def test_a_realm_without_a_user_for_the_member_is_journaled_as_not_revoked() -> None:
    world = Revocations(Revoker(RevocationOutcome.NO_ACCOUNT))
    device = world.connector(CHATGPT_CLIENT)

    await world.service.after_device_revoked(DeviceRevoked(org_id=ORG, device_id=device.id, lost=False))

    assert len(world.revoker.calls) == 1
    assert _operations(world.store) == [(NOT_REVOKED_KIND, CHATGPT_CLIENT)]


async def test_a_header_token_connector_has_no_authorization_server_sign_in_to_revoke() -> None:
    world = Revocations()
    device = world.connector(None)

    await world.service.after_device_revoked(DeviceRevoked(org_id=ORG, device_id=device.id, lost=True))

    assert world.revoker.calls == []
    assert _operations(world.store) == []


async def test_an_unreachable_authorization_server_is_retried_with_a_bound() -> None:
    world = Revocations(Revoker(Unavailable(), Unavailable(), RevocationOutcome.NOTHING_TO_REVOKE))

    outcome = await world.service.revoke(ORG, ANA, CHATGPT_CLIENT)

    assert outcome is RevocationOutcome.NOTHING_TO_REVOKE
    assert len(world.revoker.calls) == 3
    assert world.slept == [1.0, 4.0]
    assert _operations(world.store) == [(REVOKED_KIND, CHATGPT_CLIENT)]


async def test_after_three_failed_attempts_the_revocation_is_journaled_as_not_revoked() -> None:
    world = Revocations(Revoker(Unavailable()))

    outcome = await world.service.revoke(ORG, ANA, CHATGPT_CLIENT)

    assert outcome is None
    assert len(world.revoker.calls) == 3
    assert world.slept == [1.0, 4.0]
    assert _operations(world.store) == [(NOT_REVOKED_KIND, CHATGPT_CLIENT)]


async def test_a_refusal_for_good_is_not_retried() -> None:
    world = Revocations(Revoker(AuthorizationServerRefusal("403")))

    outcome = await world.service.revoke(ORG, ANA, CHATGPT_CLIENT)

    assert outcome is None
    assert len(world.revoker.calls) == 1
    assert world.slept == []
    assert _operations(world.store) == [(NOT_REVOKED_KIND, CHATGPT_CLIENT)]


async def test_without_an_admin_client_nothing_is_asked_twice_or_journaled() -> None:
    world = Revocations(Revoker(RevocationOutcome.NOT_CONFIGURED))

    outcome = await world.service.revoke(ORG, ANA, CHATGPT_CLIENT)

    assert outcome is RevocationOutcome.NOT_CONFIGURED
    assert len(world.revoker.calls) == 1
    assert _operations(world.store) == []


async def test_deactivating_a_member_sets_a_watermark_and_revokes_each_of_their_oauth_clients() -> None:
    world = Revocations()
    world.connector(CHATGPT_CLIENT)
    world.connector(CLAUDE_CLIENT)
    world.connector(None)
    revoked = world.connector("baton-codex")
    revoked.revoke(now=START, lost=False, tokens_revoked=0, sessions_ended=0)
    world.state.members[BEA] = active_member(ORG, BEA, START)
    world.connector("baton-claude-code", member_id=BEA)
    world.clock.current = START + dt.timedelta(hours=2)
    fact = MemberDeactivated(org_id=ORG, member_id=ANA, successor_id=BEA, handoff_id=uuid.uuid4())

    await world.service.on_member_deactivated(fact)
    await world.service.after_member_deactivated(fact)

    assert world.state.watermarks == {
        (ANA, CHATGPT_CLIENT): START + dt.timedelta(hours=2),
        (ANA, CLAUDE_CLIENT): START + dt.timedelta(hours=2),
    }
    assert sorted(world.revoker.calls) == sorted([(ANA, CHATGPT_CLIENT), (ANA, CLAUDE_CLIENT)])


async def test_a_member_deactivated_with_no_successor_loses_every_connector_sign_in_as_at_any_deactivation() -> None:
    """After a restore, a member deactivated again whose successor the restored database lacks hands nothing over,
    and so has no ``MemberDeactivated``: their chat connectors are cut off all the same."""
    world = Revocations()
    world.connector(CHATGPT_CLIENT)
    world.connector(None)
    world.state.members[BEA] = active_member(ORG, BEA, START)
    world.connector(CLAUDE_CLIENT, member_id=BEA)
    world.clock.current = START + dt.timedelta(hours=2)
    fact = MemberDeactivatedWithoutHandoff(org_id=ORG, member_id=ANA)

    await world.service.on_member_deactivated_without_handoff(fact)
    await world.service.after_member_deactivated_without_handoff(fact)

    assert world.state.watermarks == {(ANA, CHATGPT_CLIENT): START + dt.timedelta(hours=2)}
    assert world.revoker.calls == [(ANA, CHATGPT_CLIENT)]
    assert _operations(world.store) == [(REVOKED_KIND, CHATGPT_CLIENT)]


# -- the cleanup of registered clients and the notice near the cap ----------------------------------------------------


class Realm:
    """The authorization server's registered clients, their sessions, and what baton did to them."""

    def __init__(self, total_others: int = 10, cap: int = 1000) -> None:
        self.clients: dict[str, RegisteredClient] = {}
        self.sessions: set[str] = set()
        self.others = total_others
        self.cap = cap
        self.deleted: list[str] = []
        self.unreachable: set[str] = set()

    def register(self, client_id: str, redirects: tuple[str, ...], unused_since: dt.datetime | None = None) -> None:
        self.clients[client_id] = RegisteredClient(f"key-{client_id[:8]}", client_id, redirects, unused_since)

    async def inventory(self) -> RealmClients | None:
        return RealmClients(self.others + len(self.clients), self.cap, tuple(self.clients.values()))

    async def has_sessions(self, client: RegisteredClient) -> bool:
        if client.client_id in self.unreachable:
            raise Unavailable("The identity provider is unreachable.")
        return client.client_id in self.sessions

    async def mark_unused(self, client: RegisteredClient, since: dt.datetime) -> None:
        self.clients[client.client_id] = RegisteredClient(client.key, client.client_id, client.redirect_uris, since)

    async def mark_used(self, client: RegisteredClient) -> None:
        self.clients[client.client_id] = RegisteredClient(client.key, client.client_id, client.redirect_uris, None)

    async def delete(self, client: RegisteredClient) -> None:
        self.deleted.append(client.client_id)
        del self.clients[client.client_id]


class Inbox:
    def __init__(self) -> None:
        self.notices: list[dict[str, Any]] = []

    async def notify(self, org_id: uuid.UUID, **item: Any) -> list[object]:
        self.notices.append({"org_id": org_id, **item})
        return []


class Cleanup:
    def __init__(self, realm: Realm | None = None) -> None:
        self.state = MemoryIdentity()
        self.clock = FixedClock()
        self.transactions = active_transactions()
        self.store = MemoryJournal()
        organization, _ = Organization.found(
            org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START
        )
        self.state.organizations[ORG] = organization
        self.state.members[ANA] = active_member(ORG, ANA, START, role="admin")
        self.state.members[BEA] = active_member(ORG, BEA, START)
        self.realm = realm or Realm()
        self.inbox = Inbox()
        self.ticks = 0.0
        self.job = RegisteredClientCleanup(
            Organizations(self.state),
            Devices(self.state),
            Members(self.state),
            self.realm,
            cast("InboxApi", self.inbox),
            _journal(self.store, self.clock),
            self.clock,
            monotonic=lambda: self.ticks,
        )

    def device(self, client_id: str) -> Device:
        device, _ = Device.register_connector(
            org_id=ORG, device_id=uuid.uuid4(), member_id=BEA, host="chatgpt", now=START, client_id=client_id
        )
        self.state.devices[device.id] = device
        return device

    def later(self, hours: float) -> None:
        self.clock.current = START + dt.timedelta(hours=hours)


async def test_an_unused_registered_client_is_marked_then_deleted_after_24_hours_and_journaled() -> None:
    world = Cleanup()
    world.realm.register(CHATGPT_CLIENT, CHATGPT_REDIRECT)

    first = await world.job.run()
    world.later(23.9)
    before = await world.job.run()
    world.later(24)
    after = await world.job.run()

    assert first is not None
    assert first.marked == (CHATGPT_CLIENT,)
    assert world.realm.clients == {}
    assert world.realm.deleted == [CHATGPT_CLIENT]
    assert before is not None
    assert before.deleted == ()
    assert after is not None
    assert after.deleted == (CHATGPT_CLIENT,)
    assert _operations(world.store) == [(DELETED_KIND, CHATGPT_CLIENT)]


async def test_a_client_with_an_active_connector_device_or_a_session_is_kept_and_its_mark_cleared() -> None:
    world = Cleanup()
    day_ago = START - dt.timedelta(hours=30)
    world.realm.register(CHATGPT_CLIENT, CHATGPT_REDIRECT, unused_since=day_ago)
    world.realm.register(CLAUDE_CLIENT, CLAUDE_REDIRECT, unused_since=day_ago)
    world.device(CHATGPT_CLIENT)
    world.realm.sessions.add(CLAUDE_CLIENT)

    run = await world.job.run()

    assert run is not None
    assert run.deleted == ()
    assert {client.unused_since for client in world.realm.clients.values()} == {None}


async def test_a_revoked_connector_device_does_not_keep_its_client() -> None:
    world = Cleanup()
    world.realm.register(CHATGPT_CLIENT, CHATGPT_REDIRECT, unused_since=START - dt.timedelta(hours=24))
    world.device(CHATGPT_CLIENT).revoke(now=START, lost=False, tokens_revoked=0, sessions_ended=0)

    run = await world.job.run()

    assert run is not None
    assert run.deleted == (CHATGPT_CLIENT,)


async def test_batons_own_clients_and_clients_of_other_hosts_are_never_touched() -> None:
    world = Cleanup()
    long_ago = START - dt.timedelta(days=30)
    world.realm.register("baton-claude", CLAUDE_REDIRECT, unused_since=long_ago)
    world.realm.register("2f1e0d9c-8b7a-4654-9321-0fedcba98765", ("https://attacker.test/cb",), unused_since=long_ago)
    world.realm.register("3a2b1c0d-9e8f-4a7b-8c6d-5e4f3a2b1c0d", (*CLAUDE_REDIRECT, *CHATGPT_REDIRECT), long_ago)

    run = await world.job.run()

    assert run is not None
    assert (run.deleted, run.marked) == ((), ())
    assert world.realm.deleted == []


async def test_a_mark_in_the_future_starts_the_24_hours_again() -> None:
    world = Cleanup()
    world.realm.register(CHATGPT_CLIENT, CHATGPT_REDIRECT, unused_since=START + dt.timedelta(days=365))

    run = await world.job.run()
    world.later(24)
    later = await world.job.run()

    assert run is not None
    assert run.marked == (CHATGPT_CLIENT,)
    assert world.realm.deleted == [CHATGPT_CLIENT]
    assert later is not None
    assert later.deleted == (CHATGPT_CLIENT,)


async def test_a_run_stopped_halfway_still_journals_what_it_deleted() -> None:
    world = Cleanup()
    world.realm.register(CLAUDE_CLIENT, CLAUDE_REDIRECT, unused_since=START - dt.timedelta(hours=25))
    world.realm.register(CHATGPT_CLIENT, CHATGPT_REDIRECT)
    world.realm.unreachable.add(CHATGPT_CLIENT)

    with pytest.raises(Unavailable):
        await world.job.run()

    assert world.realm.deleted == [CLAUDE_CLIENT]
    assert _operations(world.store) == [(DELETED_KIND, CLAUDE_CLIENT)]


@pytest.mark.parametrize(("total", "cap", "near"), [(800, 1000, True), (799, 1000, False), (4, 5, True), (3, 5, False)])
def test_near_the_cap_is_80_percent_or_more(total: int, cap: int, near: bool) -> None:
    assert near_cap(total, cap) is near


async def test_the_admins_get_one_notice_a_day_at_80_percent_of_the_cap_and_again_after_it_falls_back() -> None:
    world = Cleanup(Realm(total_others=800, cap=1000))

    first = await world.job.run()
    world.ticks = 23 * 3600.0
    same_day = await world.job.run()
    world.ticks = 24 * 3600.0
    next_day = await world.job.run()
    world.realm.others = 10
    await world.job.run()
    world.realm.others = 800
    world.ticks += 60
    back = await world.job.run()

    assert [run.noticed for run in (first, same_day, next_day, back) if run is not None] == [True, False, True, True]
    assert {(notice["org_id"], tuple(notice["member_ids"])) for notice in world.inbox.notices} == {(ORG, (ANA,))}
    assert len(world.inbox.notices) == 3
    assert world.inbox.notices[0]["kind"] == "notice"
    assert "800 of its 1000 clients" in world.inbox.notices[0]["summary"]


async def test_deleted_clients_count_before_the_notice_is_decided() -> None:
    realm = Realm(total_others=799, cap=1000)
    world = Cleanup(realm)
    realm.register(CHATGPT_CLIENT, CHATGPT_REDIRECT, unused_since=START - dt.timedelta(hours=25))

    run = await world.job.run()

    assert run is not None
    assert (run.total, run.noticed) == (799, False)
    assert world.inbox.notices == []


# -- the Keycloak admin client ----------------------------------------------------------------------------------------


def _properties() -> KeycloakProperties:
    return KeycloakProperties(
        base_url="http://127.0.0.1:8080",
        realm="baton",
        client_id="baton-resource",
        client_secret=SecretStr("s3cret-for-tests"),
    )


class AdminApi:
    """Keycloak's token endpoint and admin API as a transport: each admin request answers ``respond``."""

    def __init__(self, respond: Callable[[httpx.Request], httpx.Response]) -> None:
        self.respond = respond
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/protocol/openid-connect/token"):
            return httpx.Response(200, json={"access_token": "admin-token", "expires_in": 300})
        self.requests.append(request)
        return self.respond(request)


@pytest.fixture
def admin_api(monkeypatch: pytest.MonkeyPatch) -> Callable[[Callable[[httpx.Request], httpx.Response]], AdminApi]:
    def install(respond: Callable[[httpx.Request], httpx.Response]) -> AdminApi:
        api = AdminApi(respond)
        real = httpx.AsyncClient

        def client(**options: Any) -> httpx.AsyncClient:
            return real(transport=httpx.MockTransport(api.handle), **options)

        monkeypatch.setattr(httpx, "AsyncClient", client)
        return api

    return install


ANA_REF = encode("mbr", ANA)
REALM_USER = "6d0c2b9e-31f4-4f6e-9a57-1c2d3e4f5a6b"


def _realm_user(username: str = ANA_REF, **changes: Any) -> dict[str, Any]:
    return {"id": REALM_USER, "username": username, "attributes": {"baton_member": [username]}, **changes}


def _realm(users: list[dict[str, Any]], revoke_status: int = 204) -> Callable[[httpx.Request], httpx.Response]:
    """The realm's user search answers ``users``; a consent's revocation answers ``revoke_status``."""

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/admin/realms/baton/users":
            return httpx.Response(200, json=users)
        return httpx.Response(revoke_status)

    return respond


@pytest.mark.parametrize(
    ("status", "outcome"),
    [(204, RevocationOutcome.REVOKED), (404, RevocationOutcome.NOTHING_TO_REVOKE)],
)
async def test_revoking_finds_the_realm_user_the_broker_made_for_the_member_and_revokes_its_consent(
    admin_api: Callable[..., AdminApi], status: int, outcome: RevocationOutcome
) -> None:
    api = admin_api(_realm([_realm_user()], revoke_status=status))

    answer = await KeycloakClientDirectory(_properties()).revoke_offline_sessions(ANA, CHATGPT_CLIENT)

    search, revoke = api.requests
    assert answer is outcome
    assert (search.method, search.url.path) == ("GET", "/admin/realms/baton/users")
    assert search.url.params["username"] == ANA_REF
    assert search.url.params["exact"] == "true"
    assert (revoke.method, revoke.url.path) == (
        "DELETE",
        f"/admin/realms/baton/users/{REALM_USER}/consents/{CHATGPT_CLIENT}",
    )
    assert revoke.headers["authorization"] == "Bearer admin-token"


@pytest.mark.parametrize(
    "users",
    [
        pytest.param([], id="no-user"),
        # Keycloak's search may answer near matches; without the attribute only the username tells them apart.
        pytest.param([_realm_user(username=ANA_REF + "x", attributes={})], id="a-longer-username"),
        pytest.param([_realm_user(attributes={"baton_member": [encode("mbr", BEA)]})], id="another-member-s-attribute"),
        pytest.param([_realm_user(id="../../clients/x")], id="an-id-that-would-change-the-path"),
        # httpx removes dot segments, so a user id of ".." would turn the consent's path into the realm's own.
        pytest.param([_realm_user(id="..")], id="a-dot-dot-id"),
        pytest.param([_realm_user(id=".")], id="a-dot-id"),
        # Keycloak makes its users' ids as UUIDs in their canonical form; anything else is not a user it made.
        pytest.param([_realm_user(id="ana")], id="a-name-for-an-id"),
        pytest.param([_realm_user(id=REALM_USER.upper())], id="an-upper-case-uuid"),
        pytest.param([_realm_user(id="{" + REALM_USER + "}")], id="a-braced-uuid"),
        pytest.param([_realm_user(id=REALM_USER.replace("-", ""))], id="a-uuid-without-hyphens"),
    ],
)
async def test_a_realm_without_the_members_user_revokes_nothing_and_says_so(
    admin_api: Callable[..., AdminApi], users: list[dict[str, Any]]
) -> None:
    api = admin_api(_realm(users))

    answer = await KeycloakClientDirectory(_properties()).revoke_offline_sessions(ANA, CHATGPT_CLIENT)

    assert answer is RevocationOutcome.NO_ACCOUNT
    assert [request.method for request in api.requests] == ["GET"]


@pytest.mark.parametrize(
    ("status", "error"), [(503, Unavailable), (429, Unavailable), (403, AuthorizationServerRefusal)]
)
@pytest.mark.parametrize("step", ["search", "revoke"])
async def test_a_failed_revocation_says_whether_it_may_pass(
    admin_api: Callable[..., AdminApi], status: int, error: type[Exception], step: str
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and step == "revoke":
            return httpx.Response(200, json=[_realm_user()])
        return httpx.Response(status)

    admin_api(respond)

    with pytest.raises(error):
        await KeycloakClientDirectory(_properties()).revoke_offline_sessions(ANA, CHATGPT_CLIENT)


async def test_an_id_that_could_change_the_admin_path_is_refused_before_any_call(
    admin_api: Callable[..., AdminApi],
) -> None:
    api = admin_api(_realm([_realm_user()]))
    directory = KeycloakClientDirectory(_properties())

    with pytest.raises(AuthorizationServerRefusal):
        await directory.revoke_offline_sessions(ANA, "../../clients/x")
    # httpx removes dot segments: a client id of ".." would turn the consent's DELETE into one of the realm user.
    for dots in ("..", "."):
        with pytest.raises(AuthorizationServerRefusal):
            await directory.revoke_offline_sessions(ANA, dots)
    with pytest.raises(AuthorizationServerRefusal):
        await directory.delete(RegisteredClient("../users", CHATGPT_CLIENT, (), None))
    assert api.requests == []


async def test_without_settings_nothing_is_called() -> None:
    directory = KeycloakClientDirectory(KeycloakProperties())

    assert await directory.revoke_offline_sessions(ANA, CHATGPT_CLIENT) is RevocationOutcome.NOT_CONFIGURED
    assert await directory.inventory() is None


def _client(client_id: str, **changes: Any) -> dict[str, Any]:
    return {
        "id": client_id,
        "clientId": client_id,
        "publicClient": True,
        "consentRequired": True,
        "defaultClientScopes": ["baton-mcp", "basic"],
        "redirectUris": list(CHATGPT_REDIRECT),
        "attributes": {},
        **changes,
    }


@pytest.mark.parametrize(
    ("changes", "registered"),
    [
        ({}, True),
        ({"clientId": "chatgpt-by-an-admin"}, False),
        ({"publicClient": False}, False),
        ({"consentRequired": False}, False),
        ({"bearerOnly": True}, False),
        ({"defaultClientScopes": ["basic"]}, False),
    ],
)
def test_a_connectors_registration_is_told_from_the_realms_other_clients(
    changes: dict[str, Any], registered: bool
) -> None:
    assert registered_by_a_connector(_client(CHATGPT_CLIENT, **changes)) is registered


async def test_the_inventory_counts_every_client_over_pages_and_reads_the_unused_mark(
    admin_api: Callable[..., AdminApi],
) -> None:
    others = [{"id": f"id-{n}", "clientId": f"client-{n}"} for n in range(keycloak.CLIENT_PAGE)]
    marked = _client(CHATGPT_CLIENT, attributes={UNUSED_SINCE: str(int(START.timestamp()))})
    pages = {"0": others, str(keycloak.CLIENT_PAGE): [marked, _client(CLAUDE_CLIENT)]}
    api = admin_api(lambda request: httpx.Response(200, json=pages[request.url.params["first"]]))

    realm = await KeycloakClientDirectory(_properties()).inventory()

    assert realm is not None
    assert (realm.total, realm.cap) == (keycloak.CLIENT_PAGE + 2, 1000)
    assert [(client.client_id, client.unused_since) for client in realm.registered] == [
        (CHATGPT_CLIENT, START),
        (CLAUDE_CLIENT, None),
    ]
    assert [request.url.params["first"] for request in api.requests] == ["0", str(keycloak.CLIENT_PAGE)]


async def test_marking_changes_only_the_unused_attribute(admin_api: Callable[..., AdminApi]) -> None:
    api = admin_api(lambda request: httpx.Response(204))
    client = RegisteredClient(CHATGPT_CLIENT, CHATGPT_CLIENT, CHATGPT_REDIRECT, None)
    directory = KeycloakClientDirectory(_properties())

    await directory.mark_unused(client, START)
    await directory.mark_used(client)

    bodies = [json.loads(request.content) for request in api.requests]
    assert bodies == [{"attributes": {UNUSED_SINCE: str(int(START.timestamp()))}}, {"attributes": {UNUSED_SINCE: ""}}]
    assert {(request.method, request.url.path) for request in api.requests} == {
        ("PUT", f"/admin/realms/baton/clients/{CHATGPT_CLIENT}")
    }


async def test_a_client_with_any_session_is_in_use(admin_api: Callable[..., AdminApi]) -> None:
    counts = {"session-count": 0, "offline-session-count": 1}
    admin_api(lambda request: httpx.Response(200, json={"count": counts[request.url.path.rsplit("/", 1)[1]]}))
    client = RegisteredClient(CHATGPT_CLIENT, CHATGPT_CLIENT, CHATGPT_REDIRECT, None)

    in_use = await KeycloakClientDirectory(_properties()).has_sessions(client)
    counts["offline-session-count"] = 0
    unused = await KeycloakClientDirectory(_properties()).has_sessions(client)

    assert (in_use, unused) == (True, False)
