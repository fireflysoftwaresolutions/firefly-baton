"""Transactions on pyfly: the tenant settings every unit sets after BEGIN (bound for a job, or taken from the
request's security context), the retry of serialization failures, deadlocks and lock timeouts outside the unit,
nesting, read-only and snapshot units, and the callbacks that run last before the commit.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
import types
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any, cast

import pytest
from pyfly.context import ApplicationContext
from pyfly.context.request_context import RequestContext
from pyfly.data.relational.sqlalchemy import Repository
from pyfly.data.transaction import IllegalTransactionStateError, TransactionTemplate, transactional
from pyfly.kernel import DataIntegrityException, ServiceUnavailableException
from pyfly.security import SecurityContext, SecurityContextHolder
from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import DBAPIError

from baton_server.identity.adapters.persistence.models import MemberModel
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import (
    RETRY_ATTEMPTS,
    DeadlockDetected,
    LockNotAvailable,
    SerializationFailure,
    retry_transient,
    sqlstate,
)
from baton_server.shared.persistence.statements import unit_session
from baton_server.shared.persistence.synchronization import before_commit
from packages.server.tests.integration.units import in_unit, slice_of


class RecordedSleeps:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


@pytest.fixture
async def data(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, pool_size=4) as context:
        yield context


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> RecordedSleeps:
    """The waits of pyfly's ``@retry``, recorded instead of slept."""
    recorded = RecordedSleeps()
    # pyfly.resilience re-exports the decorator under its module's name, so the module is taken from sys.modules.
    monkeypatch.setattr(sys.modules["pyfly.resilience.retry"], "asyncio", types.SimpleNamespace(sleep=recorded))
    return recorded


def settings_for(org: Any, request_id: str = "req-1") -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, request_id)


async def scalar(sql: str, **values: Any) -> Any:
    """Run ``sql`` in the open unit; its first column, or None for a statement that returns no rows."""
    async with unit_session() as session:
        result = cast("CursorResult[Any]", await session.execute(text(sql), values))
        return result.scalar() if result.returns_rows else None


async def current_settings() -> tuple[str, str, str]:
    async with unit_session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT current_setting('baton.org_id', true), current_setting('baton.member_id', true), "
                    "current_setting('baton.request_id', true)"
                )
            )
        ).one()
    return row[0], row[1], row[2]


@contextlib.contextmanager
def request_of(attributes: dict[str, str], request_id: str | None) -> Iterator[None]:
    """A request as the authentication filter leaves it: the security context and the checked request id."""
    request = RequestContext.init()
    if request_id is not None:
        request.set("baton.request_id", request_id)
    try:
        with SecurityContextHolder.using(SecurityContext(user_id="principal", attributes=attributes)):
            yield
    finally:
        RequestContext.clear()


async def test_every_unit_sets_the_organization_member_and_request(data: Any, organization: Any) -> None:
    seen = await in_unit(settings_for(organization, "abc.DEF_1-2"), current_settings)
    assert seen == (str(organization.id), str(organization.member_id), "abc.DEF_1-2")


async def test_a_system_unit_has_no_member(data: Any, organization: Any) -> None:
    seen = await in_unit(TransactionSettings.system(organization.id, "sweeper"), current_settings)
    assert seen == (str(organization.id), "", "sweeper")


async def test_a_resolver_unit_sees_no_tenant_row(data: Any, organization: Any) -> None:
    async def work() -> tuple[tuple[str, str, str], int, Any]:
        return (
            await current_settings(),
            await scalar("SELECT count(*) FROM baton.members"),
            await scalar("SELECT baton.baton_organization_by_slug(:slug)", slug=organization.slug),
        )

    seen, members, resolved = await in_unit(TransactionSettings.resolver("login"), work)
    assert seen == ("", "", "login")
    assert members == 0
    assert resolved == organization.id


async def test_an_authenticated_request_sets_its_principal_and_request_id(data: Any, organization: Any) -> None:
    attributes = {"baton.org_id": str(organization.id), "baton.member_id": str(organization.member_id)}
    with request_of(attributes, "req-0123456789abcdef"):
        async with TransactionTemplate().transaction():
            seen = await current_settings()
            visible = await scalar("SELECT count(*) FROM baton.organizations")
    assert seen == (str(organization.id), str(organization.member_id), "req-0123456789abcdef")
    assert visible == 1


async def test_a_service_account_request_has_no_member_and_a_bad_request_id_is_replaced(
    data: Any, organization: Any
) -> None:
    with request_of({"baton.org_id": str(organization.id)}, "not a valid id!"):
        async with TransactionTemplate().transaction():
            org, member, request_id = await current_settings()
    assert (org, member) == (str(organization.id), "")
    assert request_id.startswith("req-")
    assert len(request_id) == 20


async def test_a_read_auto_unit_of_a_request_reads_under_its_organization(data: Any, organization: Any) -> None:
    """A repository read outside any boundary runs in a read auto unit; the customizer makes it a transaction."""
    members = Repository(MemberModel)
    attributes = {"baton.org_id": str(organization.id), "baton.member_id": str(organization.member_id)}
    with request_of(attributes, "req-1"):
        inside = await members.count()
    outside = await members.count()
    assert (inside, outside) == (1, 0)


async def test_bound_settings_win_over_the_request(data: Any, organization: Any, other_organization: Any) -> None:
    attributes = {"baton.org_id": str(other_organization.id)}
    with request_of(attributes, "req-1"):
        seen = await in_unit(TransactionSettings.system(organization.id, "job"), current_settings)
    assert seen[0] == str(organization.id)


async def test_the_settings_end_with_their_transaction(data: Any, organization: Any) -> None:
    await in_unit(settings_for(organization), current_settings)
    async with TransactionTemplate().transaction():  # a pooled connection, nothing bound, no request
        leftover = await scalar("SELECT coalesce(current_setting('baton.org_id', true), '')")
        visible = await scalar("SELECT count(*) FROM baton.organizations")
    assert (leftover, visible) == ("", 0)


async def test_an_organization_that_is_not_a_uuid_never_reaches_sql(data: Any) -> None:
    forged = TransactionSettings("00000000-0000-0000-0000-000000000000' OR true --", None, "r1")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="UUID"):
        await in_unit(forged, current_settings)


async def fail_with(code: str) -> None:
    await scalar(f"DO $$ BEGIN RAISE EXCEPTION 'injected' USING ERRCODE = '{code}'; END $$")


@pytest.mark.parametrize(
    ("code", "failure"), [("40001", SerializationFailure), ("40P01", DeadlockDetected), ("55P03", LockNotAvailable)]
)
async def test_serialization_failures_deadlocks_and_lock_timeouts_are_retried(
    data: Any, sleeps: RecordedSleeps, organization: Any, code: str, failure: type[Exception]
) -> None:
    attempts = 0
    raised: list[type[Exception]] = []

    async def work() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            try:
                await fail_with(code)
            except Exception as error:
                raised.append(type(error))
                raise
        return "done"

    assert await in_unit(settings_for(organization), work) == "done"
    assert attempts == 3
    assert raised == [failure, failure]
    assert len(sleeps.delays) == 2
    assert 0.005 <= sleeps.delays[0] <= 0.015
    assert 0.020 <= sleeps.delays[1] <= 0.060


async def test_after_three_retries_the_service_is_busy(data: Any, sleeps: RecordedSleeps, organization: Any) -> None:
    attempts = 0

    async def work() -> None:
        nonlocal attempts
        attempts += 1
        await fail_with("40001")

    with pytest.raises(ServiceUnavailableException) as raised:
        await in_unit(settings_for(organization), work)
    assert attempts == RETRY_ATTEMPTS == 4
    assert len(sleeps.delays) == 3
    assert 0.080 <= sleeps.delays[2] <= 0.240
    assert (raised.value.code, raised.value.context) == ("unavailable", {"retry_after": 1})
    assert sqlstate(raised.value) == "40001"


async def test_other_errors_are_raised_at_once(data: Any, sleeps: RecordedSleeps, organization: Any) -> None:
    attempts = 0

    async def work() -> None:
        nonlocal attempts
        attempts += 1
        await scalar(
            "INSERT INTO baton.labels (org_id, id, name) VALUES (:org, :id, 'twice'), (:org, :other, 'twice')",
            org=organization.id,
            id=uuid.uuid4(),
            other=uuid.uuid4(),
        )

    with pytest.raises(DataIntegrityException):
        await in_unit(settings_for(organization), work)
    assert (attempts, sleeps.delays) == (1, [])


async def test_a_retry_starts_from_a_rolled_back_transaction(
    data: Any, sleeps: RecordedSleeps, organization: Any
) -> None:
    label = uuid.uuid4()
    attempts = 0

    async def work() -> int:
        nonlocal attempts
        attempts += 1
        await scalar(
            "INSERT INTO baton.labels (org_id, id, name) VALUES (:org, :id, :name)",
            org=organization.id,
            id=uuid.uuid4(),
            name=f"retried-{label}",
        )
        if attempts == 1:
            await fail_with("40001")
        return int(await scalar("SELECT count(*) FROM baton.labels WHERE name = :name", name=f"retried-{label}"))

    assert await in_unit(settings_for(organization), work) == 1


async def test_a_real_deadlock_is_retried_until_both_commands_succeed(data: Any, organization: Any) -> None:
    first, second = uuid.uuid4(), uuid.uuid4()

    async def setup() -> None:
        await scalar(
            "INSERT INTO baton.labels (org_id, id, name) VALUES (:org, :a, :na), (:org, :b, :nb)",
            org=organization.id,
            a=first,
            b=second,
            na=f"a-{first}",
            nb=f"b-{second}",
        )

    await in_unit(settings_for(organization), setup)
    holds = {first: asyncio.Event(), second: asyncio.Event()}

    async def touch(label: uuid.UUID, color: str) -> None:
        await scalar(
            "UPDATE baton.labels SET color = :c WHERE org_id = :o AND id = :i", c=color, o=organization.id, i=label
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
        in_unit(settings_for(organization), crossing(first, second)),
        in_unit(settings_for(organization), crossing(second, first)),
    )

    async def colors() -> int:
        return int(
            await scalar(
                "SELECT count(*) FROM baton.labels WHERE org_id = :o AND id IN (:a, :b) AND color IS NOT NULL",
                o=organization.id,
                a=first,
                b=second,
            )
        )

    assert await in_unit(settings_for(organization), colors) == 2


class Nested:
    @transactional
    async def inner(self) -> int:
        return int(await scalar("SELECT txid_current()"))

    @retry_transient
    @transactional
    async def outer(self) -> tuple[int, int]:
        return int(await scalar("SELECT txid_current()")), await self.inner()


async def test_a_nested_boundary_joins_the_open_unit(data: Any, organization: Any) -> None:
    with bind_transaction_settings(settings_for(organization)):
        mine, inner = await Nested().outer()
    assert mine == inner


class AcrossOrganizations:
    """A command whose work binds another organization's settings inside its own open unit."""

    def __init__(self, other: TransactionSettings) -> None:
        self._other = other

    @transactional
    async def inner(self) -> tuple[str, str, str]:
        return await current_settings()

    @retry_transient
    @transactional
    async def outer(self) -> tuple[str, str, str]:
        with bind_transaction_settings(self._other):
            return await self.inner()


async def test_a_nested_run_for_another_organization_is_refused(
    data: Any, organization: Any, other_organization: Any
) -> None:
    command = AcrossOrganizations(settings_for(other_organization))
    with (
        bind_transaction_settings(settings_for(organization)),
        pytest.raises(IllegalTransactionStateError, match="another organization"),
    ):
        await command.outer()


async def test_a_request_unit_refuses_another_organization_bound_inside_it(
    data: Any, organization: Any, other_organization: Any
) -> None:
    attributes = {"baton.org_id": str(organization.id), "baton.member_id": str(organization.member_id)}
    with request_of(attributes, "req-1"):
        async with TransactionTemplate().transaction():
            with (
                pytest.raises(IllegalTransactionStateError, match="another organization"),
                bind_transaction_settings(settings_for(other_organization)),
            ):
                pass


async def test_a_nested_run_for_the_same_caller_joins_the_open_unit(data: Any, organization: Any) -> None:
    command = AcrossOrganizations(settings_for(organization, "req-2"))
    with bind_transaction_settings(settings_for(organization)):
        seen = await command.outer()
    assert seen == (str(organization.id), str(organization.member_id), "req-1")


async def test_a_read_only_unit_refuses_writes_without_retrying(
    data: Any, sleeps: RecordedSleeps, organization: Any
) -> None:
    async def write() -> None:
        await scalar(
            "INSERT INTO baton.labels (org_id, id, name) SELECT CAST(:org AS uuid), gen_random_uuid(), 'ro'",
            org=organization.id,
        )

    with pytest.raises(DBAPIError) as raised:
        await in_unit(settings_for(organization), write, read_only=True)
    assert sqlstate(raised.value) == "25006"
    assert sleeps.delays == []


async def test_a_snapshot_unit_is_repeatable_read_and_read_only(data: Any, organization: Any) -> None:
    async def levels() -> tuple[str, str]:
        return await scalar("SHOW transaction_isolation"), await scalar("SHOW transaction_read_only")

    assert await in_unit(settings_for(organization), levels, snapshot=True) == ("repeatable read", "on")
    assert await in_unit(settings_for(organization), levels) == ("read committed", "off")


async def test_before_commit_callbacks_run_once_each_in_order_inside_the_transaction(
    data: Any, organization: Any
) -> None:
    ran: list[str] = []
    marker = f"bc-{uuid.uuid4().hex[:12]}"

    def callback(name: str) -> Any:
        async def run() -> None:
            ran.append(name)
            await scalar(
                "INSERT INTO baton.labels (org_id, id, name) VALUES (:org, gen_random_uuid(), :name)",
                org=organization.id,
                name=f"{marker}-{name}",
            )

        return run

    async def work() -> None:
        before_commit("first", callback("first"))
        before_commit("second", callback("second"))
        before_commit("first", callback("first again"))
        assert ran == []

    await in_unit(settings_for(organization), work)
    count = await in_unit(
        settings_for(organization),
        lambda: scalar("SELECT count(*) FROM baton.labels WHERE name LIKE :m", m=f"{marker}%"),
    )
    assert (ran, count) == (["first", "second"], 2)


async def test_before_commit_callbacks_do_not_run_when_the_unit_rolls_back(data: Any, organization: Any) -> None:
    ran: list[str] = []

    async def record() -> None:
        ran.append("ran")

    async def work() -> None:
        before_commit("never", record)
        raise LookupError("the command failed")

    with pytest.raises(LookupError):
        await in_unit(settings_for(organization), work)
    assert ran == []


async def test_before_commit_outside_a_unit_is_refused(data: Any) -> None:
    async def nothing() -> None:
        return None

    with pytest.raises(IllegalTransactionStateError):
        before_commit("orphan", nothing)
