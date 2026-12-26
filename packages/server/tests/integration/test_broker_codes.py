"""The broker's codes and attempts on PostgreSQL (ADR 0049 decision 13), as ``baton_app`` with row-level security in
force: a broker attempt keeps the authorization server's request in ``console_login_attempts.broker_request`` and gives
it back once; a resume the broker refuses (an expired attempt, a console sign-in's attempt, a request whose redirect is
no longer the registered one) uses the attempt up, because the attempt is taken in a unit that commits before it is
checked and pyfly rolls back a unit on any exception; a code is taken in a unit that commits before its redirect and
PKCE verifier are checked, so a code presented with the wrong verifier is used up; and a valid code gives the member's
ID token once."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
from collections.abc import AsyncIterator
from typing import Any, cast

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from pyfly.context import ApplicationContext

from baton_protocol.ids import encode
from baton_server.configuration import BatonProperties, BrokerProperties
from baton_server.identity.adapters.oidc.broker_keys import KeyRingSigner
from baton_server.identity.adapters.persistence.identity import SqlConsoleSessions, SqlLoginAttempts, SqlMembers
from baton_server.identity.adapters.persistence.sign_in import SqlBrokerCodes
from baton_server.identity.application.broker import (
    BrokerResumeGoneError,
    BrokerService,
    RedeemBrokerCode,
    RedeemBrokerCodeHandler,
    ResumeBroker,
    ResumeBrokerHandler,
)
from baton_server.identity.application.ports import BrokerCode
from baton_server.identity.domain.broker import BrokerGrantRefused, BrokerRequest, code_hash
from baton_server.identity.domain.console import LoginAttempt, LoginPurpose
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

KEYCLOAK = "https://id.example.org/realms/baton/broker/baton/endpoint"
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"  # RFC 7636 appendix B
CODE = "c" * 43
REQUEST = BrokerRequest(
    state="kc-state-0123456789", nonce="kc-nonce-0123456789", code_challenge=CHALLENGE, redirect_uri=KEYCLOAK
)


class DatabaseNow:
    """The database's own clock, read through ``baton``."""

    def __init__(self, baton: Any) -> None:
        self._baton = baton

    async def now(self) -> dt.datetime:
        async with self._baton.connect() as connection:
            return cast("dt.datetime", await connection.fetchval("SELECT now()"))

    async def decision_time(self) -> dt.datetime:
        return await self.now()


@pytest.fixture
async def broker_slice(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlLoginAttempts, SqlBrokerCodes, SqlMembers, SqlConsoleSessions, pool_size=4) as ctx:
        yield ctx


@pytest.fixture
def key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def _service(baton: Any, key: ec.EllipticCurvePrivateKey, *, redirect_uri: str | None = None) -> BrokerService:
    """The broker on the real stores; with ``redirect_uri``, configured for that registered redirect."""
    broker = BrokerProperties()
    if redirect_uri is not None:
        der = key.private_bytes(Encoding.DER, PrivateFormat.PKCS8, NoEncryption())
        ring = "k1=" + base64.urlsafe_b64encode(der).rstrip(b"=").decode("ascii")
        broker = BrokerProperties.model_validate(
            {"client_secret": "s" * 40, "redirect_uri": redirect_uri, "signing_keys": ring, "active_signing_key": "k1"}
        )
    properties = BatonProperties(profile="test", public_url="https://baton.example.org", broker=broker)
    return BrokerService(
        SqlLoginAttempts(),
        SqlBrokerCodes(),
        SqlConsoleSessions(),
        SqlMembers(),
        KeyRingSigner({"k1": key}, "k1"),
        cast("DatabaseClock", DatabaseNow(baton)),
        properties,
    )


async def _put_code(baton: Any, organization: Any, *, code: str = CODE, age: dt.timedelta = dt.timedelta(0)) -> None:
    """A code of 60 seconds for the organization's member, created ``age`` ago in database time."""
    async with baton.connect() as connection:
        now = cast("dt.datetime", await connection.fetchval("SELECT now()")) - age
    row = BrokerCode(
        code_hash=code_hash(code),
        org_id=organization.id,
        member_id=organization.member_id,
        nonce=REQUEST.nonce,
        code_challenge=CHALLENGE,
        redirect_uri=KEYCLOAK,
        auth_time=now - dt.timedelta(minutes=3),
        created_at=now,
        expires_at=now + dt.timedelta(seconds=60),
    )
    await in_unit(TransactionSettings.resolver("broker"), lambda: SqlBrokerCodes().put(row))


async def _rows(baton: Any) -> int:
    async with baton.connect() as connection:
        return cast("int", await connection.fetchval("SELECT count(*) FROM baton.broker_codes WHERE code_hash = $1",
                                                     code_hash(CODE)))  # fmt: skip


async def test_a_broker_attempt_keeps_the_request_and_gives_it_back_once(baton: Any, broker_slice: Any) -> None:
    store = SqlLoginAttempts()
    attempt = LoginAttempt.start(
        return_to="/auth/broker/authorize",
        now=dt.datetime.now(dt.UTC),
        purpose=LoginPurpose.BROKER,
        broker_request=REQUEST,
    )
    resolver = TransactionSettings.resolver("broker")
    await in_unit(resolver, lambda: store.put(attempt))

    taken = await in_unit(resolver, lambda: store.take(attempt.state))
    again = await in_unit(resolver, lambda: store.take(attempt.state))

    assert taken is not None
    assert (taken.purpose, taken.broker_request, taken.return_to) == (
        LoginPurpose.BROKER,
        REQUEST,
        "/auth/broker/authorize",
    )
    assert again is None


async def _attempt_rows(baton: Any, state: str) -> int:
    async with baton.connect() as connection:
        return cast("int", await connection.fetchval(
            "SELECT count(*) FROM baton.console_login_attempts WHERE state_hash = $1",
            hashlib.sha256(state.encode()).digest(),
        ))  # fmt: skip


async def _database_now(baton: Any) -> dt.datetime:
    async with baton.connect() as connection:
        return cast("dt.datetime", await connection.fetchval("SELECT now()"))


@pytest.mark.parametrize(
    ("purpose", "age", "registered"),
    [
        (LoginPurpose.BROKER, dt.timedelta(minutes=11), KEYCLOAK),
        (LoginPurpose.SIGN_IN, dt.timedelta(0), KEYCLOAK),
        (LoginPurpose.BROKER, dt.timedelta(0), "https://id.example.org/realms/other/broker/baton/endpoint"),
    ],
    ids=["expired-broker-attempt", "console-sign-in-attempt", "redirect-no-longer-registered"],
)
async def test_a_refused_resume_leaves_no_attempt_behind(
    baton: Any,
    broker_slice: Any,
    key: ec.EllipticCurvePrivateKey,
    purpose: LoginPurpose,
    age: dt.timedelta,
    registered: str,
) -> None:
    attempt = LoginAttempt.start(
        return_to="/auth/broker/authorize",
        now=await _database_now(baton) - age,
        purpose=purpose,
        broker_request=REQUEST if purpose is LoginPurpose.BROKER else None,
    )
    await in_unit(TransactionSettings.resolver("broker"), lambda: SqlLoginAttempts().put(attempt))
    assert await _attempt_rows(baton, attempt.state) == 1

    with pytest.raises(BrokerResumeGoneError):
        await ResumeBrokerHandler(_service(baton, key, redirect_uri=registered)).do_handle(
            ResumeBroker("broker", handle=attempt.state)
        )

    assert await _attempt_rows(baton, attempt.state) == 0


async def test_a_code_with_the_wrong_verifier_is_used_up(
    baton: Any, broker_slice: Any, organization: Any, key: ec.EllipticCurvePrivateKey
) -> None:
    await _put_code(baton, organization)
    handler = RedeemBrokerCodeHandler(_service(baton, key))
    wrong = base64.urlsafe_b64encode(hashlib.sha256(b"another").digest()).rstrip(b"=").decode("ascii")

    with pytest.raises(BrokerGrantRefused):
        await handler.do_handle(RedeemBrokerCode("broker", CODE, KEYCLOAK, wrong))

    assert await _rows(baton) == 0
    with pytest.raises(BrokerGrantRefused):
        await handler.do_handle(RedeemBrokerCode("broker", CODE, KEYCLOAK, VERIFIER))


async def test_a_code_past_its_sixty_seconds_is_not_redeemed(
    baton: Any, broker_slice: Any, organization: Any, key: ec.EllipticCurvePrivateKey
) -> None:
    # Created 61 seconds ago in database time, so it expired a second ago: only the SQL's expiry refuses it.
    expired = "e" * 43
    await _put_code(baton, organization, code=expired, age=dt.timedelta(seconds=61))

    taken = await in_unit(TransactionSettings.resolver("broker"), lambda: SqlBrokerCodes().redeem(code_hash(expired)))

    assert taken is None
    with pytest.raises(BrokerGrantRefused):
        await RedeemBrokerCodeHandler(_service(baton, key)).do_handle(
            RedeemBrokerCode("broker", expired, KEYCLOAK, VERIFIER)
        )


async def test_a_valid_code_gives_the_member_s_id_token_once(
    baton: Any, broker_slice: Any, organization: Any, key: ec.EllipticCurvePrivateKey
) -> None:
    await _put_code(baton, organization)
    handler = RedeemBrokerCodeHandler(_service(baton, key))

    tokens = await handler.do_handle(RedeemBrokerCode("broker", CODE, KEYCLOAK, VERIFIER))

    claims = jwt.decode(
        tokens.id_token,
        key.public_key(),
        algorithms=["ES256"],
        audience="baton-broker",
        issuer="https://baton.example.org/auth/broker",
    )
    assert claims["sub"] == encode("mbr", organization.member_id)
    assert claims["org"] == encode("org", organization.id)
    assert claims["nonce"] == REQUEST.nonce
    assert claims["exp"] - claims["iat"] == 300
    assert await _rows(baton) == 0
    with pytest.raises(BrokerGrantRefused):
        await handler.do_handle(RedeemBrokerCode("broker", CODE, KEYCLOAK, VERIFIER))
