"""The suspension window in token checks (ADR 0049 decision 10, ADR 0051 decision 3, D303, D328, R61.10).

- while the organization's provider is on, a member whose last accepted sign-in there is older than the window is
  suspended, and their device token answers 401 ``provider-required``;
- a sign-in inside the window, a provider that is off, and a member without an identity there are not;
- the authenticator asks the window for every member's token.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping

import pytest

from baton_server.identity.application.authentication import Authenticator, PrincipalCache
from baton_server.identity.application.ports import SignInPolicy, StoredProvider
from baton_server.identity.application.sign_in_window import SignInWindow
from baton_server.identity.domain.providers import ProviderSettings
from baton_server.identity.domain.sign_in_policy import (
    Connection,
    IdentityProvider,
    ProviderIdentityTimes,
    ProviderStatus,
    SealedSecret,
    SecretField,
)
from baton_server.shared.kernel.errors import Unauthorized
from packages.server.tests.unit.identity.fakes import (
    ConsoleSessions,
    Delegations,
    ServiceAccounts,
)
from packages.server.tests.unit.identity.test_identity_services import ANA, ORG, World
from packages.server.tests.unit.shared.clock import START, FixedClock

PROVIDER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000d1")


class Providers:
    def __init__(self, status: ProviderStatus, turned_on_at: dt.datetime) -> None:
        sealed = SealedSecret(b"x", bytes(12), "k1", "abcd", None, START, SecretField.CLIENT_SECRET)
        self.provider = IdentityProvider(
            org_id=ORG,
            id=PROVIDER,
            name="Acme sign-in",
            status=status,
            live=Connection(ProviderSettings.oidc(issuer="https://login.acme.test", client_id="baton"), sealed),
            turned_on_at=turned_on_at,
        )

    async def current(self, org_id: uuid.UUID) -> StoredProvider | None:
        return StoredProvider(self.provider, ANA, START, 1)


class Policies:
    async def get(self, org_id: uuid.UUID, *, moment: object = None) -> SignInPolicy | None:
        return SignInPolicy(required=False, suspend_after_days=7, version=1, required_since=None)


class Times:
    def __init__(self, times: Mapping[uuid.UUID, ProviderIdentityTimes]) -> None:
        self.times = dict(times)

    async def provider_times(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, *, member_ids: Collection[uuid.UUID] | None = None
    ) -> Mapping[uuid.UUID, ProviderIdentityTimes]:
        return {member: value for member, value in self.times.items() if member_ids is None or member in member_ids}


def window(
    clock: FixedClock,
    *,
    status: ProviderStatus = ProviderStatus.ON,
    last_sign_in: dt.datetime | None = START,
    holds_identity: bool = True,
) -> SignInWindow:
    times = (
        {ANA: ProviderIdentityTimes(provider_last_sign_in_at=last_sign_in, provider_linked_at=START)}
        if holds_identity
        else {}
    )
    return SignInWindow(
        Providers(status, START),  # type: ignore[arg-type]
        Policies(),  # type: ignore[arg-type]
        Times(times),  # type: ignore[arg-type]
        clock,
    )


async def test_eight_days_after_the_last_sign_in_through_the_provider_the_member_is_suspended() -> None:
    clock = FixedClock()
    clock.advance(days=8)

    with pytest.raises(Unauthorized) as refused:
        await window(clock).refuse_if_suspended(ORG, ANA)

    assert refused.value.code == "provider-required"


@pytest.mark.parametrize(
    ("days", "status", "holds_identity"),
    [
        (6, ProviderStatus.ON, True),
        (8, ProviderStatus.OFF, True),
        (8, ProviderStatus.ON, False),
    ],
)
async def test_inside_the_window_with_the_provider_off_or_without_an_identity_nobody_is_suspended(
    days: int, status: ProviderStatus, holds_identity: bool
) -> None:
    clock = FixedClock()
    clock.advance(days=days)

    state = await window(clock, status=status, holds_identity=holds_identity).of_member(ORG, ANA)

    assert state.suspended is False


async def test_a_suspended_members_device_token_answers_provider_required() -> None:
    world = World()
    token = await world.login()
    world.clock.advance(days=8)
    world.authenticator = Authenticator(
        world.tokens,
        world.members,
        world.organizations,
        world.devices,
        ServiceAccounts(world.state),
        Delegations(world.state),
        ConsoleSessions(world.state),
        world.notifier,
        world.journal,
        world.facts,
        world.clock,
        PrincipalCache(monotonic=lambda: 0.0),
        window(world.clock, last_sign_in=START),
    )

    with pytest.raises(Unauthorized) as refused:
        await world.authenticator.authenticate_bearer(token, "r1")

    assert refused.value.code == "provider-required"
