"""What the job does with a due request, on in-memory ports: the export document, its counted tries and its lease,
the erasure in its order, the expiry of an unused window, a legal hold, a request another unit holds; the retention
cutoff, and a retention refused in one organization, which ends the run failed once the others ran."""

import datetime as dt
import json
import uuid

import pytest

from baton_server.privacy.application.jobs import DataRequestJobs, DataRequestRetentionError, months_before
from baton_server.privacy.application.services import DataRequestService
from baton_server.privacy.application.work import DataRequestWork, ExportDue, Outcome
from baton_server.privacy.domain.processing import CATEGORIES
from baton_server.privacy.domain.requests import EXPORT_LEASE, DataRequest, RequestKind, RequestState
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.privacy.fakes import ORG, MemberRow, World, member, person
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.unit.shared.transactions import memory_transactions

ANA = person("ana")
ADA = person("ada", role=OrgRole.ADMIN, stepped_up=START + dt.timedelta(minutes=10))


@pytest.fixture
def world() -> World:
    return World()


def work(world: World) -> DataRequestWork:
    return DataRequestWork(
        world.requests,
        world.people,
        world.profiles,
        world.source_list(),
        world.sweep,
        world.notices,
        world.journal,
        world.clock,
    )


def service(world: World) -> DataRequestService:
    return DataRequestService(world.requests, world.people, world.notices, world.journal, world.clock)


async def exported(world: World, request_id: uuid.UUID) -> Outcome:
    """The job's three units of an export: find it due, read the member's data, store it."""
    due = await work(world).process(ORG, request_id)
    assert isinstance(due, ExportDue), due
    document = await work(world).document(ORG, due.member_id)
    return await work(world).finish_export(ORG, request_id, document)


async def approved_erasure(world: World) -> DataRequest:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    world.people.people[member("ana")] = MemberRow("deactivated")  # an erasure is approved once deactivated (D579)
    return await service(world).answer(ADA, request.id, approve=True, reason=None)


@pytest.mark.parametrize("category", ["inbox", "person_confirmations"])
def test_every_category_needs_a_source(world: World, category: str) -> None:
    sources = [source for source in world.source_list() if source.category != category]
    with pytest.raises(ValueError, match=category):
        DataRequestWork(
            world.requests,
            world.people,
            world.profiles,
            sources,
            world.sweep,
            world.notices,
            world.journal,
            world.clock,
        )


async def test_an_export_holds_the_member_the_processing_and_only_their_records(world: World) -> None:
    world.sources["texts"].by_member[member("ana")] = [{"id": "txt_ana", "body": "my note"}]
    world.sources["texts"].by_member[member("ben")] = [{"id": "txt_ben", "body": "not mine"}]
    world.people.organization_row.retention_months = 24
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    world.clock.advance(minutes=5)

    assert await exported(world, request.id) is Outcome.EXPORTED

    document = json.loads(world.requests.artifacts[request.id])
    assert (document["format"], document["v"], document["generated_at"]) == (
        "baton-member-export",
        1,
        "2026-12-21T10:05:00.000000Z",
    )
    assert document["member"]["display_name"] == "Ana"
    assert list(document["data"]) == list(CATEGORIES)
    assert document["data"]["texts"] == [{"id": "txt_ana", "body": "my note"}]
    retention = {row["category"]: row["retention"] for row in document["processing"]["categories"]}
    assert retention["sessions"] == "2 years; a legal hold stops removal"
    stored = world.requests.rows[request.id]
    assert (stored.state, stored.completed_at, stored.download_until) == (
        RequestState.COMPLETED,
        START + dt.timedelta(minutes=5),
        START + dt.timedelta(hours=24, minutes=5),
    )
    assert world.types()[-1] == "data_request.completed"
    assert world.entries()[-1].attribution.trust.value == "system"
    assert [n.summary for n in world.notices.sent] == [
        "Your copy of your data is ready: download it from Your data within 24 hours."
    ]


async def test_a_document_another_unit_stored_first_is_not_stored_again(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    due = await work(world).process(ORG, request.id)
    assert due == ExportDue(member("ana"), START + EXPORT_LEASE)
    first = await work(world).document(ORG, member("ana"))
    assert await work(world).finish_export(ORG, request.id, first) is Outcome.EXPORTED
    stored = world.requests.artifacts[request.id]
    world.clock.advance(minutes=1)
    late = await work(world).document(ORG, member("ana"))

    assert await work(world).finish_export(ORG, request.id, late) is Outcome.NOTHING
    assert world.requests.artifacts[request.id] == stored
    assert world.types().count("data_request.completed") == 1
    assert len(world.notices.sent) == 1


async def failed_try(world: World, request_id: uuid.UUID) -> Outcome:
    """One pass whose read fails: the take counts the try, the read fails, the job releases the export."""
    due = await work(world).process(ORG, request_id)
    assert isinstance(due, ExportDue), due
    return await work(world).failed_try(ORG, request_id, due.lease_end)


async def test_an_export_whose_tries_fail_five_times_ends_failed_and_the_member_may_ask_again(world: World) -> None:
    """AC-463: A failing export ends failed and the member is told."""
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    outcomes = [await failed_try(world, request.id) for _ in range(5)]

    assert outcomes == [Outcome.RETRIED] * 4 + [Outcome.FAILED]
    stored = world.requests.rows[request.id]
    assert (stored.state, stored.attempts, stored.completed_at, stored.lease_end) == (
        RequestState.FAILED,
        5,
        None,
        None,
    )
    failed = world.entries()[-1]
    assert (failed.type, failed.payload, failed.attribution.trust.value) == (
        "data_request.failed",
        {"kind": "export", "member": str(member("ana"))},
        "system",
    )
    assert world.types().count("data_request.failed") == 1
    assert [n.summary for n in world.notices.sent] == [
        "Your copy of your data could not be prepared: ask for a new one from Your data."
    ]
    assert await work(world).failed_try(ORG, request.id, START + EXPORT_LEASE) is Outcome.NOTHING
    assert await work(world).process(ORG, request.id) is Outcome.NOTHING
    again = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    assert (again.state, again.attempts) == (RequestState.REQUESTED, 0)


async def test_a_failed_try_waits_for_a_unit_that_holds_the_row_and_releases_the_lease(world: World) -> None:
    """Another replica's unit holds the row for a moment: the failed try waits for it rather than skip it, so the
    lease goes and the next pass tries again at once (test_data_requests_flow.py shows the wait on PostgreSQL)."""
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    due = await work(world).process(ORG, request.id)
    assert isinstance(due, ExportDue), due
    world.requests.held.add(request.id)

    assert await work(world).failed_try(ORG, request.id, due.lease_end) is Outcome.RETRIED
    stored = world.requests.rows[request.id]
    assert (stored.attempts, stored.lease_end) == (1, None)


async def test_a_failed_try_past_its_lease_leaves_the_next_takes_lease_alone(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    first = await work(world).process(ORG, request.id)
    assert isinstance(first, ExportDue), first
    world.clock.advance(minutes=12)
    second = await work(world).process(ORG, request.id)
    assert isinstance(second, ExportDue), second

    assert await work(world).failed_try(ORG, request.id, first.lease_end) is Outcome.NOTHING
    stored = world.requests.rows[request.id]
    assert (stored.attempts, stored.lease_end) == (2, START + dt.timedelta(minutes=12) + EXPORT_LEASE)
    assert await world.requests.due(ORG, await world.clock.now(), 50) == []


async def test_an_approved_erasure_runs_identity_then_the_sweep_then_drops_the_members_exports(world: World) -> None:
    export = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    await exported(world, export.id)
    await service(world).ask(ANA, RequestKind.EXPORT, None, "a second copy")
    request = await approved_erasure(world)

    assert await work(world).process(ORG, request.id) is Outcome.ERASED

    assert world.people.erased == [member("ana")]
    assert world.sweep.calls == [(member("ana"), "former member 1")]
    assert export.id not in world.requests.artifacts
    assert world.requests.rows[export.id].download_until is None
    assert all(text_id in world.store.erased for text_id in world.store.texts)
    assert world.requests.rows[request.id].state is RequestState.COMPLETED
    completed = world.entries()[-1]
    assert (completed.type, completed.payload) == (
        "data_request.completed",
        {"kind": "erasure", "member": str(member("ana"))},
    )


async def test_a_legal_hold_keeps_an_approved_erasure_waiting(world: World) -> None:
    request = await approved_erasure(world)
    world.people.organization_row.legal_hold = True
    assert await work(world).process(ORG, request.id) is Outcome.HELD
    assert world.requests.rows[request.id].state is RequestState.APPROVED
    assert world.people.erased == []
    world.people.organization_row.legal_hold = False
    assert await work(world).process(ORG, request.id) is Outcome.ERASED


async def test_a_requested_erasure_is_not_run(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    assert await work(world).process(ORG, request.id) is Outcome.NOTHING
    assert world.people.erased == []


async def test_a_request_another_unit_holds_is_left_to_it(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    world.requests.held.add(request.id)
    assert await work(world).process(ORG, request.id) is Outcome.NOTHING
    assert world.requests.rows[request.id].state is RequestState.REQUESTED


async def test_an_unused_window_expires_with_its_artifact_and_is_journaled(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.EXPORT, None, None)
    await exported(world, request.id)
    world.clock.advance(hours=23)
    assert await world.requests.due(ORG, await world.clock.now(), 50) == []
    world.clock.advance(hours=1)
    assert await world.requests.due(ORG, await world.clock.now(), 50) == [request.id]

    assert await work(world).process(ORG, request.id) is Outcome.EXPIRED

    assert request.id not in world.requests.artifacts
    assert world.requests.rows[request.id].download_until is None
    assert world.types()[-1] == "data_request.expired"
    assert await work(world).process(ORG, request.id) is Outcome.NOTHING


@pytest.mark.parametrize(
    ("moment", "months", "cutoff"),
    [
        (dt.datetime(2027, 3, 31, 3, 40, tzinfo=dt.UTC), 1, dt.datetime(2027, 2, 28, 3, 40, tzinfo=dt.UTC)),
        (dt.datetime(2028, 3, 31, 3, 40, tzinfo=dt.UTC), 1, dt.datetime(2028, 2, 29, 3, 40, tzinfo=dt.UTC)),
        (dt.datetime(2027, 1, 15, tzinfo=dt.UTC), 13, dt.datetime(2025, 12, 15, tzinfo=dt.UTC)),
        (dt.datetime(2027, 12, 15, tzinfo=dt.UTC), 120, dt.datetime(2017, 12, 15, tzinfo=dt.UTC)),
    ],
    ids=["month-end", "leap-year", "across-years", "ten-years"],
)
def test_the_retention_cutoff_counts_calendar_months(moment: dt.datetime, months: int, cutoff: dt.datetime) -> None:
    assert months_before(moment, months) == cutoff


class NoExportReads:
    """The export's read-only snapshot, which the retention never opens."""

    async def lift_timeouts(self) -> None:
        return None


REFUSED_ORG = uuid.UUID("0193e2a4-0000-7000-8000-000000000001")
"""An organization the night's order visits before the world's own."""


async def test_retention_refused_in_one_organization_removes_the_others_requests_and_then_ends_failed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An organization whose deletes the database refuses keeps its finished requests for the next night; the
    organizations after it in the night's order still lose theirs, and the run then ends failed, naming only the
    organizations it could not clean, so a night where every organization fails never reads as a success."""
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    await service(world).answer(ADA, request.id, approve=False, reason="Your records are under audit.")
    world.clock.advance(days=430)  # asked for longer ago than the 13 months the organization keeps
    delete = world.requests.delete_finished_before

    async def organization_ids() -> list[uuid.UUID]:
        return [REFUSED_ORG, ORG]

    async def refusing(org_id: uuid.UUID, cutoff: dt.datetime) -> int:
        if org_id == REFUSED_ORG:
            raise PermissionError("permission denied for table data_requests")
        return await delete(org_id, cutoff)

    monkeypatch.setattr(world.people, "organization_ids", organization_ids)
    monkeypatch.setattr(world.requests, "delete_finished_before", refusing)
    jobs = DataRequestJobs(work(world), world.requests, world.people, NoExportReads(), world.clock)

    expected = r"data request retention failed for 1 of 2 organizations \(1 requests removed from the others\)"
    with memory_transactions(), pytest.raises(DataRequestRetentionError, match=expected) as failed:
        await jobs.retain()

    assert failed.value.failed == (REFUSED_ORG,)
    assert str(ORG) not in str(failed.value)
    assert request.id not in world.requests.rows
