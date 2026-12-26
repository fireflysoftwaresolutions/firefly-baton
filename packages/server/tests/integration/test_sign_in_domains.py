"""An organization's verified domains through the service, on PostgreSQL 17 with row-level security (ADR 0049 decision
14, R61.5, EC-132, D361).

- a domain is claimed in its kept form from a fresh console session, never a public suffix, and journaled;
- ``verifyDomain`` verifies it when the TXT record is there, answers ``domain-unverified`` when it is not, and
  ``domain-taken`` when another organization of the deployment verified the domain, naming none;
- the daily check marks a verified domain failing the first day its record is gone and lapses it after 7 days,
  telling the admins each time; a removed domain is no longer listed.

The DNS is the one boundary faked (``Dns``); the repositories, the journal and the public suffix list are real.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Collection
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.identity.adapters.dns.names import VendoredDomainNames
from baton_server.identity.adapters.persistence.identity import SqlConsoleSessions, SqlMembers, SqlOrganizations
from baton_server.identity.adapters.persistence.sign_in import SqlVerifiedDomains
from baton_server.identity.application.domains import DomainChecks, VerifiedDomainService
from baton_server.identity.application.ports import DomainStatus
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.errors import Conflict, Forbidden, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.test_sign_in_settings import (
    REASON,
    AllowEvery,
    admin,
    console_admin,
    journaled,
    now,
    unit,
)
from packages.server.tests.integration.units import in_unit, slice_of


class Dns:
    """The TXT records published, by name; a name in ``silent`` gets no answer from any resolver."""

    def __init__(self) -> None:
        self.records: dict[str, tuple[str, ...]] = {}
        self.silent: set[str] = set()

    async def txt(self, name: str) -> tuple[str, ...] | None:
        return None if name in self.silent else self.records.get(name, ())


class Told:
    def __init__(self) -> None:
        self.notices: list[tuple[frozenset[uuid.UUID], str, str]] = []

    async def tell(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, summary: str, ref_type: str, ref_id: str
    ) -> None:
        self.notices.append((frozenset(member_ids), summary, ref_id))


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    beans = (
        SqlVerifiedDomains,
        SqlMembers,
        SqlOrganizations,
        SqlConsoleSessions,
        JournalRepository,
        ChainRepository,
        TextRepository,
    )
    async with slice_of(baton, *beans, pool_size=4) as started:
        yield started


class World:
    def __init__(self) -> None:
        texts = TextRepository()
        journal = Journal(
            JournalRepository(), PostgresDatabaseClock(), reader=ChainRepository(), texts=texts, text_writer=texts
        )
        self.dns = Dns()
        self.told = Told()
        self.names = VendoredDomainNames()
        self.domains = VerifiedDomainService(
            SqlVerifiedDomains(), self.names, SqlMembers(), self.told, AllowEvery(), journal, PostgresDatabaseClock()
        )
        self.checks = DomainChecks(SqlOrganizations(), self.domains, self.names, self.dns)

    def publish(self, view: Any) -> None:
        self.dns.records[view.record_name] = (view.record_value,)

    async def add(self, org: Any, principal: Any, domain: str, *, join: bool = False) -> Any:
        return await in_unit(unit(org), lambda: self.domains.add(principal, domain=domain, join=join, reason=REASON))

    async def verify(self, org: Any, principal: Any, domain_id: uuid.UUID) -> Any:
        check = await in_unit(unit(org), lambda: self.domains.prepare_verify(principal, domain_id), read_only=True)
        records = await self.dns.txt(check.name)
        return await in_unit(unit(org), lambda: self.domains.verify(principal, domain_id, records))


@pytest.fixture
def world() -> World:
    return World()


def name_of(org: Any) -> str:
    """A domain of this test's own: the deployment's database is shared by the module's tests."""
    return f"{org.slug}.example"


async def test_a_domain_is_claimed_pending_in_its_kept_form_with_a_fresh_challenge(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal = await console_admin(baton, organization)

    view = await world.add(organization, principal, name_of(organization).upper(), join=True)

    assert (view.domain.domain, view.domain.status, view.domain.join) == (
        name_of(organization),
        DomainStatus.PENDING,
        True,
    )
    assert view.record_name == f"_baton-challenge.{name_of(organization)}"
    assert view.record_value == f"baton-domain-verification={view.domain.challenge}"
    entries = await journaled(baton, organization)
    assert [(kind, json.loads(payload)) for kind, payload in entries if kind.startswith("domain.")] == [
        ("domain.added", {"domain": name_of(organization), "join": True})
    ]


async def test_a_public_suffix_and_an_admin_token_are_refused(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal = await console_admin(baton, organization)
    token = admin(organization, signed_in=await now(organization), console=None)

    with pytest.raises(ValidationFailed) as suffix:
        await world.add(organization, principal, "github.io")
    with pytest.raises(Forbidden):
        await world.add(organization, token, name_of(organization))

    assert suffix.value.extensions["errors"] == [{"pointer": "/domain", "message": "a public suffix"}]


async def test_verify_finds_the_record_or_answers_domain_unverified(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal = await console_admin(baton, organization)
    view = await world.add(organization, principal, name_of(organization))

    with pytest.raises(ValidationFailed) as missing:
        await world.verify(organization, principal, view.domain.id)
    world.publish(view)
    verified = await world.verify(organization, principal, view.domain.id)

    assert missing.value.code == "domain-unverified"
    assert (verified.domain.status, verified.domain.verified_at is not None) == (DomainStatus.VERIFIED, True)
    kinds = [kind for kind, _ in await journaled(baton, organization) if kind.startswith("domain.")]
    assert kinds == ["domain.added", "domain.verified"]


async def test_a_domain_another_organization_verified_is_taken_without_naming_it(
    baton: Any, context: Any, world: World, organization: Any, other_organization: Any
) -> None:
    first = await console_admin(baton, organization)
    second = await console_admin(baton, other_organization)
    ours = await world.add(organization, first, name_of(organization))
    world.publish(ours)
    await world.verify(organization, first, ours.domain.id)

    theirs = await world.add(other_organization, second, name_of(organization))
    world.publish(theirs)
    with pytest.raises(Conflict) as taken:
        await world.verify(other_organization, second, theirs.domain.id)

    assert theirs.domain.status is DomainStatus.PENDING
    assert taken.value.code == "domain-taken"
    assert str(organization.id) not in str(taken.value.extensions)


async def test_join_changes_and_a_removed_domain_is_no_longer_listed(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal = await console_admin(baton, organization)
    view = await world.add(organization, principal, name_of(organization))

    changed = await in_unit(
        unit(organization),
        lambda: world.domains.update(principal, view.domain.id, based_on=view.domain.version, join=True, reason=REASON),
    )
    await in_unit(unit(organization), lambda: world.domains.remove(principal, view.domain.id, reason=REASON))
    listed = await in_unit(
        unit(organization), lambda: world.domains.list(principal, PageRequest(limit=50)), read_only=True
    )

    assert changed.domain.join is True
    assert listed.items == []
    kinds = [kind for kind, _ in await journaled(baton, organization) if kind.startswith("domain.")]
    assert kinds == ["domain.added", "domain.changed", "domain.removed"]


async def _age(baton: Any, org: Any, domain_id: uuid.UUID, *, failing_days: int | None = None) -> None:
    """Make the domain due for the daily check (and failing for ``failing_days``)."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.verified_domains SET last_checked_at = now() - interval '25 hours' "
            "WHERE org_id = $1 AND id = $2",
            org.id,
            domain_id,
        )
        if failing_days is not None:
            await connection.execute(
                "UPDATE baton.verified_domains SET failing_since = now() - make_interval(days => $3) "
                "WHERE org_id = $1 AND id = $2",
                org.id,
                domain_id,
                failing_days,
            )


async def test_the_daily_check_fails_a_domain_whose_record_is_gone_then_lapses_it_after_7_days(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal = await console_admin(baton, organization)
    view = await world.add(organization, principal, name_of(organization))
    world.publish(view)
    await world.verify(organization, principal, view.domain.id)
    world.dns.records.clear()

    await _age(baton, organization, view.domain.id)
    first = await world.checks.check(organization.id)
    again = await world.checks.check(organization.id)
    await _age(baton, organization, view.domain.id, failing_days=7)
    lapsed = await world.checks.check(organization.id)

    stored = await in_unit(
        unit(organization), lambda: SqlVerifiedDomains().get(organization.id, view.domain.id), read_only=True
    )
    assert (first, again, lapsed) == (1, 0, 1)
    assert stored is not None
    assert stored.status is DomainStatus.LAPSED
    kinds = [kind for kind, _ in await journaled(baton, organization) if kind.startswith("domain.")]
    assert kinds == ["domain.added", "domain.verified", "domain.failing", "domain.lapsed"]
    assert [(members, name_of(organization) in summary) for members, summary, _ in world.told.notices] == [
        (frozenset({organization.member_id}), True),
        (frozenset({organization.member_id}), True),
    ]


async def test_the_daily_check_changes_nothing_when_no_resolver_answers(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal = await console_admin(baton, organization)
    view = await world.add(organization, principal, name_of(organization))
    world.publish(view)
    await world.verify(organization, principal, view.domain.id)
    world.dns.silent.add(view.record_name)

    await _age(baton, organization, view.domain.id)
    written = await world.checks.check(organization.id)

    stored = await in_unit(
        unit(organization), lambda: SqlVerifiedDomains().get(organization.id, view.domain.id), read_only=True
    )
    assert written == 0
    assert stored is not None
    assert stored.status is DomainStatus.VERIFIED
    assert world.told.notices == []
