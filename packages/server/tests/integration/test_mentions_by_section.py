"""A text's mentions follow the text that holds them (R37.4, D708), on the whole server and PostgreSQL 17.

A project's note and an item's description are written a section at a time, and both keep their mentions under the
whole note or the whole item: the member's data export reads them there, with every section's text. So a save of
one section must leave the mentions of the others as they are, and tell only the people that section names; and a
change that takes a mention out of the text takes it out of the stored mentions too.

Lea, the organization's admin, writes a project's note and feature items that mention Ana Ruiz (``@ana-ruiz``),
then saves other sections, which mention nobody or Ben Okafor (``@ben-okafor``).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from baton_server.portfolio.application.services import PortfolioService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from baton_server.work.application.services import ItemUpdate, NewItem, WorkService
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member

pytestmark = pytest.mark.asyncio(loop_scope="module")

# The MCP suite's running server and its fixtures: the whole server on this suite's PostgreSQL 17.
port, application, organization = served.port, served.application, served.organization

REASON = "The team keeps the project's state here"


def lea(org: Organization) -> Principal:
    """The organization's first member, an admin, signed in to the console."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        org_role=OrgRole.ADMIN,
        console_session_id=uuid.uuid4(),
    )


async def mentioned(database: Any, org: Organization, source_type: str, source_id: uuid.UUID) -> set[uuid.UUID]:
    """The members the stored mentions of one source name."""
    async with database.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT member_id FROM mentions WHERE org_id = $1 AND source_type = $2 AND source_id = $3",
            org.id,
            source_type,
            source_id,
        )
    return {row["member_id"] for row in rows}


async def notices(database: Any, org: Organization, member_id: uuid.UUID) -> list[str]:
    """The mention notices in a member's inbox, by what they point at."""
    async with database.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT ref_type, ref_id FROM inbox_items WHERE org_id = $1 AND member_id = $2 AND kind = 'mention' "
            "ORDER BY ref_id",
            org.id,
            member_id,
        )
    return [f"{row['ref_type']}:{row['ref_id']}" for row in rows]


async def project_key(database: Any, org: Organization) -> str:
    async with database.transaction("baton_app", org.id) as connection:
        return str(
            await connection.fetchval("SELECT key FROM projects WHERE org_id = $1 AND id = $2", org.id, org.project_id)
        )


async def test_saving_one_note_section_keeps_the_mentions_of_the_others_and_tells_nobody_new(
    application: Running, organization: Organization, baton: Any
) -> None:
    ana = await add_member(baton, organization, "Ana Ruiz")
    writer, notes = lea(organization), application.bean(PortfolioService)
    purpose = "Refunds keep their currency. Ask @ana-ruiz before changing the fee rules."

    async def write(section: str, text: str) -> None:
        await application.in_unit(
            organization.id,
            writer.member_id,
            lambda: notes.write_note_section(
                writer, organization.project_id, section, text, reason=REASON, based_on=None
            ),
        )

    await write("purpose", purpose)
    await write("links", "The refunds plan: https://example.org/plans/refunds")

    key = await project_key(baton, organization)
    assert await mentioned(baton, organization, "note_section", organization.project_id) == {ana.member_id}
    assert await notices(baton, organization, ana.member_id) == [f"note:{key}#purpose"]


async def test_updating_some_description_sections_keeps_the_mentions_of_the_others(
    application: Running, organization: Organization, baton: Any
) -> None:
    ana = await add_member(baton, organization, "Ana Ruiz")
    ben = await add_member(baton, organization, "Ben Okafor")
    writer, work = lea(organization), application.bean(WorkService)
    new = NewItem(
        type="feature",
        title="Refunds API",
        project_id=organization.project_id,
        description={"context": "Refunds mix currency rules and retries; @ana-ruiz knows the currency rules."},
    )
    created = await application.in_unit(organization.id, writer.member_id, lambda: work.create_item(writer, new))
    item = created.item
    scope = ItemUpdate(description={"scope": "The refund API and its handler; @ben-okafor owns the webhook queue."})
    await application.in_unit(
        organization.id,
        writer.member_id,
        lambda: work.update_item(writer, item.human_id, scope, based_on=item.version, reason=REASON),
    )

    assert await mentioned(baton, organization, "item", item.id) == {ana.member_id, ben.member_id}


async def test_an_update_that_takes_the_last_mention_out_of_a_description_takes_it_out_of_the_mentions(
    application: Running, organization: Organization, baton: Any
) -> None:
    await add_member(baton, organization, "Ana Ruiz")
    writer, work = lea(organization), application.bean(WorkService)
    new = NewItem(
        type="feature",
        title="Partial refunds",
        project_id=organization.project_id,
        description={"context": "Merchants refund part of an order; @ana-ruiz asked for it."},
    )
    created = await application.in_unit(organization.id, writer.member_id, lambda: work.create_item(writer, new))
    item = created.item
    reworded = ItemUpdate(description={"context": "Merchants refund part of an order."})
    await application.in_unit(
        organization.id,
        writer.member_id,
        lambda: work.update_item(writer, item.human_id, reworded, based_on=item.version, reason=REASON),
    )

    assert await mentioned(baton, organization, "item", item.id) == set()
