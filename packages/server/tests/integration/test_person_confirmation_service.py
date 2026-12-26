"""The person-confirmation service on PostgreSQL 17 (ADR 0047, D169; C-BE-35): a refused device-token write records
a pending confirmation of exactly that request, valid five minutes by the database's clock, at most five per member;
the confirmed retry uses it once under its row lock, and every other request, device, body, query, use after use or
after expiry changes nothing; only its member reads it, only a console session approves it, and the journal names
the operation and the device but never the digests or the summary."""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Collection
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.ids import decode, encode
from baton_protocol.problems import ProblemType
from baton_server.identity.adapters.persistence.confirmations import SqlPersonConfirmations
from baton_server.identity.adapters.persistence.identity import SqlDevices, SqlMembers
from baton_server.identity.application.confirmations import PersonConfirmationService
from baton_server.identity.domain.confirmations import Name
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.confirmations import ConfirmableRequest
from baton_server.shared.kernel.errors import (
    DomainError,
    Forbidden,
    NotFound,
    PersonRequired,
    RateLimited,
    TransitionNotAllowed,
)
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from baton_server.shared.web.security import canonical_body, query_digest
from packages.server.tests.integration.units import in_unit, slice_of

BEANS = (SqlPersonConfirmations, SqlMembers, SqlDevices, JournalRepository, ChainRepository, TextRepository)
REFUSED = PersonRequired("Only a person sets a board's limits.", console_path="/board", command="baton board limits")


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *BEANS, pool_size=6) as started:
        yield started


class NoNames:
    """The slice reads no names: every id stays the id (test_confirmation_summary_names covers the names)."""

    async def of(self, principal: Principal, ids: Collection[str]) -> dict[str, Name]:
        return {}


def service() -> PersonConfirmationService:
    clock = PostgresDatabaseClock()
    texts = TextRepository()
    journal = Journal(JournalRepository(), clock, reader=ChainRepository(), texts=texts, text_writer=texts)
    return PersonConfirmationService(SqlPersonConfirmations(), NoNames(), SqlDevices(), journal, clock)


def device_token(org: Any, *, device_id: uuid.UUID | None = None) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.WORK}),
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=org.member_id,
        device_id=device_id or org.device_id,
        token_id=uuid.uuid4(),
        token_kind=TokenKind.DEVICE.value,
        confirmation_required=True,
    )


def console(org: Any) -> Principal:
    return dataclasses.replace(
        device_token(org), token_id=None, token_kind=None, device_id=None, console_session_id=uuid.uuid4()
    )


def limits(org: Any, *, body: bytes = b'{"columns": [{"state": "ready", "limit": 3}]}', query: str = "") -> Any:
    query = query or f"project={encode('prj', org.project_id)}"
    digest, parsed = canonical_body(body)
    return ConfirmableRequest(
        operation="putBoardLimits",
        method="PUT",
        path="/v1/board/limits",
        query=query,
        query_sha256=query_digest(query),
        body_sha256=digest,
        body=parsed,
        presented=None,
    )


async def unit(org: Any, work: Any) -> Any:
    return await in_unit(TransactionSettings(org.id, org.member_id, "confirmations"), work)


async def asked(org: Any, request: ConfirmableRequest, principal: Principal | None = None) -> DomainError:
    who = principal or device_token(org)
    return await unit(org, lambda: service().refuse(who, request, REFUSED))


def pcf_of(refusal: DomainError) -> str:
    return str(refusal.extensions["confirmation"]["id"])


async def entries(baton: Any, org: Any) -> list[tuple[str, dict[str, Any]]]:
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT type, payload FROM baton.journal_entries WHERE org_id = $1 AND type LIKE 'person_confirmation.%' "
            "ORDER BY recorded_at, seq",
            org.id,
        )
    return [
        (row["type"], json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]) for row in rows
    ]


async def approve(org: Any, pcf: str) -> None:
    await unit(org, lambda: service().approve(console(org), decode(pcf, "pcf")))


async def test_a_refused_write_records_a_pending_confirmation_of_five_minutes_by_the_database_clock(
    baton: Any, context: Any, organization: Any
) -> None:
    refusal = await asked(organization, limits(organization))

    assert isinstance(refusal, Forbidden)
    assert refusal.slug is ProblemType.PERSON_CONFIRMATION_REQUIRED
    confirmation = refusal.extensions["confirmation"]
    assert confirmation["console_path"] == f"/confirm/{confirmation['id']}"
    assert confirmation["poll_interval_seconds"] >= 1
    async with baton.transaction("baton_app", organization.id) as connection:
        row = await connection.fetchrow(
            "SELECT state, expires_at - created_at AS life, device_id, operation, query_sha256, body_sha256, "
            "(SELECT body FROM baton.texts t WHERE t.org_id = c.org_id AND t.id = c.summary_text_id) AS summary "
            "FROM baton.person_confirmations c WHERE id = $1",
            decode(confirmation["id"], "pcf"),
        )
    assert (row["state"], row["life"], row["device_id"], row["operation"]) == (
        "pending",
        dt.timedelta(minutes=5),
        organization.device_id,
        "putBoardLimits",
    )
    assert bytes(row["query_sha256"]) == query_digest(f"project={encode('prj', organization.project_id)}")
    assert "Set the WIP limits of the board" in row["summary"]
    assert "[{limit 3, state ready}]" in row["summary"]
    ((kind, payload),) = await entries(baton, organization)
    assert kind == "person_confirmation.requested"
    assert payload == {"operation": "putBoardLimits", "device": str(organization.device_id)}  # no digest, no summary


async def test_the_sixth_pending_confirmation_of_a_member_is_rate_limited(
    baton: Any, context: Any, organization: Any
) -> None:
    for _ in range(5):
        assert (await asked(organization, limits(organization))).slug is ProblemType.PERSON_CONFIRMATION_REQUIRED

    sixth = await asked(organization, limits(organization))

    assert isinstance(sixth, RateLimited)
    assert 1 <= sixth.retry_after_seconds <= 301  # type: ignore[operator]
    async with baton.transaction("baton_app", organization.id) as connection:
        assert await connection.fetchval("SELECT count(*) FROM baton.person_confirmations") == 5


async def test_a_request_baton_cannot_summarize_in_full_keeps_person_required(
    baton: Any, context: Any, organization: Any
) -> None:
    deep = limits(organization, body=b'{"columns": [{"state": {"a": {"b": {"c": 1}}}}]}')
    other = dataclasses.replace(limits(organization), operation=None)

    assert await asked(organization, deep) is REFUSED
    assert await asked(organization, other) is REFUSED
    assert await entries(baton, organization) == []


async def test_the_retry_uses_an_approved_confirmation_once_and_journals_it(
    baton: Any, context: Any, organization: Any
) -> None:
    request = limits(organization)
    who = device_token(organization)
    pcf = pcf_of(await asked(organization, request, who))
    await approve(organization, pcf)
    retry = dataclasses.replace(request, presented=pcf)

    assert await unit(organization, lambda: service().use(who, retry)) is True
    assert await unit(organization, lambda: service().use(who, retry)) is False  # one request, once

    assert [kind for kind, _ in await entries(baton, organization)] == [
        "person_confirmation.requested",
        "person_confirmation.approved",
        "person_confirmation.used",
    ]
    view = await unit(organization, lambda: service().view(who, decode(pcf, "pcf")))
    assert (view.state, view.confirmation.used_at is not None, view.other_pending) == ("used", True, 0)


async def test_an_approval_never_serves_another_device_body_query_or_a_lapsed_request(
    baton: Any, context: Any, organization: Any
) -> None:
    request = limits(organization)
    pcf = pcf_of(await asked(organization, request))
    await approve(organization, pcf)
    retry = dataclasses.replace(request, presented=pcf)
    other_board = limits(organization, query=f"project={encode('prj', uuid.uuid4())}")
    abuses = [
        (device_token(organization, device_id=uuid.uuid4()), retry),
        (device_token(organization), dataclasses.replace(retry, body_sha256=hashlib.sha256(b"{}").digest())),
        (device_token(organization), dataclasses.replace(other_board, presented=pcf)),
        (device_token(organization), dataclasses.replace(retry, path="/v1/board/limits/x")),
        (device_token(organization), dataclasses.replace(retry, presented="pcf_not-a-typeid")),
    ]
    for who, sent in abuses:
        assert await unit(organization, lambda who=who, sent=sent: service().use(who, sent)) is False
    async with baton.transaction("baton_app", organization.id) as connection:  # five minutes pass
        await connection.execute(
            "UPDATE baton.person_confirmations SET expires_at = now() - interval '1 second' WHERE id = $1",
            decode(pcf, "pcf"),
        )
    assert await unit(organization, lambda: service().use(device_token(organization), retry)) is False
    assert "person_confirmation.used" not in [kind for kind, _ in await entries(baton, organization)]


async def test_two_retries_with_one_confirmation_take_turns_on_its_row_and_only_one_uses_it(
    baton: Any, context: Any, organization: Any
) -> None:
    request = limits(organization)
    pcf = pcf_of(await asked(organization, request))
    await approve(organization, pcf)
    retry = dataclasses.replace(request, presented=pcf)

    results = await asyncio.gather(
        unit(organization, lambda: service().use(device_token(organization), retry)),
        unit(organization, lambda: service().use(device_token(organization), retry)),
    )

    assert sorted(results) == [False, True]


async def test_only_its_member_reads_it_only_a_console_approves_it_and_the_asking_device_declines_it(
    baton: Any, context: Any, organization: Any, make_organization: Any
) -> None:
    """AC-341 (R60.4, R60.7): the asking device's decline is journaled once as person_confirmation.declined naming
    the operation and the device, and the declined confirmation is never approved afterwards."""
    pcf = pcf_of(await asked(organization, limits(organization)))
    other = pcf_of(await asked(organization, limits(organization)))
    wanted = decode(pcf, "pcf")
    stranger = dataclasses.replace(device_token(organization), member_id=uuid.uuid4())

    with pytest.raises(NotFound):
        await unit(organization, lambda: service().view(stranger, wanted))
    with pytest.raises(NotFound):  # the member's other device
        await unit(organization, lambda: service().view(device_token(organization, device_id=uuid.uuid4()), wanted))
    with pytest.raises(Forbidden):  # the device token never approves
        await unit(organization, lambda: service().approve(device_token(organization), wanted))
    seen = await unit(organization, lambda: service().view(device_token(organization), wanted))
    assert (seen.state, seen.other_pending, seen.device and seen.device.name) == ("pending", 1, "ana-mbp")

    declined = await unit(organization, lambda: service().decline(device_token(organization), wanted))
    assert declined.state == "declined"
    with pytest.raises(TransitionNotAllowed):  # decided once
        await unit(organization, lambda: service().approve(console(organization), wanted))
    assert decode(other, "pcf") != wanted
    assert (await entries(baton, organization))[-1] == (
        "person_confirmation.declined",
        {"operation": "putBoardLimits", "device": str(organization.device_id), "by": "cli"},
    )
