# ruff: noqa: F811 - the fixtures of test_sign_in_settings, imported by name
"""Group mappings and identity links through the services, on PostgreSQL 17 with row-level security (ADR 0049
decisions 3 and 6, D291, D296, R61.7, R61.9).

- replacing the mappings is versioned, keeps a group's mapping id while it stays, and journals the mappings before
  and after by the SHA-256 of the group value, never the value or its name;
- a link is created once per member (an open one is skipped), revoked once, and journaled each time;
- following a link records the provider identity on the link's member, marks the link used, journals both, and
  opens a console session through the provider; the link works once;
- an identity already linked to another member is refused (``identity_linked_elsewhere``) and the link stays open;
- the hourly job expires an open link past its 7 days.

The provider's network is the one boundary faked, as in ``test_sign_in_settings``.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

import pytest

from baton_server.identity.adapters.persistence.identity import (
    SqlConsoleSessions,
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
)
from baton_server.identity.application.group_mappings import GroupMappingService, MappingInput
from baton_server.identity.application.identity_links import IdentityLinkService, SkipReason
from baton_server.identity.application.org_sign_in import ProviderSignIn, SignInRefused
from baton_server.identity.application.ports import LinkState
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.identity.domain.providers import RefusalReason
from baton_server.identity.domain.teams import TeamRole
from baton_server.shared.kernel.errors import NotFound, StaleVersion, TransitionNotAllowed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.test_sign_in_settings import (  # noqa: F401 - the fixtures
    REASON,
    World,
    context,
    journaled,
    now,
    on_provider,
    unit,
    world,
)
from packages.server.tests.integration.test_sign_in_through_provider import (
    Notices,
    WorkSessions,
    claims_for,
    linked,
    signs,
    work_session,
)
from packages.server.tests.integration.units import in_unit


def links_of(world: World) -> IdentityLinkService:
    return IdentityLinkService(
        SqlIdentityLinks(),
        SqlIdentityProviders(),
        SqlMembers(),
        SqlMemberIdentities(),
        SqlOrganizations(),
        SqlLoginAttempts(),
        world.client,
        world.journal,
        PostgresDatabaseClock(),
        world.properties,
    )


def linking(world: World, notices: Notices, sessions: WorkSessions) -> ProviderSignIn:
    service = signs(world, notices, sessions)
    service._links = SqlIdentityLinks()  # the application's repository, which the shared helper leaves out
    return service


async def another_member(org: Any) -> uuid.UUID:
    member = Member(
        org.id,
        uuid.uuid4(),
        MemberKind.PERSON,
        MemberStatus.ACTIVE,
        OrgRole.MEMBER,
        "Ben Okafor",
        await now(org),
        email=f"ben-{uuid.uuid4().hex[:6]}@acme.test",
    )
    await in_unit(unit(org), lambda: SqlMembers().add(member))
    return member.id


async def test_mappings_are_replaced_by_version_and_journaled_without_their_values(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal, provider_id = await on_provider(baton, world, organization)
    service = GroupMappingService(
        SqlIdentityProviders(), SqlGroupMappings(), SqlTeams(), world.journal, PostgresDatabaseClock()
    )
    first = [
        MappingInput("research-oid", "Research", organization.team_id, TeamRole.MEMBER),
        MappingInput("leads-oid", None, organization.team_id, TeamRole.LEAD),
    ]

    put = await in_unit(
        unit(organization),
        lambda: service.put(principal, provider_id, based_on=1, items=first, reason=REASON),
    )
    kept = next(mapping.id for mapping, _ in put.items if mapping.group_value == "research-oid")
    again = await in_unit(
        unit(organization),
        lambda: service.put(principal, provider_id, based_on=put.version, items=first[:1], reason=REASON),
    )
    with pytest.raises(StaleVersion):
        await in_unit(
            unit(organization),
            lambda: service.put(principal, provider_id, based_on=put.version, items=first, reason=REASON),
        )

    assert [mapping.group_value for mapping, _ in put.items] == ["leads-oid", "research-oid"]
    assert (put.version, again.version) == (2, 3)
    assert [mapping.id for mapping, _ in again.items] == [kept]
    entries = await journaled(baton, organization)
    changed = [json.loads(payload) for kind, payload in entries if kind == "identity_provider.mappings_changed"]
    last = changed[-1]
    assert last["count"] == 1
    assert last["after"] == [
        {
            "mapping": str(kept),
            "group_sha256": hashlib.sha256(b"research-oid").hexdigest(),
            "team": str(organization.team_id),
            "role": "member",
        }
    ]
    every = json.dumps(changed)
    assert "research-oid" not in every
    assert "Research" not in every


async def test_a_link_is_made_once_per_member_and_revoked_once(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal, provider_id = await on_provider(baton, world, organization)
    service = links_of(world)
    ben = await another_member(organization)

    made = await in_unit(
        unit(organization),
        lambda: service.create(principal, members=[ben], all_unlinked=False, reason=REASON),
    )
    second = await in_unit(
        unit(organization),
        lambda: service.create(principal, members=[ben], all_unlinked=False, reason=REASON),
    )
    link_id = made.links[0].link.id
    revoked = await in_unit(unit(organization), lambda: service.revoke(principal, link_id))
    with pytest.raises(TransitionNotAllowed):
        await in_unit(unit(organization), lambda: service.revoke(principal, link_id))

    assert (made.links[0].link.member_id, made.links[0].link.provider_id) == (ben, provider_id)
    assert made.links[0].url.startswith("http://127.0.0.1:8080/link/lnk_")
    assert second.links == []
    assert second.skipped == [(ben, SkipReason.HAS_OPEN_LINK)]
    assert revoked.state is LinkState.REVOKED
    kinds = [kind for kind, _ in await journaled(baton, organization) if kind.startswith("identity_link.")]
    assert kinds == ["identity_link.created", "identity_link.revoked"]


async def _follow(
    baton: Any,
    world: World,
    org: Any,
    service: IdentityLinkService,
    principal: Any,
    link_id: uuid.UUID,
    *,
    replaces: uuid.UUID | None = None,
    sessions: WorkSessions | None = None,
    **claims: Any,
) -> Any:
    """Start the link as its member and bring the provider sign-in back to the link's callback."""
    prepared = await in_unit(unit(org), lambda: service.prepare_start(principal, link_id), read_only=True)
    started = await in_unit(unit(org), lambda: service.start(principal, prepared))
    attempt = await in_unit(
        TransactionSettings.resolver("sign-in"), lambda: SqlLoginAttempts().take(started.location.split("state=")[1])
    )
    assert attempt is not None
    notices, sessions = Notices(), sessions or WorkSessions()
    await work_session(baton, org, sessions)
    signing = linking(world, notices, sessions)
    issuer = f"https://login.{org.slug}.test"
    found = await claims_for(org, attempt, issuer, **claims)
    under_way = await in_unit(unit(org), lambda: signing.under_way(attempt), read_only=True)
    return await in_unit(unit(org), lambda: signing.complete_link(under_way, found, replaces=replaces))


async def test_following_a_link_records_the_identity_on_its_member_once(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    """AC-525's last part: the provider's sign-in through the link records the identity on the link's member, whose
    devices and work stay theirs."""
    principal, provider_id = await on_provider(baton, world, organization)
    service = links_of(world)
    made = await in_unit(
        unit(organization),
        lambda: service.create(principal, members=[organization.member_id], all_unlinked=False, reason=REASON),
    )
    link_id = made.links[0].link.id

    signed = await _follow(baton, world, organization, service, principal, link_id, sub="ana-at-acme")
    with pytest.raises(TransitionNotAllowed):
        await in_unit(unit(organization), lambda: service.prepare_start(principal, link_id), read_only=True)

    assert (signed.session.member_id, signed.session.provider_id) == (organization.member_id, provider_id)
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        identity = await connection.fetchrow(
            "SELECT id, member_id, subject, linked_via FROM baton.member_identities WHERE org_id = $1 AND "
            "provider_id = $2",
            organization.id,
            provider_id,
        )
        link = await connection.fetchrow(
            "SELECT state, identity_id FROM baton.identity_links WHERE org_id = $1 AND id = $2",
            organization.id,
            link_id,
        )
    assert (identity["member_id"], identity["subject"], identity["linked_via"]) == (
        organization.member_id,
        "ana-at-acme",
        "link",
    )
    assert (link["state"], link["identity_id"]) == ("used", identity["id"])
    assert signed.session.identity_id == identity["id"]
    kinds = [kind for kind, _ in await journaled(baton, organization)]
    assert kinds[-2:] == ["member.identity_linked", "identity_link.used"]


async def test_following_a_link_from_a_live_console_session_replaces_it_and_its_work_session(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    """D828, through a link's callback: the member's live console session ends, and so does the work session its
    sign-in opened, as replaced."""
    principal, _ = await on_provider(baton, world, organization)
    service = links_of(world)
    made = await in_unit(
        unit(organization),
        lambda: service.create(principal, members=[organization.member_id], all_unlinked=False, reason=REASON),
    )
    console_session = principal.console_session_id
    assert console_session is not None
    replaced = await in_unit(unit(organization), lambda: SqlConsoleSessions().get(organization.id, console_session))
    assert replaced is not None
    sessions = WorkSessions()

    await _follow(
        baton,
        world,
        organization,
        service,
        principal,
        made.links[0].link.id,
        replaces=replaced.id,
        sessions=sessions,
        sub="ana-at-acme",
    )

    ended = await in_unit(unit(organization), lambda: SqlConsoleSessions().get(organization.id, replaced.id))
    assert ended is not None
    assert ended.ended_at is not None
    assert sessions.ended == [(replaced.baton_session_id, True)]


async def test_an_identity_linked_to_another_member_is_refused_and_the_link_stays_open(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal, provider_id = await on_provider(baton, world, organization)
    ben = await another_member(organization)
    await linked(baton, organization, provider_id, ben, "ben-at-acme")
    service = links_of(world)
    made = await in_unit(
        unit(organization),
        lambda: service.create(principal, members=[organization.member_id], all_unlinked=False, reason=REASON),
    )
    link_id = made.links[0].link.id

    with pytest.raises(SignInRefused) as refused:
        await _follow(baton, world, organization, service, principal, link_id, sub="ben-at-acme")

    assert (refused.value.code, refused.value.reason, refused.value.member_id) == (
        "transition-not-allowed",
        RefusalReason.IDENTITY_LINKED_ELSEWHERE,
        organization.member_id,
    )
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        state = await connection.fetchval(
            "SELECT state FROM baton.identity_links WHERE org_id = $1 AND id = $2", organization.id, link_id
        )
    assert state == "open"


async def test_a_link_of_another_member_is_not_found_for_the_caller(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal, _ = await on_provider(baton, world, organization)
    ben = await another_member(organization)
    service = links_of(world)
    made = await in_unit(
        unit(organization), lambda: service.create(principal, members=[ben], all_unlinked=False, reason=REASON)
    )

    with pytest.raises(NotFound):
        await in_unit(unit(organization), lambda: service.mine(principal, made.links[0].link.id), read_only=True)


async def test_the_hourly_job_expires_an_open_link_past_its_end(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal, _ = await on_provider(baton, world, organization)
    ben = await another_member(organization)
    service = links_of(world)
    made = await in_unit(
        unit(organization), lambda: service.create(principal, members=[ben], all_unlinked=False, reason=REASON)
    )
    link_id = made.links[0].link.id
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.identity_links SET created_at = now() - interval '8 days', "
            "expires_at = now() - interval '1 day' WHERE org_id = $1 AND id = $2",
            organization.id,
            link_id,
        )

    expired = await in_unit(unit(organization), lambda: service.expire(organization.id))
    listed = await in_unit(
        unit(organization),
        lambda: service.list(principal, PageRequest(limit=10), state=LinkState.EXPIRED),
        read_only=True,
    )

    assert expired == 1
    assert [view.link.id for view in listed.items] == [link_id]
    kinds = [kind for kind, _ in await journaled(baton, organization) if kind.startswith("identity_link.")]
    assert kinds == ["identity_link.created", "identity_link.expired"]
