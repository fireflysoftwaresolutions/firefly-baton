"""The admins' ask to merge an import's placeholder (D511) through the whole server on PostgreSQL 17: an import makes a
placeholder and every active admin has one open Inbox item about it; an admin who joins later, by an invitation or a
sign-in, is asked too; erasing the placeholder ends the ask, and an erased admin keeps no item (each deactivated first,
as an erasure needs); once it is merged, a replay of its import entry asks nobody again.

The ask reads identity's journal entries in the unit that wrote them, so the items commit with their cause.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.application.erasure import MemberErasure
from baton_server.identity.application.imports import ImportIdentities
from baton_server.identity.application.people import MemberService
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import ChainRef, DomainEvent
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Member, Running, add_member

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue = served.issue


def console_admin(org: Organization, *, step_up_until: dt.datetime | None = None) -> Principal:
    """The organization's admin signed in to the console; ``step_up_until`` for a privileged change."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        org_role=OrgRole.ADMIN,
        console_session_id=uuid.uuid4(),
        step_up_until=step_up_until,
    )


class Asks:
    """The organization's placeholders and admins, and the open items about each placeholder."""

    def __init__(self, application: Running, org: Organization, baton: Any) -> None:
        self.application, self.org, self.baton = application, org, baton

    async def unit(self, work: Callable[[], Any]) -> Any:
        return await self.application.in_unit(self.org.id, self.org.member_id, work)

    async def placeholder(self, identity: str) -> uuid.UUID:
        """A placeholder an import resolves for an identity nobody has yet (``member.joined`` via import)."""
        imports = self.application.bean(ImportIdentities)
        resolved = await self.unit(lambda: imports.resolve(console_admin(self.org), [identity], {}))
        return resolved[identity].member_id

    async def admin(self, name: str) -> Member:
        added = await add_member(self.baton, self.org, name)
        async with self.baton.transaction("baton_app", self.org.id) as connection:
            await connection.execute(
                "UPDATE members SET org_role = 'admin' WHERE org_id = $1 AND id = $2", self.org.id, added.member_id
            )
        return added

    async def joined(self, member_id: uuid.UUID, via: str) -> None:
        """The entry identity records when a person joins by an invitation or a sign-in (console_login, org_sign_in),
        or when an import makes a placeholder (``via`` import)."""
        journal = self.application.bean(Journal)
        joined = DomainEvent("member.joined", "member", member_id, {"via": via})
        await self.unit(
            lambda: journal.record(
                self.org.id, ChainRef.organization(self.org.id), [joined], Attribution.system(self.org.id)
            )
        )

    async def as_admin(self, change: Callable[[MemberService, Principal], Awaitable[Any]]) -> None:
        """A change to a member by the admin, signed in to the console a moment ago (a privileged change)."""
        members, clock = self.application.bean(MemberService), self.application.bean(DatabaseClock)

        async def changed() -> None:
            admin = console_admin(self.org, step_up_until=await clock.now() + dt.timedelta(minutes=15))
            await change(members, admin)

        await self.unit(changed)

    async def merge(self, placeholder: uuid.UUID, into: uuid.UUID) -> None:
        """The admin merges the placeholder into a person (``mergeMember``)."""
        reason = "The same person, on a new laptop."
        await self.as_admin(lambda members, admin: members.merge(admin, placeholder, into_id=into, reason=reason))

    async def deactivate(self, member_id: uuid.UUID) -> None:
        """The admin deactivates the member, as an erasure needs first (R9.10); their work goes to the admin."""
        successor, reason = self.org.member_id, "Leaves the study."
        await self.as_admin(
            lambda members, admin: members.deactivate(admin, member_id, successor_id=successor, reason=reason)
        )

    async def erase(self, member_id: uuid.UUID) -> None:
        erasure = self.application.bean(MemberErasure)
        await self.unit(lambda: erasure.erase(self.org.id, member_id))

    async def asked(self, placeholder: uuid.UUID) -> set[uuid.UUID]:
        """Who has an open item about the placeholder."""
        async with self.baton.transaction("baton_app", self.org.id, journaled=False) as connection:
            rows = await connection.fetch(
                "SELECT member_id FROM inbox_items WHERE org_id = $1 AND ref_type = 'placeholder' AND ref_id = $2 "
                "AND done_at IS NULL",
                self.org.id,
                f"placeholder:{encode('mbr', placeholder)}",
            )
        return {row["member_id"] for row in rows}


async def test_an_admin_who_joins_by_an_invitation_or_a_sign_in_is_asked_about_the_waiting_placeholder(
    application: Running, organization: Organization, baton: Any
) -> None:
    asks = Asks(application, organization, baton)
    waiting = await asks.placeholder("lea@old-laptop")
    before = await asks.asked(waiting)
    invited, signed_in = await asks.admin("Ines"), await asks.admin("Omar")

    await asks.joined(invited.member_id, "invitation")
    await asks.joined(signed_in.member_id, "sign_in")

    assert organization.member_id in before
    assert await asks.asked(waiting) == before | {invited.member_id, signed_in.member_id}


async def test_erasing_a_placeholder_ends_its_ask_and_an_erased_admin_keeps_no_item(
    application: Running, organization: Organization, baton: Any
) -> None:
    asks = Asks(application, organization, baton)
    first, second = await asks.placeholder("raj@old-desktop"), await asks.placeholder("cara@old-tablet")
    leaving = await asks.admin("Nora")
    await asks.joined(leaving.member_id, "invitation")
    assert leaving.member_id in await asks.asked(second)

    for member_id in (first, leaving.member_id):
        await asks.deactivate(member_id)
        await asks.erase(member_id)

    assert await asks.asked(first) == set()
    remaining = await asks.asked(second)
    assert organization.member_id in remaining
    assert leaving.member_id not in remaining


async def test_a_replayed_import_entry_of_a_merged_placeholder_asks_nobody_again(
    application: Running, organization: Organization, baton: Any
) -> None:
    asks = Asks(application, organization, baton)
    merged = await asks.placeholder("tom@old-laptop")
    tom = await add_member(baton, organization, "Tom")
    assert organization.member_id in await asks.asked(merged)

    await asks.merge(merged, tom.member_id)
    after_the_merge = await asks.asked(merged)
    await asks.joined(merged, "import")

    assert after_the_merge == set()
    assert await asks.asked(merged) == set()
