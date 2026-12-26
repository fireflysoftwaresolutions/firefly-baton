"""The idempotency store (replays, key reuse, no secret ever stored) and the live event writer with its NOTIFY, as
pyfly repositories in units of a started context."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
from pyfly.context import ApplicationContext
from sqlalchemy import text

from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.idempotency import IdempotencyGate, IdempotencyRequest, StoredResponse
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.idempotency import IdempotencyKeyRepository
from baton_server.shared.persistence.live import LiveEvent, LiveEventRepository, LiveEventWriter
from baton_server.shared.persistence.notify import Channel, notify
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.units import in_unit, slice_of

TOKEN = "btn_dev_" + "A" * 43 + "_abcdef"


@pytest.fixture
async def data(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, IdempotencyKeyRepository, LiveEventRepository, LiveEventWriter, pool_size=5) as context:
        yield context


def test_the_context_binds_the_idempotency_gate_and_the_live_writer(data: ApplicationContext) -> None:
    assert isinstance(data.get_bean(IdempotencyGate), IdempotencyKeyRepository)
    assert isinstance(data.get_bean(LiveEventWriter), LiveEventWriter)


def request(
    org: Any, principal: uuid.UUID, key: str, body: bytes = b'{"a": 1}', route: str = "/v1/claims"
) -> IdempotencyRequest:
    return IdempotencyRequest(org.id, principal, key, "POST", route, hashlib.sha256(body).digest())


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "idem")


async def test_the_first_use_runs_and_a_repeat_replays_the_stored_answer(
    data: ApplicationContext, organization: Any
) -> None:
    store = IdempotencyKeyRepository()
    principal = uuid.uuid4()
    answer = StoredResponse(201, {"id": "clm_1", "state": "granted"}, {"Location": "/v1/claims/clm_1"})

    async def first() -> StoredResponse | None:
        replay = await store.begin(request(organization, principal, "k-1"))
        await store.complete(request(organization, principal, "k-1"), answer)
        return replay

    assert await in_unit(settings(organization), first) is None
    replay = await in_unit(settings(organization), lambda: store.begin(request(organization, principal, "k-1")))
    assert replay == answer


async def test_a_key_reused_with_another_body_or_route_is_refused(data: ApplicationContext, organization: Any) -> None:
    """AC-55 and AC-250: the store refuses a key sent again with another body (another path) or route."""
    store = IdempotencyKeyRepository()
    principal = uuid.uuid4()

    async def first() -> None:
        await store.begin(request(organization, principal, "k-2"))
        await store.complete(request(organization, principal, "k-2"), StoredResponse(200, {}, {}))

    await in_unit(settings(organization), first)
    for changed in (
        request(organization, principal, "k-2", body=b"other"),
        request(organization, principal, "k-2", route="/v1/items"),
    ):
        with pytest.raises(ValidationFailed) as raised:
            await in_unit(settings(organization), lambda changed=changed: store.begin(changed))
        assert raised.value.slug.value == "idempotency-key-reuse"


async def test_no_secret_is_ever_stored_with_a_response(
    baton: Any, data: ApplicationContext, organization: Any
) -> None:
    store = IdempotencyKeyRepository()
    principal = uuid.uuid4()
    answer = StoredResponse(
        201,
        {"token": TOKEN, "session": {"id": "ses_1", "refresh_token": TOKEN}, "expires_at": "2027-01-01T00:00:00Z"},
        {"Location": "/v1/sessions/ses_1", "Set-Cookie": "baton_console=secret", "ETag": '"1"'},
    )

    async def work() -> None:
        await store.begin(request(organization, principal, "k-3"))
        await store.complete(request(organization, principal, "k-3"), answer, secret_fields={"token", "refresh_token"})

    await in_unit(settings(organization), work)
    async with baton.connect() as connection:
        row = await connection.fetchrow(
            "SELECT response_body::text AS body, response_headers::text AS headers FROM baton.idempotency_keys "
            "WHERE org_id = $1 AND principal_id = $2",
            organization.id,
            principal,
        )
    assert "btn_" not in row["body"]
    assert "secret" not in row["headers"]
    assert json.loads(row["body"]) == {"session": {"id": "ses_1"}, "expires_at": "2027-01-01T00:00:00Z"}
    assert json.loads(row["headers"]) == {"Location": "/v1/sessions/ses_1", "ETag": '"1"'}


async def test_a_token_left_in_a_response_is_refused_rather_than_stored(
    data: ApplicationContext, organization: Any
) -> None:
    store = IdempotencyKeyRepository()
    principal = uuid.uuid4()

    async def work() -> None:
        await store.begin(request(organization, principal, "k-4"))
        await store.complete(request(organization, principal, "k-4"), StoredResponse(200, {"note": f"use {TOKEN}"}, {}))

    with pytest.raises(ValueError, match="secret"):
        await in_unit(settings(organization), work)


async def test_a_concurrent_repeat_waits_for_the_first_and_replays_it(
    data: ApplicationContext, organization: Any
) -> None:
    store = IdempotencyKeyRepository()
    principal = uuid.uuid4()
    first_began = asyncio.Event()
    finish_first = asyncio.Event()

    async def first() -> StoredResponse | None:
        replay = await store.begin(request(organization, principal, "k-5"))
        first_began.set()
        await finish_first.wait()
        await store.complete(request(organization, principal, "k-5"), StoredResponse(202, {"n": 1}, {}))
        return replay

    async def second() -> StoredResponse | None:
        await first_began.wait()
        return await store.begin(request(organization, principal, "k-5"))

    running_first = asyncio.create_task(in_unit(settings(organization), first))
    running_second = asyncio.create_task(in_unit(settings(organization), second))
    await first_began.wait()
    finish_first.set()
    first_result, second_result = await asyncio.gather(running_first, running_second)
    assert first_result is None
    assert second_result == StoredResponse(202, {"n": 1}, {})


async def test_a_key_older_than_a_day_counts_as_unused(baton: Any, data: ApplicationContext, organization: Any) -> None:
    store = IdempotencyKeyRepository()
    principal = uuid.uuid4()

    async def first() -> None:
        await store.begin(request(organization, principal, "k-6"))
        await store.complete(request(organization, principal, "k-6"), StoredResponse(200, {"old": True}, {}))

    await in_unit(settings(organization), first)
    async with baton.connect() as connection:
        await connection.execute(
            "UPDATE baton.idempotency_keys SET created_at = now() - interval '25 hours' WHERE principal_id = $1",
            principal,
        )
    other_body = request(organization, principal, "k-6", body=b"new body")
    assert await in_unit(settings(organization), lambda: store.begin(other_body)) is None


async def listen(baton: Any) -> tuple[Any, asyncio.Queue[str]]:
    queue: asyncio.Queue[str] = asyncio.Queue()
    connection = await asyncpg.connect(baton.url("baton_app"))
    await connection.add_listener("baton_live", lambda *args: queue.put_nowait(args[3]))
    return connection, queue


async def test_live_events_are_written_at_commit_and_announced_after_it(
    baton: Any, data: ApplicationContext, organization: Any
) -> None:
    writer = data.get_bean(LiveEventWriter)
    listener, notifications = await listen(baton)
    try:

        async def work() -> int:
            await writer.append(
                LiveEvent(
                    organization.id,
                    organization.project_id,
                    f"project:{organization.project_id}",
                    "claim.granted",
                    {"claim": "clm_1"},
                )
            )
            await writer.append(LiveEvent(organization.id, None, "org:", "session.started", {"session": "ses_1"}))
            async with unit_session() as session:
                visible = (
                    await session.execute(
                        text("SELECT count(*) FROM baton.live_events WHERE org_id = :o"), {"o": organization.id}
                    )
                ).scalar_one()
            assert notifications.empty()
            return int(visible)

        before_commit = await in_unit(settings(organization), work)
        announced = await asyncio.wait_for(notifications.get(), timeout=5)
        async with baton.transaction("baton_app", organization.id) as connection:
            rows = await connection.fetch(
                "SELECT id, type FROM baton.live_events WHERE org_id = $1 ORDER BY id", organization.id
            )
    finally:
        await listener.close()
    assert before_commit == 0
    assert [row["type"] for row in rows] == ["claim.granted", "session.started"]
    assert rows[0]["id"] < rows[1]["id"]
    assert announced == f"{organization.id}:{rows[1]['id']}"


async def test_a_rolled_back_command_announces_nothing(baton: Any, data: ApplicationContext, organization: Any) -> None:
    writer = data.get_bean(LiveEventWriter)
    listener, notifications = await listen(baton)
    try:

        async def work() -> None:
            await writer.append(LiveEvent(organization.id, None, "org:", "claim.granted", {}))
            raise LookupError("the command failed")

        with pytest.raises(LookupError):
            await in_unit(settings(organization), work)
        async with baton.transaction("baton_app", organization.id) as connection:
            await connection.execute("SELECT pg_notify('baton_live', 'marker')")
        assert await asyncio.wait_for(notifications.get(), timeout=5) == "marker"
    finally:
        await listener.close()


@pytest.mark.parametrize(
    ("channel", "payload"),
    [
        pytest.param("baton_other", "x", id="unknown channel"),
        pytest.param(Channel.LIVE, "x" * 129, id="payload too long"),
        pytest.param(Channel.TOKEN_REVOKED, "ana@example.com", id="not ids"),
    ],
)
async def test_notify_refuses_unknown_channels_and_payloads_that_are_not_ids(
    data: ApplicationContext, organization: Any, channel: Any, payload: str
) -> None:
    with pytest.raises(ValueError, match=r"channel|payload"):
        await in_unit(settings(organization), lambda: notify(channel, payload))
