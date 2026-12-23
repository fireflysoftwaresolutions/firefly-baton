"""The devkit import's store against its port, in units of a started pyfly context, on the real schema: one open
import per organization, even for concurrent opens; the job's lock, report and end; and the records applied at
most once per source version, read back at their highest version.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.problems import ProblemType
from baton_server.integration.devkit.ports import AppliedRecord, ImportStore, NewImport
from baton_server.shared.kernel.errors import Conflict
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.imports import SqlImports
from packages.server.tests.integration.units import in_unit, slice_of

imports = SqlImports()


@pytest.fixture
async def store(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlImports, pool_size=4) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "import")


def new_import(org: Any) -> NewImport:
    return NewImport(
        org_id=org.id,
        id=uuid.uuid4(),
        source_ref="fp:repo-1",
        source_commit="a" * 40,
        dry_run=False,
        identity_map={"ana@mbp": {"member": str(org.member_id)}},
        started_by_member_id=org.member_id,
    )


def test_the_context_binds_the_import_port_to_its_store(store: ApplicationContext) -> None:
    assert type(store.get_bean(ImportStore)) is SqlImports


async def test_an_organization_has_one_open_import_even_when_two_open_at_once(
    store: Any, organization: Any, other_organization: Any
) -> None:
    async def open_one() -> Any:
        return await in_unit(settings(organization), lambda: imports.open(new_import(organization)), retried=False)

    outcomes = await asyncio.gather(open_one(), open_one(), return_exceptions=True)
    opened = [outcome for outcome in outcomes if not isinstance(outcome, BaseException)]
    refused = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
    assert len(opened) == 1
    assert [type(error) for error in refused] == [Conflict]
    assert "already open" in str(refused[0])
    assert cast(Conflict, refused[0]).slug is ProblemType.IMPORT_OPEN
    other = await in_unit(settings(other_organization), lambda: imports.open(new_import(other_organization)))
    assert other.state == "open"  # another organization's import is its own
    finished = await in_unit(
        settings(organization),
        lambda: imports.finish(organization.id, opened[0].id, state="completed", report={"n": 1}),
    )
    assert (finished.state, finished.report, finished.completed_at is not None) == ("completed", {"n": 1}, True)
    again = await in_unit(settings(organization), lambda: imports.open(new_import(organization)))
    assert again.state == "open"  # a completed import makes room


async def test_a_job_is_locked_reported_and_listed_newest_first(store: Any, organization: Any) -> None:
    first = await in_unit(settings(organization), lambda: imports.open(new_import(organization)))
    await in_unit(settings(organization), lambda: imports.finish(organization.id, first.id, state="failed", report={}))
    second = await in_unit(settings(organization), lambda: imports.open(new_import(organization)))

    async def report_under_lock() -> Any:
        locked = await imports.get(organization.id, second.id, for_update=True)
        assert locked is not None
        await imports.save_report(organization.id, second.id, {"created": 3})
        return locked

    locked = await in_unit(settings(organization), report_under_lock)
    reread = await in_unit(settings(organization), lambda: imports.get(organization.id, second.id))
    assert reread is not None
    assert (locked.identity_map, reread.report) == (
        {"ana@mbp": {"member": str(organization.member_id)}},
        {"created": 3},
    )
    first_page = await in_unit(settings(organization), lambda: imports.page(organization.id, PageRequest(limit=1)))
    rest = await in_unit(
        settings(organization), lambda: imports.page(organization.id, PageRequest.of(1, first_page.next_cursor))
    )
    assert [row.id for row in [*first_page.items, *rest.items]] == [second.id, first.id]
    assert rest.next_cursor is None


async def test_applied_records_are_kept_once_per_version_and_read_at_their_highest(
    store: Any, organization: Any
) -> None:
    job = await in_unit(settings(organization), lambda: imports.open(new_import(organization)))
    target = uuid.uuid4()

    def record(source_id: str, version: int, digest: bytes) -> AppliedRecord:
        return AppliedRecord(organization.id, source_id, version, "item", target, job.id, digest)

    await in_unit(
        settings(organization),
        lambda: imports.add_records(
            [record("T-1", 1, b"\x01" * 32), record("T-1", 2, b"\x02" * 32), record("P-1", 1, b"\x03" * 32)]
        ),
    )
    await in_unit(settings(organization), lambda: imports.add_records([record("T-1", 2, b"\x09" * 32)]))  # replayed
    latest = await in_unit(
        settings(organization), lambda: imports.latest(organization.id, "devkit", ["T-1", "P-1", "L-1"])
    )
    assert {key: (value.source_version, value.content_sha256[:1]) for key, value in latest.items()} == {
        "T-1": (2, b"\x02"),  # the first write of version 2 stays
        "P-1": (1, b"\x03"),
    }


async def test_a_member_lists_the_imports_it_started(baton: Any, store: Any, organization: Any) -> None:
    bea = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Bea')",
            organization.id,
            bea,
        )
    mine = await in_unit(settings(organization), lambda: imports.open(new_import(organization)))
    await in_unit(
        settings(organization), lambda: imports.finish(organization.id, mine.id, state="completed", report={})
    )
    theirs = dataclasses.replace(new_import(organization), started_by_member_id=bea)
    await in_unit(settings(organization), lambda: imports.open(theirs))
    listed = await in_unit(
        settings(organization), lambda: imports.page(organization.id, PageRequest(), started_by=organization.member_id)
    )
    everyone = await in_unit(settings(organization), lambda: imports.page(organization.id, PageRequest()))
    assert [row.id for row in listed.items] == [mine.id]
    assert [row.id for row in everyone.items] == [theirs.id, mine.id]


async def test_a_savepoint_undoes_only_its_block_and_the_unit_goes_on(store: Any, organization: Any) -> None:
    job = await in_unit(settings(organization), lambda: imports.open(new_import(organization)))

    def record(source_id: str) -> AppliedRecord:
        return AppliedRecord(organization.id, source_id, 1, "item", uuid.uuid4(), job.id, b"\x01" * 32)

    async def refused() -> None:
        async with imports.savepoint():
            await imports.add_records([record("T-refused")])
            raise RuntimeError("refused record")

    async def batch() -> None:
        await imports.add_records([record("T-kept")])
        with pytest.raises(RuntimeError, match="refused"):
            await refused()
        await imports.add_records([record("T-after")])

    await in_unit(settings(organization), batch)
    latest = await in_unit(
        settings(organization), lambda: imports.latest(organization.id, "devkit", ["T-kept", "T-refused", "T-after"])
    )
    assert sorted(latest) == ["T-after", "T-kept"]


async def test_the_open_import_is_found_and_an_abandoned_one_makes_room(store: Any, organization: Any) -> None:
    assert await in_unit(settings(organization), lambda: imports.open_import(organization.id)) is None
    job = await in_unit(settings(organization), lambda: imports.open(new_import(organization)))
    found = await in_unit(settings(organization), lambda: imports.open_import(organization.id))
    assert found is not None
    assert (found.id, found.source_ref, found.dry_run, found.started_by_member_id) == (
        job.id,
        "fp:repo-1",
        False,
        organization.member_id,
    )

    async def refused_then_read() -> Any:
        with pytest.raises(Conflict):
            await imports.open(new_import(organization))
        return await imports.open_import(organization.id)  # the unit goes on after the refusal

    assert (await in_unit(settings(organization), refused_then_read)).id == job.id
    ended = await in_unit(
        settings(organization), lambda: imports.finish(organization.id, job.id, state="abandoned", report={"n": 2})
    )
    assert (ended.state, ended.report) == ("abandoned", {"n": 2})
    assert await in_unit(settings(organization), lambda: imports.open_import(organization.id)) is None
    assert (await in_unit(settings(organization), lambda: imports.open(new_import(organization)))).state == "open"


async def test_a_chains_head_is_the_furthest_one_its_organizations_imports_applied(
    store: Any, organization: Any, other_organization: Any
) -> None:
    """Abandoned and completed imports hold what their batches applied; a dry run and another organization hold
    nothing here (C-MG-04)."""

    def report(**chains: list[Any]) -> dict[str, Any]:
        return {"counts": {}, "_state": {"chains": {k.replace("_", "@", 1): v for k, v in chains.items()}}}

    async def ended(org: Any, state: str, value: dict[str, Any], *, dry_run: bool = False) -> None:
        job = dataclasses.replace(new_import(org), dry_run=dry_run)
        await in_unit(settings(org), lambda: imports.open(job))
        await in_unit(settings(org), lambda: imports.finish(org.id, job.id, state=state, report=value))

    await ended(organization, "completed", report(ana_mbp=[3, "c3"], ben_mbp=[2, "b2"]))
    await ended(organization, "abandoned", report(ana_mbp=[5, "a5"]))
    await ended(organization, "completed", report(ana_mbp=[9, "d9"], cid_mbp=[4, "x4"]), dry_run=True)
    await ended(organization, "completed", {"counts": {}})  # a report an older server wrote, without chains
    await ended(other_organization, "completed", report(ben_mbp=[7, "o7"]))
    heads = await in_unit(
        settings(organization), lambda: imports.chain_heads(organization.id, ["ana@mbp", "ben@mbp", "cid@mbp"])
    )
    assert heads == {"ana@mbp": (5, "a5"), "ben@mbp": (2, "b2")}
    assert await in_unit(settings(organization), lambda: imports.chain_heads(organization.id, ["ben@mbp"])) == {
        "ben@mbp": (2, "b2")
    }
