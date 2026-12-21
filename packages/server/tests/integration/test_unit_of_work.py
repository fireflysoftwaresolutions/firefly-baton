"""The unit of work on pyfly transactions: transaction settings with bound values, the retry policy, nesting,
read-only and snapshot units, and callbacks before commit.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.core.config import Config
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
from pyfly.data.transaction import IllegalTransactionStateError, TransactionTemplate
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from baton_server.shared.kernel.errors import Unavailable
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.retry import DatabaseBusy, RetryPolicy, sqlstate
from baton_server.shared.persistence.session import ambient_session
from baton_server.shared.persistence.settings import TransactionSettingsCustomizer, bind_transaction_settings
from baton_server.shared.persistence.unit_of_work import PostgresUnitOfWork


class RecordedSleeps:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


@pytest.fixture
async def registry(baton: Any) -> AsyncIterator[DataSourceRegistry]:
    config = Config(
        {"pyfly": {"data": {"relational": {"url": baton.url("baton_app", driver="asyncpg"), "pool": {"size": 2}}}}}
    )
    registry = DataSourceRegistry(config)
    registry.add_customizer(TransactionSettingsCustomizer())
    yield registry
    await registry.close()


@pytest.fixture
def template(registry: DataSourceRegistry) -> TransactionTemplate:
    return TransactionTemplate(SqlAlchemyTransactionManager(registry.primary))


@pytest.fixture
def sleeps() -> RecordedSleeps:
    return RecordedSleeps()


@pytest.fixture
def unit_of_work(template: TransactionTemplate, sleeps: RecordedSleeps) -> PostgresUnitOfWork:
    return PostgresUnitOfWork(template, retry=RetryPolicy(sleep=sleeps))


def settings_for(org: Any, request_id: str = "req-1") -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, request_id)


async def scalar(sql: str, **values: Any) -> Any:
    return (await ambient_session().execute(text(sql), values)).scalar()


async def current_settings() -> tuple[str, str, str]:
    row = (
        await ambient_session().execute(
            text(
                "SELECT current_setting('baton.org_id', true), current_setting('baton.member_id', true), "
                "current_setting('baton.request_id', true)"
            )
        )
    ).one()
    return row[0], row[1], row[2]


async def test_every_unit_sets_the_organization_member_and_request(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    seen = await unit_of_work.run(settings_for(organization, "abc.DEF_1-2"), current_settings)
    assert seen == (str(organization.id), str(organization.member_id), "abc.DEF_1-2")


async def test_a_system_unit_has_no_member(unit_of_work: PostgresUnitOfWork, organization: Any) -> None:
    seen = await unit_of_work.run(TransactionSettings.system(organization.id, "sweeper"), current_settings)
    assert seen == (str(organization.id), "", "sweeper")


async def test_a_resolver_unit_sees_no_tenant_row(unit_of_work: PostgresUnitOfWork, organization: Any) -> None:
    async def work() -> tuple[tuple[str, str, str], int, Any]:
        return (
            await current_settings(),
            await scalar("SELECT count(*) FROM baton.members"),
            await scalar("SELECT baton.baton_organization_by_slug(:slug)", slug=organization.slug),
        )

    seen, members, resolved = await unit_of_work.run(TransactionSettings.resolver("login"), work)
    assert seen == ("", "", "login")
    assert members == 0
    assert resolved == organization.id


async def test_the_settings_end_with_their_transaction(
    template: TransactionTemplate, unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    await unit_of_work.run(settings_for(organization), current_settings)
    async with template.transaction():  # the same pooled connection, no settings bound
        leftover = await scalar("SELECT coalesce(current_setting('baton.org_id', true), '')")
        visible = await scalar("SELECT count(*) FROM baton.organizations")
    assert (leftover, visible) == ("", 0)


async def test_a_plain_transaction_inside_a_bound_block_gets_the_settings_too(
    template: TransactionTemplate, organization: Any
) -> None:
    with bind_transaction_settings(settings_for(organization)):
        async with template.transaction():
            visible = await scalar("SELECT count(*) FROM baton.organizations")
    assert visible == 1


async def test_an_organization_that_is_not_a_uuid_never_reaches_sql(unit_of_work: PostgresUnitOfWork) -> None:
    forged = TransactionSettings("00000000-0000-0000-0000-000000000000' OR true --", None, "r1")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="UUID"):
        await unit_of_work.run(forged, current_settings)


async def fail_with(code: str) -> None:
    await ambient_session().execute(text(f"DO $$ BEGIN RAISE EXCEPTION 'injected' USING ERRCODE = '{code}'; END $$"))


@pytest.mark.parametrize("code", ["40001", "40P01", "55P03"])
async def test_serialization_failures_deadlocks_and_lock_timeouts_are_retried(
    unit_of_work: PostgresUnitOfWork, sleeps: RecordedSleeps, organization: Any, code: str
) -> None:
    attempts = 0

    async def work() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            await fail_with(code)
        return "done"

    assert await unit_of_work.run(settings_for(organization), work) == "done"
    assert attempts == 3
    assert len(sleeps.delays) == 2
    assert 0.005 <= sleeps.delays[0] <= 0.015
    assert 0.020 <= sleeps.delays[1] <= 0.060


async def test_after_three_retries_the_service_is_busy(
    unit_of_work: PostgresUnitOfWork, sleeps: RecordedSleeps, organization: Any
) -> None:
    attempts = 0

    async def work() -> None:
        nonlocal attempts
        attempts += 1
        await fail_with("40001")

    with pytest.raises(DatabaseBusy) as raised:
        await unit_of_work.run(settings_for(organization), work)
    assert attempts == 4
    assert len(sleeps.delays) == 3
    assert 0.080 <= sleeps.delays[2] <= 0.240
    assert isinstance(raised.value, Unavailable)
    assert raised.value.retry_after_seconds == 1
    assert sqlstate(raised.value) == "40001"


async def test_other_errors_are_raised_at_once(
    unit_of_work: PostgresUnitOfWork, sleeps: RecordedSleeps, organization: Any
) -> None:
    attempts = 0

    async def work() -> None:
        nonlocal attempts
        attempts += 1
        await ambient_session().execute(
            text("INSERT INTO baton.labels (org_id, id, name) VALUES (:org, :id, 'twice'), (:org, :other, 'twice')"),
            {"org": organization.id, "id": uuid.uuid4(), "other": uuid.uuid4()},
        )

    with pytest.raises(IntegrityError):
        await unit_of_work.run(settings_for(organization), work)
    assert (attempts, sleeps.delays) == (1, [])


async def test_a_retry_starts_from_a_rolled_back_transaction(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    label = uuid.uuid4()
    attempts = 0

    async def work() -> int:
        nonlocal attempts
        attempts += 1
        await ambient_session().execute(
            text("INSERT INTO baton.labels (org_id, id, name) VALUES (:org, :id, :name)"),
            {"org": organization.id, "id": uuid.uuid4(), "name": f"retried-{label}"},
        )
        if attempts == 1:
            await fail_with("40001")
        return int(await scalar("SELECT count(*) FROM baton.labels WHERE name = :name", name=f"retried-{label}"))

    assert await unit_of_work.run(settings_for(organization), work) == 1


async def test_a_real_deadlock_is_retried_until_both_commands_succeed(
    template: TransactionTemplate, organization: Any
) -> None:
    unit_of_work = PostgresUnitOfWork(template)  # real backoff
    first, second = uuid.uuid4(), uuid.uuid4()

    async def setup() -> None:
        await ambient_session().execute(
            text("INSERT INTO baton.labels (org_id, id, name) VALUES (:org, :a, :na), (:org, :b, :nb)"),
            {"org": organization.id, "a": first, "b": second, "na": f"a-{first}", "nb": f"b-{second}"},
        )

    await unit_of_work.run(settings_for(organization), setup)
    holds = {first: asyncio.Event(), second: asyncio.Event()}

    async def touch(label: uuid.UUID, color: str) -> None:
        await ambient_session().execute(
            text("UPDATE baton.labels SET color = :c WHERE org_id = :o AND id = :i"),
            {"c": color, "o": organization.id, "i": label},
        )

    def crossing(one: uuid.UUID, other: uuid.UUID) -> Any:
        async def work() -> None:
            await touch(one, "#000000")
            holds[one].set()
            with contextlib.suppress(TimeoutError):  # a retried attempt finds the other's event already set
                await asyncio.wait_for(holds[other].wait(), timeout=2)
            await touch(other, "#ffffff")

        return work

    await asyncio.gather(
        unit_of_work.run(settings_for(organization), crossing(first, second)),
        unit_of_work.run(settings_for(organization), crossing(second, first)),
    )

    async def colors() -> list[str]:
        rows = await ambient_session().execute(
            text("SELECT color FROM baton.labels WHERE org_id = :o AND id IN (:a, :b)"),
            {"o": organization.id, "a": first, "b": second},
        )
        return sorted(row[0] for row in rows)

    assert len(await unit_of_work.run(settings_for(organization), colors)) == 2


async def test_a_nested_run_joins_the_open_unit(unit_of_work: PostgresUnitOfWork, organization: Any) -> None:
    settings = settings_for(organization)

    async def outer() -> tuple[int, int]:
        mine = int(await scalar("SELECT txid_current()"))
        inner = await unit_of_work.run(settings, lambda: scalar("SELECT txid_current()"))
        return mine, int(inner)

    mine, inner = await unit_of_work.run(settings, outer)
    assert mine == inner


async def test_a_nested_run_for_another_organization_is_refused(
    unit_of_work: PostgresUnitOfWork, organization: Any, other_organization: Any
) -> None:
    async def outer() -> None:
        await unit_of_work.run(settings_for(other_organization), current_settings)

    with pytest.raises(IllegalTransactionStateError, match="another organization"):
        await unit_of_work.run(settings_for(organization), outer)


async def test_a_read_only_unit_refuses_writes_without_retrying(
    unit_of_work: PostgresUnitOfWork, sleeps: RecordedSleeps, organization: Any
) -> None:
    async def write() -> None:
        await ambient_session().execute(
            text("INSERT INTO baton.labels (org_id, id, name) SELECT CAST(:org AS uuid), gen_random_uuid(), 'ro'"),
            {"org": organization.id},
        )

    with pytest.raises(DBAPIError) as raised:
        await unit_of_work.run(settings_for(organization), write, read_only=True)
    assert sqlstate(raised.value) == "25006"
    assert sleeps.delays == []


async def test_a_snapshot_unit_is_repeatable_read_and_read_only(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    async def levels() -> tuple[str, str]:
        return await scalar("SHOW transaction_isolation"), await scalar("SHOW transaction_read_only")

    assert await unit_of_work.run(settings_for(organization), levels, read_only=True, snapshot=True) == (
        "repeatable read",
        "on",
    )
    assert await unit_of_work.run(settings_for(organization), levels) == ("read committed", "off")


async def test_before_commit_callbacks_run_once_each_in_order_inside_the_transaction(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    ran: list[str] = []
    marker = f"bc-{uuid.uuid4().hex[:12]}"

    def callback(name: str) -> Any:
        async def run() -> None:
            ran.append(name)
            await ambient_session().execute(
                text("INSERT INTO baton.labels (org_id, id, name) VALUES (:org, gen_random_uuid(), :name)"),
                {"org": organization.id, "name": f"{marker}-{name}"},
            )

        return run

    async def work() -> None:
        unit_of_work.before_commit("first", callback("first"))
        unit_of_work.before_commit("second", callback("second"))
        unit_of_work.before_commit("first", callback("first again"))
        assert ran == []

    await unit_of_work.run(settings_for(organization), work)
    count = await unit_of_work.run(
        settings_for(organization),
        lambda: scalar("SELECT count(*) FROM baton.labels WHERE name LIKE :m", m=f"{marker}%"),
    )
    assert (ran, count) == (["first", "second"], 2)


async def test_before_commit_callbacks_do_not_run_when_the_unit_rolls_back(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    ran: list[str] = []

    async def record() -> None:
        ran.append("ran")

    async def work() -> None:
        unit_of_work.before_commit("never", record)
        raise LookupError("the command failed")

    with pytest.raises(LookupError):
        await unit_of_work.run(settings_for(organization), work)
    assert ran == []


async def test_before_commit_outside_a_unit_is_refused(unit_of_work: PostgresUnitOfWork) -> None:
    async def nothing() -> None:
        return None

    with pytest.raises(IllegalTransactionStateError):
        unit_of_work.before_commit("orphan", nothing)
