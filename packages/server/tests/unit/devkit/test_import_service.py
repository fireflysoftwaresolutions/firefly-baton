"""The import jobs on in-memory ports, fed the records the importer makes of its fixture repository: each record
applies once by source id and version (R32.5), a dry run writes nothing (R32.7), the audit chain is checked again
(C-MG-01, AB-65), secrets are redacted and counted on the server too (R32.10), and only an admin with a recent
sign-in maps identities to other members (C-MG-02)."""

from __future__ import annotations

import copy
import hashlib
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.integration.devkit.service import ImportService, public
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.unit.devkit.fakes import (
    ANA_ID,
    BEN_ID,
    MemoryImports,
    RecordingJournal,
    RecordingTargets,
    fixture_records,
    principal,
    provider,
)
from packages.server.tests.unit.shared.clock import FixedClock

ANA = "ana@m-a1b2c3d4"
BEN = "ben@m-e5f6g7h8"


class World:
    def __init__(self) -> None:
        self.store = MemoryImports()
        self.targets = RecordingTargets({ANA: ANA_ID})
        self.journal = RecordingJournal()
        self.store.undo_with(self.targets, self.journal)
        self.service = ImportService(self.store, provider(self.targets), self.journal, FixedClock())

    async def run(
        self,
        records: list[dict[str, Any]],
        *,
        dry_run: bool = False,
        who: Any = None,
        identity_map: dict[str, dict[str, str]] | None = None,
        size: int = 500,
    ) -> dict[str, Any]:
        caller = who or principal()
        row = await self.service.create(
            caller, source_ref="devkit:abc", source_commit=None, dry_run=dry_run, identity_map=identity_map or {}
        )
        report: dict[str, Any] = {}
        for start in range(0, len(records), size):
            report = await self.service.batch(caller, row.id, records[start : start + size])
        await self.service.complete(caller, row.id)
        return report


@pytest.fixture
def world() -> World:
    return World()


def counts(report: dict[str, Any], outcome: str) -> dict[str, int]:
    return {kind: c[outcome] for kind, c in report["counts"].items() if c.get(outcome)}


async def test_a_first_import_applies_every_record_once(world: World) -> None:
    report = await world.run(fixture_records())
    assert counts(report, "created") == {
        "audit_record": 6,
        "delivery_policy": 1,
        "initiative": 1,
        "item": 4,
        "lesson": 3,
        "note": 3,
        "operation": 2,
        "plan": 5,
        "project": 3,
        "session_line": 4,
    }
    assert len(world.store.records) == 32
    assert len(world.journal.of_type("imported.audit_record")) == 6


async def test_a_second_import_of_the_same_repository_changes_nothing(world: World) -> None:
    await world.run(fixture_records())
    calls, entries = len(world.targets.calls), len(world.journal.of_type("imported.audit_record"))
    report = await world.run(fixture_records())
    assert counts(report, "created") == {}
    assert sum(counts(report, "unchanged").values()) == 32
    assert (len(world.targets.calls), len(world.journal.of_type("imported.audit_record"))) == (calls, entries)


async def test_a_newer_version_updates_and_an_older_one_is_skipped(world: World) -> None:
    records = fixture_records()
    await world.run(records)
    item = next(r for r in records if r["source_id"] == "item:T-iabc00aaaaaa")
    newer = {**copy.deepcopy(item), "source_version": 4}
    newer["payload"]["title"] = "Refund endpoint, cards"
    older = {**copy.deepcopy(item), "source_version": 2}
    older["payload"]["title"] = "An old title"
    report = await world.run([newer, older])
    assert report["counts"]["item"] == {"created": 0, "updated": 1, "unchanged": 0, "skipped": 1}
    assert world.targets.calls[-1][3]["title"] == "Refund endpoint, cards"
    assert report["problems"] == [
        {"source_id": "item:T-iabc00aaaaaa", "message": "version 2 is not newer than the imported version 4"}
    ]


async def test_a_dry_run_plans_every_record_and_writes_nothing_but_its_report(world: World) -> None:
    report = await world.run(fixture_records(), dry_run=True)
    assert sum(counts(report, "created").values()) == 32
    assert world.targets.calls == []
    assert world.store.records == {}
    assert world.journal.of_type("imported.audit_record") == []
    assert report["unmapped_identities"] == [ANA, BEN]


async def test_a_dry_run_reports_the_refusals_the_import_meets() -> None:
    dry, real = World(), World()
    for world in (dry, real):
        world.targets.refuse.add("project:globex/billing")
    planned = await dry.run(fixture_records(), dry_run=True)
    done = await real.run(fixture_records())
    assert planned["counts"] == done["counts"]
    assert planned["problems"] == done["problems"]
    assert done["counts"]["project"]["skipped"] == 1
    assert dry.targets.calls == []
    assert dry.store.records == {}


async def test_a_dry_run_in_many_batches_resolves_the_projects_an_earlier_batch_planned() -> None:
    dry, real = World(), World()
    for world in (dry, real):
        world.targets.refuse.add("lesson:L-iabc00gggggg")
    planned = await dry.run(fixture_records(), dry_run=True, size=2)
    done = await real.run(fixture_records(), size=2)
    assert planned["counts"] == done["counts"]
    assert planned["problems"] == done["problems"]
    assert [p["source_id"] for p in done["problems"]] == ["lesson:L-iabc00gggggg"]
    assert (planned["counts"]["item"]["created"], planned["counts"]["note"]["created"]) == (4, 3)
    assert dry.targets.calls == []
    assert dry.targets.placeholders == {}


async def test_changelog_actors_become_member_ids_and_unmapped_ones_placeholders(world: World) -> None:
    report = await world.run(fixture_records(), identity_map={ANA: {"member": encode("mbr", ANA_ID)}})
    _, target, scope, _, assignee = world.targets.of("item:T-iabc00aaaaaa")
    assert assignee == ANA_ID
    assert [h.original_member for h in target.history] == [
        world.targets.placeholders[BEN],
        world.targets.placeholders[BEN],
        ANA_ID,
    ]
    assert target.original_member == world.targets.placeholders[BEN]  # created_by
    assert scope is not None
    assert scope.project_id == world.targets.projects["globex/billing"]
    assert ANA not in str(world.journal.of_type("imported.audit_record"))
    assert report["unmapped_identities"] == [BEN]


async def test_every_call_is_attributed_to_the_importing_member_with_trust_imported(world: World) -> None:
    await world.run(fixture_records())
    principals = [call[1].principal for call in world.targets.calls] + world.journal.principals
    assert {(p.member_id, p.trust.value) for p in principals} == {(ANA_ID, "imported")}


async def test_an_edited_audit_record_refuses_its_batch(world: World) -> None:
    records = fixture_records()
    forged = next(r for r in records if r["kind"] == "audit_record")
    forged["payload"]["record"]["action"] = "task.delete"
    caller = principal()
    row = await world.service.create(
        caller, source_ref="devkit:abc", source_commit=None, dry_run=False, identity_map={}
    )
    with pytest.raises(Conflict) as refused:
        await world.service.batch(caller, row.id, records)
    assert refused.value.slug is ProblemType.IMPORT_CHAIN_BROKEN
    assert refused.value.extensions["source_id"] == forged["source_id"]
    assert world.targets.calls == []


async def test_an_audit_record_that_skips_the_one_before_it_refuses_its_batch(world: World) -> None:
    audit = [r for r in fixture_records() if r["kind"] == "audit_record" and r["payload"]["chain"].startswith("ana")]
    caller = principal()
    row = await world.service.create(
        caller, source_ref="devkit:abc", source_commit=None, dry_run=False, identity_map={}
    )
    await world.service.batch(caller, row.id, audit[:2])
    with pytest.raises(Conflict) as refused:
        await world.service.batch(caller, row.id, [audit[3]])
    assert (refused.value.slug, refused.value.extensions["position"]) == (ProblemType.IMPORT_CHAIN_BROKEN, 4)


async def test_a_record_whose_project_was_never_imported_is_skipped_alone(world: World) -> None:
    records = [r for r in fixture_records() if r["kind"] != "project"]
    report = await world.run(records)
    notes = [p for p in report["problems"] if p["source_id"].startswith("note:")]
    assert notes[0]["message"] == "its project “_local/market-study” was not imported"
    assert report["counts"]["note"]["skipped"] == 3
    assert report["counts"]["operation"]["created"] == 2


async def test_a_refused_record_rolls_back_only_itself(world: World) -> None:
    world.targets.refuse.add("lesson:L-iabc00gggggg")
    report = await world.run(fixture_records())
    assert report["counts"]["lesson"] == {"created": 2, "updated": 0, "unchanged": 0, "skipped": 1}
    assert world.store.rolled_back == 1
    assert ("lesson:L-iabc00gggggg", 1) not in world.store.records
    assert {"source_id": "lesson:L-iabc00gggggg", "message": "refused: The target refused the record."} in report[
        "problems"
    ]


async def test_the_server_redacts_a_secret_the_importer_missed_and_counts_both(world: World) -> None:
    records = fixture_records()
    item = next(r for r in records if r["source_id"] == "item:T-iabc00aaaaaa")
    item["payload"]["body"] = "key " + "ghp_" + "Z" * 36 + " and an earlier [redacted:aws-access-token]"
    report = await world.run(records)
    body = world.targets.of("item:T-iabc00aaaaaa")[3]["body"]
    assert body == "key [redacted:github-pat] and an earlier [redacted:aws-access-token]"
    assert report["secrets_redacted"] == 2


async def test_imported_history_older_than_retention_is_counted(world: World) -> None:
    records = fixture_records()
    item = next(r for r in records if r["source_id"] == "item:T-iabc00aaaaaa")
    item["changelog"][0]["at"] = "2025-01-01T00:00:00Z"
    report = await world.run(records)
    assert report["older_than_retention"] == 1


async def test_the_importers_own_lessons_are_counted_confirmed_and_agents_lessons_not(world: World) -> None:
    caller = principal()
    row = await world.service.create(
        caller, source_ref="devkit:abc", source_commit=None, dry_run=False, identity_map={}
    )
    await world.service.batch(caller, row.id, fixture_records())
    done = await world.service.complete(caller, row.id)
    # Ana's archived lesson is hers; her other one an agent wrote; Ben's maps to a placeholder.
    assert (done.report["counts"]["lesson"]["confirmed"], done.report["counts"]["lesson"]["unconfirmed"]) == (1, 2)
    assert "_state" not in public(done.report)
    completed = world.journal.of_type("import.completed")[0]
    assert completed["counts"]["lesson"] == 3


async def test_mapping_another_member_needs_an_admin_with_a_recent_sign_in(world: World) -> None:
    other = {BEN: {"member": encode("mbr", BEN_ID)}}
    with pytest.raises(Forbidden):
        await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=other)
    with pytest.raises(Forbidden) as stale:
        await world.service.create(
            principal(admin=True), source_ref="r", source_commit=None, dry_run=False, identity_map=other
        )
    assert stale.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED
    row = await world.service.create(
        principal(admin=True, stepped_up=True), source_ref="r", source_commit=None, dry_run=False, identity_map=other
    )
    assert row.state == "open"
    member = encode("mbr", BEN_ID)
    expected = hashlib.sha256(
        b"baton-identity-map-v1\n" + ('{"ben@m-e5f6g7h8":{"member":"' + member + '"}}').encode()
    ).hexdigest()
    assert world.journal.of_type("import.started")[0]["identity_map_sha256"] == expected


async def test_only_its_starter_or_an_admin_sees_and_feeds_an_import(world: World) -> None:
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=True, identity_map={})
    with pytest.raises(NotFound):
        await world.service.batch(principal(BEN_ID), row.id, fixture_records()[:1])
    assert (await world.service.get(principal(BEN_ID, admin=True), row.id)).id == row.id
    assert [r.id for r in (await world.service.page(principal(BEN_ID), _page())).items] == []


async def test_a_completed_import_takes_no_more_batches(world: World) -> None:
    caller = principal()
    row = await world.service.create(caller, source_ref="r", source_commit=None, dry_run=True, identity_map={})
    await world.service.complete(caller, row.id)
    with pytest.raises(Conflict):
        await world.service.batch(caller, row.id, fixture_records()[:1])


async def test_a_second_open_import_is_refused(world: World) -> None:
    await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=True, identity_map={})
    with pytest.raises(Conflict):
        await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=True, identity_map={})


def _page() -> PageRequest:
    return PageRequest.of(None, None)


ANA_MONTH = "audit/ana@m-a1b2c3d4/2026-11.jsonl"
BEN_MONTH = "audit/ben@m-e5f6g7h8/2026-11.jsonl"


async def open_with_breaks(world: World, breaks: list[dict[str, Any]], *, dry_run: bool = False) -> Any:
    return await world.service.create(
        principal(), source_ref="devkit:abc", source_commit=None, dry_run=dry_run, identity_map={}, chain_breaks=breaks
    )


async def test_the_report_keeps_the_chain_breaks_the_importer_sent_in_file_order(world: World) -> None:
    breaks = [
        {"file": BEN_MONTH, "first_bad_line": 2, "kind": "edited"},
        {"file": ANA_MONTH, "first_bad_line": 0, "kind": "unreadable"},
    ]
    row = await open_with_breaks(world, breaks)
    report = await world.service.batch(principal(), row.id, [r for r in fixture_records() if r["kind"] == "project"])
    assert report["chain_breaks"] == [breaks[1], breaks[0]]
    assert public((await world.service.complete(principal(), row.id)).report)["chain_breaks"] == [breaks[1], breaks[0]]


@pytest.mark.parametrize("dry_run", [False, True])
async def test_an_audit_record_at_or_after_a_reported_break_refuses_its_batch(world: World, dry_run: bool) -> None:
    audit = [r for r in fixture_records() if r["source_file"] == ANA_MONTH]
    assert [r["payload"]["line"] for r in audit] == [1, 3]
    row = await open_with_breaks(world, [{"file": ANA_MONTH, "first_bad_line": 3, "kind": "unlinked"}], dry_run=dry_run)
    with pytest.raises(Conflict) as refused:
        await world.service.batch(principal(), row.id, audit)
    assert refused.value.slug is ProblemType.IMPORT_CHAIN_BROKEN
    assert refused.value.extensions == {"source_id": audit[1]["source_id"], "file": ANA_MONTH, "first_bad_line": 3}
    report = await world.service.batch(principal(), row.id, audit[:1])
    assert report["counts"]["audit_record"]["created"] == 1


async def test_an_unreadable_file_refuses_every_audit_record_of_it_and_no_other(world: World) -> None:
    records = fixture_records()
    row = await open_with_breaks(world, [{"file": ANA_MONTH, "first_bad_line": 0, "kind": "unreadable"}])
    first = next(r for r in records if r["source_file"] == ANA_MONTH)
    with pytest.raises(Conflict):
        await world.service.batch(principal(), row.id, [first])
    report = await world.service.batch(principal(), row.id, [r for r in records if r["source_file"] == BEN_MONTH])
    assert report["counts"]["audit_record"]["created"] == 1


async def test_a_chain_break_that_names_no_audit_month_file_is_refused(world: World) -> None:
    with pytest.raises(ValidationFailed):
        await open_with_breaks(world, [{"file": "items/T-1.md", "first_bad_line": 1, "kind": "edited"}])
    with pytest.raises(ValidationFailed):
        await open_with_breaks(world, [{"file": ANA_MONTH, "first_bad_line": 1, "kind": "lost"}])
