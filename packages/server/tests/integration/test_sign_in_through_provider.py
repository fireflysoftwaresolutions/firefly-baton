# ruff: noqa: F811 - the fixtures of test_sign_in_settings, imported by name
"""Sign-in through an organization's own provider, on PostgreSQL 17 with row-level security (ADR 0049 decisions 3 to
6, ADR 0051 decision 1, ADR 0052 decision 3).

- a new identity whose group is mapped joins, is linked by provider, issuer and subject, gets the mapped team, and
  opens a console session that names the provider and the identity;
- an identity whose verified email a member holds joins nobody: ``link-required``, and ``sign_in.refused`` names that
  member with the reason ``email_of_member`` and no email;
- an ID token for another application is refused as ``audience`` and names nobody;
- two sign-ins that each would take one of a team's two mapped leads out leave one lead: the second waits for the
  team's lock and counts one lead.

The provider's network is the one boundary faked, as in ``test_sign_in_settings``.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Sequence
from typing import Any

import pytest

from baton_protocol.problems import ProblemType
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
    SqlIdentityProviders,
    SqlMemberIdentities,
    SqlVerifiedDomains,
)
from baton_server.identity.application.org_sign_in import ProviderSignIn, SignInRefused
from baton_server.identity.application.ports import ProjectDirectory, StoredGroupMapping, TeamProject
from baton_server.identity.domain.console import LoginAttempt, LoginPurpose
from baton_server.identity.domain.providers import RefusalReason
from baton_server.identity.domain.teams import TeamRole
from baton_server.shared.kernel.facts import FactBus, FactPublisher
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.test_identity_token_replay import another_waits_on_a_lock
from packages.server.tests.integration.test_sign_in_settings import (  # noqa: F401 - the fixtures
    World,
    context,
    journaled,
    now,
    on_provider,
    unit,
    world,
)
from packages.server.tests.integration.units import in_unit


class Projects:
    async def team_projects(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[TeamProject]:
        return ()

    async def projects_of_members(self, org_id: uuid.UUID, member_ids: Any) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
        return {}


class Notices:
    def __init__(self) -> None:
        self.told: list[tuple[tuple[uuid.UUID, ...], str]] = []

    async def tell(self, org_id: uuid.UUID, member_ids: Any, *, summary: str, ref_type: str, ref_id: str) -> None:
        self.told.append((tuple(member_ids), summary))


class WorkSessions:
    """The execution session behind each console sign-in, created before the unit that needs it."""

    def __init__(self) -> None:
        self.ready: list[uuid.UUID] = []
        self.ended: list[tuple[uuid.UUID, bool]] = []
        """Each work session a sign-in ended, and whether a step-up replaced its sign-in."""

    async def start_console_session(self, org_id: uuid.UUID, member_id: uuid.UUID) -> uuid.UUID:
        return self.ready.pop(0)

    async def end_console_session(self, org_id: uuid.UUID, session_id: uuid.UUID, *, replaced: bool = False) -> None:
        self.ended.append((session_id, replaced))


def signs(
    world: World,
    notices: Notices,
    sessions: WorkSessions,
    *,
    projects: ProjectDirectory | None = None,
    facts: FactPublisher | None = None,
) -> ProviderSignIn:
    """The sign-in on the suite's database with the provider's network faked; ``projects`` and ``facts`` are the
    running server's when its listeners must hear what a sign-in changes, none of the teams' projects otherwise."""
    return ProviderSignIn(
        SqlIdentityProviders(),
        world.store,
        world.client,
        SqlOrganizations(),
        SqlMembers(),
        SqlMemberIdentities(),
        SqlInvitations(),
        SqlVerifiedDomains(),
        SqlGroupMappings(),
        SqlTeams(),
        SqlTeams(),
        projects if projects is not None else Projects(),
        SqlConsoleSessions(),
        SqlLoginAttempts(),
        sessions,
        notices,
        world.limiter,
        world.journal,
        facts if facts is not None else FactBus(),
        PostgresDatabaseClock(),
        world.properties,
    )


async def work_session(baton: Any, org: Any, sessions: WorkSessions) -> None:
    session_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id) "
            "VALUES ($1, $2, $3, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', $4)",
            org.id,
            session_id,
            org.agent_id,
            org.member_id,
        )
    sessions.ready.append(session_id)


async def claims_for(org: Any, attempt: LoginAttempt, issuer: str, **changes: Any) -> dict[str, Any]:
    at = int((await now(org)).timestamp())
    claims: dict[str, Any] = {
        "iss": issuer,
        "aud": "baton",
        "sub": "lea-at-acme",
        "exp": at + 300,
        "iat": at,
        "auth_time": at,
        "nonce": attempt.nonce,
        "email": "lea@acme.test",
        "email_verified": True,
        "name": "Lea Park",
        "groups": ["research"],
    }
    claims.update(changes)
    return claims


def attempt_for(org: Any, provider_id: uuid.UUID, at: Any) -> LoginAttempt:
    return LoginAttempt.start(
        return_to="/board", now=at, purpose=LoginPurpose.SIGN_IN, org_id=org.id, provider_id=provider_id
    )


async def map_group(org: Any, provider_id: uuid.UUID, group: str, team_id: uuid.UUID, role: TeamRole) -> None:
    mapping = StoredGroupMapping(uuid.uuid4(), provider_id, group, team_id, role)
    await in_unit(unit(org), lambda: SqlGroupMappings().replace(org.id, provider_id, [mapping], based_on=1))


async def sign_in(service: ProviderSignIn, org: Any, attempt: LoginAttempt, claims: dict[str, Any]) -> Any:
    under_way = await in_unit(unit(org), lambda: service.under_way(attempt), read_only=True)
    world_claims = claims
    return await in_unit(unit(org), lambda: service.complete(under_way, world_claims, replaces=None))


async def refused(service: ProviderSignIn, org: Any, attempt: LoginAttempt, claims: dict[str, Any]) -> SignInRefused:
    with pytest.raises(SignInRefused) as raised:
        await sign_in(service, org, attempt, claims)
    await in_unit(unit(org), lambda: service.record_refusal(attempt, raised.value, org.id))
    return raised.value


async def test_a_new_identity_with_a_mapped_group_joins_and_signs_in_through_the_provider(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    _, provider_id = await on_provider(baton, world, organization)
    await map_group(organization, provider_id, "research", organization.team_id, TeamRole.MEMBER)
    notices, sessions = Notices(), WorkSessions()
    await work_session(baton, organization, sessions)
    service = signs(world, notices, sessions)
    attempt = attempt_for(organization, provider_id, await now(organization))
    issuer = f"https://login.{organization.slug}.test"

    signed = await sign_in(service, organization, attempt, await claims_for(organization, attempt, issuer))

    assert (signed.session.provider_id, signed.joined.value if signed.joined else None) == (provider_id, "group")
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        identity = await connection.fetchrow(
            "SELECT id, member_id, provider_id, issuer, subject, linked_via, last_sign_in_at "
            "FROM baton.member_identities WHERE org_id = $1 AND provider_id = $2",
            organization.id,
            provider_id,
        )
        team = await connection.fetchrow(
            "SELECT role, source FROM baton.team_members WHERE org_id = $1 AND team_id = $2 AND member_id = $3",
            organization.id,
            organization.team_id,
            identity["member_id"],
        )
    assert (identity["issuer"], identity["subject"], identity["linked_via"]) == (issuer, "lea-at-acme", "group")
    assert identity["last_sign_in_at"] is not None
    assert signed.session.identity_id == identity["id"]
    assert (team["role"], team["source"]) == ("member", "mapping")
    kinds = [kind for kind, _ in await journaled(baton, organization)]
    assert kinds[-3:] == ["member.joined", "member.identity_linked", "team.member_added"]


async def test_a_step_up_through_the_provider_ends_the_replaced_console_session_and_its_work_session(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    """D828: a step-up sign-in from a live console session of the same member ends that console session and asks
    execution to end the work session its sign-in opened as replaced, before it opens the new ones."""
    principal, provider_id = await on_provider(baton, world, organization)
    await linked(baton, organization, provider_id, organization.member_id, "ana-at-acme")
    console_session = principal.console_session_id
    assert console_session is not None
    replaced = await in_unit(unit(organization), lambda: SqlConsoleSessions().get(organization.id, console_session))
    assert replaced is not None
    notices, sessions = Notices(), WorkSessions()
    await work_session(baton, organization, sessions)
    service = signs(world, notices, sessions)
    attempt = attempt_for(organization, provider_id, await now(organization))
    issuer = f"https://login.{organization.slug}.test"
    found = await claims_for(organization, attempt, issuer, sub="ana-at-acme")
    under_way = await in_unit(unit(organization), lambda: service.under_way(attempt), read_only=True)

    signed = await in_unit(unit(organization), lambda: service.complete(under_way, found, replaces=replaced.id))

    ended = await in_unit(unit(organization), lambda: SqlConsoleSessions().get(organization.id, replaced.id))
    assert ended is not None
    assert ended.ended_at is not None
    assert sessions.ended == [(replaced.baton_session_id, True)]
    assert signed.session.member_id == organization.member_id


async def test_an_identity_with_a_members_verified_email_joins_nobody_and_names_that_member(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    _, provider_id = await on_provider(baton, world, organization)
    await map_group(organization, provider_id, "research", organization.team_id, TeamRole.MEMBER)
    notices, sessions = Notices(), WorkSessions()
    service = signs(world, notices, sessions)
    attempt = attempt_for(organization, provider_id, await now(organization))
    issuer = f"https://login.{organization.slug}.test"
    claims = await claims_for(organization, attempt, issuer, email=f" ANA@{organization.slug.upper()}.test ")

    refusal = await refused(service, organization, attempt, claims)

    assert (refusal.code, refusal.reason, refusal.member_id) == (
        ProblemType.LINK_REQUIRED.value,
        RefusalReason.EMAIL_OF_MEMBER,
        organization.member_id,
    )
    entries = await journaled(baton, organization)
    (payload,) = [json.loads(body) for kind, body in entries if kind == "sign_in.refused"]
    assert payload == {
        "attempt": str(attempt.record_id),
        "purpose": "sign_in",
        "provider": str(provider_id),
        "reason": "email_of_member",
        "member": str(organization.member_id),
    }
    assert all("@" not in body for _, body in entries if body)
    assert [member_ids for member_ids, _ in notices.told] == [(organization.member_id,)]
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        members = await connection.fetchval("SELECT count(*) FROM baton.members WHERE org_id = $1", organization.id)
    assert members == 1, "nobody joined"


async def test_an_identity_that_nothing_lets_join_is_asked_for_an_invitation(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    """No member, open invitation, verified domain or mapped group lets it in: the console asks for an invitation."""
    _, provider_id = await on_provider(baton, world, organization)
    service = signs(world, Notices(), WorkSessions())
    attempt = attempt_for(organization, provider_id, await now(organization))
    issuer = f"https://login.{organization.slug}.test"
    claims = await claims_for(organization, attempt, issuer, sub="nora-sub", email=f"nora@{organization.slug}.test")

    refusal = await refused(service, organization, attempt, claims)

    assert (refusal.code, refusal.reason, refusal.member_id) == (
        ProblemType.INVITATION_REQUIRED.value,
        RefusalReason.NOT_A_MEMBER,
        None,
    )


async def test_an_id_token_for_another_application_is_refused_as_audience_and_names_nobody(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    _, provider_id = await on_provider(baton, world, organization)
    service = signs(world, Notices(), WorkSessions())
    attempt = attempt_for(organization, provider_id, await now(organization))
    issuer = f"https://login.{organization.slug}.test"

    refusal = await refused(service, organization, attempt, await claims_for(organization, attempt, issuer, aud="x"))

    assert (refusal.reason, refusal.member_id) == (RefusalReason.AUDIENCE, None)
    (payload,) = [json.loads(body) for kind, body in await journaled(baton, organization) if kind == "sign_in.refused"]
    assert (payload["reason"], payload["member"]) == ("audience", None)


async def test_two_sign_ins_that_each_would_take_out_one_of_two_leads_leave_one(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    """Ana and Ben lead Core through the mapping of ``leads``; both sign in without that group at once. The first
    takes Ana out; the second waits for Core's lock, counts one lead, and keeps Ben."""
    _, provider_id = await on_provider(baton, world, organization)
    await map_group(organization, provider_id, "leads", organization.team_id, TeamRole.LEAD)
    ben = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, display_name) VALUES ($1, $2, 'person', 'active', "
            "'Ben')",
            organization.id,
            ben,
        )
        await connection.execute(
            "DELETE FROM baton.team_members WHERE org_id = $1 AND team_id = $2", organization.id, organization.team_id
        )
    mapping_id = await baton_mapping_id(baton, organization, provider_id)
    for member_id, subject in ((organization.member_id, "ana-sub"), (ben, "ben-sub")):
        await lead_by_mapping(baton, organization, member_id, mapping_id)
        await linked(baton, organization, provider_id, member_id, subject)
    sessions = WorkSessions()
    for _ in range(2):
        await work_session(baton, organization, sessions)
    service = signs(world, Notices(), sessions)
    issuer = f"https://login.{organization.slug}.test"
    at = await now(organization)
    first, second = attempt_for(organization, provider_id, at), attempt_for(organization, provider_id, at)
    first_claims = await claims_for(organization, first, issuer, sub="ana-sub", email="ana2@x.test", groups=[])
    second_claims = await claims_for(organization, second, issuer, sub="ben-sub", email="ben@x.test", groups=[])
    first_done = asyncio.Event()

    async def first_sign_in() -> Any:
        under_way = await in_unit(unit(organization), lambda: service.under_way(first), read_only=True)

        async def work() -> Any:
            signed = await service.complete(under_way, first_claims, replaces=None)
            first_done.set()
            await another_waits_on_a_lock(baton)
            return signed

        return await in_unit(unit(organization), work, retried=False)

    async def second_sign_in() -> Any:
        await first_done.wait()
        return await sign_in(service, organization, second, second_claims)

    results = await asyncio.gather(first_sign_in(), second_sign_in(), return_exceptions=True)

    assert not any(isinstance(result, BaseException) for result in results), results
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        leads = await connection.fetch(
            "SELECT member_id FROM baton.team_members WHERE org_id = $1 AND team_id = $2 AND role = 'lead'",
            organization.id,
            organization.team_id,
        )
    assert [row["member_id"] for row in leads] == [ben]
    kinds = [kind for kind, _ in await journaled(baton, organization)]
    assert kinds.count("team.member_removed") == 1
    assert kinds.count("team.mapping_kept_lead") == 1


async def baton_mapping_id(baton: Any, org: Any, provider_id: uuid.UUID) -> uuid.UUID:
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        return await connection.fetchval(
            "SELECT id FROM baton.identity_group_mappings WHERE org_id = $1 AND provider_id = $2", org.id, provider_id
        )


async def lead_by_mapping(baton: Any, org: Any, member_id: uuid.UUID, mapping_id: uuid.UUID) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.team_members (org_id, team_id, member_id, role, source, mapping_id) "
            "VALUES ($1, $2, $3, 'lead', 'mapping', $4)",
            org.id,
            org.team_id,
            member_id,
            mapping_id,
        )


async def linked(baton: Any, org: Any, provider_id: uuid.UUID, member_id: uuid.UUID, subject: str) -> None:
    from baton_server.identity.application.ports import LinkedVia, MemberIdentity
    from baton_server.identity.domain.providers import identity_key

    issuer = f"https://login.{org.slug}.test"
    identity = MemberIdentity(
        org_id=org.id,
        id=uuid.uuid4(),
        member_id=member_id,
        provider_id=provider_id,
        issuer=issuer,
        subject=subject,
        subject_hash=identity_key(issuer, subject),
        linked_via=LinkedVia.LINK,
    )
    await in_unit(unit(org), lambda: SqlMemberIdentities().add(identity))
