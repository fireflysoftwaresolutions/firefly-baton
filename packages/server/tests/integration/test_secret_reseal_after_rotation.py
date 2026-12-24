"""A key rotation of the secret store, then the hourly job, on PostgreSQL 17 with row-level security (ADR 0049
decision 8): every stored client secret opens under the new key alone, none opens under the old key alone, and the
admins enter nothing again.

Two organizations: one whose provider is on with a staged secret of its own, one whose provider is off. The secrets
are sealed under ``k1`` through the services; the ring then gains ``k2`` as its active key, and ``SecretReseal.run``
runs as the scheduler runs it: the organizations listed in a resolver unit, each one in a system unit of its own.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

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
from baton_server.identity.application.sign_in_jobs import SecretReseal
from baton_server.identity.domain.sign_in_policy import SealedSecret, SecretUnreadable
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from packages.server.tests.integration.test_sign_in_settings import (
    NEW_SECRET,
    SECRET,
    World,
    add_provider,
    console_admin,
    journaled,
    on_provider,
    stage,
    unit,
)
from packages.server.tests.integration.test_sign_in_settings import (
    ProviderFields as Fields,
)
from packages.server.tests.integration.units import in_unit, slice_of

OLD_RING = {"k1": bytes(range(32))}
NEW_KEY = {"k2": bytes(range(32, 64))}


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    beans = (
        SqlOrganizations,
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


async def key_ids(baton: Any, org: Any) -> list[tuple[str | None, str | None, int]]:
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT secret_key_id, staged_secret_key_id, version FROM baton.identity_providers "
            "WHERE org_id = $1 AND status <> 'removed'",
            org.id,
        )
    return [(row["secret_key_id"], row["staged_secret_key_id"], row["version"]) for row in rows]


async def secrets_of(org: Any) -> tuple[Any, list[SealedSecret]]:
    stored = await in_unit(unit(org), lambda: SqlIdentityProviders().current(org.id), read_only=True)
    assert stored is not None
    provider = stored.provider
    found = [connection.secret for connection in (provider.live, provider.staged) if connection is not None]
    return provider, found


async def test_after_a_rotation_every_secret_opens_under_the_new_key_and_none_under_the_old_key_alone(
    baton: Any, context: Any, organization: Any, other_organization: Any
) -> None:
    world = World()
    world.store = SecretStore(OLD_RING, "k1")
    world.settings_service._sealer = world.store
    principal, _ = await on_provider(baton, world, organization)
    await stage(
        world,
        organization,
        principal,
        (await secrets_of(organization))[0].id,
        Fields(client_secret=NEW_SECRET, given=frozenset({"client_secret"})),
    )
    await add_provider(world, other_organization, await console_admin(baton, other_organization))
    before = {org.id: await key_ids(baton, org) for org in (organization, other_organization)}
    assert before[organization.id][0][:2] == ("k1", "k1")
    assert before[other_organization.id][0][:2] == ("k1", None)

    rotated = SecretStore({**OLD_RING, **NEW_KEY}, "k2")
    job = SecretReseal(SqlOrganizations(), SqlIdentityProviders(), rotated, world.journal)
    written = await job.run()
    again = await job.run()

    assert (written, again) == (2, 0)
    assert await key_ids(baton, organization) == [("k2", "k2", before[organization.id][0][2])]
    assert await key_ids(baton, other_organization) == [("k2", None, before[other_organization.id][0][2])]
    new_only, old_only = SecretStore(NEW_KEY, "k2"), SecretStore(OLD_RING, "k1")
    expected = {organization.id: [SECRET, NEW_SECRET], other_organization.id: [SECRET]}
    for org in (organization, other_organization):
        provider, secrets = await secrets_of(org)
        opened = [new_only.open(secret, org_id=org.id, provider_id=provider.id) for secret in secrets]
        assert opened == expected[org.id]
        for secret in secrets:
            with pytest.raises(SecretUnreadable):
                old_only.open(secret, org_id=org.id, provider_id=provider.id)

    for org, fields in (
        (organization, ["client_secret", "staged_client_secret"]),
        (other_organization, ["client_secret"]),
    ):
        entries = await journaled(baton, org)
        resealed = [json.loads(payload) for kind, payload in entries if kind == "identity_provider.secret_resealed"]
        assert resealed == [{"fields": fields, "key_id": "k2"}]
        assert all(SECRET not in payload and NEW_SECRET not in payload for _, payload in entries)
