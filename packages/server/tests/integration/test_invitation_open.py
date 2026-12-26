"""Invitations of one email on PostgreSQL 17 with row-level security (D437): ``invitations_open_uq`` keys every
unaccepted invitation of an email, expired or not.

- of two admins who invite the same email at once, the second answers ``invitation-open`` naming the first, which
  the unique index decided (the second's read found nothing while the first had not committed);
- an expired, unaccepted invitation of the email is deleted in the unit that stores its replacement, journaled
  ``member.invitation_replaced`` before ``member.invited``, so the index never refuses the replacement;
- of two admins who replace the same expired invitation at once, the second's delete waits for the first's and
  finds the row gone: one ``member.invitation_replaced``, and the second answers ``invitation-open`` naming the first;
- a replacement that races another admin's withdrawal of the expired invitation deletes nothing and journals only its
  own ``member.invited``: the old invitation ends once, withdrawn.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.ids import encode
from baton_server.identity.adapters.persistence.identity import SqlInvitations, SqlMembers, SqlOrganizations, SqlTeams
from baton_server.identity.application.people import InvitationService
from baton_server.identity.domain.teams import Invitation
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import DeviceLabel, TrustLevel
from baton_server.shared.kernel.errors import Conflict
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of

BEANS = (SqlInvitations, SqlMembers, SqlOrganizations, SqlTeams, JournalRepository, ChainRepository, TextRepository)


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *BEANS, pool_size=6) as started:
        yield started


def service() -> InvitationService:
    clock = PostgresDatabaseClock()
    texts = TextRepository()
    journal = Journal(JournalRepository(), clock, reader=ChainRepository(), texts=texts, text_writer=texts)
    return InvitationService(SqlInvitations(), SqlTeams(), journal, clock, SqlMembers(), SqlOrganizations())


def admin(org: Any) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.WORK, Scope.ADMIN}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        device_label=DeviceLabel.WEB_CONSOLE,
        console_session_id=uuid.uuid4(),
        org_role=OrgRole.ADMIN,
    )


async def unit(org: Any, work: Any) -> Any:
    return await in_unit(TransactionSettings(org.id, org.member_id, "invitations"), work)


async def invite(org: Any, email: str) -> Invitation:
    return await service().create(admin(org), email=email, org_role=OrgRole.MEMBER, team_id=None, team_role=None)


async def stored(baton: Any, org: Any) -> list[tuple[uuid.UUID, str]]:
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT id, email FROM baton.invitations WHERE org_id = $1 AND accepted_at IS NULL ORDER BY created_at, id",
            org.id,
        )
    return [(row["id"], row["email"]) for row in rows]


async def entries(baton: Any, org: Any) -> list[tuple[str, str, dict[str, Any]]]:
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT type, subject_id, payload::text AS payload FROM baton.journal_entries "
            "WHERE org_id = $1 AND type LIKE 'member.%' ORDER BY recorded_at, seq",
            org.id,
        )
    return [(row["type"], str(row["subject_id"]), json.loads(row["payload"])) for row in rows]


async def blocked_on_a_lock(baton: Any) -> None:
    """Return once some transaction of this database waits for a lock (the index entry's holder), each poll one
    round trip."""
    async with baton.connect() as observer:
        for _ in range(5000):
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
            ):
                return
    raise AssertionError("no transaction ever waited for the first invitation")


async def test_the_second_of_two_racing_invitations_answers_invitation_open_naming_the_first(
    baton: Any, context: Any, organization: Any
) -> None:
    email = f"lea@{organization.slug}.test"
    inserted = asyncio.Event()
    release = asyncio.Event()

    async def first() -> Invitation:
        made = await invite(organization, email)
        inserted.set()
        await release.wait()
        return made

    async def second() -> BaseException:
        await inserted.wait()
        attempt = asyncio.ensure_future(unit(organization, lambda: invite(organization, email.upper())))
        await blocked_on_a_lock(baton)  # its read found no invitation; its insert waits on the first's index entry
        release.set()
        with pytest.raises(Conflict) as refused:
            await attempt
        return refused.value

    winner, refusal = await asyncio.gather(unit(organization, first), second())

    assert isinstance(refusal, Conflict)
    assert (refusal.code, refusal.extensions) == ("invitation-open", {"invitation": encode("inv", winner.id)})
    assert await stored(baton, organization) == [(winner.id, email)]
    assert [kind for kind, _, _ in await entries(baton, organization)] == ["member.invited"]


async def test_an_expired_invitation_is_replaced_in_the_unit_that_stores_the_new_one(
    baton: Any, context: Any, organization: Any
) -> None:
    email = f"raj@{organization.slug}.test"
    old = await unit(organization, lambda: invite(organization, email))
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        await connection.execute(
            "UPDATE baton.invitations SET created_at = now() - interval '15 days', "
            "expires_at = now() - interval '1 day' WHERE org_id = $1 AND id = $2",
            organization.id,
            old.id,
        )

    new = await unit(organization, lambda: invite(organization, f" Raj@{organization.slug.upper()}.test"))

    assert await stored(baton, organization) == [(new.id, f"Raj@{organization.slug.upper()}.test")]
    assert (await entries(baton, organization))[-2:] == [
        ("member.invitation_replaced", str(old.id), {"replaced_by": str(new.id)}),
        ("member.invited", str(new.id), {"org_role": "member"}),
    ]
    with pytest.raises(Conflict) as refused:
        await unit(organization, lambda: invite(organization, email))
    assert refused.value.extensions == {"invitation": encode("inv", new.id)}
    assert all(organization.slug not in json.dumps(payload) for _, _, payload in await entries(baton, organization)), (
        "no entry names the email"
    )


async def expired_invitation(baton: Any, org: Any, email: str) -> Invitation:
    old = await unit(org, lambda: invite(org, email))
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        await connection.execute(
            "UPDATE baton.invitations SET created_at = now() - interval '15 days', "
            "expires_at = now() - interval '1 day' WHERE org_id = $1 AND id = $2",
            org.id,
            old.id,
        )
    return old


async def held_until_the_second_waits(baton: Any, org: Any, first: Any, second: Any) -> tuple[Any, Any]:
    """``first`` runs in a unit that stays open until ``second``, started once ``first`` has done its work, waits for a
    lock ``first`` holds; then ``first`` commits. Returns ``first``'s result and ``second``'s result or error."""
    done, release = asyncio.Event(), asyncio.Event()

    async def held() -> Any:
        result = await first()
        done.set()
        await release.wait()
        return result

    async def waiting() -> Any:
        await done.wait()
        attempt = asyncio.ensure_future(unit(org, second))
        await blocked_on_a_lock(baton)
        release.set()
        try:
            return await attempt
        except Conflict as refused:
            return refused

    return await asyncio.gather(unit(org, held), waiting())


async def test_the_second_of_two_racing_replacements_answers_invitation_open_naming_the_first(
    baton: Any, context: Any, organization: Any
) -> None:
    email = f"mia@{organization.slug}.test"
    old = await expired_invitation(baton, organization, email)

    winner, refusal = await held_until_the_second_waits(
        baton, organization, lambda: invite(organization, email), lambda: invite(organization, email)
    )

    assert isinstance(refusal, Conflict)
    assert (refusal.code, refusal.extensions) == ("invitation-open", {"invitation": encode("inv", winner.id)})
    assert await stored(baton, organization) == [(winner.id, email)]
    assert [(kind, subject) for kind, subject, _ in await entries(baton, organization)] == [
        ("member.invited", str(old.id)),
        ("member.invitation_replaced", str(old.id)),
        ("member.invited", str(winner.id)),
    ]


async def test_a_replacement_that_races_a_withdrawal_journals_only_its_own_invitation(
    baton: Any, context: Any, organization: Any
) -> None:
    email = f"noa@{organization.slug}.test"
    old = await expired_invitation(baton, organization, email)

    _, new = await held_until_the_second_waits(
        baton,
        organization,
        lambda: service().delete(admin(organization), old.id),
        lambda: invite(organization, email),
    )

    assert isinstance(new, Invitation)
    assert await stored(baton, organization) == [(new.id, email)]
    assert [(kind, subject) for kind, subject, _ in await entries(baton, organization)] == [
        ("member.invited", str(old.id)),
        ("member.invitation_withdrawn", str(old.id)),
        ("member.invited", str(new.id)),
    ]


async def test_an_open_invitation_is_found_before_an_expired_one(baton: Any, context: Any, organization: Any) -> None:
    """Two unaccepted invitations whose addresses differ in normalization only (NFD and NFC): the index keys them
    apart, the email key matches both, and the open one is the one named."""
    decomposed, composed = f"e\u0301mile@{organization.slug}.test", f"\u00e9mile@{organization.slug}.test"
    expired = await unit(organization, lambda: invite(organization, decomposed))
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        await connection.execute(
            "UPDATE baton.invitations SET expires_at = now() - interval '1 day' WHERE org_id = $1 AND id = $2",
            organization.id,
            expired.id,
        )
        open_id = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.invitations (org_id, id, email, org_role, invited_by, expires_at) "
            "VALUES ($1, $2, $3, 'member', $4, now() + interval '14 days')",
            organization.id,
            open_id,
            composed,
            organization.member_id,
        )

    found = await in_unit(
        TransactionSettings(organization.id, organization.member_id, "invitations"),
        lambda: SqlInvitations().unaccepted_for(organization.id, composed.upper()),
        read_only=True,
    )

    assert found is not None
    assert found.id == open_id
