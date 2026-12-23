"""Organization sign-in's repositories against their ports (ADR 0049), in units of a started pyfly context as
``baton_app``, on the migrated schema with row-level security in force: an organization's provider with its live and
staged settings and secrets, its tests and group mappings, verified domains and their routing, the identities that
link members and the memberships of a deployment identity, identity links, the sign-in policy with its break-glass
admins, and the broker's single-use codes.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext
from sqlalchemy import text

from baton_protocol.problems import ProblemType
from baton_server.identity.adapters.persistence.identity import SqlTeams
from baton_server.identity.adapters.persistence.sign_in import (
    SqlBrokerCodes,
    SqlGroupMappings,
    SqlIdentityLinks,
    SqlIdentityProviders,
    SqlMemberIdentities,
    SqlProviderTests,
    SqlSignInPolicies,
    SqlVerifiedDomains,
)
from baton_server.identity.application.ports import (
    BrokerCode,
    BrokerCodeStore,
    DomainStatus,
    GroupMappingStore,
    IdentityLink,
    IdentityLinkRepository,
    IdentityMembership,
    IdentityProviderRepository,
    LinkedVia,
    LinkState,
    MappedMemberships,
    MemberIdentity,
    MemberIdentityRepository,
    ProviderTest,
    ProviderTestState,
    ProviderTestStore,
    SignInPolicy,
    SignInPolicyRepository,
    SignInRoute,
    StoredGroupMapping,
    UnlinkReason,
    VerifiedDomain,
    VerifiedDomainRepository,
)
from baton_server.identity.domain.group_sync import CurrentMembership, MembershipSource
from baton_server.identity.domain.providers import ProviderSettings, identity_key
from baton_server.identity.domain.sign_in_policy import (
    Connection,
    IdentityProvider,
    ProviderStatus,
    SealedSecret,
    SecretField,
    SettingsUnderTest,
)
from baton_server.identity.domain.teams import TeamMembership, TeamRole
from baton_server.shared.kernel.errors import Conflict, StaleVersion, Unavailable, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.positions import Resolved
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = (
    SqlIdentityProviders,
    SqlProviderTests,
    SqlGroupMappings,
    SqlVerifiedDomains,
    SqlMemberIdentities,
    SqlIdentityLinks,
    SqlSignInPolicies,
    SqlBrokerCodes,
    SqlTeams,
)
T0 = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)


@pytest.fixture
async def sign_in(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=4) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "sign-in")


async def database_now(baton: Any) -> dt.datetime:
    async with baton.connect() as connection:
        return await connection.fetchval("SELECT now()")


def sealed(tag: str, *, at: dt.datetime = T0, field: SecretField = SecretField.CLIENT_SECRET) -> SealedSecret:
    return SealedSecret(
        ciphertext=f"ciphertext of {tag}".encode(),
        nonce=hashlib.sha256(tag.encode()).digest()[:12],
        key_id="k1",
        last4=tag[-4:].rjust(4, "x"),
        ends_on=dt.date(2027, 6, 30),
        set_at=at,
        field=field,
    )


def oidc(org: Any, path: str, secret: SealedSecret) -> Connection:
    return Connection(ProviderSettings.oidc(issuer=f"https://login.{org.slug}.test/{path}", client_id="baton"), secret)


def provider(org: Any, **changes: Any) -> IdentityProvider:
    made = IdentityProvider(
        org_id=org.id,
        id=uuid.uuid4(),
        name="Company sign-in",
        status=ProviderStatus.OFF,
        live=oidc(org, "a", sealed("live")),
    )
    for name, value in changes.items():
        setattr(made, name, value)
    return made


async def add_provider(org: Any, **changes: Any) -> IdentityProvider:
    made = provider(org, **changes)
    await in_unit(settings(org), lambda: SqlIdentityProviders().add(made, created_by_member_id=org.member_id))
    return made


async def add_member(baton: Any, org: Any, name: str) -> uuid.UUID:
    member_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, display_name) "
            "VALUES ($1, $2, 'person', 'active', $3)",
            org.id,
            member_id,
            name,
        )
    return member_id


async def add_reason(baton: Any, org: Any) -> uuid.UUID:
    text_id, salt = uuid.uuid4(), secrets.token_bytes(16)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'reason', $3, 'Moving to the company provider', $4, $5)",
            org.id,
            text_id,
            org.member_id,
            salt,
            hashlib.sha256(salt + b"Moving to the company provider").digest(),
        )
    return text_id


def identity(org: Any, member_id: uuid.UUID, subject: str, *, provider_id: uuid.UUID | None = None) -> MemberIdentity:
    issuer = f"https://login.{org.slug}.test/a" if provider_id is not None else "https://id.baton.test/realms/baton"
    return MemberIdentity(
        org_id=org.id,
        id=uuid.uuid4(),
        member_id=member_id,
        provider_id=provider_id,
        issuer=issuer,
        subject=subject,
        subject_hash=identity_key(issuer, subject),
        linked_via=LinkedVia.SIGN_IN,
        pairwise_sub=f"pairwise-{subject}",
    )


def test_the_context_binds_every_sign_in_port_to_its_repository(sign_in: ApplicationContext) -> None:
    ports = {
        IdentityProviderRepository: SqlIdentityProviders,
        ProviderTestStore: SqlProviderTests,
        GroupMappingStore: SqlGroupMappings,
        VerifiedDomainRepository: SqlVerifiedDomains,
        MemberIdentityRepository: SqlMemberIdentities,
        IdentityLinkRepository: SqlIdentityLinks,
        SignInPolicyRepository: SqlSignInPolicies,
        BrokerCodeStore: SqlBrokerCodes,
        MappedMemberships: SqlTeams,
    }
    assert {port: type(sign_in.get_bean(port)) for port in ports} == ports


# -- providers ------------------------------------------------------------------------------------------------------
async def test_a_provider_reads_back_its_live_settings_and_secret_and_staged_ones_with_their_own_secret(
    sign_in: Any, organization: Any
) -> None:
    staged = oidc(
        organization, "b", sealed("next", at=T0 + dt.timedelta(hours=1), field=SecretField.STAGED_CLIENT_SECRET)
    )
    added = await add_provider(
        organization,
        status=ProviderStatus.ON,
        turned_on_at=T0,
        version=3,
        staged=staged,
        staged_at=T0 + dt.timedelta(hours=1),
        staged_version=3,
    )

    stored = await in_unit(settings(organization), lambda: SqlIdentityProviders().get(organization.id, added.id))

    assert stored is not None
    found = stored.provider
    assert (found.org_id, found.id, found.name, found.status, found.version) == (
        organization.id,
        added.id,
        "Company sign-in",
        ProviderStatus.ON,
        3,
    )
    assert found.live == added.live
    assert found.staged == staged
    assert (found.staged_at, found.staged_version, found.turned_on_at) == (T0 + dt.timedelta(hours=1), 3, T0)
    assert (stored.created_by_member_id, stored.mappings_version) == (organization.member_id, 1)


async def test_staged_settings_that_keep_the_live_secret_store_no_secret_of_their_own(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    added = await add_provider(organization, status=ProviderStatus.ON, turned_on_at=T0)
    assert added.live is not None
    added.change(now=T0, connection=oidc(organization, "b", added.live.secret))
    await in_unit(settings(organization), lambda: SqlIdentityProviders().save(added, based_on=1))

    stored = await in_unit(settings(organization), lambda: SqlIdentityProviders().get(organization.id, added.id))
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        own = await connection.fetchval(
            "SELECT staged_secret_ciphertext FROM baton.identity_providers WHERE org_id = $1 AND id = $2",
            organization.id,
            added.id,
        )

    assert own is None
    assert stored is not None
    assert stored.provider.staged is not None
    assert stored.provider.staged.secret == added.live.secret
    assert stored.provider.staged.secret.field is SecretField.CLIENT_SECRET
    assert stored.provider.staged.settings.issuer == f"https://login.{organization.slug}.test/b"


async def test_a_live_secret_still_sealed_under_the_staged_field_is_never_saved(
    sign_in: Any, organization: Any
) -> None:
    added = await add_provider(organization)
    added.live = oidc(organization, "a", sealed("next", field=SecretField.STAGED_CLIENT_SECRET))
    with pytest.raises(ValueError, match="before the provider is saved"):
        await in_unit(settings(organization), lambda: SqlIdentityProviders().save(added, based_on=1))


async def test_a_second_provider_that_is_not_removed_is_refused_and_the_unit_goes_on(
    sign_in: Any, organization: Any
) -> None:
    first = await add_provider(organization)
    repository = SqlIdentityProviders()

    async def add_another() -> Any:
        with pytest.raises(Conflict) as refused:
            await repository.add(provider(organization), created_by_member_id=organization.member_id)
        return refused.value.slug, await repository.current(organization.id)

    slug, current = await in_unit(settings(organization), add_another)

    assert slug == ProblemType.TRANSITION_NOT_ALLOWED
    assert current is not None
    assert current.provider.id == first.id


async def test_a_provider_save_checks_its_version_and_a_removed_one_keeps_its_settings_without_secrets(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    added = await add_provider(organization)
    repository = SqlIdentityProviders()
    added.remove(T0)
    with pytest.raises(StaleVersion):
        await in_unit(settings(organization), lambda: repository.save(added, based_on=7))
    await in_unit(settings(organization), lambda: repository.save(added, based_on=1))

    async def read() -> tuple[Any, ...]:
        listed = await repository.list(organization.id, PageRequest(limit=10))
        everything = await repository.list(organization.id, PageRequest(limit=10), include_removed=True)
        return (
            await repository.get(organization.id, added.id),
            await repository.current(organization.id),
            listed,
            everything,
        )

    stored, current, listed, everything = await in_unit(settings(organization), read, read_only=True)
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        row = await connection.fetchrow(
            "SELECT issuer, secret_ciphertext, secret_nonce FROM baton.identity_providers "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            added.id,
        )

    assert stored is not None
    assert (stored.provider.status, stored.provider.live, stored.provider.version) == (ProviderStatus.REMOVED, None, 2)
    assert (row["issuer"], row["secret_ciphertext"], row["secret_nonce"]) == (
        f"https://login.{organization.slug}.test/a",
        None,
        None,
    )
    assert current is None
    assert listed.items == []
    assert [found.provider.id for found in everything.items] == [added.id]


async def test_a_provider_read_as_of_a_position_answers_its_name_then(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    added = await add_provider(organization)
    async with baton.connect() as connection:
        then = await connection.fetchrow(
            "SELECT position, committed_at FROM baton.journal_transactions WHERE org_id = $1 "
            "ORDER BY position DESC LIMIT 1",
            organization.id,
        )
    moment = Resolved(int(then["position"]), then["committed_at"], int(then["position"]))
    added.change(now=T0, name="Acme sign-in")
    await in_unit(settings(organization), lambda: SqlIdentityProviders().save(added, based_on=1))

    async def names(at: Any) -> tuple[Any, ...]:
        stored = await SqlIdentityProviders().get(organization.id, added.id, moment=at)
        page = await SqlIdentityProviders().list(organization.id, PageRequest(limit=5), moment=at)
        return stored.provider.name if stored else None, [found.provider.name for found in page.items]

    past = await in_unit(settings(organization), lambda: names(moment), snapshot=True)
    now = await in_unit(settings(organization), lambda: names(None), snapshot=True)

    assert past == ("Company sign-in", ["Company sign-in"])
    assert now == ("Acme sign-in", ["Acme sign-in"])


# -- provider tests -------------------------------------------------------------------------------------------------
async def test_a_provider_test_ends_once_and_the_newest_is_its_providers_latest(
    sign_in: Any, organization: Any
) -> None:
    added = await add_provider(organization)
    store = SqlProviderTests()

    def started(at: dt.datetime) -> ProviderTest:
        return ProviderTest(
            org_id=organization.id,
            id=uuid.uuid4(),
            provider_id=added.id,
            of=SettingsUnderTest.LIVE,
            provider_version=1,
            started_by_member_id=organization.member_id,
            started_at=at,
        )

    older, newer = started(T0), started(T0 + dt.timedelta(minutes=3))
    await in_unit(settings(organization), lambda: store.add(older))
    await in_unit(settings(organization), lambda: store.add(newer))
    steps = ({"step": "discovery", "outcome": "passed"}, {"step": "claims", "outcome": "passed"})
    arrived = {"issuer": "https://login.example.test", "subject": "ana", "email_verified": True}

    async def finish() -> ProviderTest | None:
        return await store.finish(
            organization.id,
            newer.id,
            state=ProviderTestState.PASSED,
            steps=steps,
            arrived=arrived,
            would={"link_to": None, "join": "nobody", "teams": []},
        )

    ended = await in_unit(settings(organization), finish)
    again = await in_unit(settings(organization), finish)
    latest = await in_unit(settings(organization), lambda: store.latest(organization.id, added.id))
    first = await in_unit(settings(organization), lambda: store.get(organization.id, older.id))

    assert ended is not None
    assert (ended.state, ended.steps, ended.arrived) == (ProviderTestState.PASSED, steps, arrived)
    assert ended.ended_at is not None
    assert again is None
    assert latest is not None
    assert latest.id == newer.id
    assert first is not None
    assert (first.state, first.steps, first.ended_at) == (ProviderTestState.WAITING_FOR_SIGN_IN, (), None)


# -- group mappings and the memberships they make -------------------------------------------------------------------
async def test_group_mappings_are_replaced_as_a_set_and_a_mapping_that_stays_keeps_its_id(
    sign_in: Any, organization: Any
) -> None:
    added = await add_provider(organization)
    store = SqlGroupMappings()
    team = organization.team_id
    writers = StoredGroupMapping(uuid.uuid4(), added.id, "writers", team, TeamRole.MEMBER)
    editors = StoredGroupMapping(uuid.uuid4(), added.id, "editors", team, TeamRole.LEAD, group_name="Editors")
    version = await in_unit(
        settings(organization), lambda: store.replace(organization.id, added.id, [writers, editors], based_on=1)
    )
    promoted = dataclasses.replace(writers, id=uuid.uuid4(), role=TeamRole.LEAD, group_name="Writers")
    analysts = StoredGroupMapping(uuid.uuid4(), added.id, "analysts", team, TeamRole.MEMBER)
    second = await in_unit(
        settings(organization), lambda: store.replace(organization.id, added.id, [promoted, analysts], based_on=version)
    )
    with pytest.raises(StaleVersion):
        await in_unit(settings(organization), lambda: store.replace(organization.id, added.id, [], based_on=version))

    found = await in_unit(settings(organization), lambda: store.list(organization.id, added.id))
    stored = await in_unit(settings(organization), lambda: SqlIdentityProviders().get(organization.id, added.id))

    assert (version, second) == (2, 3)
    assert [(m.id, m.group_value, m.role, m.group_name) for m in found] == [
        (analysts.id, "analysts", TeamRole.MEMBER, None),
        (writers.id, "writers", TeamRole.LEAD, "Writers"),
    ]
    assert stored is not None
    assert (stored.mappings_version, stored.provider.version) == (3, 1)


async def test_more_than_200_mappings_or_a_group_twice_for_one_team_are_refused(
    sign_in: Any, organization: Any
) -> None:
    added = await add_provider(organization)
    store = SqlGroupMappings()

    def mapping(group: str) -> StoredGroupMapping:
        return StoredGroupMapping(uuid.uuid4(), added.id, group, organization.team_id, TeamRole.MEMBER)

    with pytest.raises(ValidationFailed):
        await in_unit(
            settings(organization),
            lambda: store.replace(organization.id, added.id, [mapping(f"g{n}") for n in range(201)], based_on=1),
        )
    with pytest.raises(ValidationFailed):
        await in_unit(
            settings(organization),
            lambda: store.replace(organization.id, added.id, [mapping("same"), mapping("same")], based_on=1),
        )
    kept = await in_unit(settings(organization), lambda: SqlIdentityProviders().get(organization.id, added.id))
    assert kept is not None
    assert kept.mappings_version == 1


async def test_a_mapping_membership_follows_its_mapping_and_never_changes_one_set_by_hand(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    added = await add_provider(organization)
    ben, cleo = await add_member(baton, organization, "Ben"), await add_member(baton, organization, "Cleo")
    team = organization.team_id
    leads = StoredGroupMapping(uuid.uuid4(), added.id, "leads", team, TeamRole.LEAD)
    await in_unit(
        settings(organization), lambda: SqlGroupMappings().replace(organization.id, added.id, [leads], based_on=1)
    )
    teams = SqlTeams()
    await in_unit(
        settings(organization), lambda: teams.put_member(organization.id, TeamMembership(team, cleo, TeamRole.MEMBER))
    )
    await in_unit(  # two members and, once Ben is mapped in, one lead: the counts tell them apart
        settings(organization),
        lambda: teams.put_member(organization.id, TeamMembership(team, organization.member_id, TeamRole.MEMBER)),
    )

    mapped = await in_unit(
        settings(organization),
        lambda: teams.put_mapped_member(organization.id, TeamMembership(team, ben, TeamRole.LEAD), leads.id),
    )
    by_hand = await in_unit(
        settings(organization),
        lambda: teams.put_mapped_member(organization.id, TeamMembership(team, cleo, TeamRole.LEAD), leads.id),
    )
    counts = await in_unit(settings(organization), lambda: teams.lead_counts(organization.id, [team, uuid.uuid4()]))
    await in_unit(settings(organization), lambda: SqlGroupMappings().replace(organization.id, added.id, [], based_on=2))
    bens = await in_unit(settings(organization), lambda: teams.sourced_memberships_of(organization.id, ben))
    cleos = await in_unit(settings(organization), lambda: teams.sourced_memberships_of(organization.id, cleo))
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        mapping_of_ben = await connection.fetchval(
            "SELECT mapping_id FROM baton.team_members WHERE org_id = $1 AND team_id = $2 AND member_id = $3",
            organization.id,
            team,
            ben,
        )

    assert (mapped, by_hand) == (True, False)
    assert counts == {team: 1}
    assert bens == [CurrentMembership(team, TeamRole.LEAD, MembershipSource.MAPPING)]
    assert mapping_of_ben is None
    assert cleos == [CurrentMembership(team, TeamRole.MEMBER, MembershipSource.MANUAL)]


# -- verified domains -----------------------------------------------------------------------------------------------
def domain(org: Any, name: str, **changes: Any) -> VerifiedDomain:
    return VerifiedDomain(
        org_id=org.id, id=uuid.uuid4(), domain=name, challenge=secrets.token_urlsafe(32)[:43], **changes
    )


def unique_domain(org: Any) -> str:
    return f"{org.slug}-{secrets.token_hex(3)}.example"


async def test_an_organization_claims_a_domain_once_and_lists_its_domains_by_name(
    sign_in: Any, organization: Any
) -> None:
    base = unique_domain(organization)
    beta, alpha = domain(organization, f"beta.{base}"), domain(organization, f"alpha.{base}")
    repository = SqlVerifiedDomains()
    await in_unit(settings(organization), lambda: repository.add(beta))
    await in_unit(settings(organization), lambda: repository.add(alpha))

    async def again() -> Any:
        with pytest.raises(Conflict) as refused:
            await repository.add(domain(organization, f"alpha.{base}"))
        return refused.value.slug, await repository.list(organization.id, PageRequest(limit=10))

    slug, listed = await in_unit(settings(organization), again)

    assert slug == ProblemType.TRANSITION_NOT_ALLOWED
    assert [found.domain for found in listed.items] == [f"alpha.{base}", f"beta.{base}"]


async def test_a_domain_another_organization_verified_is_taken_without_naming_it(
    sign_in: Any, organization: Any, other_organization: Any
) -> None:
    name = unique_domain(organization)
    repository = SqlVerifiedDomains()
    theirs = domain(other_organization, name, status=DomainStatus.VERIFIED, verified_at=T0)
    await in_unit(settings(other_organization), lambda: repository.add(theirs))
    ours = domain(organization, name)
    await in_unit(settings(organization), lambda: repository.add(ours))
    verified = dataclasses.replace(ours, status=DomainStatus.VERIFIED, verified_at=T0, version=2)

    async def verify() -> Any:
        with pytest.raises(Conflict) as refused:
            await repository.save(verified, based_on=1)
        return refused.value, await repository.get(organization.id, ours.id)

    refusal, still = await in_unit(settings(organization), verify)

    assert refusal.slug == ProblemType.DOMAIN_TAKEN
    assert str(other_organization.id) not in refusal.detail
    assert other_organization.slug not in refusal.detail
    assert still is not None
    assert (still.status, still.version) == (DomainStatus.PENDING, 1)


async def test_a_verified_domain_routes_to_its_organizations_provider_only_while_it_is_on(
    sign_in: Any, organization: Any
) -> None:
    name = unique_domain(organization)
    await in_unit(
        settings(organization),
        lambda: SqlVerifiedDomains().add(
            domain(organization, name, status=DomainStatus.FAILING, verified_at=T0, failing_since=T0)
        ),
    )
    resolver = TransactionSettings.resolver("route")
    before = await in_unit(resolver, lambda: SqlVerifiedDomains().route(name), read_only=True)
    on = await add_provider(organization, status=ProviderStatus.ON, turned_on_at=T0)

    routed = await in_unit(resolver, lambda: SqlVerifiedDomains().route(name), read_only=True)
    upper = await in_unit(resolver, lambda: SqlVerifiedDomains().route(name.upper()), read_only=True)

    assert before is None
    assert routed == SignInRoute(organization.id, organization.slug, on.id)
    assert upper is None


async def test_only_verified_or_failing_domains_with_join_on_are_joinable(sign_in: Any, organization: Any) -> None:
    base = unique_domain(organization)
    repository = SqlVerifiedDomains()
    rows = [
        domain(organization, f"verified.{base}", status=DomainStatus.VERIFIED, verified_at=T0, join=True),
        domain(
            organization, f"failing.{base}", status=DomainStatus.FAILING, verified_at=T0, failing_since=T0, join=True
        ),
        domain(organization, f"closed.{base}", status=DomainStatus.VERIFIED, verified_at=T0, join=False),
        domain(organization, f"pending.{base}", join=True),
        domain(organization, f"lapsed.{base}", status=DomainStatus.LAPSED, verified_at=T0, join=True),
        domain(organization, f"removed.{base}", status=DomainStatus.VERIFIED, verified_at=T0, join=True, removed_at=T0),
    ]
    for row in rows:
        await in_unit(settings(organization), lambda row=row: repository.add(row))

    joinable = await in_unit(settings(organization), lambda: repository.joinable(organization.id), read_only=True)

    assert joinable == frozenset({f"verified.{base}", f"failing.{base}"})


async def test_a_check_takes_the_domain_out_of_the_due_ones_without_a_new_version(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    base = unique_domain(organization)
    repository = SqlVerifiedDomains()
    checked, never = domain(organization, f"checked.{base}"), domain(organization, f"never.{base}")
    await in_unit(settings(organization), lambda: repository.add(checked))
    await in_unit(settings(organization), lambda: repository.add(never))
    now = await database_now(baton)
    await in_unit(settings(organization), lambda: repository.record_check(organization.id, checked.id))

    due = await in_unit(settings(organization), lambda: repository.due(organization.id, now), read_only=True)
    later = await in_unit(
        settings(organization), lambda: repository.due(organization.id, now + dt.timedelta(days=1)), read_only=True
    )
    found = await in_unit(settings(organization), lambda: repository.get(organization.id, checked.id))
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        versions = await connection.fetchval(
            "SELECT count(*) FROM baton.verified_domains_history WHERE org_id = $1 AND id = $2",
            organization.id,
            checked.id,
        )

    assert [row.id for row in due] == [never.id]
    assert [row.id for row in later] == [never.id, checked.id]
    assert found is not None
    assert (found.version, found.last_checked_at is not None) == (1, True)
    assert versions == 0


# -- member identities ----------------------------------------------------------------------------------------------
async def test_an_identity_is_its_provider_issuer_and_subject_together_and_is_linked_once(
    sign_in: Any, organization: Any
) -> None:
    on = await add_provider(organization, status=ProviderStatus.ON, turned_on_at=T0)
    repository = SqlMemberIdentities()
    deployment = identity(organization, organization.member_id, "ana")
    company = dataclasses.replace(
        identity(organization, organization.member_id, "ana", provider_id=on.id), issuer=deployment.issuer
    )
    assert await in_unit(settings(organization), lambda: repository.add(deployment)) is True
    assert await in_unit(settings(organization), lambda: repository.add(company)) is True

    async def twice() -> tuple[bool, Any]:
        again = await repository.add(dataclasses.replace(deployment, id=uuid.uuid4()))
        return again, await repository.find(organization.id, None, deployment.issuer or "", "ana")

    again, still = await in_unit(settings(organization), twice)
    by_provider = await in_unit(
        settings(organization), lambda: repository.find(organization.id, on.id, deployment.issuer or "", "ana")
    )

    assert again is False
    assert still is not None
    assert still.id == deployment.id
    assert by_provider is not None
    assert by_provider.id == company.id


async def test_a_members_linked_identities_are_listed_by_link_time_and_an_unlinked_one_drops_out(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    on = await add_provider(organization)
    ben = await add_member(baton, organization, "Ben")
    repository = SqlMemberIdentities()
    first = dataclasses.replace(identity(organization, ben, "ben"), linked_at=T0)
    second = dataclasses.replace(
        identity(organization, ben, "ben", provider_id=on.id), linked_at=T0 + dt.timedelta(days=1)
    )
    anas = identity(organization, organization.member_id, "ana")
    for row in (second, first, anas):
        await in_unit(settings(organization), lambda row=row: repository.add(row))

    listed = await in_unit(settings(organization), lambda: repository.of_member(organization.id, ben))
    unlinked = await in_unit(
        settings(organization), lambda: repository.unlink(organization.id, first.id, UnlinkReason.ADMIN)
    )
    twice = await in_unit(
        settings(organization), lambda: repository.unlink(organization.id, first.id, UnlinkReason.ADMIN)
    )
    many = await in_unit(
        settings(organization), lambda: repository.of_members(organization.id, [ben, organization.member_id])
    )

    assert [row.id for row in listed] == [first.id, second.id]
    assert unlinked is not None
    assert (unlinked.unlinked_reason, unlinked.issuer, unlinked.linked) == (UnlinkReason.ADMIN, first.issuer, False)
    assert twice is None
    assert {member: [row.id for row in rows] for member, rows in many.items()} == {
        ben: [second.id],
        organization.member_id: [anas.id],
    }


async def test_unlinking_a_removed_providers_identities_leaves_the_deployment_ones(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    on = await add_provider(organization)
    repository = SqlMemberIdentities()
    company, deployment = (
        identity(organization, organization.member_id, "ana", provider_id=on.id),
        identity(organization, organization.member_id, "ana"),
    )
    for row in (company, deployment):
        await in_unit(settings(organization), lambda row=row: repository.add(row))

    unlinked = await in_unit(settings(organization), lambda: repository.unlink_for_provider(organization.id, on.id))
    left = await in_unit(settings(organization), lambda: repository.of_member(organization.id, organization.member_id))

    assert [(row.id, row.unlinked_reason) for row in unlinked] == [(company.id, UnlinkReason.PROVIDER_REMOVED)]
    assert [row.id for row in left] == [deployment.id]


async def test_erasure_clears_every_identity_of_the_member_so_history_erasure_runs(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    ben = await add_member(baton, organization, "Ben")
    repository = SqlMemberIdentities()
    linked, earlier = identity(organization, ben, "ben"), identity(organization, ben, "ben-old")
    for row in (linked, earlier):
        await in_unit(settings(organization), lambda row=row: repository.add(row))
    unlinked = await in_unit(
        settings(organization), lambda: repository.unlink(organization.id, earlier.id, UnlinkReason.ADMIN)
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET status = 'erased', display_name = 'former member 1', erased_at = now(), "
            "pseudonym_no = 1, version = version + 1 WHERE org_id = $1 AND id = $2",
            organization.id,
            ben,
        )

    async def erase() -> tuple[Any, int]:
        erased = await repository.erase_for_member(organization.id, ben)
        async with unit_session() as session:  # the history erasure runs in the same unit, as the erasure's does
            rewritten = await session.scalar(text("SELECT baton.baton_erase_member_history(:m)"), {"m": ben})
        return erased, int(rewritten or 0)

    erased, rewritten = await in_unit(settings(organization), erase)
    rows = [
        await in_unit(settings(organization), lambda key=key: repository.get(organization.id, key)) for key, _ in erased
    ]

    assert erased == sorted([(linked.id, None), (earlier.id, None)])
    assert rewritten >= 1
    assert [(row.issuer, row.subject, row.pairwise_sub, row.unlinked_reason) for row in rows if row] == [
        (None, None, None, UnlinkReason.ERASED)
    ] * 2
    # D382: nothing recomputes the hash from an issuer and a subject once the member is erased.
    hashes = {row.subject_hash for row in rows if row}
    assert len(hashes) == 2
    assert hashes.isdisjoint({linked.subject_hash, earlier.subject_hash})
    assert unlinked is not None
    assert {row.id: row.unlinked_at for row in rows if row}[earlier.id] == unlinked.unlinked_at  # kept


async def test_a_sign_in_time_is_recorded_from_the_database_clock_without_a_new_version(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    repository = SqlMemberIdentities()
    anas = identity(organization, organization.member_id, "ana")
    await in_unit(settings(organization), lambda: repository.add(anas))
    before = await database_now(baton)

    await in_unit(settings(organization), lambda: repository.record_sign_in(organization.id, anas.id))
    found = await in_unit(settings(organization), lambda: repository.get(organization.id, anas.id))
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        versions = await connection.fetchval(
            "SELECT count(*) FROM baton.member_identities_history WHERE org_id = $1 AND id = $2",
            organization.id,
            anas.id,
        )

    assert found is not None
    assert found.last_sign_in_at is not None
    assert found.last_sign_in_at >= before
    assert versions == 0


async def test_a_deployment_identitys_memberships_are_read_before_any_organization_with_each_provider_on(
    baton: Any, sign_in: Any, organization: Any, other_organization: Any
) -> None:
    subject = f"subject-{secrets.token_hex(4)}"
    on = await add_provider(organization, status=ProviderStatus.ON, turned_on_at=T0)
    for org in (organization, other_organization):
        await in_unit(settings(org), lambda org=org: SqlMemberIdentities().add(identity(org, org.member_id, subject)))
    issuer = identity(organization, organization.member_id, subject).issuer or ""

    found = await in_unit(
        TransactionSettings.resolver("chooser"),
        lambda: SqlMemberIdentities().memberships_for_identity(issuer, subject),
        read_only=True,
    )

    expected = sorted(
        [
            IdentityMembership(organization.id, organization.member_id, organization.slug, "Test organization", on.id),
            IdentityMembership(
                other_organization.id, other_organization.member_id, other_organization.slug, "Test organization", None
            ),
        ],
        key=lambda one: (one.name, one.slug, str(one.org_id)),
    )
    assert list(found) == expected


# -- identity links -------------------------------------------------------------------------------------------------
async def test_a_link_is_open_once_per_member_and_provider_and_used_once_before_it_expires(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    on = await add_provider(organization)
    ben = await add_member(baton, organization, "Ben")
    reason = await add_reason(baton, organization)
    now = await database_now(baton)
    repository = SqlIdentityLinks()

    def link(member_id: uuid.UUID, expires_at: dt.datetime) -> IdentityLink:
        return IdentityLink(
            org_id=organization.id,
            id=uuid.uuid4(),
            member_id=member_id,
            provider_id=on.id,
            created_by_member_id=organization.member_id,
            reason_text_id=reason,
            expires_at=expires_at,
        )

    bens, anas = link(ben, now + dt.timedelta(days=7)), link(organization.member_id, now - dt.timedelta(minutes=1))
    linked = identity(organization, ben, "ben", provider_id=on.id)
    added = [await in_unit(settings(organization), lambda one=one: repository.add(one)) for one in (bens, anas)]
    second = await in_unit(settings(organization), lambda: repository.add(link(ben, now + dt.timedelta(days=1))))
    await in_unit(settings(organization), lambda: SqlMemberIdentities().add(linked))

    used = await in_unit(settings(organization), lambda: repository.use(organization.id, bens.id, linked.id))
    reused = await in_unit(settings(organization), lambda: repository.use(organization.id, bens.id, linked.id))
    late = await in_unit(settings(organization), lambda: repository.use(organization.id, anas.id, linked.id))
    expired = await in_unit(settings(organization), lambda: repository.expire_due(organization.id))
    revoked_used = await in_unit(settings(organization), lambda: repository.revoke(organization.id, bens.id))

    assert (added, second) == ([True, True], False)
    assert used is not None
    assert (used.state, used.identity_id, used.used_at is not None) == (LinkState.USED, linked.id, True)
    assert (reused, late) == (None, None)
    assert expired == [anas.id]
    assert revoked_used is False


async def test_a_link_records_only_an_identity_of_its_own_member_at_its_provider(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    on = await add_provider(organization)
    ben = await add_member(baton, organization, "Ben")
    reason = await add_reason(baton, organization)
    now = await database_now(baton)
    repository = SqlIdentityLinks()
    bens = IdentityLink(
        org_id=organization.id,
        id=uuid.uuid4(),
        member_id=ben,
        provider_id=on.id,
        created_by_member_id=organization.member_id,
        reason_text_id=reason,
        expires_at=now + dt.timedelta(days=7),
    )
    anas_identity = identity(organization, organization.member_id, "ana", provider_id=on.id)
    bens_deployment_identity = identity(organization, ben, "ben-old")
    await in_unit(settings(organization), lambda: repository.add(bens))
    for one in (anas_identity, bens_deployment_identity):
        await in_unit(settings(organization), lambda one=one: SqlMemberIdentities().add(one))

    anothers = await in_unit(settings(organization), lambda: repository.use(organization.id, bens.id, anas_identity.id))
    wrong_provider = await in_unit(
        settings(organization), lambda: repository.use(organization.id, bens.id, bens_deployment_identity.id)
    )
    still = await in_unit(settings(organization), lambda: repository.get(organization.id, bens.id))

    assert (anothers, wrong_provider) == (None, None)
    assert still is not None
    assert (still.state, still.identity_id) == (LinkState.OPEN, None)


async def test_links_are_listed_newest_first_in_pages_and_by_state(baton: Any, sign_in: Any, organization: Any) -> None:
    on = await add_provider(organization)
    reason = await add_reason(baton, organization)
    now = await database_now(baton)
    members = [await add_member(baton, organization, name) for name in ("Ben", "Cleo", "Dan")]
    repository = SqlIdentityLinks()
    links = [
        IdentityLink(
            org_id=organization.id,
            id=uuid.uuid4(),
            member_id=member_id,
            provider_id=on.id,
            created_by_member_id=organization.member_id,
            reason_text_id=reason,
            created_at=now - dt.timedelta(hours=hours),
            expires_at=now + dt.timedelta(days=1),
        )
        for hours, member_id in zip((3, 1, 2), members, strict=True)
    ]
    for one in links:
        await in_unit(settings(organization), lambda one=one: repository.add(one))
    await in_unit(settings(organization), lambda: repository.revoke(organization.id, links[2].id))

    first = await in_unit(settings(organization), lambda: repository.list(organization.id, PageRequest(limit=2)))
    rest = await in_unit(
        settings(organization),
        lambda: repository.list(organization.id, PageRequest.of(2, first.next_cursor)),
    )
    revoked = await in_unit(
        settings(organization), lambda: repository.list(organization.id, PageRequest(limit=5), state=LinkState.REVOKED)
    )

    assert [one.id for one in first.items] == [links[1].id, links[2].id]
    assert [one.id for one in rest.items] == [links[0].id]
    assert rest.next_cursor is None
    assert [one.id for one in revoked.items] == [links[2].id]


# -- the sign-in policy ---------------------------------------------------------------------------------------------
async def test_a_sign_in_policy_is_saved_by_its_own_version_with_its_break_glass_admins(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    ben, cleo = await add_member(baton, organization, "Ben"), await add_member(baton, organization, "Cleo")
    repository = SqlSignInPolicies()
    initial = await in_unit(settings(organization), lambda: repository.get(organization.id))
    required = SignInPolicy(True, 14, 2, T0, (ben, organization.member_id))
    await in_unit(settings(organization), lambda: repository.save(organization.id, required, based_on=1))
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        named_before = await connection.fetchval(
            "SELECT named_at FROM baton.break_glass_admins WHERE org_id = $1 AND member_id = $2", organization.id, ben
        )
    with pytest.raises(StaleVersion):
        await in_unit(settings(organization), lambda: repository.save(organization.id, required, based_on=1))
    swapped = SignInPolicy(True, 14, 3, T0, (ben, cleo))
    await in_unit(settings(organization), lambda: repository.save(organization.id, swapped, based_on=2))

    found = await in_unit(settings(organization), lambda: repository.get(organization.id))
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        named_after = await connection.fetchval(
            "SELECT named_at FROM baton.break_glass_admins WHERE org_id = $1 AND member_id = $2", organization.id, ben
        )
        org_version = await connection.fetchval(
            "SELECT version FROM baton.organizations WHERE id = $1", organization.id
        )

    assert initial == SignInPolicy(False, 7, 1, None, ())
    assert found is not None
    assert (found.required, found.suspend_after_days, found.version, found.required_since) == (True, 14, 3, T0)
    assert set(found.break_glass_admins) == {ben, cleo}
    assert named_after == named_before
    assert org_version == 1


# -- broker codes ---------------------------------------------------------------------------------------------------
def broker_code(org: Any, now: dt.datetime, *, seconds: int = 60) -> BrokerCode:
    return BrokerCode(
        code_hash=secrets.token_bytes(32),
        org_id=org.id,
        member_id=org.member_id,
        nonce=secrets.token_urlsafe(16),
        code_challenge=secrets.token_urlsafe(32)[:43],
        redirect_uri="https://claude.ai/api/mcp/auth_callback",
        auth_time=now - dt.timedelta(minutes=2),
        created_at=now,
        expires_at=now + dt.timedelta(seconds=seconds),
    )


async def test_a_broker_code_is_redeemed_once_before_the_organization_is_known_and_never_after_it_expires(
    baton: Any, sign_in: Any, organization: Any
) -> None:
    now = await database_now(baton)
    store = SqlBrokerCodes()
    live = broker_code(organization, now)
    stale = broker_code(organization, now - dt.timedelta(minutes=5))
    resolver = TransactionSettings.resolver("broker")
    for code in (live, stale):
        await in_unit(resolver, lambda code=code: store.put(code))

    redeemed = await in_unit(resolver, lambda: store.redeem(live.code_hash))
    again = await in_unit(resolver, lambda: store.redeem(live.code_hash))
    expired = await in_unit(resolver, lambda: store.redeem(stale.code_hash))

    assert redeemed == live
    assert (again, expired) == (None, None)


async def test_broker_codes_past_the_cap_are_unavailable(baton: Any, sign_in: Any, organization: Any) -> None:
    one_more = broker_code(organization, await database_now(baton))
    # Five codes at most per member (revision 0051): the deployment's 1,000 are spread over 200 others.
    members = [await add_member(baton, organization, f"Cap member {n}") for n in range(200)]
    async with baton.connect("baton_app") as connection:
        await connection.execute(
            "INSERT INTO baton.broker_codes (code_hash, org_id, member_id, nonce, code_challenge, redirect_uri, "
            "auth_time, expires_at) SELECT sha256(convert_to('cap' || g, 'UTF8')), $1, "
            "($2::uuid[])[1 + (g - 1) % 200], "
            "'cap-nonce-' || g, repeat('c', 43), 'https://claude.ai/api/mcp/auth_callback', now(), "
            "now() + interval '60 seconds' "
            "FROM generate_series(1, 1000 - (SELECT count(*) FROM baton.broker_codes c WHERE c.expires_at > now())) g",
            organization.id,
            members,
        )
    try:
        with pytest.raises(Unavailable):
            await in_unit(TransactionSettings.resolver("broker"), lambda: SqlBrokerCodes().put(one_more))
    finally:
        async with baton.connect("baton_app") as connection:
            await connection.execute("DELETE FROM baton.broker_codes WHERE nonce LIKE 'cap-nonce-%'")


# -- row-level security ---------------------------------------------------------------------------------------------
async def test_one_organizations_sign_in_rows_are_invisible_to_another(
    baton: Any, sign_in: Any, organization: Any, other_organization: Any
) -> None:
    added = await add_provider(organization)
    name = unique_domain(organization)
    claimed = domain(organization, name)
    anas = identity(organization, organization.member_id, "ana")
    await in_unit(settings(organization), lambda: SqlVerifiedDomains().add(claimed))
    await in_unit(settings(organization), lambda: SqlMemberIdentities().add(anas))

    async def look() -> tuple[Any, ...]:
        return (
            await SqlIdentityProviders().get(organization.id, added.id),
            await SqlIdentityProviders().current(organization.id),
            await SqlGroupMappings().list(organization.id, added.id),
            await SqlVerifiedDomains().get(organization.id, claimed.id),
            await SqlVerifiedDomains().joinable(organization.id),
            await SqlMemberIdentities().find(organization.id, None, anas.issuer or "", "ana"),
            await SqlMemberIdentities().of_member(organization.id, organization.member_id),
            await SqlIdentityLinks().list(organization.id, PageRequest(limit=5)),
            await SqlSignInPolicies().get(organization.id),
        )

    seen = await in_unit(settings(other_organization), look, read_only=True)
    own = await in_unit(settings(organization), look, read_only=True)

    assert [bool(found) if not hasattr(found, "items") else bool(found.items) for found in seen] == [False] * 9
    assert own[0] is not None
    assert own[3] is not None
    assert own[5] is not None
    assert own[8] is not None
