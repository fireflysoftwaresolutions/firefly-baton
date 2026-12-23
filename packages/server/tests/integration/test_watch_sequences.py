"""baton watch's client sequences on the real schema with RLS on (ADR 0039 decision 4): each observation once per
organization, device and client_seq, so a replayed batch is answered and not recorded again; another device's seq
and another organization's rows are their own."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.integration.watch.adapters.persistence.sequences import SqlWatchSequences
from baton_server.integration.watch.ports import WatchSequences
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

sequences = SqlWatchSequences()


@pytest.fixture
async def store(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlWatchSequences, pool_size=2) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "watch")


async def second_device(baton: Any, org: Any) -> uuid.UUID:
    device_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'ana-xps', 'windows')",
            org.id,
            device_id,
            org.member_id,
        )
    return device_id


def test_the_context_binds_the_watch_port_to_its_store(store: ApplicationContext) -> None:
    assert type(store.get_bean(WatchSequences)) is SqlWatchSequences


async def test_a_client_seq_is_new_once_per_device(store: Any, baton: Any, organization: Any) -> None:
    org = organization
    other = await second_device(baton, org)

    async def seen(device_id: uuid.UUID, seq: int) -> bool:
        return await in_unit(settings(org), lambda: sequences.seen(org.id, device_id, seq))

    assert [await seen(org.device_id, 1), await seen(org.device_id, 2)] == [True, True]
    assert [await seen(org.device_id, 1), await seen(org.device_id, 2)] == [False, False]
    assert await seen(other, 1) is True  # another device numbers its own observations


async def test_a_repeat_inside_one_unit_is_already_seen(store: Any, organization: Any) -> None:
    org = organization

    async def twice() -> list[bool]:
        return [await sequences.seen(org.id, org.device_id, 7), await sequences.seen(org.id, org.device_id, 7)]

    assert await in_unit(settings(org), twice) == [True, False]


async def test_another_organizations_rows_are_kept_apart(
    store: Any, baton: Any, organization: Any, other_organization: Any
) -> None:
    await in_unit(settings(organization), lambda: sequences.seen(organization.id, organization.device_id, 3))
    first = await in_unit(
        settings(other_organization), lambda: sequences.seen(other_organization.id, other_organization.device_id, 3)
    )
    assert first is True
    async with baton.transaction("baton_app", other_organization.id) as connection:
        visible = await connection.fetch("SELECT org_id FROM baton.watch_client_events")
    assert {row["org_id"] for row in visible} == {other_organization.id}  # RLS: the other organization's row only
