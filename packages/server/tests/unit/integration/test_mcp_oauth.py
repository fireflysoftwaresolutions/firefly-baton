"""baton as the OAuth protected resource of /mcp, without a network: the metadata document, the challenges, the
access token checks against a local signing key, and the authentication filter on pyfly's filter chain
(contracts/mcp-auth.md; C-SE-02, C-SE-03, AB-20, AB-54)."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import uuid
from collections.abc import AsyncIterator, MutableMapping
from typing import Any, cast

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import RSAAlgorithm
from jwt.utils import base64url_encode
from pydantic import SecretStr
from pyfly.container import Provider
from pyfly.web.adapters.starlette.filter_chain import WebFilterChainMiddleware
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties, OidcProperties
from baton_server.identity.adapters.oidc.keycloak import KeycloakProperties
from baton_server.identity.application.api import ConnectorSignIn, ConnectorTokenAuthenticator
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.oauth import filter as mcp_filter
from baton_server.integration.mcp.oauth.challenges import ENDED_DESCRIPTION, scope_required, sign_in_required
from baton_server.integration.mcp.oauth.filter import McpAuthenticationFilter, tool_called
from baton_server.integration.mcp.oauth.metadata import protected_resource_metadata
from baton_server.integration.mcp.oauth.scopes import granted, oauth_scopes_for
from baton_server.integration.mcp.oauth.settings import McpOAuthProperties
from baton_server.integration.mcp.oauth.tokens import ConnectorJwtAuthentication, TokenRefusedError
from baton_server.integration.mcp.settings import McpProperties
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from baton_server.shared.web import problems
from baton_server.shared.web.principal import BatonSecurityContext

PUBLIC_URL = "https://baton.example"
RESOURCE = PUBLIC_URL + "/mcp"
ISSUER = "https://id.example/realms/baton"
JWKS_URI = ISSUER + "/protocol/openid-connect/certs"
NO_CONNECTORS = cast("ConnectorTokenAuthenticator", None)
"""Settings tests never reach a connector token, so no authenticator answers them."""
METADATA = PUBLIC_URL + "/.well-known/oauth-protected-resource/mcp"
SIGN_IN = f'Bearer resource_metadata="{METADATA}", scope="baton.read baton.claims"'
ORG = uuid.UUID("00000000-0000-7000-8000-000000000001")
MEMBER = uuid.UUID("00000000-0000-7000-8000-000000000002")


def _broker_key() -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    der = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return base64url_encode(der).decode("ascii")


BROKER = {
    "client_secret": "b" * 40,
    "redirect_uri": "https://id.example/realms/baton/broker/baton/endpoint",
    "signing_keys": f"k1={_broker_key()}",
    "active_signing_key": "k1",
}
"""The broker of ADR 0049 decision 13, which connectors need before the server starts."""


def _properties(*, broker: bool = True) -> BatonProperties:
    return BatonProperties.model_validate(
        {"profile": "test", "public_url": PUBLIC_URL, **({"broker": BROKER} if broker else {})}
    )


class KeySet:
    """The realm's signing keys as a JWKS endpoint serves them; ``rotate`` publishes a new key."""

    def __init__(self) -> None:
        self.fetches = 0
        self.keys: dict[str, Any] = {}
        self.published: list[dict[str, Any]] = []
        self.rotate()

    def rotate(self) -> str:
        kid = f"key-{len(self.keys) + 1}"
        self.keys[kid] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(RSAAlgorithm.to_jwk(self.keys[kid].public_key()))
        self.published.append({**jwk, "kid": kid, "alg": "RS256", "use": "sig"})
        return kid

    def fetch(self, uri: str, *, timeout: float, max_bytes: int) -> bytes:
        assert uri == JWKS_URI
        self.fetches += 1
        return json.dumps({"keys": self.published}).encode()

    @property
    def current(self) -> str:
        return list(self.keys)[-1]


NOT_YET_VALID = object()
"""A ``nbf`` the test computes when it runs: a time taken at collection is long past in a full run."""


def claims(**changes: Any) -> dict[str, Any]:
    now = int(dt.datetime.now(dt.UTC).timestamp())
    base: dict[str, Any] = {
        "iss": ISSUER,
        "aud": [RESOURCE, "account"],
        "typ": "Bearer",
        "azp": "baton-claude-code",
        "sub": "f1d2c3b4-0000-4000-8000-000000000001",
        "baton_member": encode("mbr", MEMBER),
        "auth_time": now - 60,
        "iat": now,
        "exp": now + 600,
        "scope": "openid email baton.read baton.claims offline_access",
    }
    base.update(changes)
    return {name: value for name, value in base.items() if value is not None}


def sign(keys: KeySet, payload: dict[str, Any], *, kid: str | None = None) -> str:
    chosen = kid or keys.current
    return jwt.encode(payload, keys.keys[chosen], algorithm="RS256", headers={"kid": chosen})


KEYCLOAK = KeycloakProperties(
    base_url="https://id.example", realm="baton", client_id="baton-resource", client_secret=SecretStr("s" * 32)
)


def verifier(keys: KeySet, connectors: Any = None) -> ConnectorJwtAuthentication:
    return ConnectorJwtAuthentication(
        _properties(),
        McpOAuthProperties(enabled=True, issuer=ISSUER),
        KEYCLOAK,
        connectors,
        discover=lambda issuer: (JWKS_URI, issuer),
        fetcher=keys.fetch,
    )


# -- discovery and challenges ----------------------------------------------------------------------------------------


def test_the_metadata_names_the_mcp_resource_the_realm_and_every_scope() -> None:
    properties = _properties()

    document = protected_resource_metadata(properties, McpOAuthProperties(enabled=True, issuer=ISSUER))

    assert document == {
        "resource": "https://baton.example/mcp",
        "authorization_servers": [ISSUER],
        "scopes_supported": [
            "baton.read",
            "baton.claims",
            "baton.work",
            "baton.ledger",
            "baton.handoffs",
            "baton.inbox",
            "offline_access",
        ],
        "bearer_methods_supported": ["header"],
        "resource_name": "firefly baton",
    }
    documented = McpOAuthProperties(
        enabled=True, issuer=ISSUER, documentation_url="https://help.example/baton/connectors"
    )
    assert protected_resource_metadata(properties, documented)["resource_documentation"] == (
        "https://help.example/baton/connectors"
    )


@pytest.mark.parametrize(
    "url",
    ["http://help.example/baton/connectors", "javascript:alert(1)", "help.example/baton/connectors"],
)
def test_a_documentation_url_that_is_not_https_stops_the_server(url: str) -> None:
    with pytest.raises(ValueError, match=r"baton\.mcp\.oauth (needs HTTPS|is not an absolute URL)"):
        McpOAuthProperties(enabled=True, documentation_url=url)


def test_the_console_s_issuer_is_never_the_connectors_and_none_is_named_while_switched_off() -> None:
    """The realm federates to baton's broker, so the console signs in at another provider (ADR 0049 decision 13):
    connectors trust only the realm the settings name."""
    other = "https://other.example/realms/x"
    console = BatonProperties(
        profile="test",
        public_url=PUBLIC_URL,
        oidc=OidcProperties(issuer=ISSUER, client_id="baton-console", client_secret="s" * 32),  # type: ignore[arg-type]
    )

    assert protected_resource_metadata(console, McpOAuthProperties(enabled=True))["authorization_servers"] == []
    with pytest.raises(ValueError, match=r"baton\.mcp\.oauth\.issuer"):
        McpOAuthProperties(enabled=True).require_complete(console, directory_configured=True)

    enabled = protected_resource_metadata(_properties(), McpOAuthProperties(enabled=True, issuer=other))
    disabled = protected_resource_metadata(_properties(), McpOAuthProperties(issuer=other))

    assert enabled["authorization_servers"] == [other]
    assert disabled["authorization_servers"] == []


@pytest.mark.parametrize(
    ("oauth", "keycloak", "missing"),
    [
        (McpOAuthProperties(enabled=True), KEYCLOAK, "baton.mcp.oauth.issuer"),
        (McpOAuthProperties(enabled=True, issuer=ISSUER), KeycloakProperties(), "baton.keycloak"),
    ],
)
def test_access_tokens_switched_on_without_their_settings_stop_the_server(
    oauth: McpOAuthProperties, keycloak: KeycloakProperties, missing: str
) -> None:
    with pytest.raises(ValueError, match=missing):
        ConnectorJwtAuthentication(_properties(), oauth, keycloak, NO_CONNECTORS)


def test_the_challenges_are_the_contracts_headers() -> None:
    assert sign_in_required(METADATA) == SIGN_IN
    assert sign_in_required(METADATA, ended=True) == (
        SIGN_IN + f', error="invalid_token", error_description="{ENDED_DESCRIPTION}"'
    )
    assert scope_required(METADATA, ("baton.claims",)) == (
        f'Bearer error="insufficient_scope", scope="baton.claims", resource_metadata="{METADATA}"'
    )


def test_a_challenge_never_carries_a_quote() -> None:
    with pytest.raises(ValueError, match="quote"):
        sign_in_required('https://baton.example/x", error="none')


def test_oauth_scopes_grant_their_baton_scopes_and_nothing_else() -> None:
    assert granted("openid baton.read baton.work offline_access baton.admin admin") == {
        Scope.READ,
        Scope.WORK,
        Scope.PLANS,
    }
    assert granted(None) == frozenset()
    assert oauth_scopes_for({Scope.CLAIMS, Scope.INBOX}) == ("baton.claims", "baton.inbox")


# -- access tokens ---------------------------------------------------------------------------------------------------


async def test_a_realm_access_token_for_the_mcp_resource_is_a_connector_sign_in() -> None:
    keys = KeySet()
    payload = claims()

    sign_in = await verifier(keys).verify(sign(keys, payload))

    assert sign_in == ConnectorSignIn(
        issuer=ISSUER,
        member_id=MEMBER,
        client_id="baton-claude-code",
        auth_time=dt.datetime.fromtimestamp(payload["auth_time"], dt.UTC),
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
    )


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"aud": ["account", "https://other.example/mcp"]}, id="another-audience"),
        pytest.param({"aud": None}, id="no-audience"),
        pytest.param({"iss": "https://evil.example/realms/baton"}, id="another-issuer"),
        pytest.param({"typ": "ID"}, id="an-id-token"),
        pytest.param({"azp": "baton-console"}, id="the-console-client"),
        pytest.param({"azp": None}, id="no-client"),
        pytest.param({"auth_time": None}, id="no-sign-in-time"),
        pytest.param({"baton_member": None}, id="no-member"),
        pytest.param({"baton_member": "f1d2c3b4-0000-4000-8000-000000000001"}, id="a-member-that-is-no-member-id"),
        pytest.param({"baton_member": encode("org", MEMBER)}, id="another-kind-of-id"),
        pytest.param({"baton_member": None, "sub": encode("mbr", MEMBER)}, id="the-member-only-in-sub"),
        pytest.param({"azp": "baton-broker"}, id="the-broker-client"),
        pytest.param({"exp": None}, id="no-expiry"),
        pytest.param({"nbf": NOT_YET_VALID}, id="not-yet-valid"),
    ],
)
async def test_a_token_that_breaks_one_check_is_refused(changes: dict[str, Any]) -> None:
    keys = KeySet()
    if changes.get("nbf") is NOT_YET_VALID:  # two minutes after the test runs, never after its collection
        changes = {"nbf": int(dt.datetime.now(dt.UTC).timestamp()) + 120}

    with pytest.raises(TokenRefusedError) as refused:
        await verifier(keys).verify(sign(keys, claims(**changes)))

    assert refused.value.ended is False


async def test_expiry_allows_30_seconds_of_clock_skew_and_says_the_sign_in_ended_after() -> None:
    keys = KeySet()
    now = int(dt.datetime.now(dt.UTC).timestamp())
    check = verifier(keys)

    within = await check.verify(sign(keys, claims(exp=now - 20, iat=now - 620)))
    with pytest.raises(TokenRefusedError) as refused:
        await check.verify(sign(keys, claims(exp=now - 45, iat=now - 645)))

    assert within.client_id == "baton-claude-code"
    assert refused.value.ended is True


async def test_unsigned_and_symmetric_tokens_are_refused() -> None:
    keys = KeySet()
    public_pem = (
        keys.keys[keys.current]
        .public_key()
        .public_bytes(encoding=serialization.Encoding.PEM, format=serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    unsigned = jwt.encode(claims(), None, algorithm="none", headers={"kid": keys.current})  # pyright: ignore[reportArgumentType]
    header = base64url_encode(json.dumps({"alg": "HS256", "kid": keys.current, "typ": "JWT"}).encode())
    body = base64url_encode(json.dumps(claims()).encode())
    mac = hmac.new(public_pem, header + b"." + body, hashlib.sha256).digest()
    confused = (header + b"." + body + b"." + base64url_encode(mac)).decode()
    check = verifier(keys)

    for token in (unsigned, confused):
        with pytest.raises(TokenRefusedError):
            await check.verify(token)


async def test_a_key_from_another_signer_is_refused_even_with_a_known_kid() -> None:
    keys = KeySet()
    stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = jwt.encode(claims(), stranger, algorithm="RS256", headers={"kid": keys.current})

    with pytest.raises(TokenRefusedError):
        await verifier(keys).verify(forged)


async def test_a_rotated_key_is_fetched_once_and_then_accepted() -> None:
    keys = KeySet()
    check = verifier(keys)
    await check.verify(sign(keys, claims()))
    fetched = keys.fetches

    keys.rotate()
    after_rotation = await check.verify(sign(keys, claims()))
    again = await check.verify(sign(keys, claims()))

    assert after_rotation.client_id == again.client_id == "baton-claude-code"
    assert keys.fetches == fetched + 1


async def test_unknown_key_ids_do_not_refetch_the_key_set_each_time() -> None:
    keys = KeySet()
    check = verifier(keys)
    await check.verify(sign(keys, claims()))
    keys.rotate()
    await check.verify(sign(keys, claims()))
    fetched = keys.fetches
    stranger = ec.generate_private_key(ec.SECP256R1())

    for index in range(5):
        forged = jwt.encode(claims(), stranger, algorithm="ES256", headers={"kid": f"random-{index}"})
        with pytest.raises(TokenRefusedError):
            await check.verify(forged)

    assert keys.fetches == fetched


async def test_while_access_tokens_are_switched_off_every_jwt_is_refused() -> None:
    keys = KeySet()
    unconfigured = ConnectorJwtAuthentication(
        _properties(), McpOAuthProperties(issuer=ISSUER), KeycloakProperties(), NO_CONNECTORS, fetcher=keys.fetch
    )

    assert unconfigured.configured is False
    with pytest.raises(TokenRefusedError):
        await unconfigured.verify(sign(keys, claims()))
    assert keys.fetches == 0


# -- the filter ------------------------------------------------------------------------------------------------------


def principal(scopes: frozenset[Scope], *, kind: str = "session", session: uuid.UUID | None = None) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=scopes,
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=MEMBER,
        session_id=session,
        token_id=uuid.uuid4(),
        token_kind=kind,
    )


class Callers:
    """``CallerAuthenticator`` by token: a principal, or the refusal to raise."""

    def __init__(self, known: dict[str, Principal | Exception]) -> None:
        self.known = known

    async def authenticate_bearer(self, presented: str, request_id: str) -> Principal:
        found = self.known.get(presented)
        if found is None:
            raise Unauthorized("Unknown token.")
        if isinstance(found, Exception):
            raise found
        return found

    async def authenticate_console_cookie(
        self, cookie: str, *, csrf: str | None, mutating: bool, request_id: str
    ) -> Principal:
        raise AssertionError("a console cookie is never a credential at /mcp")


class Given[T]:
    def __init__(self, value: T) -> None:
        self.value = value

    def get(self) -> T:
        return self.value


def given[T](value: T) -> Provider[T]:
    """pyfly's ``Provider`` of one ready object, as the filter receives it."""
    return cast("Provider[T]", Given(value))


class Connectors:
    """``ConnectorTokenAuthenticator``: every verified sign-in is the member, with its scopes."""

    async def authenticate(self, sign_in: ConnectorSignIn, request_id: str, network: str | None) -> Principal:
        return principal(sign_in.scopes, kind="oauth")


class DirectSessionIds:
    """``DirectSessions``: the sessions of ``direct`` are their person's direct sessions."""

    def __init__(self, direct: frozenset[uuid.UUID]) -> None:
        self.direct = direct
        self.reads: list[uuid.UUID] = []

    async def is_direct(self, org_id: uuid.UUID, session_id: uuid.UUID, request_id: str) -> bool:
        self.reads.append(session_id)
        return session_id in self.direct


def mcp_app(
    callers: Callers,
    jwts: ConnectorJwtAuthentication | None = None,
    limit: int = 65536,
    direct: DirectSessionIds | None = None,
) -> Starlette:
    """``/mcp`` behind the authentication filter, with an endpoint that echoes the caller's token kind and body."""
    seen: dict[str, Any] = {}

    async def endpoint(request: Request) -> JSONResponse:
        context = request.state.security_context
        assert isinstance(context, BatonSecurityContext)
        assert context.principal is not None
        seen["body"] = await request.body()
        return JSONResponse({"kind": context.principal.token_kind, "body": seen["body"].decode()})

    catalog = Catalog.load(_properties().contracts_dir)
    flt = McpAuthenticationFilter(
        callers,
        _properties(),
        given(jwts),
        given(catalog),
        given(McpProperties(max_request_body=limit)),
        direct_sessions=given(direct),
    )
    app = Starlette(routes=[Route("/mcp", endpoint, methods=["POST", "DELETE"])])
    app.add_middleware(WebFilterChainMiddleware, filters=[flt])
    return app


def mcp_client(
    callers: Callers,
    jwts: ConnectorJwtAuthentication | None = None,
    limit: int = 65536,
    direct: DirectSessionIds | None = None,
) -> httpx.AsyncClient:
    app = mcp_app(callers, jwts, limit, direct)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=PUBLIC_URL)


def call(tool: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": tool, "arguments": {}}}


async def test_no_credential_answers_401_with_the_problem_and_the_challenge() -> None:
    async with mcp_client(Callers({})) as client:
        answer = await client.post("/mcp", json=call("baton_status"))

    assert answer.status_code == 401
    assert answer.headers["www-authenticate"] == SIGN_IN
    assert answer.json()["type"].endswith("/unauthorized")


async def test_an_unknown_baton_token_and_an_unusable_bearer_answer_the_same_challenge() -> None:
    async with mcp_client(Callers({})) as client:
        unknown = await client.post("/mcp", json=call("baton_status"), headers={"Authorization": "Bearer btn_x"})
        garbage = await client.post("/mcp", json=call("baton_status"), headers={"Authorization": "Bearer a.b.c"})
        basic = await client.post("/mcp", json=call("baton_status"), headers={"Authorization": "Basic dXNlcg=="})

    assert [unknown.status_code, garbage.status_code, basic.status_code] == [401, 401, 401]
    assert {
        unknown.headers["www-authenticate"],
        garbage.headers["www-authenticate"],
        basic.headers["www-authenticate"],
    } == {SIGN_IN}


async def test_an_expired_or_revoked_baton_token_says_the_sign_in_ended() -> None:
    callers = Callers(
        {
            "btn_expired": Unauthorized("The token has expired.", slug=ProblemType.TOKEN_EXPIRED),
            "btn_revoked": Unauthorized("The token was revoked.", slug=ProblemType.TOKEN_REVOKED),
        }
    )
    async with mcp_client(callers) as client:
        answers = [
            await client.post("/mcp", json=call("baton_status"), headers={"Authorization": f"Bearer {token}"})
            for token in ("btn_expired", "btn_revoked")
        ]

    for answer in answers:
        assert answer.status_code == 401
        assert 'error="invalid_token"' in answer.headers["www-authenticate"]
        assert ENDED_DESCRIPTION in answer.headers["www-authenticate"]


async def test_an_admin_token_is_refused_at_mcp_without_a_challenge() -> None:
    callers = Callers({"btn_admin": principal(frozenset({Scope.ADMIN, Scope.READ}), kind="admin")})
    async with mcp_client(callers) as client:
        answer = await client.post("/mcp", json=call("baton_status"), headers={"Authorization": "Bearer btn_admin"})

    assert answer.status_code == 403
    assert answer.json()["detail"] == "Admin tokens are not accepted at /mcp."
    assert "www-authenticate" not in answer.headers


TERMINAL = uuid.UUID("00000000-0000-7000-8000-000000000003")
"""The person's direct session: her CLI in a terminal."""
HOST = uuid.UUID("00000000-0000-7000-8000-000000000004")
"""Her Claude Code's own session on the same device."""


async def test_a_direct_sessions_token_is_refused_before_the_step_up_and_with_no_challenge() -> None:
    """The person's own session never acts at /mcp (D728): its token answers 403 forbidden whatever the request,
    even a tool beyond its scopes, where the host's own session gets the step-up challenge or reaches the transport,
    and so does a device token, which names no session."""
    reader = frozenset({Scope.READ})
    callers = Callers(
        {
            "btn_terminal": principal(reader, session=TERMINAL),
            "btn_host": principal(reader, session=HOST),
            "btn_device": principal(reader, kind="device"),
        }
    )
    direct = DirectSessionIds(frozenset({TERMINAL}))
    async with mcp_client(callers, direct=direct) as client:
        refused = [
            await client.post("/mcp", json=body, headers={"Authorization": "Bearer btn_terminal"})
            for body in (call("baton_status"), call("baton_claim"), {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        ]
        stepped = await client.post("/mcp", json=call("baton_claim"), headers={"Authorization": "Bearer btn_host"})
        allowed = await client.post("/mcp", json=call("baton_status"), headers={"Authorization": "Bearer btn_host"})
        device = await client.post("/mcp", json=call("baton_status"), headers={"Authorization": "Bearer btn_device"})

    for answer in refused:
        assert answer.status_code == 403
        assert "www-authenticate" not in answer.headers
        assert answer.headers["content-type"].startswith("application/problem+json")
        assert answer.json()["type"].endswith("/problems/forbidden")
        assert answer.json()["detail"] == (
            "A direct session is the person's own, not an agent's: update the baton CLI and restart the agent, so it "
            "starts its own session."
        )
    assert stepped.status_code == 403
    assert stepped.headers["www-authenticate"].startswith('Bearer error="insufficient_scope"')
    assert allowed.status_code == 200
    assert device.status_code == 200


async def test_the_guard_reads_a_sessions_host_kind_once_and_refuses_the_direct_token_every_time() -> None:
    """A session's host kind never changes once it starts, so the guard asks execution once per session: three calls
    with the direct session's token are each refused, three with the host's own session each pass, in two reads."""
    reader = frozenset({Scope.READ})
    callers = Callers(
        {"btn_terminal": principal(reader, session=TERMINAL), "btn_host": principal(reader, session=HOST)}
    )
    direct = DirectSessionIds(frozenset({TERMINAL}))
    async with mcp_client(callers, direct=direct) as client:
        answers = [
            await client.post("/mcp", json=call("baton_status"), headers={"Authorization": f"Bearer {token}"})
            for token in ("btn_terminal", "btn_host", "btn_terminal", "btn_host", "btn_terminal", "btn_host")
        ]

    assert [answer.status_code for answer in answers] == [403, 200, 403, 200, 403, 200]
    assert direct.reads == [TERMINAL, HOST]


async def test_the_guard_keeps_a_bounded_number_of_sessions_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Past ``HOST_KINDS_KEPT`` sessions the least recently used answer is dropped and read again, so a server's
    memory never grows with every session it has seen."""
    monkeypatch.setattr(mcp_filter, "HOST_KINDS_KEPT", 1)
    reader = frozenset({Scope.READ})
    callers = Callers(
        {"btn_terminal": principal(reader, session=TERMINAL), "btn_host": principal(reader, session=HOST)}
    )
    direct = DirectSessionIds(frozenset({TERMINAL}))
    async with mcp_client(callers, direct=direct) as client:
        answers = [
            await client.post("/mcp", json=call("baton_status"), headers={"Authorization": f"Bearer {token}"})
            for token in ("btn_terminal", "btn_host", "btn_terminal")
        ]

    assert [answer.status_code for answer in answers] == [403, 200, 403]
    assert direct.reads == [TERMINAL, HOST, TERMINAL]


async def test_a_tool_beyond_the_tokens_scopes_answers_the_step_up_challenge() -> None:
    callers = Callers({"btn_reader": principal(frozenset({Scope.READ}))})
    async with mcp_client(callers) as client:
        answer = await client.post("/mcp", json=call("baton_claim"), headers={"Authorization": "Bearer btn_reader"})

    assert answer.status_code == 403
    assert answer.json()["type"].endswith("/insufficient-scope")
    assert answer.headers["www-authenticate"] == (
        f'Bearer error="insufficient_scope", scope="baton.claims", resource_metadata="{METADATA}"'
    )


async def test_the_routing_headers_name_the_tool_without_reading_the_body() -> None:
    callers = Callers({"btn_reader": principal(frozenset({Scope.READ}))})
    headers = {"Authorization": "Bearer btn_reader", "Mcp-Method": "tools/call", "Mcp-Name": "baton_release"}
    async with mcp_client(callers) as client:
        refused = await client.post("/mcp", content=b"not json", headers=headers)
        allowed = await client.post("/mcp", content=b"{}", headers={**headers, "Mcp-Name": "baton_status"})

    assert refused.status_code == 403
    assert 'scope="baton.claims"' in refused.headers["www-authenticate"]
    assert allowed.status_code == 200


async def test_an_allowed_call_reaches_the_transport_with_its_body_intact() -> None:
    callers = Callers({"btn_claimer": principal(frozenset({Scope.READ, Scope.CLAIMS}))})
    body = json.dumps(call("baton_claim"))
    async with mcp_client(callers) as client:
        answer = await client.post(
            "/mcp", content=body, headers={"Authorization": "Bearer btn_claimer", "Content-Type": "application/json"}
        )

    assert answer.status_code == 200
    assert answer.json() == {"kind": "session", "body": body}


async def test_a_body_past_the_limit_without_a_length_is_refused_before_the_transport() -> None:
    callers = Callers({"btn_claimer": principal(frozenset({Scope.READ, Scope.CLAIMS}))})

    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(3):
            yield b"x" * 40

    async with mcp_client(callers, limit=100) as client:
        answer = await client.post("/mcp", content=chunks(), headers={"Authorization": "Bearer btn_claimer"})

    assert answer.status_code == 413


class RecordedLog:
    """Stands for the problem mapper's logger: each call's level and event."""

    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []

    def __getattr__(self, level: str) -> Any:
        def record(event: str, **fields: Any) -> None:
            self.events.append((level, event))

        return record


async def test_a_client_that_leaves_while_the_filter_reads_the_body_answers_499_not_a_server_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The filter reads a 2025-11-25 call's body to find its tool. A client that closes the connection there (as a
    forced stop of the server makes every such request do) is the client's: logged at info, answered 499, so the HTTP
    server metrics around the chain count no 500 for it, and the transport never runs."""
    logged = RecordedLog()
    monkeypatch.setattr(problems, "log", logged)
    app = mcp_app(Callers({"btn_claimer": principal(frozenset({Scope.READ, Scope.CLAIMS}))}))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/mcp",
        "raw_path": b"/mcp",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"baton.example"),
            (b"authorization", b"Bearer btn_claimer"),
            (b"content-type", b"application/json"),
            (b"content-length", b"400"),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("baton.example", 443),
    }
    pending: list[dict[str, Any]] = [
        {"type": "http.request", "body": b'{"jsonrpc": "2.0", "method": "tools/ca', "more_body": True}
    ]
    sent: list[MutableMapping[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return pending.pop(0) if pending else {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)

    assert sent[0]["status"] == 499
    assert json.loads(sent[1]["body"])["status"] == 499
    assert logged.events == [("info", "client_disconnected")]


async def test_a_realm_token_is_resolved_to_the_member_and_its_scopes_apply() -> None:
    keys = KeySet()
    jwts = verifier(keys, Connectors())
    token = sign(keys, claims(scope="baton.read"))
    async with mcp_client(Callers({}), jwts) as client:
        read = await client.post("/mcp", json=call("baton_status"), headers={"Authorization": f"Bearer {token}"})
        claim = await client.post("/mcp", json=call("baton_claim"), headers={"Authorization": f"Bearer {token}"})
        other = await client.post(
            "/mcp",
            json=call("baton_status"),
            headers={"Authorization": f"Bearer {sign(keys, claims(aud=['https://other.example/mcp']))}"},
        )

    assert read.status_code == 200
    assert read.json()["kind"] == "oauth"
    assert claim.status_code == 403
    assert other.status_code == 401
    assert other.headers["www-authenticate"] == SIGN_IN


async def test_an_expired_realm_token_says_the_sign_in_ended() -> None:
    keys = KeySet()
    now = int(dt.datetime.now(dt.UTC).timestamp())
    token = sign(keys, claims(exp=now - 300, iat=now - 900))
    async with mcp_client(Callers({}), verifier(keys, Connectors())) as client:
        answer = await client.post("/mcp", json=call("baton_status"), headers={"Authorization": f"Bearer {token}"})

    assert answer.status_code == 401
    assert 'error="invalid_token"' in answer.headers["www-authenticate"]


@pytest.mark.parametrize(
    ("path", "skipped"), [("/mcp", False), ("/mcp/", False), ("/v1/meta", True), ("/.well-known/x", True)]
)
def test_the_filter_covers_exactly_the_prefix_the_api_filter_leaves_out(path: str, skipped: bool) -> None:
    flt = McpAuthenticationFilter(Callers({}), _properties(), given(None), given(None), given(None))

    assert flt.should_not_filter(type("R", (), {"url": httpx.URL(PUBLIC_URL + path)})()) is skipped


@pytest.mark.parametrize(
    ("method", "name", "body", "tool"),
    [
        (None, None, json.dumps(call("baton_claim")).encode(), "baton_claim"),
        (None, None, b'{"method": "tools/list"}', None),
        (None, None, b"[1, 2]", None),
        (None, None, b"\xff", None),
        ("tools/call", "baton_task_add", None, "baton_task_add"),
        ("resources/read", "baton://x", None, None),
    ],
)
def test_the_called_tool_comes_from_the_headers_or_the_body(
    method: str | None, name: str | None, body: bytes | None, tool: str | None
) -> None:
    assert tool_called(method, name, body) == tool
