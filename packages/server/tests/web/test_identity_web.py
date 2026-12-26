"""Identity over HTTP: the console sign-in through the backend for frontend, the device flow (RFC 8628) and the
token-issuing operations, through pyfly's controllers, buses and command gateway; every answer validates against
contracts/openapi.yaml."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import AsyncIterator, Collection
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.identity.adapters.web.access import DeviceController
from baton_server.identity.adapters.web.auth import AuthController
from baton_server.identity.adapters.web.directory import MemberController
from baton_server.identity.application.api import IdentityApi
from baton_server.identity.application.console_login import ConsoleLoginService
from baton_server.identity.application.device_login import DeviceLoginService
from baton_server.identity.application.handlers import (
    CompleteConsoleLoginHandler,
    CreateConnectorTokenHandler,
    CreateInvitationHandler,
    DeleteInvitationHandler,
    ListInvitationsHandler,
    ListTokensHandler,
    PollDeviceTokenHandler,
    ReissueTokenHandler,
    RequestDeviceCodeHandler,
    RevokeTokenHandler,
    StartConsoleLoginHandler,
)
from baton_server.identity.application.people import InvitationService
from baton_server.identity.application.ports import ConsoleSessionStore, OrganizationRepository
from baton_server.identity.application.references import References
from baton_server.identity.application.tokens import TokenService
from baton_server.identity.domain.organization import Organization
from baton_server.identity.domain.teams import Invitation
from baton_server.identity.domain.tokens import RevocationReason
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.idempotency import IdempotencyGate
from baton_server.shared.kernel.principal import OrgRole, Principal, Surface
from baton_server.shared.persistence.synchronization import open_unit
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.identity.fakes import ConsoleSessions, Organizations
from packages.server.tests.unit.identity.test_console_login import World as SignInWorld
from packages.server.tests.unit.identity.test_identity_access import BEA
from packages.server.tests.unit.identity.test_identity_access import Directory as AccessWorld
from packages.server.tests.unit.identity.test_identity_services import ANA, ORG, World
from packages.server.tests.unit.shared.clock import START, FixedClock
from packages.server.tests.unit.shared.transactions import memory_transactions
from packages.server.tests.web.support import MemoryIdempotency, answer, bearer, web_client
from packages.server.tests.web.test_auth_login_cookie import assert_only_the_login_cookie_cleared
from packages.server.tests.web.test_identity_teams_web import Positions


class Directory:
    """What the controllers ask of ``IdentityApi``: the references of an answer."""

    async def references(self, org_id: uuid.UUID, *, members: Collection[uuid.UUID] = (), **_: object) -> References:
        return References()


@dataclass
class Web:
    client: PyFlyTestClient
    world: World
    console: Principal
    gate: MemoryIdempotency


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    with memory_transactions():
        world = World()
    world.state.organizations[next(iter(world.state.organizations))].surfaces[Surface.CLAUDE_CONNECTORS] = True
    console = world.console(OrgRole.MEMBER)
    beans = (
        DeviceController,
        AuthController,
        CreateConnectorTokenHandler,
        ReissueTokenHandler,
        RevokeTokenHandler,
        ListTokensHandler,
        RequestDeviceCodeHandler,
        PollDeviceTokenHandler,
    )
    gate = MemoryIdempotency()
    overrides = {
        TokenService: world.token_service,
        DeviceLoginService: world.device_login,
        IdentityApi: Directory(),
        IdempotencyGate: gate,
        StateReads: StateReads(Journal(world.journal_store, world.clock, positions=Positions())),
    }
    async with web_client(*beans, callers={"ana": console}, overrides=overrides) as client:
        yield Web(client, world, console, gate)


def _connector(web: Web, key: str) -> Any:
    return web.client.post(
        "/v1/connector-tokens",
        headers=bearer("ana", **{"Idempotency-Key": key}),
        json={"name": "claude.ai personal", "scopes": ["read", "claims"]},
    )


def test_a_replayed_token_call_answers_a_new_secret_and_revokes_the_first(web: Web) -> None:
    """D54, C-DB-05: the stored answer has no secret; a replay revokes the token issued under the key."""
    first = answer(_connector(web, "key-1"), "createConnectorToken", 201)
    replay_response = _connector(web, "key-1")
    replay = answer(replay_response, "createConnectorToken", 201)
    assert replay_response.headers["idempotency-replayed"] == "true"
    assert replay["token"] != first["token"]
    assert replay["token"].startswith("btn_con_")
    revoked = [t for t in web.world.state.tokens.values() if t.revoked_reason is RevocationReason.REISSUED]
    assert [encode("tok", t.id) for t in revoked] == [first["token_info"]["id"]]
    assert first["token_info"]["id"] != replay["token_info"]["id"]
    assert "token.rotated" in web.world.journaled()


def _reported_compromised(web: Web, usable_from: str) -> Any:
    """Ana reports her connector token copied, usable since ``usable_from``, three days after its issue."""
    token = answer(_connector(web, "key-1"), "createConnectorToken", 201)["token_info"]["id"]
    web.world.clock.advance(days=3)
    body = {"compromised": True, "usable_from": usable_from, "reason": "It was pasted into a shared document"}
    return web.client.post(f"/v1/tokens/{token}:revoke", headers=bearer("ana"), json=body)


@pytest.mark.parametrize(
    "sent", ["2026-12-23T19:19:43Z", "2026-12-23T21:19:43+02:00"], ids=["whole-seconds-in-utc", "another-offset"]
)
def test_a_compromised_tokens_usable_from_takes_any_rfc_3339_form_with_an_offset_and_journals_it_in_utc(
    web: Web, sent: str
) -> None:
    """AC-63 (in part: the period's form only): A token reported compromised is revoked and annotated."""
    answer(_reported_compromised(web, sent), "revokeToken", 200)
    (reported,) = [
        entry
        for entries in web.world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "token.compromise_reported"
    ]
    assert reported.payload["usable_from"] == "2026-12-23T19:19:43.000000Z"


@pytest.mark.parametrize("sent", ["2026-12-23T19:19:43", "2026-12-25T00:00:00Z"], ids=["no-offset", "after-now"])
def test_a_compromised_tokens_usable_from_without_an_offset_or_after_now_answers_422(web: Web, sent: str) -> None:
    problem = answer(_reported_compromised(web, sent), "revokeToken", 422)
    assert (problem["slug"], [error["pointer"] for error in problem["errors"]]) == ("validation", ["/usable_from"])


def test_the_idempotency_store_never_keeps_the_secret(web: Web) -> None:
    first = answer(_connector(web, "key-2"), "createConnectorToken", 201)
    stored = [row for _, row in web.gate.rows.values() if row is not None]
    assert stored
    assert all("token" not in row.body for row in stored)
    assert all(first["token"] not in str(row.body) for row in stored)


def test_a_connector_token_needs_its_surface(web: Web) -> None:
    """AC-183 (in part: no token created): A connector token needs its surface."""
    organization = next(iter(web.world.state.organizations.values()))
    organization.surfaces[Surface.CLAUDE_CONNECTORS] = False
    response = _connector(web, "key-3")
    assert response.status_code == 403
    assert response.json()["slug"] == "surface-disabled"


def test_a_connector_token_never_carries_admin_import_or_export(web: Web) -> None:
    """AC-183 (in part: no token created): A connector token never carries admin."""
    response = web.client.post(
        "/v1/connector-tokens", headers=bearer("ana"), json={"name": "c", "scopes": ["read", "journal:export"]}
    )
    assert response.status_code == 422


def _code(web: Web, **fields: str) -> Any:
    form = {
        "client_id": "baton-cli",
        "device_name": "build-box",
        "platform": "linux",
        "install_id_hash": "ab" * 32,
        **fields,
    }
    return web.client.post(
        "/v1/auth/device/code",
        content="&".join(f"{name}={value}" for name, value in form.items()),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )


def _poll(web: Web, device_code: str, grant: str = "urn:ietf:params:oauth:grant-type:device_code") -> Any:
    return web.client.post(
        "/v1/auth/device/token",
        content=f"grant_type={grant}&device_code={device_code}&client_id=baton-cli",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )


def test_a_device_code_answer_has_no_completion_link(web: Web) -> None:
    response = _code(web)
    body = answer(response, "requestDeviceCode", 200)
    assert "verification_uri_complete" not in body
    assert body["verification_uri"] == "https://baton.example/device"
    assert response.headers["cache-control"] == "no-store"


def test_a_device_code_request_with_an_unknown_field_is_refused(web: Web) -> None:
    response = _code(web, verification_uri_complete="https://evil.example")
    assert response.status_code == 422


async def test_the_device_flow_answers_rfc_8628_errors_then_the_token_once(web: Web) -> None:
    code = answer(_code(web), "requestDeviceCode", 200)
    pending = _poll(web, code["device_code"])
    assert (pending.status_code, pending.json()["error"]) == (400, "authorization_pending")
    assert _poll(web, code["device_code"], grant="password").json()["error"] == "unsupported_grant_type"
    await web.world.device_login.decide(
        web.console, entered=code["user_code"], approve=True, device_name=None, signed_in_at=web.world.clock.current
    )
    web.world.clock.advance(seconds=10)
    issued = answer(_poll(web, code["device_code"]), "pollDeviceToken", 200)
    assert issued["access_token"].startswith("btn_dev_")
    assert issued["token_kind"] == "device"  # noqa: S105 - a token kind
    web.world.clock.advance(seconds=10)
    again = _poll(web, code["device_code"])
    assert (again.status_code, again.json()["error"]) == (400, "invalid_grant")


@dataclass
class SignIn:
    client: PyFlyTestClient
    world: SignInWorld


@pytest.fixture
async def sign_in() -> AsyncIterator[SignIn]:
    world = SignInWorld()
    overrides = {
        ConsoleLoginService: world.service,
        OrganizationRepository: Organizations(world.state),
        ConsoleSessionStore: ConsoleSessions(world.state),
    }
    beans = (AuthController, StartConsoleLoginHandler, CompleteConsoleLoginHandler)
    async with web_client(*beans, callers={}, overrides=overrides) as client:
        yield SignIn(client, world)


class UnitClock(FixedClock):
    """The database clock's rule: it reads the time only inside an open unit of work."""

    async def now(self) -> dt.datetime:
        open_unit()
        return await super().now()


@pytest.fixture
async def unit_bound_sign_in() -> AsyncIterator[SignIn]:
    world = SignInWorld(UnitClock())
    overrides = {
        ConsoleLoginService: world.service,
        OrganizationRepository: Organizations(world.state),
        ConsoleSessionStore: ConsoleSessions(world.state),
    }
    beans = (AuthController, StartConsoleLoginHandler, CompleteConsoleLoginHandler)
    async with web_client(*beans, callers={}, overrides=overrides) as client:
        yield SignIn(client, world)


def _start(sign_in: SignIn, query: str = "return_to=/board") -> str:
    response = sign_in.client.get(f"/auth/login?{query}", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["cache-control"].startswith("no-store")
    return parse_qs(urlsplit(response.headers["location"]).query)["state"][0]


def test_a_sign_in_sets_http_only_cookies_and_returns_to_the_console_path(sign_in: SignIn) -> None:
    state = _start(sign_in)
    attempt = sign_in.world.attempts.rows[state]
    sign_in.world.invitations.rows.clear()
    invitation, _ = Invitation.invite(
        org_id=sign_in.world.organization.id,
        invitation_id=uuid.uuid4(),
        email="ana@example.org",
        org_role=OrgRole.MEMBER,
        invited_by=uuid.uuid4(),
        now=sign_in.world.clock.current,
    )
    sign_in.world.invitations.rows[invitation.id] = invitation
    sign_in.world.provider.claims = sign_in.world.claims(attempt.nonce)
    response = sign_in.client.get(f"/auth/callback?code=c1&state={state}", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (302, "/board")
    cookies = dict(
        re.findall(r"(baton_session|baton_csrf)=[^;]+;([^,]*(?:,(?! baton_)[^,]*)*)", response.headers["set-cookie"])
    )
    assert set(cookies) == {"baton_session", "baton_csrf"}
    assert all("HttpOnly" in flags and "SameSite=lax" in flags and "Path=/" in flags for flags in cookies.values())
    assert sign_in.world.state.console
    assert next(iter(sign_in.world.state.console.values())).ended_at is None


def test_the_callback_checks_the_id_token_against_the_database_clock_inside_a_unit(
    unit_bound_sign_in: SignIn,
) -> None:
    sign_in = unit_bound_sign_in
    state = _start(sign_in)
    attempt = sign_in.world.attempts.rows[state]
    sign_in.world.invitations.rows.clear()
    invitation, _ = Invitation.invite(
        org_id=sign_in.world.organization.id,
        invitation_id=uuid.uuid4(),
        email="ana@example.org",
        org_role=OrgRole.MEMBER,
        invited_by=uuid.uuid4(),
        now=sign_in.world.clock.current,
    )
    sign_in.world.invitations.rows[invitation.id] = invitation
    sign_in.world.provider.claims = sign_in.world.claims(attempt.nonce)
    response = sign_in.client.get(f"/auth/callback?code=c1&state={state}", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (302, "/board")
    assert "baton_session=" in response.headers["set-cookie"]


def _second_organization(sign_in: SignIn) -> uuid.UUID:
    """A deployment bootstrapped with ``--allow-additional``: Harbor Studio next to Acme."""
    harbor, _ = Organization.found(
        org_id=uuid.uuid4(), slug="harbor-studio", name="Harbor Studio", default_team_id=uuid.uuid4(), now=START
    )
    sign_in.world.state.organizations[harbor.id] = harbor
    return harbor.id


def _invite(sign_in: SignIn, org_id: uuid.UUID, email: str = "ana@example.org") -> None:
    invitation, _ = Invitation.invite(
        org_id=org_id,
        invitation_id=uuid.uuid4(),
        email=email,
        org_role=OrgRole.MEMBER,
        invited_by=uuid.uuid4(),
        now=sign_in.world.clock.current,
    )
    sign_in.world.invitations.rows[invitation.id] = invitation


def test_with_several_organizations_a_person_signs_in_to_the_one_that_admits_them(sign_in: SignIn) -> None:
    """AC-364 (in part: chooser text, same 403 for both): A person in several organizations chooses one."""
    harbor = _second_organization(sign_in)
    sign_in.world.invitations.rows.clear()
    _invite(sign_in, harbor)
    state = _start(sign_in)
    sign_in.world.provider.claims = sign_in.world.claims(sign_in.world.attempts.rows[state].nonce)
    response = sign_in.client.get(f"/auth/callback?code=c1&state={state}", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (302, "/board")
    (session,) = sign_in.world.state.console.values()
    assert session.org_id == harbor


def test_a_replayed_callback_sets_no_cookie_and_names_the_problem(sign_in: SignIn) -> None:
    state = _start(sign_in)
    sign_in.world.attempts.rows.pop(state)
    response = sign_in.client.get(f"/auth/callback?code=c1&state={state}", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/sign-in?problem=expired-token"
    assert_only_the_login_cookie_cleared(response)


def test_a_sign_in_without_an_invitation_is_asked_for_one(sign_in: SignIn) -> None:
    """The console says "Ask an Acme admin for an invitation." for this slug (R61.6, AC-428 (in part: the words)),
    never access denied."""
    state = _start(sign_in)
    attempt = sign_in.world.attempts.rows[state]
    sign_in.world.provider.claims = sign_in.world.claims(attempt.nonce, email="stranger@example.org")
    response = sign_in.client.get(f"/auth/callback?code=c1&state={state}", follow_redirects=False)
    assert response.headers["location"] == "/sign-in?problem=invitation-required&org=acme", "the only organization"
    assert_only_the_login_cookie_cleared(response)


def test_a_step_up_login_asks_the_provider_for_max_age_zero(sign_in: SignIn) -> None:
    state = _start(sign_in, "step_up=true")
    assert sign_in.world.attempts.rows[state].max_age_seconds == 0


# -- invitations over HTTP (D430, D437, D455) ------------------------------------------------------------------------


class InvitationReferences:
    """``IdentityApi.references`` over the directory world's members."""

    def __init__(self, world: AccessWorld) -> None:
        self._world = world

    async def references(self, org_id: uuid.UUID, *, members: Collection[uuid.UUID] = (), **_: object) -> References:
        known = self._world.state.members
        return References(members={member: known[member] for member in members if member in known})


@dataclass
class Invitations:
    client: PyFlyTestClient
    world: AccessWorld


@pytest.fixture
async def invitations() -> AsyncIterator[Invitations]:
    with memory_transactions():
        world = AccessWorld()
    callers = {
        "bea": world.as_member(BEA, OrgRole.MEMBER, signed_in=dt.timedelta(minutes=1)),
        "ana-admin": world.as_member(ANA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=1)),
    }
    beans = (MemberController, ListInvitationsHandler, CreateInvitationHandler, DeleteInvitationHandler)
    overrides: dict[type, Any] = {
        InvitationService: world.invitation_service,
        IdentityApi: InvitationReferences(world),
        IdempotencyGate: MemoryIdempotency(),
        StateReads: StateReads(Journal(world.journal_store, world.clock, positions=Positions())),
    }
    async with web_client(*beans, callers=callers, overrides=overrides) as client:
        yield Invitations(client, world)


def _send(invitations: Invitations, caller: str, email: str, key: str) -> Any:
    return invitations.client.post(
        "/v1/invitations", headers=bearer(caller, **{"Idempotency-Key": key}), json={"email": email}
    )


def test_invitations_name_who_invited(invitations: Invitations) -> None:
    created = answer(_send(invitations, "ana-admin", "carla@example.org", "i-1"), "createInvitation", 201)
    former = uuid.uuid4()
    gone, _ = Invitation.invite(
        org_id=ORG,
        invitation_id=uuid.uuid4(),
        email="dan@example.org",
        org_role=OrgRole.MEMBER,
        invited_by=former,
        now=START,
    )
    invitations.world.state.invitations[gone.id] = gone

    listed = answer(invitations.client.get("/v1/invitations", headers=bearer("ana-admin")), "listInvitations", 200)

    ana = {"id": encode("mbr", ANA), "display_name": invitations.world.state.members[ANA].display_name, "former": False}
    assert created["invited_by"] == ana
    by_id = {item["id"]: item["invited_by"] for item in listed["items"]}
    assert by_id[created["id"]] == ana
    assert by_id[encode("inv", gone.id)] == {
        "id": encode("mbr", former),
        "display_name": "former member",
        "former": True,
    }


def test_a_second_invitation_of_an_email_answers_409_invitation_open_naming_the_first(
    invitations: Invitations,
) -> None:
    first = answer(_send(invitations, "ana-admin", "carla@example.org", "o-1"), "createInvitation", 201)

    refused = answer(_send(invitations, "ana-admin", "CARLA@example.org", "o-2"), "createInvitation", 409)

    assert (refused["slug"], refused["invitation"]) == ("invitation-open", first["id"])
    assert len(invitations.world.state.invitations) == 1


def test_a_non_admin_gets_the_same_403_for_an_invited_email_and_any_other(invitations: Invitations) -> None:
    answer(_send(invitations, "ana-admin", "carla@example.org", "n-1"), "createInvitation", 201)

    invited = answer(_send(invitations, "bea", "carla@example.org", "n-2"), "createInvitation", 403)
    other = answer(_send(invitations, "bea", "nobody@example.org", "n-3"), "createInvitation", 403)

    def without_instance(problem: dict[str, Any]) -> dict[str, Any]:
        return {name: value for name, value in problem.items() if name != "instance"}

    assert without_instance(invited) == without_instance(other)
    assert "invitation" not in invited


def test_withdrawing_an_invitation_answers_204_and_leaves_a_record(invitations: Invitations) -> None:
    created = answer(_send(invitations, "ana-admin", "erin@example.org", "w-1"), "createInvitation", 201)

    withdrawn = invitations.client.delete(
        f"/v1/invitations/{created['id']}", headers=bearer("ana-admin", **{"Idempotency-Key": "w-2"})
    )

    assert answer(withdrawn, "deleteInvitation", 204) is None
    assert invitations.world.state.invitations == {}
    assert invitations.world.journaled()[-1] == "member.invitation_withdrawn"
