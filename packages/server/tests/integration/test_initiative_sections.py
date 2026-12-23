"""An initiative's sections on PostgreSQL 17 (D130, D131): ``initiative_sections`` keeps each section's text, title,
version and whole writer, answers them decisions and gotchas, links, then those of kind other by their first write,
and refuses a write that did not read the stored version."""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.portfolio.adapters.persistence.portfolio import SqlInitiatives
from baton_server.portfolio.domain.initiatives import Initiative
from baton_server.portfolio.domain.notes import InitiativeSection, OtherSection, SectionKey, SectionName
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)
initiatives = SqlInitiatives()
texts = TextRepository()


@pytest.fixture
async def portfolio(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlInitiatives, pool_size=2) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "initiative-sections")


async def stored(org: Any, body: str, author: uuid.UUID | None) -> TextField:
    text = StoredText.commit(uuid.uuid4(), TextField("text", body, author))
    await texts.add(org.id, text)
    return TextField("text", body, author, text_id=text.id, commitment=text.commitment)


async def test_sections_keep_their_text_title_and_writer_in_order_and_check_their_version(
    portfolio: ApplicationContext, organization: Any
) -> None:
    imported = Attribution(organization.id, member_id=organization.member_id, trust=TrustLevel.IMPORTED)
    initiative = Initiative(uuid.uuid4(), organization.id, f"checkout-{secrets.token_hex(3)}", "Checkout", T0)

    def write(*sections: tuple[SectionKey, str | None, str]) -> Callable[[], Awaitable[None]]:
        async def written() -> None:
            for key, title, body in sections:
                section, _ = InitiativeSection.write(
                    organization.id, initiative.id, key, await stored(organization, body, None), None, T0,
                    by=imported, title=title,
                )  # fmt: skip
                await initiatives.add_section(section)

        return written

    await in_unit(settings(organization), lambda: initiatives.add(initiative))
    # Two units, so the sections of kind other are first written in an order their keys do not sort in.
    await in_unit(
        settings(organization),
        write(
            (OtherSection("workstreams"), "Workstreams", "Payments and web."),
            (SectionName.LINKS, None, "- [Board](https://example.org/board)"),
        ),
    )
    await in_unit(
        settings(organization),
        write(
            (SectionName.DECISIONS_GOTCHAS, None, "Cards first."),
            (OtherSection("audit"), "Audit", "Every change journaled."),
        ),
    )
    found = await in_unit(settings(organization), lambda: initiatives.sections(organization.id, initiative.id))
    assert [(s.section.value, s.title, s.text.text, s.text.author_member_id, s.version) for s in found] == [
        ("decisions_gotchas", None, "Cards first.", None, 1),
        ("links", None, "- [Board](https://example.org/board)", None, 1),
        ("other-workstreams", "Workstreams", "Payments and web.", None, 1),
        ("other-audit", "Audit", "Every change journaled.", None, 1),
    ]
    assert {(s.updated_by.member_id, s.updated_by.trust) for s in found if s.updated_by} == {
        (organization.member_id, TrustLevel.IMPORTED)
    }

    decisions = found[0]

    async def revise() -> None:
        decisions.revise(await stored(organization, "Cards, then wallets.", organization.member_id), based_on=1, now=T0)
        await initiatives.save_section(decisions, based_on=1)

    await in_unit(settings(organization), revise)
    with pytest.raises(StaleVersion):
        await in_unit(settings(organization), lambda: initiatives.save_section(decisions, based_on=1))
    again, _ = InitiativeSection.write(
        organization.id, initiative.id, SectionName.LINKS, found[1].text, None, T0, title=None
    )
    with pytest.raises(StaleVersion) as raised:
        await in_unit(settings(organization), lambda: initiatives.add_section(again))
    assert raised.value.current_version == 1
    latest = await in_unit(settings(organization), lambda: initiatives.sections(organization.id, initiative.id))
    first = latest[0]
    assert (first.section.value, first.version, first.text.text) == ("decisions_gotchas", 2, "Cards, then wallets.")
    await in_unit(settings(organization), lambda: initiatives.lock(organization.id, initiative.id))
