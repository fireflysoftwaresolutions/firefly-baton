"""The refusals past an hour's first 60, counted in ``sign_in_refusal_counts`` and journaled by the hourly job, on
PostgreSQL 17 with row-level security (ADR 0051 decision 1, D326, D381, revision 0051).

- the 61st refusal of an hour is counted, not journaled, by reason and provider, the deployment provider's null as
  one value;
- the hourly job journals one ``sign_in.refusals_counted`` for the hour that ended and removes its counts, so the
  hour is journaled once; the current hour stays counted;
- another organization sees none of the counts.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.problems import ProblemType
from baton_server.identity.adapters.persistence.identity import SqlMembers, SqlOrganizations
from baton_server.identity.adapters.persistence.refusal_counts import SqlSignInRefusalCounts
from baton_server.identity.application.org_sign_in import SignInRefused
from baton_server.identity.application.sign_in_jobs import SignInRefusalsCounted
from baton_server.identity.domain.console import LoginAttempt
from baton_server.identity.domain.providers import RefusalReason
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.test_sign_in_settings import World, journaled, now, unit
from packages.server.tests.integration.test_sign_in_through_provider import Notices, WorkSessions, signs
from packages.server.tests.integration.units import in_unit, slice_of


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    beans = (SqlOrganizations, SqlMembers, JournalRepository, ChainRepository, TextRepository)
    async with slice_of(baton, *beans, pool_size=4) as started:
        yield started


def journal() -> Journal:
    texts = TextRepository()
    return Journal(
        JournalRepository(), PostgresDatabaseClock(), reader=ChainRepository(), texts=texts, text_writer=texts
    )


async def counts_of(baton: Any, org: Any) -> list[tuple[str, uuid.UUID | None, int]]:
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT reason, provider_id, count FROM baton.sign_in_refusal_counts ORDER BY reason",
        )
    return [(row["reason"], row["provider_id"], row["count"]) for row in rows]


async def test_refusals_past_60_are_counted_then_journaled_once_by_the_hourly_job(
    baton: Any, context: Any, organization: Any, other_organization: Any
) -> None:
    world = World()
    service = signs(world, Notices(), WorkSessions())
    service._refusal_counts = SqlSignInRefusalCounts()  # the application's store, which the shared helper leaves out
    at = await now(organization)
    refused = SignInRefused("No.", slug=ProblemType.ACCESS_DENIED, reason=RefusalReason.NOT_A_MEMBER)
    nonce = SignInRefused("No.", slug=ProblemType.ACCESS_DENIED, reason=RefusalReason.NONCE)

    for index in range(62):
        attempt = LoginAttempt.start(return_to=None, now=at, org_id=organization.id)
        reason = nonce if index == 61 else refused
        await in_unit(unit(organization), lambda a=attempt, r=reason: service.record_refusal(a, r, organization.id))

    entries = [kind for kind, _ in await journaled(baton, organization) if kind.startswith("sign_in.")]
    counted = await counts_of(baton, organization)
    assert entries.count("sign_in.refused") == 60
    assert counted == [("nonce", None, 1), ("not_a_member", None, 1)]
    assert await counts_of(baton, other_organization) == []

    job = SignInRefusalsCounted(SqlOrganizations(), journal(), PostgresDatabaseClock(), SqlSignInRefusalCounts())
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.sign_in_refusal_counts SET hour = hour - interval '1 hour' WHERE org_id = $1",
            organization.id,
        )
    written = await job.record(organization.id)
    again = await job.record(organization.id)

    assert (written, again) == (1, 0)
    assert await counts_of(baton, organization) == []
    payloads = [
        json.loads(payload)
        for kind, payload in await journaled(baton, organization)
        if kind == "sign_in.refusals_counted"
    ]
    assert len(payloads) == 1
    hour = at.astimezone(dt.UTC).replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=1)
    assert payloads[0]["counts"] == {"nonce": 1, "not_a_member": 1}
    assert payloads[0]["providers"] == []
    assert dt.datetime.fromisoformat(payloads[0]["from"].replace("Z", "+00:00")) == hour


async def test_the_current_hour_is_not_taken(baton: Any, context: Any, organization: Any) -> None:
    store = SqlSignInRefusalCounts()
    at = await now(organization)

    await in_unit(
        unit(organization),
        lambda: store.count(organization.id, hour=at, reason=RefusalReason.SIGNATURE, provider_id=None),
    )
    taken = await in_unit(
        unit(organization), lambda: store.take(organization.id, before=at.replace(minute=0, second=0, microsecond=0))
    )

    assert taken == []
    assert await counts_of(baton, organization) == [("signature", None, 1)]
