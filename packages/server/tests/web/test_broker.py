"""baton's broker for the MCP authorization server over REST (ADR 0049 decision 13): the one client and its one
redirect, a live console session used without a second sign-in, the console sign-in otherwise, codes of 60 seconds
used once with PKCE S256, and the ES256 ID token; every answer validates against contracts/openapi.yaml."""

from __future__ import annotations

import base64
import dataclasses
import datetime as dt
import hashlib
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm
from pyfly.testing import PyFlyTestClient
from pyfly.testing.client import TestResponse

from baton_protocol.ids import encode
from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.oidc.broker_keys import KeyRingSigner
from baton_server.identity.adapters.web.broker import BrokerController
from baton_server.identity.application.broker import (
    AuthorizeBrokerHandler,
    BrokerService,
    RedeemBrokerCodeHandler,
    ResumeBrokerHandler,
)
from baton_server.identity.application.ports import BrokerCode
from baton_server.identity.application.sign_in_window import SignInWindow
from baton_server.identity.domain.console import ConsoleSession, LoginPurpose, SessionPurpose
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, Organization
from baton_server.identity.domain.sign_in_policy import Suspension
from baton_server.identity.domain.tokens import parse_token
from baton_server.integration.mcp.oauth.tokens import looks_like_jwt
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import ConsoleSessions, Members, MemoryIdentity
from packages.server.tests.unit.identity.test_console_login import Attempts
from packages.server.tests.unit.shared.clock import START, FixedClock
from packages.server.tests.web.support import answer, web_client

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e01")
PUBLIC_URL = "http://127.0.0.1:8080"
ISSUER = f"{PUBLIC_URL}/auth/broker"
KEYCLOAK = "http://127.0.0.1:9090/realms/baton/broker/baton/endpoint"
SECRET = "s" * 40
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"  # RFC 7636 appendix B


def _key() -> tuple[ec.EllipticCurvePrivateKey, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    der = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return key, base64.urlsafe_b64encode(der).rstrip(b"=").decode("ascii")


class Codes:
    """``broker_codes`` in memory: a row is redeemed once, and only while ``expires_at`` is after the clock."""

    def __init__(self, clock: FixedClock) -> None:
        self.clock = clock
        self.rows: dict[bytes, BrokerCode] = {}

    async def put(self, code: BrokerCode) -> None:
        self.rows[code.code_hash] = code

    async def redeem(self, code_hash: bytes) -> BrokerCode | None:
        found = self.rows.pop(code_hash, None)
        return found if found is not None and found.expires_at > await self.clock.now() else None


class Window:
    def __init__(self) -> None:
        self.suspended: set[uuid.UUID] = set()

    async def of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Suspension:
        return Suspension(applies=True, suspended=member_id in self.suspended)


@dataclass
class Broker:
    client: PyFlyTestClient
    state: MemoryIdentity
    attempts: Attempts
    codes: Codes
    clock: FixedClock
    window: Window
    public_keys: dict[str, ec.EllipticCurvePublicKey]

    def session(self, purpose: SessionPurpose = SessionPurpose.FULL, *, opened: dt.datetime = START) -> str:
        """A console session of Ana opened at ``opened``; answers its cookie."""
        session, cookie, _ = ConsoleSession.open(
            org_id=ORG,
            session_id=uuid.uuid4(),
            member_id=ANA,
            baton_session_id=uuid.uuid4(),
            now=opened,
            auth_time=opened - dt.timedelta(days=3),  # a provider's claim, which the broker never passes on
            purpose=purpose,
        )
        self.state.console[session.id] = session
        return cookie


def _query(**changes: str | None) -> str:
    params: dict[str, str | None] = {
        "response_type": "code",
        "client_id": "baton-broker",
        "redirect_uri": KEYCLOAK,
        "scope": "openid",
        "state": "kc-state-0123456789",
        "nonce": "kc-nonce-0123456789",
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
    }
    params.update(changes)
    return urlencode({name: value for name, value in params.items() if value is not None})


@pytest.fixture
async def broker(request: pytest.FixtureRequest) -> AsyncIterator[Broker]:
    """The broker on ``PUBLIC_URL``, or on the public URL a test passes as the fixture's parameter."""
    public_url = cast("str", getattr(request, "param", PUBLIC_URL))
    clock = FixedClock(START + dt.timedelta(hours=1))
    state = MemoryIdentity()
    organization, _ = Organization.found(org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START)
    state.organizations[ORG] = organization
    state.members[ANA] = Member(
        org_id=ORG,
        id=ANA,
        kind=MemberKind.PERSON,
        status=MemberStatus.ACTIVE,
        org_role=OrgRole.MEMBER,
        display_name="Ana",
        created_at=START,
        email="ana@example.org",
    )
    old, old_text = _key()
    new, new_text = _key()
    properties = BatonProperties.model_validate(
        {
            "profile": "test",
            "public_url": public_url,
            "broker": {
                "client_secret": SECRET,
                "redirect_uri": KEYCLOAK,
                "signing_keys": f"k2027={new_text},k2026={old_text}",
                "active_signing_key": "k2026",
            },
        }
    )
    attempts, codes, window = Attempts(), Codes(clock), Window()
    signer = KeyRingSigner(properties.broker.key_ring(), properties.broker.active_signing_key)
    service = BrokerService(
        attempts,
        codes,
        ConsoleSessions(state),
        Members(state),
        signer,
        clock,
        properties,
        window=cast("SignInWindow", window),
    )
    beans = (BrokerController, AuthorizeBrokerHandler, ResumeBrokerHandler, RedeemBrokerCodeHandler)
    async with web_client(
        *beans, callers={}, overrides={BrokerService: service, BatonProperties: properties}
    ) as client:
        keys = {"k2026": old.public_key(), "k2027": new.public_key()}
        yield Broker(client, state, attempts, codes, clock, window, keys)


def _authorize(broker: Broker, query: str, cookie: str | None = None) -> TestResponse:
    headers = {"Cookie": cookie} if cookie is not None else {}
    return broker.client.get(f"/auth/broker/authorize?{query}", headers=headers, follow_redirects=False)


def _basic(client: str = "baton-broker", secret: str = SECRET) -> dict[str, str]:
    raw = base64.b64encode(f"{client}:{secret}".encode()).decode("ascii")
    return {"Authorization": f"Basic {raw}", "Content-Type": "application/x-www-form-urlencoded"}


def _token(broker: Broker, code: str, *, verifier: str = VERIFIER, headers: dict[str, str] | None = None) -> Any:
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": KEYCLOAK, "code_verifier": verifier}
    return broker.client.post("/auth/broker/token", content=urlencode(form), headers=headers or _basic())


def _code_from(response: TestResponse) -> dict[str, str]:
    assert response.status_code == 302, response.body
    location = response.headers["location"]
    assert location.startswith(KEYCLOAK + "?"), location
    return {name: values[0] for name, values in parse_qs(urlsplit(location).query).items()}


_COOKIE = re.compile(r"(?:^|, )([A-Za-z_][\w-]*)=([^;]*)((?:;[^,]*(?:, \d\d [A-Z][a-z]{2} [^;]*)?)*)")


def _set_cookie(response: TestResponse, name: str) -> str:
    """The Set-Cookie of ``name``: its value, then its attributes."""
    header = response.headers.get("set-cookie", "")
    found = {cookie: f"{cookie}={value}{flags}" for cookie, value, flags in _COOKIE.findall(header)}
    return found[name]


def test_the_discovery_names_the_one_client_s_endpoints(broker: Broker) -> None:
    response = broker.client.get("/auth/broker/.well-known/openid-configuration")
    body = answer(response, "getBrokerConfiguration", 200)
    assert body["issuer"] == ISSUER
    assert body["authorization_endpoint"] == f"{ISSUER}/authorize"
    assert body["token_endpoint"] == f"{ISSUER}/token"
    assert body["jwks_uri"] == f"{ISSUER}/jwks"
    assert body["id_token_signing_alg_values_supported"] == ["ES256"]
    assert body["code_challenge_methods_supported"] == ["S256"]
    assert body["token_endpoint_auth_methods_supported"] == ["client_secret_basic"]


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"client_id": "baton-mcp"}, id="another-client"),
        pytest.param({"client_id": None}, id="no-client"),
        pytest.param({"redirect_uri": "https://evil.example/cb"}, id="another-redirect"),
        pytest.param({"redirect_uri": KEYCLOAK + "/x"}, id="a-longer-redirect"),
        pytest.param({"redirect_uri": KEYCLOAK + "?next=https://evil.example"}, id="a-redirect-with-a-query"),
    ],
)
def test_another_client_or_redirect_gets_an_error_page_and_never_a_redirect(
    broker: Broker, changes: dict[str, str | None]
) -> None:
    cookie = broker.session()
    response = _authorize(broker, _query(**changes), cookie=f"baton_session={cookie}")
    body = answer(response, "authorizeBroker", 400)
    assert "location" not in response.headers
    assert body["errors"][0]["pointer"] in ("/client_id", "/redirect_uri")
    assert broker.codes.rows == {}
    assert broker.attempts.rows == {}


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"code_challenge_method": "plain"}, id="plain-pkce"),
        pytest.param({"code_challenge": None, "code_challenge_method": None}, id="no-pkce"),
        pytest.param({"scope": "profile"}, id="no-openid"),
        pytest.param({"response_type": "token"}, id="implicit"),
    ],
)
def test_a_request_without_pkce_s256_or_openid_is_refused_on_the_page(
    broker: Broker, changes: dict[str, str | None]
) -> None:
    response = _authorize(broker, _query(**changes), cookie=f"baton_session={broker.session()}")
    answer(response, "authorizeBroker", 400)
    assert "location" not in response.headers
    assert broker.codes.rows == {}


def test_a_repeated_parameter_is_refused_on_the_page(broker: Broker) -> None:
    # The same valid value twice: only the repeat itself is wrong, so only the repeat check can refuse it.
    response = _authorize(broker, _query() + "&state=kc-state-0123456789", cookie=f"baton_session={broker.session()}")
    body = answer(response, "authorizeBroker", 400)
    assert "location" not in response.headers
    assert body["errors"] == [{"pointer": "/state", "message": "given more than once"}]
    assert broker.codes.rows == {}
    assert broker.attempts.rows == {}


def test_a_live_console_session_gets_a_code_without_a_second_sign_in(broker: Broker) -> None:
    opened = START + dt.timedelta(minutes=20)
    response = _authorize(broker, _query(), cookie=f"baton_session={broker.session(opened=opened)}")
    back = _code_from(response)
    # The redirect carries a single-use code: no cache may keep it.
    assert response.headers["cache-control"] == "no-store"
    assert back["state"] == "kc-state-0123456789"
    assert back["iss"] == ISSUER
    (row,) = broker.codes.rows.values()
    assert row.member_id == ANA
    assert row.org_id == ORG
    assert row.expires_at - row.created_at == dt.timedelta(seconds=60)
    # baton's own record of the accepted sign-in (the session's opening), never the provider's auth_time (D308).
    assert row.auth_time == opened
    assert row.code_challenge == CHALLENGE
    assert broker.attempts.rows == {}


@pytest.mark.parametrize("purpose", [SessionPurpose.BREAK_GLASS, SessionPurpose.LINK_ONLY])
def test_a_short_session_of_limited_reach_signs_in_again_instead(broker: Broker, purpose: SessionPurpose) -> None:
    # A live session: a short one lasts 1 hour, so it opened 10 minutes ago.
    live = broker.session(purpose, opened=broker.clock.current - dt.timedelta(minutes=10))
    response = _authorize(broker, _query(), cookie=f"baton_session={live}")
    assert response.status_code == 302
    assert urlsplit(response.headers["location"]).path == "/auth/login"
    assert broker.codes.rows == {}


def _signs_in_again_with_no_code(broker: Broker, cookie: str) -> None:
    response = _authorize(broker, _query(), cookie=f"baton_session={cookie}")
    assert response.status_code == 302
    assert urlsplit(response.headers["location"]).path == "/auth/login"
    assert broker.codes.rows == {}


def test_an_ended_console_session_signs_in_again_instead(broker: Broker) -> None:
    # The cookie still resolves (the resolver does not filter ended sessions): only the broker's own check stops it.
    cookie = broker.session()
    (session,) = broker.state.console.values()
    session.end(broker.clock.current - dt.timedelta(minutes=1))
    _signs_in_again_with_no_code(broker, cookie)


def test_an_idled_out_console_session_signs_in_again_instead(broker: Broker) -> None:
    # Opened 8 hours ago and never used since: idle for its whole 8 hours, though its 12 hours have not passed.
    cookie = broker.session(opened=broker.clock.current - dt.timedelta(hours=8))
    _signs_in_again_with_no_code(broker, cookie)


def test_an_expired_console_session_signs_in_again_instead(broker: Broker) -> None:
    # Used a minute ago, so not idle, but its 12 hours since it opened have passed.
    cookie = broker.session(opened=broker.clock.current - dt.timedelta(hours=12))
    (session,) = broker.state.console.values()
    session.last_seen_at = broker.clock.current - dt.timedelta(minutes=1)
    session.idle_expires_at = broker.clock.current + dt.timedelta(hours=1)
    _signs_in_again_with_no_code(broker, cookie)


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"status": MemberStatus.DEACTIVATED}, id="deactivated"),
        pytest.param({"kind": MemberKind.PLACEHOLDER}, id="not-a-person"),
    ],
)
def test_a_live_session_whose_member_is_no_active_person_signs_in_again_instead(
    broker: Broker, change: dict[str, Any]
) -> None:
    cookie = broker.session()
    member = broker.state.members[ANA]
    for name, value in change.items():
        setattr(member, name, value)
    _signs_in_again_with_no_code(broker, cookie)


def test_a_member_the_suspension_window_stopped_signs_in_again_instead(broker: Broker) -> None:
    broker.window.suspended.add(ANA)
    response = _authorize(broker, _query(), cookie=f"baton_session={broker.session()}")
    assert urlsplit(response.headers["location"]).path == "/auth/login"
    assert broker.codes.rows == {}


def test_without_a_session_the_person_signs_in_as_at_the_console(broker: Broker) -> None:
    response = _authorize(broker, _query(login_hint="ana@example.org"))
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert location.path == "/auth/login"
    assert parse_qs(location.query) == {"return_to": ["/auth/broker/authorize"], "login_hint": ["ana@example.org"]}
    cookie = _set_cookie(response, "baton_broker")
    assert "HttpOnly" in cookie
    assert "Max-Age=600" in cookie
    assert "SameSite=lax" in cookie
    handle = cookie.split(";")[0].split("=", 1)[1]
    attempt = broker.attempts.rows[handle]
    assert attempt.purpose is LoginPurpose.BROKER
    assert attempt.broker_request is not None
    assert attempt.broker_request.redirect_uri == KEYCLOAK
    # The handle lives only in the cookie: never in the address the console sign-in carries.
    assert handle not in response.headers["location"]


def _resume(broker: Broker, handle: str | None, session: str | None) -> TestResponse:
    cookies = [f"baton_broker={handle}"] if handle is not None else []
    if session is not None:
        cookies.append(f"baton_session={session}")
    headers = {"Cookie": "; ".join(cookies)} if cookies else {}
    return broker.client.get("/auth/broker/authorize", headers=headers, follow_redirects=False)


def _handle(broker: Broker) -> str:
    response = _authorize(broker, _query())
    return _set_cookie(response, "baton_broker").split(";")[0].split("=", 1)[1]


def test_the_console_sign_in_resumes_the_broker_attempt_once(broker: Broker) -> None:
    handle = _handle(broker)
    session = broker.session(opened=START + dt.timedelta(minutes=59))
    response = _resume(broker, handle, session)
    back = _code_from(response)
    assert back["state"] == "kc-state-0123456789"
    assert "Max-Age=0" in _set_cookie(response, "baton_broker")
    again = _resume(broker, handle, session)
    answer(again, "authorizeBroker", 400)
    assert "location" not in again.headers
    assert len(broker.codes.rows) == 1


def test_a_resume_whose_session_cannot_be_used_answers_access_denied_and_never_loops(broker: Broker) -> None:
    handle = _handle(broker)
    live = broker.session(SessionPurpose.BREAK_GLASS, opened=broker.clock.current - dt.timedelta(minutes=10))
    back = _code_from(_resume(broker, handle, live))
    assert back == {"error": "access_denied", "state": "kc-state-0123456789", "iss": ISSUER}
    assert broker.codes.rows == {}


def test_a_resume_without_the_browser_s_broker_cookie_is_refused_on_the_page(broker: Broker) -> None:
    _handle(broker)
    response = _resume(broker, None, broker.session())
    answer(response, "authorizeBroker", 400)
    assert "location" not in response.headers


def test_a_kept_request_whose_redirect_is_no_longer_the_registered_one_is_refused_on_the_page(broker: Broker) -> None:
    # The request was kept under an earlier setting of the broker's redirect: the resume checks it again.
    handle = _handle(broker)
    attempt = broker.attempts.rows[handle]
    assert attempt.broker_request is not None
    earlier = dataclasses.replace(attempt.broker_request, redirect_uri="https://old-keycloak.example/endpoint")
    broker.attempts.rows[handle] = dataclasses.replace(attempt, broker_request=earlier)
    response = _resume(broker, handle, broker.session())
    answer(response, "authorizeBroker", 400)
    assert "location" not in response.headers
    assert broker.codes.rows == {}


@pytest.mark.parametrize("broker", ["https://baton.example"], indirect=True)
def test_on_an_https_origin_the_broker_cookie_is_a_secure_host_only_cookie(broker: Broker) -> None:
    response = _authorize(broker, _query())
    cookie = _set_cookie(response, "__Host-baton_broker")
    assert "Secure" in cookie
    assert "Path=/" in cookie
    assert "Domain" not in cookie
    assert "baton_broker=" not in response.headers["set-cookie"].replace("__Host-baton_broker=", "")


def test_a_broker_attempt_expires_after_ten_minutes(broker: Broker) -> None:
    handle = _handle(broker)
    broker.clock.advance(minutes=10, seconds=1)
    answer(_resume(broker, handle, broker.session()), "authorizeBroker", 400)


def _issued_code(broker: Broker) -> str:
    return _code_from(_authorize(broker, _query(), cookie=f"baton_session={broker.session()}"))["code"]


def test_the_code_gives_an_es256_id_token_with_ids_and_times_only(broker: Broker) -> None:
    code = _issued_code(broker)
    response = _token(broker, code)
    body = answer(response, "brokerToken", 200)
    assert response.headers["cache-control"] == "no-store"
    header = jwt.get_unverified_header(body["id_token"])
    assert header["alg"] == "ES256"
    assert header["kid"] == "k2026"
    # The token is minted on the test's fixed clock, so its times are checked below against that clock.
    claims = jwt.decode(
        body["id_token"],
        broker.public_keys["k2026"],
        algorithms=["ES256"],
        audience="baton-broker",
        issuer=ISSUER,
        options={"verify_exp": False, "verify_iat": False},
    )
    now = int(broker.clock.current.timestamp())
    assert claims == {
        "iss": ISSUER,
        "sub": encode("mbr", ANA),
        "aud": "baton-broker",
        "nonce": "kc-nonce-0123456789",
        "auth_time": int(START.timestamp()),
        "iat": now,
        "exp": now + 300,
        "org": encode("org", ORG),
    }


def test_the_access_token_is_accepted_nowhere(broker: Broker) -> None:
    body = answer(_token(broker, _issued_code(broker)), "brokerToken", 200)
    access = body["access_token"]
    assert body["expires_in"] == 60
    assert not looks_like_jwt(access)
    assert parse_token(access) is None
    assert access not in repr(broker.codes.rows)


def test_a_code_works_once(broker: Broker) -> None:
    code = _issued_code(broker)
    answer(_token(broker, code), "brokerToken", 200)
    assert answer(_token(broker, code), "brokerToken", 400) == {
        "error": "invalid_grant",
        "error_description": "The code is unknown, used, expired or does not match.",
    }


def test_a_code_expires_after_sixty_seconds(broker: Broker) -> None:
    code = _issued_code(broker)
    broker.clock.advance(seconds=60)
    assert answer(_token(broker, code), "brokerToken", 400)["error"] == "invalid_grant"


def test_a_wrong_pkce_verifier_is_refused_and_uses_the_code_up(broker: Broker) -> None:
    code = _issued_code(broker)
    other = base64.urlsafe_b64encode(hashlib.sha256(b"other").digest()).rstrip(b"=").decode("ascii")
    assert answer(_token(broker, code, verifier=other), "brokerToken", 400)["error"] == "invalid_grant"
    assert answer(_token(broker, code), "brokerToken", 400)["error"] == "invalid_grant"


def test_a_redirect_other_than_the_code_s_is_refused_and_uses_the_code_up(broker: Broker) -> None:
    code = _issued_code(broker)
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": KEYCLOAK + "/x",
        "code_verifier": VERIFIER,
    }
    refused = broker.client.post("/auth/broker/token", content=urlencode(form), headers=_basic())
    assert answer(refused, "brokerToken", 400)["error"] == "invalid_grant"
    assert answer(_token(broker, code), "brokerToken", 400)["error"] == "invalid_grant"


@pytest.mark.parametrize(
    "form",
    [
        pytest.param(
            f"grant_type=authorization_code&code=CODE&redirect_uri={KEYCLOAK}&code_verifier={VERIFIER}"
            "&client_id=baton-mcp",
            id="another-client-id",
        ),
        pytest.param(
            f"grant_type=authorization_code&code=CODE&code=CODE&redirect_uri={KEYCLOAK}&code_verifier={VERIFIER}",
            id="a-repeated-field",
        ),
    ],
)
def test_a_token_request_that_names_another_client_or_repeats_a_field_is_invalid(broker: Broker, form: str) -> None:
    code = _issued_code(broker)
    response = broker.client.post("/auth/broker/token", content=form.replace("CODE", code), headers=_basic())
    assert answer(response, "brokerToken", 400)["error"] == "invalid_request"
    assert len(broker.codes.rows) == 1


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param(_basic(secret="t" * 40), id="wrong-secret"),
        pytest.param(_basic(client="baton-mcp"), id="another-client"),
        pytest.param({"Content-Type": "application/x-www-form-urlencoded"}, id="no-authentication"),
    ],
)
def test_only_baton_broker_with_its_secret_redeems_a_code(broker: Broker, headers: dict[str, str]) -> None:
    code = _issued_code(broker)
    response = _token(broker, code, headers=headers)
    assert answer(response, "brokerToken", 401)["error"] == "invalid_client"
    assert len(broker.codes.rows) == 1


def test_a_member_deactivated_before_the_code_is_redeemed_gets_no_id_token(broker: Broker) -> None:
    code = _issued_code(broker)
    member = broker.state.members[ANA]
    broker.state.members[ANA] = Member(
        org_id=member.org_id,
        id=member.id,
        kind=member.kind,
        status=MemberStatus.DEACTIVATED,
        org_role=member.org_role,
        display_name=member.display_name,
        created_at=member.created_at,
    )
    assert answer(_token(broker, code), "brokerToken", 400)["error"] == "invalid_grant"


def test_the_key_set_lists_every_key_of_the_ring_for_ten_minutes(broker: Broker) -> None:
    response = broker.client.get("/auth/broker/jwks")
    body = answer(response, "getBrokerJwks", 200)
    assert response.headers["cache-control"] == "public, max-age=600"
    assert [key["kid"] for key in body["keys"]] == ["k2026", "k2027"]
    for key in body["keys"]:
        published = ECAlgorithm.from_jwk(key)
        expected = broker.public_keys[key["kid"]].public_numbers()
        assert cast("ec.EllipticCurvePublicKey", published).public_numbers() == expected
