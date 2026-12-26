"""The broker's rules without a server (ADR 0049 decision 13): its settings, the authorization request it accepts,
PKCE S256, the ID token's claims, the key ring that signs and publishes, and the login attempt that keeps a
connector's request while the person signs in."""

from __future__ import annotations

import base64
import datetime as dt
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from baton_protocol.ids import encode
from baton_server.configuration import BatonProperties, BrokerProperties
from baton_server.identity.adapters.oidc.broker_keys import KeyRingSigner
from baton_server.identity.adapters.oidc.keycloak import KeycloakProperties
from baton_server.identity.application.broker import client_authenticated
from baton_server.identity.domain.broker import (
    BrokerRequest,
    BrokerRequestRefusedError,
    broker_request,
    id_token_claims,
    issue_code,
    pkce_matches,
)
from baton_server.identity.domain.console import LoginAttempt, LoginPurpose
from baton_server.integration.mcp.oauth.settings import McpOAuthProperties
from baton_server.shared.kernel.errors import Unauthorized
from packages.server.tests.unit.shared.clock import START

KEYCLOAK = "https://id.example.org/realms/baton/broker/baton/endpoint"
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"  # RFC 7636 appendix B
ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")


def _der(key: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey) -> str:
    der = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return base64.urlsafe_b64encode(der).rstrip(b"=").decode("ascii")


def _p256() -> str:
    return _der(ec.generate_private_key(ec.SECP256R1()))


def _broker(**changes: object) -> dict[str, object]:
    values: dict[str, object] = {
        "client_secret": "s" * 40,
        "redirect_uri": KEYCLOAK,
        "signing_keys": f"k1={_p256()}",
        "active_signing_key": "k1",
    }
    values.update(changes)
    return values


def _params(**changes: str | None) -> dict[str, str | None]:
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
    return {name: value for name, value in params.items() if value is not None}


# -- settings --------------------------------------------------------------------------------------------------------


def test_the_broker_is_off_until_every_value_is_set() -> None:
    assert BrokerProperties().configured is False
    assert BrokerProperties.model_validate(_broker()).configured is True


@pytest.mark.parametrize("missing", ["client_secret", "redirect_uri", "signing_keys", "active_signing_key"])
def test_a_broker_with_a_value_missing_stops_the_server(missing: str) -> None:
    with pytest.raises(ValueError, match="together"):
        BrokerProperties.model_validate(_broker(**{missing: ""}))


def test_the_active_key_must_be_in_the_ring() -> None:
    with pytest.raises(ValueError, match="names no key"):
        BrokerProperties.model_validate(_broker(active_signing_key="k2"))


@pytest.mark.parametrize(
    "key",
    [
        pytest.param(lambda: _der(rsa.generate_private_key(public_exponent=65537, key_size=2048)), id="rsa"),
        pytest.param(lambda: _der(ec.generate_private_key(ec.SECP384R1())), id="p-384"),
        pytest.param(lambda: "not+base64url", id="not-base64url"),
        pytest.param(lambda: "AAAA", id="not-a-key"),
    ],
)
def test_only_a_p256_key_signs_the_broker_s_id_tokens(key: object) -> None:
    with pytest.raises(ValueError, match=r"baton\.broker\.signing-keys"):
        BrokerProperties.model_validate(_broker(signing_keys=f"k1={key()}"))  # type: ignore[operator]


def test_a_short_client_secret_stops_the_server() -> None:
    with pytest.raises(ValueError, match="at least 32"):
        BrokerProperties.model_validate(_broker(client_secret="s" * 31))


def test_a_plain_http_redirect_is_only_for_a_loopback_host() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        BrokerProperties.model_validate(
            _broker(redirect_uri="http://id.example.org/realms/baton/broker/baton/endpoint")
        )
    loopback = "http://127.0.0.1:9090/realms/baton/broker/baton/endpoint"
    assert BrokerProperties.model_validate(_broker(redirect_uri=loopback)).redirect_uri == loopback


def test_the_secret_and_the_keys_never_reach_repr() -> None:
    broker = BrokerProperties.model_validate(_broker())
    text = repr(broker)
    assert "s" * 40 not in text
    assert broker.signing_keys["k1"].get_secret_value() not in text


def test_connectors_need_the_broker_before_the_server_starts() -> None:
    properties = BatonProperties(profile="test", public_url="https://baton.example.org")
    with pytest.raises(ValueError, match=r"baton\.broker"):
        McpOAuthProperties(enabled=True, issuer="https://id.example.org/realms/baton").require_complete(
            properties, directory_configured=True
        )
    with_broker = BatonProperties.model_validate(
        {"profile": "test", "public_url": "https://baton.example.org", "broker": _broker()}
    )
    McpOAuthProperties(enabled=True, issuer="https://id.example.org/realms/baton").require_complete(
        with_broker, directory_configured=True
    )
    assert KeycloakProperties().configured is False


# -- the authorization request ----------------------------------------------------------------------------------------


def test_the_one_client_with_its_redirect_and_pkce_s256_is_accepted() -> None:
    request, hint = broker_request(_params(login_hint="ana@example.org"), redirect_uri=KEYCLOAK)
    assert request == BrokerRequest(
        state="kc-state-0123456789", nonce="kc-nonce-0123456789", code_challenge=CHALLENGE, redirect_uri=KEYCLOAK
    )
    assert hint == "ana@example.org"


def test_an_unconfigured_broker_refuses_every_request() -> None:
    with pytest.raises(BrokerRequestRefusedError) as refused:
        broker_request(_params(), redirect_uri=None)
    assert refused.value.field_name == "redirect_uri"


def test_the_client_is_checked_before_anything_the_request_carries() -> None:
    with pytest.raises(BrokerRequestRefusedError) as refused:
        broker_request(_params(client_id="evil", redirect_uri="https://evil.example/cb"), redirect_uri=KEYCLOAK)
    assert refused.value.field_name == "client_id"
    assert "evil" not in str(refused.value.extensions)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"redirect_uri": KEYCLOAK.upper()}, "redirect_uri"),
        ({"redirect_uri": KEYCLOAK + "/"}, "redirect_uri"),
        ({"scope": "openid\nprofile"}, "scope"),
        ({"scope": "openidx"}, "scope"),
        ({"state": "short"}, "state"),
        ({"state": "kc state with spaces"}, "state"),
        ({"nonce": None}, "nonce"),
        ({"code_challenge_method": "plain"}, "code_challenge_method"),
        ({"code_challenge": "x" * 42}, "code_challenge"),
        ({"code_challenge": CHALLENGE[:-1] + "="}, "code_challenge"),
        ({"login_hint": "no-at-sign"}, "login_hint"),
        ({"login_hint": "a@" + "b" * 253}, "login_hint"),
    ],
)
def test_a_malformed_request_names_its_field(changes: dict[str, str | None], field: str) -> None:
    with pytest.raises(BrokerRequestRefusedError) as refused:
        broker_request(_params(**changes), redirect_uri=KEYCLOAK)
    assert refused.value.field_name == field
    assert refused.value.status == 400


def test_pkce_s256_matches_the_rfc_example_and_nothing_else() -> None:
    assert pkce_matches(VERIFIER, CHALLENGE)
    assert not pkce_matches(VERIFIER[:-1] + "l", CHALLENGE)
    assert not pkce_matches(CHALLENGE, CHALLENGE)  # the plain method: the challenge as its own verifier
    assert not pkce_matches("short", CHALLENGE)
    assert not pkce_matches(VERIFIER + "+", CHALLENGE)


# -- codes and the ID token -----------------------------------------------------------------------------------------


def test_a_code_lives_sixty_seconds_and_never_holds_a_later_sign_in_time() -> None:
    request, _ = broker_request(_params(), redirect_uri=KEYCLOAK)
    issued = issue_code(request, org_id=ORG, member_id=ANA, auth_time=START + dt.timedelta(hours=1), now=START)
    assert issued.expires_at - issued.created_at == dt.timedelta(seconds=60)
    assert issued.auth_time == START
    assert issued.code not in repr(issued)
    other = issue_code(request, org_id=ORG, member_id=ANA, auth_time=START, now=START)
    assert other.code != issued.code
    assert other.code_hash != issued.code_hash


def test_the_id_token_carries_ids_and_times_only() -> None:
    claims = id_token_claims(
        issuer="https://baton.example.org/auth/broker",
        org_id=ORG,
        member_id=ANA,
        nonce="kc-nonce-0123456789",
        auth_time=START - dt.timedelta(minutes=30),
        now=START,
    )
    assert claims == {
        "iss": "https://baton.example.org/auth/broker",
        "sub": encode("mbr", ANA),
        "aud": "baton-broker",
        "nonce": "kc-nonce-0123456789",
        "auth_time": int(START.timestamp()) - 1800,
        "iat": int(START.timestamp()),
        "exp": int(START.timestamp()) + 300,
        "org": encode("org", ORG),
    }


def test_client_secret_basic_needs_the_broker_client_and_its_exact_secret() -> None:
    def basic(value: str) -> str:
        return "Basic " + base64.b64encode(value.encode()).decode()

    secret = "s" * 40
    assert client_authenticated(basic(f"baton-broker:{secret}"), secret)
    assert client_authenticated(basic("baton%2Dbroker:" + secret), secret)  # each part form-encoded (RFC 6749)
    assert not client_authenticated(basic(f"baton-broker:{secret}x"), secret)
    assert not client_authenticated(basic(f"baton-mcp:{secret}"), secret)
    assert not client_authenticated(basic("baton-broker"), secret)
    assert not client_authenticated(f"Bearer {secret}", secret)
    assert not client_authenticated("Basic !!!", secret)
    assert not client_authenticated(basic(f"baton-broker:{secret}"), None)


# -- the key ring --------------------------------------------------------------------------------------------------


def test_the_active_key_signs_and_every_key_of_the_ring_is_published() -> None:
    old, new = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    signer = KeyRingSigner({"k2027": new, "k2026": old}, "k2026")

    token = signer.sign({"sub": "mbr_x"})
    published = signer.jwks()["keys"]

    assert [key["kid"] for key in published] == ["k2026", "k2027"]
    assert jwt.get_unverified_header(token) == {"alg": "ES256", "kid": "k2026", "typ": "JWT"}
    assert jwt.decode(token, old.public_key(), algorithms=["ES256"]) == {"sub": "mbr_x"}
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(token, new.public_key(), algorithms=["ES256"])
    assert all(set(key) == {"kty", "crv", "x", "y", "kid", "use", "alg"} for key in published)
    assert all("d" not in key for key in published)


def test_after_rotation_the_new_key_signs_and_the_retired_one_stays_published() -> None:
    old, new = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    rotated = KeyRingSigner({"k2026": old, "k2027": new}, "k2027")

    assert jwt.get_unverified_header(rotated.sign({}))["kid"] == "k2027"
    assert [key["kid"] for key in rotated.jwks()["keys"]] == ["k2026", "k2027"]


def test_an_unconfigured_ring_signs_nothing_and_publishes_no_key() -> None:
    signer = KeyRingSigner({}, None)
    assert signer.configured is False
    assert signer.jwks() == {"keys": []}
    with pytest.raises(RuntimeError):
        signer.sign({})


# -- the login attempt ----------------------------------------------------------------------------------------------


def test_a_broker_attempt_and_only_one_keeps_the_connector_s_request() -> None:
    request, _ = broker_request(_params(), redirect_uri=KEYCLOAK)
    attempt = LoginAttempt.start(
        return_to="/auth/broker/authorize", now=START, purpose=LoginPurpose.BROKER, broker_request=request
    )
    assert attempt.return_to == "/auth/broker/authorize"
    assert BrokerRequest.from_record(request.record()) == request
    with pytest.raises(ValueError, match="broker"):
        LoginAttempt.start(return_to=None, now=START, purpose=LoginPurpose.BROKER)
    with pytest.raises(ValueError, match="broker"):
        LoginAttempt.start(return_to=None, now=START, broker_request=request)


async def test_a_callback_that_names_a_broker_attempt_is_refused_and_uses_it_up() -> None:
    """A broker attempt's handle was never sent to a provider: as a callback's ``state`` it signs nobody in."""
    from packages.server.tests.unit.identity.test_console_login import World

    world = World()
    request, _ = broker_request(_params(), redirect_uri=KEYCLOAK)
    attempt = LoginAttempt.start(
        return_to="/auth/broker/authorize", now=START, purpose=LoginPurpose.BROKER, broker_request=request
    )
    await world.attempts.put(attempt)

    with pytest.raises(Unauthorized):
        await world.take(attempt.state, attempt.state)
    assert attempt.state not in world.attempts.rows
