"""An organization's provider set up, tested and turned on through the services, on PostgreSQL 17 with row-level
security (ADR 0049 decisions 7 to 9, ADR 0051 decisions 2 and 3, D292, D299, D327, D328).

- a provider is added from a fresh console session only; its secret is stored as ciphertext and never journaled;
- an http issuer is refused unless its host is one of the emulation's;
- a passing test of the live settings lets the provider turn on; a staged change that keeps the secret, and one that
  brings a new secret, each apply by a passing test, and the live secret then opens under ``client_secret``;
- requiring the provider needs it on and the asking admin's session to have come through it, and sets
  ``required_since`` once.

The provider's network is the one boundary faked: ``FakeProviders`` answers prepared metadata and the claims a test
sign-in brings back. Everything else is the real repositories, the secret store and the journal.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Mapping
from typing import Any, cast

import pytest
from pyfly.context import ApplicationContext

from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.persistence.identity import (
    SqlConsoleSessions,
    SqlInvitations,
    SqlLoginAttempts,
    SqlMembers,
    SqlOrganizations,
    SqlTeams,
)
from baton_server.identity.adapters.persistence.sign_in import (
    SqlGroupMappings,
    SqlIdentityLinks,
    SqlIdentityProviders,
    SqlMemberIdentities,
    SqlProviderTests,
    SqlSignInPolicies,
    SqlVerifiedDomains,
)
from baton_server.identity.adapters.secrets.store import SecretStore
from baton_server.identity.application.identity_links import IdentityLinkService
from baton_server.identity.application.outbound import ProviderStep, ProviderStepFailed, RefusedBy
from baton_server.identity.application.ports import ProviderTestState
from baton_server.identity.application.provider_tests import ProviderTestCallbacks
from baton_server.identity.application.sign_in_jobs import SignInHourly
from baton_server.identity.application.sign_in_settings import ProviderFields, SignInSettingsService
from baton_server.identity.application.window_notices import WindowNotices
from baton_server.identity.domain.console import ConsoleSession
from baton_server.identity.domain.providers import ProviderKind, ProviderSettings
from baton_server.identity.domain.sign_in_policy import ProviderStatus, SecretField
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, RateLimited, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.unit.identity.fakes import OpenLimiter

SECRET = "the-first-client-secret-7f3a"  # noqa: S105 - a test value
NEW_SECRET = "the-second-client-secret-9c1d"  # noqa: S105 - a test value
REASON = "Moving Acme to its own provider"
KEYS = {"k1": bytes(range(32))}


class FakeProviders:
    """The provider's network: prepared metadata answers an authorization URL, and a sign-in answers ``claims``."""

    def __init__(self) -> None:
        self.claims: dict[str, Any] = {}
        self.secrets_seen: list[str] = []

    async def prepare(self, provider_id: uuid.UUID, settings: ProviderSettings) -> None:
        return None

    def authorization_url(self, provider_id: uuid.UUID, settings: ProviderSettings, **request: Any) -> str:
        return f"{settings.issuer}/authorize?state={request['state']}"

    async def sign_in(self, provider_id: uuid.UUID, settings: ProviderSettings, **request: Any) -> Mapping[str, Any]:
        self.secrets_seen.append(request["client_secret"])
        return self.claims


class AllowEvery:
    """Every test may go ahead, except where a test counts the limits with ``OpenLimiter``."""

    async def allow(self, key: str, *, limit: int, per: dt.timedelta) -> int | None:
        return None


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    beans = (
        SqlIdentityProviders,
        SqlProviderTests,
        SqlSignInPolicies,
        SqlMembers,
        SqlMemberIdentities,
        SqlIdentityLinks,
        SqlLoginAttempts,
        SqlConsoleSessions,
        SqlInvitations,
        SqlVerifiedDomains,
        SqlGroupMappings,
        SqlTeams,
        JournalRepository,
        ChainRepository,
        TextRepository,
    )
    async with slice_of(baton, *beans, pool_size=4) as started:
        yield started


@pytest.fixture
def world() -> World:
    return World()


class World:
    def __init__(self) -> None:
        self.properties = BatonProperties(profile="test", public_url="http://127.0.0.1:8080")
        self.store = SecretStore(KEYS, "k1")
        self.client = FakeProviders()
        self.limiter = AllowEvery()
        texts = TextRepository()
        self.journal = Journal(
            JournalRepository(), PostgresDatabaseClock(), reader=ChainRepository(), texts=texts, text_writer=texts
        )
        self.settings_service = SignInSettingsService(
            SqlIdentityProviders(),
            SqlProviderTests(),
            SqlSignInPolicies(),
            SqlMembers(),
            SqlMemberIdentities(),
            SqlIdentityLinks(),
            SqlLoginAttempts(),
            SqlConsoleSessions(),
            self.store,
            self.client,
            self.limiter,
            self.journal,
            PostgresDatabaseClock(),
            self.properties,
        )
        self.tests = ProviderTestCallbacks(
            SqlIdentityProviders(),
            SqlProviderTests(),
            SqlMemberIdentities(),
            SqlMembers(),
            SqlInvitations(),
            SqlVerifiedDomains(),
            SqlGroupMappings(),
            SqlTeams(),
            self.store,
            self.client,
            self.journal,
            PostgresDatabaseClock(),
            self.properties,
        )


def unit(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "sign-in")


async def now(org: Any) -> dt.datetime:
    return await in_unit(unit(org), PostgresDatabaseClock().now, read_only=True)


def admin(org: Any, *, signed_in: dt.datetime, console: uuid.UUID | None) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.ADMIN}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        console_session_id=console,
        org_role=OrgRole.ADMIN,
        step_up_until=signed_in + dt.timedelta(minutes=15),
    )


async def console_admin(baton: Any, org: Any, *, provider_id: uuid.UUID | None = None) -> Principal:
    at = await now(org)
    work_session = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id) "
            "VALUES ($1, $2, $3, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', $4)",
            org.id,
            work_session,
            org.agent_id,
            org.member_id,
        )
    session, _, _ = ConsoleSession.open(
        org_id=org.id,
        session_id=uuid.uuid4(),
        member_id=org.member_id,
        baton_session_id=work_session,
        now=at,
        auth_time=at,
        provider_id=provider_id,
    )
    await in_unit(unit(org), lambda: SqlConsoleSessions().add(session))
    return admin(org, signed_in=at, console=session.id)


def oidc_fields(issuer: str, *, secret: str = SECRET) -> ProviderFields:
    return ProviderFields(
        issuer=issuer,
        client_id="baton",
        client_secret=secret,
        given=frozenset({"issuer", "client_id", "client_secret"}),
    )


async def add_provider(world: World, org: Any, principal: Principal) -> Any:
    return await in_unit(
        unit(org),
        lambda: world.settings_service.create(
            principal,
            kind=ProviderKind.OIDC,
            name="Acme sign-in",
            fields=oidc_fields(f"https://login.{org.slug}.test"),
            reason=REASON,
        ),
    )


async def passing_test(world: World, org: Any, principal: Principal, provider_id: uuid.UUID) -> uuid.UUID:
    """Start a test and bring back a sign-in whose claims pass every check."""
    prepared = await in_unit(unit(org), lambda: world.settings_service.prepare_test(principal, provider_id))
    started = await in_unit(unit(org), lambda: world.settings_service.start_test(principal, prepared, None))
    assert started.authorization_url is not None
    state = started.authorization_url.split("state=")[1]
    attempt = await in_unit(TransactionSettings.resolver("sign-in"), lambda: SqlLoginAttempts().take(state))
    assert attempt is not None
    at = int((await now(org)).timestamp())
    world.client.claims = {
        "iss": prepared.settings.issuer,
        "aud": prepared.settings.client_id,
        "sub": "ana-at-acme",
        "exp": at + 300,
        "iat": at,
        "auth_time": at,
        "nonce": attempt.nonce,
        "email": "ana@acme.test",
        "email_verified": True,
        "groups": [],
    }
    under_way = await in_unit(unit(org), lambda: world.tests.under_way(attempt), read_only=True)
    assert under_way is not None
    claims = await world.tests.exchange(under_way, "code-1", None)
    return await in_unit(unit(org), lambda: world.tests.record(under_way, claims, None))


async def journaled(baton: Any, org: Any) -> list[tuple[str, str]]:
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT type, payload::text AS payload FROM baton.journal_entries WHERE org_id = $1 "
            "ORDER BY recorded_at, seq",
            org.id,
        )
    return [(row["type"], row["payload"]) for row in rows]


# -- adding a provider -----------------------------------------------------------------------------------------------


async def test_a_provider_is_added_off_with_its_secret_sealed_and_never_journaled(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal = await console_admin(baton, organization)

    view = await add_provider(world, organization, principal)

    assert view.provider.status is ProviderStatus.OFF
    assert view.provider.live is not None
    assert (view.provider.live.secret.last4, view.provider.live.secret.field) == ("7f3a", SecretField.CLIENT_SECRET)
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        stored = await connection.fetchval(
            "SELECT secret_ciphertext FROM baton.identity_providers WHERE org_id = $1", organization.id
        )
    assert SECRET.encode() not in bytes(stored)
    entries = await journaled(baton, organization)
    assert [kind for kind, _ in entries if kind.startswith("identity_provider.")] == ["identity_provider.created"]
    assert all(SECRET not in payload and "7f3a" not in payload for _, payload in entries)


async def test_admin_tokens_and_stale_console_sessions_cannot_add_a_provider(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    at = await now(organization)
    admin_token = admin(organization, signed_in=at, console=None)
    stale = admin(organization, signed_in=at - dt.timedelta(minutes=20), console=uuid.uuid4())

    with pytest.raises(Forbidden):
        await add_provider(world, organization, admin_token)
    with pytest.raises(Forbidden) as refused:
        await add_provider(world, organization, stale)
    assert refused.value.code == "recent-sign-in-required"


@pytest.mark.parametrize(
    ("issuer", "insecure", "accepted"),
    [
        ("http://keycloak:8080/realms/acme-oidc", (), False),
        ("http://keycloak:8080/realms/acme-oidc", ("keycloak",), True),
        ("http://other:8080/realms/acme-oidc", ("keycloak",), False),
    ],
)
async def test_an_http_issuer_only_for_the_emulations_hosts(
    baton: Any, context: Any, world: World, organization: Any, issuer: str, insecure: tuple[str, ...], accepted: bool
) -> None:
    world.settings_service._properties = BatonProperties(
        profile="test",
        public_url="http://127.0.0.1:8080",
        identity={"emulation": {"insecure_issuers": insecure}},  # type: ignore[arg-type]
    )
    principal = await console_admin(baton, organization)

    async def create() -> Any:
        return await world.settings_service.create(
            principal, kind=ProviderKind.OIDC, name="Acme", fields=oidc_fields(issuer), reason=REASON
        )

    if accepted:
        assert (await in_unit(unit(organization), create)).provider.status is ProviderStatus.OFF
    else:
        with pytest.raises(ValidationFailed) as refused:
            await in_unit(unit(organization), create)
        assert refused.value.context["errors"][0]["pointer"] == "/issuer"


# -- testing, turning on and staged changes -------------------------------------------------------------------------


async def test_a_passing_test_lets_the_provider_turn_on_and_signs_nobody_in(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal = await console_admin(baton, organization)
    view = await add_provider(world, organization, principal)
    provider_id = view.provider.id

    with pytest.raises(TransitionNotAllowed):
        await in_unit(
            unit(organization),
            lambda: world.settings_service.enable(principal, provider_id, based_on=1, reason=REASON),
        )
    test_id = await passing_test(world, organization, principal, provider_id)
    test = await in_unit(
        unit(organization), lambda: world.settings_service.get_test(principal, provider_id, test_id), read_only=True
    )
    enabled = await in_unit(
        unit(organization),
        lambda: world.settings_service.enable(principal, provider_id, based_on=1, reason=REASON),
    )

    assert test.state is ProviderTestState.PASSED
    assert test.arrived is not None
    assert test.arrived["subject"] == "ana-at-acme"
    assert test.would == {"link_to": None, "join": "nobody", "teams": []}
    assert enabled.provider.status is ProviderStatus.ON
    assert world.client.secrets_seen == [SECRET]
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        identities = await connection.fetchval(
            "SELECT count(*) FROM baton.member_identities WHERE org_id = $1 AND provider_id IS NOT NULL",
            organization.id,
        )
    assert identities == 0, "a test links nobody"


async def on_provider(baton: Any, world: World, org: Any) -> tuple[Principal, uuid.UUID]:
    principal = await console_admin(baton, org)
    view = await add_provider(world, org, principal)
    await passing_test(world, org, principal, view.provider.id)
    await in_unit(
        unit(org), lambda: world.settings_service.enable(principal, view.provider.id, based_on=1, reason=REASON)
    )
    return principal, view.provider.id


async def stage(world: World, org: Any, principal: Principal, provider_id: uuid.UUID, fields: ProviderFields) -> Any:
    current = await in_unit(unit(org), lambda: world.settings_service.get(principal, provider_id), read_only=True)
    return await in_unit(
        unit(org),
        lambda: world.settings_service.update(
            principal,
            provider_id,
            based_on=current.provider.version,
            name=None,
            name_given=False,
            fields=fields,
            reason=REASON,
        ),
    )


async def test_a_staged_change_that_keeps_the_secret_applies_by_a_passing_test_and_the_secret_still_opens(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    """The reviewer's case: while on, only the client id changes; the staged settings carry the live ciphertext
    under ``client_secret``, the test opens it, the pass applies the change, and the live secret opens."""
    principal, provider_id = await on_provider(baton, world, organization)

    staged = await stage(
        world, organization, principal, provider_id, ProviderFields(client_id="baton-2", given=frozenset({"client_id"}))
    )
    assert staged.provider.staged is not None
    assert staged.provider.staged.secret.field is SecretField.CLIENT_SECRET
    await passing_test(world, organization, principal, provider_id)
    after = await in_unit(
        unit(organization), lambda: world.settings_service.get(principal, provider_id), read_only=True
    )

    assert after.provider.staged is None
    assert after.provider.live is not None
    assert after.provider.live.settings.client_id == "baton-2"
    assert world.store.open(after.provider.live.secret, org_id=organization.id, provider_id=provider_id) == SECRET
    assert world.client.secrets_seen[-1] == SECRET


async def test_a_staged_new_secret_is_sealed_again_under_the_live_field_when_its_test_passes(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal, provider_id = await on_provider(baton, world, organization)

    staged = await stage(
        world,
        organization,
        principal,
        provider_id,
        ProviderFields(client_secret=NEW_SECRET, given=frozenset({"client_secret"})),
    )
    assert staged.provider.staged is not None
    assert staged.provider.staged.secret.field is SecretField.STAGED_CLIENT_SECRET
    live_before = staged.provider.live
    assert live_before is not None
    assert world.store.open(live_before.secret, org_id=organization.id, provider_id=provider_id) == SECRET
    await passing_test(world, organization, principal, provider_id)
    after = await in_unit(
        unit(organization), lambda: world.settings_service.get(principal, provider_id), read_only=True
    )

    assert after.provider.live is not None
    assert after.provider.live.secret.field is SecretField.CLIENT_SECRET
    assert world.store.open(after.provider.live.secret, org_id=organization.id, provider_id=provider_id) == NEW_SECRET
    assert world.client.secrets_seen[-1] == NEW_SECRET


async def test_a_failed_discovery_ends_the_test_at_its_step_without_an_attempt(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal = await console_admin(baton, organization)
    view = await add_provider(world, organization, principal)
    prepared = await in_unit(
        unit(organization), lambda: world.settings_service.prepare_test(principal, view.provider.id)
    )
    failure = ProviderStepFailed(
        ProviderStep.DISCOVERY, "baton could not read the discovery document.", refused_by=RefusedBy.DISCOVERY
    )

    started = await in_unit(unit(organization), lambda: world.settings_service.start_test(principal, prepared, failure))

    assert (started.test.state, started.authorization_url) == (ProviderTestState.FAILED, None)
    assert [step["outcome"] for step in started.test.steps][:2] == ["failed", "skipped"]
    tested = [payload for kind, payload in await journaled(baton, organization) if kind == "identity_provider.tested"]
    assert len(tested) == 1
    assert '"failed_step": "discovery"' in tested[0]


class NothingDue:
    """The hourly job's other work, with nothing due: its window notices and identity links."""

    async def hourly(self, org_id: uuid.UUID) -> int:
        return 0

    async def expire(self, org_id: uuid.UUID) -> int:
        return 0


async def test_the_hourly_job_expires_a_test_whose_sign_in_did_not_come_back_within_10_minutes_once(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    """``IdentityProviderTest.state`` expired (``TEST_LIFETIME``): the hourly sign-in job ends a test that waited 10
    minutes for its sign-in, journaled ``identity_provider.tested`` by the system with outcome expired; a test that
    still has time keeps waiting, and the next run expires nothing again."""
    principal = await console_admin(baton, organization)
    view = await add_provider(world, organization, principal)

    async def waiting_test() -> uuid.UUID:
        prepared = await world.settings_service.prepare_test(principal, view.provider.id)
        return (await world.settings_service.start_test(principal, prepared, None)).test.id

    old = await in_unit(unit(organization), waiting_test)
    fresh = await in_unit(unit(organization), waiting_test)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.identity_provider_tests SET started_at = now() - interval '10 minutes 1 second' "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            old,
        )
    hourly = SignInHourly(
        SqlOrganizations(),
        cast("WindowNotices", NothingDue()),
        cast("IdentityLinkService", NothingDue()),
        PostgresDatabaseClock(),
        tests=world.settings_service,
    )

    assert await hourly.once(organization.id) == 1
    assert await hourly.once(organization.id) == 0

    states = {
        test_id: await in_unit(
            unit(organization), lambda test_id=test_id: SqlProviderTests().get(organization.id, test_id)
        )
        for test_id in (old, fresh)
    }
    expired, waiting = states[old], states[fresh]
    assert expired is not None
    assert waiting is not None
    assert (expired.state, expired.ended_at is not None) == (ProviderTestState.EXPIRED, True)
    assert (waiting.state, waiting.ended_at) == (ProviderTestState.WAITING_FOR_SIGN_IN, None)
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT payload, trust, member_id FROM baton.journal_entries "
            "WHERE org_id = $1 AND type = 'identity_provider.tested'",
            organization.id,
        )
    assert [(json.loads(row["payload"]), row["trust"], row["member_id"]) for row in rows] == [
        ({"test": str(old), "of": "live", "outcome": "expired", "applied": False}, "system", None)
    ]


# -- the sign-in policy ----------------------------------------------------------------------------------------------


async def test_requiring_needs_the_provider_on_and_a_session_through_it_and_sets_required_since_once(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal, provider_id = await on_provider(baton, world, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET org_role = 'admin' WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.member_id,
        )
        await connection.execute(
            "INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, "
            "linked_via) VALUES ($1, $2, $3, NULL, 'https://id.baton.test', 'ana', $4, 'sign_in')",
            organization.id,
            uuid.uuid4(),
            organization.member_id,
            bytes(32),
        )

    async def require(caller: Principal, version: int) -> Any:
        return await world.settings_service.put_policy(
            caller,
            based_on=version,
            required=True,
            break_glass_admins=[organization.member_id],
            window_days=7,
            reason=REASON,
        )

    with pytest.raises(TransitionNotAllowed):
        await in_unit(unit(organization), lambda: require(principal, 1))  # this session came through the deployment's
    through_provider = await console_admin(baton, organization, provider_id=provider_id)
    first = await in_unit(unit(organization), lambda: require(through_provider, 1))
    again = await in_unit(unit(organization), lambda: require(through_provider, first.version))

    assert first.required
    assert first.required_since is not None
    assert again.required_since == first.required_since
    assert first.break_glass_admins == (organization.member_id,)


async def test_one_provider_is_tested_at_most_once_a_minute(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    """EP-28: a test reads discovery and the key set, so a second test of one provider within a minute is 429."""
    world.settings_service._limiter = OpenLimiter()
    principal = await console_admin(baton, organization)
    view = await add_provider(world, organization, principal)
    provider_id = view.provider.id

    await in_unit(unit(organization), lambda: world.settings_service.prepare_test(principal, provider_id))
    with pytest.raises(RateLimited):
        await in_unit(unit(organization), lambda: world.settings_service.prepare_test(principal, provider_id))


async def test_a_test_the_minute_refuses_spends_none_of_the_hours_tests(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    limiter = OpenLimiter()
    world.settings_service._limiter = limiter
    principal = await console_admin(baton, organization)
    view = await add_provider(world, organization, principal)
    provider_id = view.provider.id

    await in_unit(unit(organization), lambda: world.settings_service.prepare_test(principal, provider_id))
    with pytest.raises(RateLimited):
        await in_unit(unit(organization), lambda: world.settings_service.prepare_test(principal, provider_id))

    assert limiter.calls[f"identity-provider-tests:{organization.id}"] == 1


async def test_the_one_test_right_after_a_change_skips_the_minute_and_counts_for_the_hour(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    """D392: an admin who corrects a wrong secret tests again at once."""
    limiter = OpenLimiter()
    world.settings_service._limiter = limiter
    principal = await console_admin(baton, organization)
    view = await add_provider(world, organization, principal)
    provider_id = view.provider.id
    await in_unit(unit(organization), lambda: world.settings_service.prepare_test(principal, provider_id))
    await stage(
        world,
        organization,
        principal,
        provider_id,
        oidc_fields(f"https://login.{organization.slug}.test", secret=NEW_SECRET),
    )

    again = await in_unit(unit(organization), lambda: world.settings_service.prepare_test(principal, provider_id))

    assert again.version == view.provider.version + 1
    assert limiter.calls[f"identity-provider-tests:{organization.id}"] == 2
