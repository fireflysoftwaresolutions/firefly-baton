"""The import jobs on in-memory ports, fed the records the importer makes of its fixture repository: each record
applies once by source id and version (R32.5), a dry run writes nothing (R32.7), the audit chain is checked again
(C-MG-01, AB-65), secrets are redacted and counted on the server too (R32.10), and only an admin with a recent
sign-in maps identities to other members (C-MG-02)."""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import datetime as dt
import hashlib
import json
from typing import Any, cast

import pytest

from baton_import import importer, plan_import, run_import
from baton_protocol.ids import decode, encode
from baton_protocol.problems import ProblemType
from baton_sdk import BatonProblemError
from baton_server.integration.devkit.appliers import approver_of
from baton_server.integration.devkit.journal import JournalImports
from baton_server.integration.devkit.ports import History, Scope
from baton_server.integration.devkit.service import ImportService, import_body, public
from baton_server.journal.application.api import Journal
from baton_server.journal.application.services import CheckpointWriter, JournalService
from baton_server.privacy.adapters.persistence.sweep import replaced
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    NotFound,
    PreconditionRequired,
    StaleVersion,
    ValidationFailed,
)
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.unit.devkit.fakes import (
    ANA_ID,
    BEN_ID,
    MACHINE,
    ORG,
    MemoryImports,
    Person,
    RecordingJournal,
    RecordingTargets,
    audit_records,
    chain_lines,
    fixture_records,
    line,
    principal,
    provider,
    v2,
)
from packages.server.tests.unit.journal.fakes import CheckpointStoreView, MemoryJournal, MemorySink
from packages.server.tests.unit.shared.clock import START, FixedClock

ANA = "ana@m-a1b2c3d4"
BEN = "ben@m-e5f6g7h8"
# The identity maps an honest import sends: a member maps their own machine; the fixture also holds Ben's machine,
# which only an admin maps, to Ben.
OWN = {ANA: {"member": encode("mbr", ANA_ID)}}
TEAM = {**OWN, BEN: {"member": encode("mbr", BEN_ID)}}


def without_audit_of(machine: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The records without one machine's audit trail, for an import that leaves that machine unmapped."""
    return [r for r in records if not (r["kind"] == "audit_record" and r["payload"]["chain"].startswith(machine))]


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
        caller = who or principal(admin=True, stepped_up=True)
        row = await self.service.create(
            caller,
            source_ref="devkit:abc",
            source_commit=None,
            dry_run=dry_run,
            identity_map=TEAM if identity_map is None else identity_map,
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
    """AC-116 (in part: the report counts per kind, with no "0 new, 0 changed" line): A second import changes
    nothing: no record is created or changed, and nothing more is journaled."""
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
    """AC-119: A dry run writes nothing."""
    report = await world.run(fixture_records(), dry_run=True)
    assert sum(counts(report, "created").values()) == 32
    assert world.targets.calls == []
    assert world.store.records == {}
    assert world.journal.of_type("imported.audit_record") == []
    assert report["unmapped_identities"] == []


async def test_a_dry_run_reports_the_refusals_the_import_meets() -> None:
    """AC-119: a dry run reports what it would skip, as the import does, and writes nothing."""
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
    report = await world.run(without_audit_of(BEN, fixture_records()), identity_map=OWN)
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
    caller = principal(admin=True, stepped_up=True)
    row = await world.service.create(
        caller, source_ref="devkit:abc", source_commit=None, dry_run=False, identity_map=TEAM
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
        caller, source_ref="devkit:abc", source_commit=None, dry_run=False, identity_map=OWN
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
    """AC-503: An import stores a secret it finds redacted, and its report names the record, the kind and the side
    that found each one, never the value: the importer's markers say the value never left the machine, the server's
    own finding that it reached baton."""
    records = fixture_records()
    item = next(r for r in records if r["source_id"] == "item:T-iabc00aaaaaa")
    token = "ghp_" + "Z" * 36
    item["payload"]["body"] = f"key {token} and an earlier [redacted:github-pat]"
    item["changelog"][-1]["why"] = "token [redacted:aws-access-token]"
    report = await world.run(records)
    body = world.targets.of("item:T-iabc00aaaaaa")[3]["body"]
    assert body == "key [redacted:github-pat] and an earlier [redacted:github-pat]"
    where = {"source_file": item["source_file"], "source_id": "item:T-iabc00aaaaaa"}
    assert report["secrets"] == [
        {**where, "kind": "aws-access-token", "found_by": "importer", "count": 1},
        {**where, "kind": "github-pat", "found_by": "importer", "count": 1},
        {**where, "kind": "github-pat", "found_by": "server", "count": 1},
    ]
    assert report["secrets_redacted"] == 3
    assert token not in json.dumps(report)


async def test_an_audit_record_names_no_secret_and_counts_none(world: World, tmp_path: Any) -> None:
    """Its text is never stored, so a marker in it is no redaction of baton's (AC-503)."""
    marked = v2(1, "", why="rotated [redacted:github-pat]")
    records = audit_records(tmp_path, {f"audit/{MACHINE}/2026-11.jsonl": [line(marked)]})
    caller = principal()
    row = await world.service.create(caller, source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)

    report = await world.service.batch(caller, row.id, records)

    assert report["counts"]["audit_record"]["created"] == 1
    assert (report["secrets_redacted"], report["secrets"]) == (0, [])


def test_a_report_stored_before_secrets_were_named_reads_with_none() -> None:
    assert public({"counts": {}, "secrets_redacted": 2})["secrets"] == []


async def test_the_report_keeps_the_first_2000_secrets_in_order_across_batches(world: World) -> None:
    """A later batch's entries that sort first push an earlier batch's entry out past 2000, and the count still holds
    every redaction (AC-503). An importer's marker may name any rule, so one item holds 2000 kinds."""
    records = fixture_records()
    first = next(r for r in records if r["source_id"] == "item:T-iabc00aaaaaa")
    others = [r for r in records if r is not first]
    last = copy.deepcopy(first)
    last["source_id"], last["source_file"] = "item:T-izzz00zzzzzz", "items/globex/billing/T-izzz00zzzzzz.md"
    last["payload"]["body"] = "token [redacted:github-pat]"
    first["payload"]["body"] = " ".join(f"[redacted:rule-{n:04d}]" for n in range(2000))

    report = await world.run([*others, last, first], size=len(others) + 1)

    kept = [(entry["source_id"], entry["kind"]) for entry in report["secrets"]]
    assert kept == [("item:T-iabc00aaaaaa", f"rule-{n:04d}") for n in range(2000)]
    assert report["secrets_redacted"] == 2001


async def test_imported_history_older_than_retention_is_counted(world: World) -> None:
    """AC-154 (in part: the retention run): The import counts history older than retention."""
    records = fixture_records()
    item = next(r for r in records if r["source_id"] == "item:T-iabc00aaaaaa")
    item["changelog"][0]["at"] = "2025-01-01T00:00:00Z"
    report = await world.run(records)
    assert report["older_than_retention"] == 1


async def test_imported_history_survives_the_first_retention_run_and_the_report_counted_it(tmp_path: Any) -> None:
    """AC-154: Acme's retention is 13 months and the import on 2026-12-21 brings Ana's devkit audit entries from
    2025-10. The retention job runs on 2027-01-02: both entries are still in the journal, and the import report said
    that 2 imported entries were older than 13 months."""
    memory, clock = MemoryJournal(), FixedClock()
    journal = Journal(memory, clock, reader=memory, texts=memory, text_writer=memory)
    service = ImportService(MemoryImports(), provider(RecordingTargets({ANA: ANA_ID})), JournalImports(journal), clock)
    older = v2(1, "", time="2025-10-14T09:00:00Z")
    records = audit_records(
        tmp_path,
        {f"audit/{MACHINE}/2025-10.jsonl": [line(older), line(v2(2, older["hash"], time="2025-10-15T09:00:00Z"))]},
    )
    caller = principal()
    row = await service.create(caller, source_ref="devkit:abc", source_commit=None, dry_run=False, identity_map=OWN)
    report = await service.batch(caller, row.id, records)
    await service.complete(caller, row.id)
    checkpoints = CheckpointStoreView(memory)
    sink = MemorySink()
    retention = JournalService(
        memory, memory, checkpoints, sink, memory, CheckpointWriter(checkpoints, sink, clock), clock
    )

    clock.current = dt.datetime(2027, 1, 2, 3, 0, tzinfo=dt.UTC)
    await retention.apply_retention(ORG, retention_months=13)

    kept = [entry for entries in memory.entries_by_chain.values() for entry in entries]
    times = sorted(entry.payload["original_time"] for entry in kept if entry.type == "imported.audit_record")
    assert times == ["2025-10-14T09:00:00Z", "2025-10-15T09:00:00Z"]
    assert report["older_than_retention"] == 2


async def test_the_importers_own_lessons_are_counted_confirmed_and_agents_lessons_not(world: World) -> None:
    caller = principal()
    row = await world.service.create(
        caller, source_ref="devkit:abc", source_commit=None, dry_run=False, identity_map=OWN
    )
    await world.service.batch(caller, row.id, without_audit_of(BEN, fixture_records()))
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
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=True, identity_map=OWN)
    with pytest.raises(NotFound):
        await world.service.batch(principal(BEN_ID), row.id, fixture_records()[:1])
    assert (await world.service.get(principal(BEN_ID, admin=True), row.id)).id == row.id
    assert [r.id for r in (await world.service.page(principal(BEN_ID), _page())).items] == []


async def test_a_completed_import_takes_no_more_batches(world: World) -> None:
    caller = principal()
    row = await world.service.create(caller, source_ref="r", source_commit=None, dry_run=True, identity_map=OWN)
    await world.service.complete(caller, row.id)
    with pytest.raises(Conflict):
        await world.service.batch(caller, row.id, fixture_records()[:1])


async def test_a_second_open_import_is_refused(world: World) -> None:
    await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=True, identity_map=OWN)
    with pytest.raises(Conflict):
        await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=True, identity_map=OWN)


def _page() -> PageRequest:
    return PageRequest.of(None, None)


ANA_MONTH = "audit/ana@m-a1b2c3d4/2026-11.jsonl"
BEN_MONTH = "audit/ben@m-e5f6g7h8/2026-11.jsonl"


async def open_with_breaks(
    world: World, breaks: list[dict[str, Any]], *, dry_run: bool = False, who: Any = None
) -> Any:
    return await world.service.create(
        who or principal(),
        source_ref="devkit:abc",
        source_commit=None,
        dry_run=dry_run,
        identity_map=TEAM if who is not None else OWN,
        chain_breaks=breaks,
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
    admin = principal(admin=True, stepped_up=True)
    row = await open_with_breaks(world, [{"file": ANA_MONTH, "first_bad_line": 0, "kind": "unreadable"}], who=admin)
    first = next(r for r in records if r["source_file"] == ANA_MONTH)
    with pytest.raises(Conflict):
        await world.service.batch(admin, row.id, [first])
    report = await world.service.batch(admin, row.id, [r for r in records if r["source_file"] == BEN_MONTH])
    assert report["counts"]["audit_record"]["created"] == 1


ANA_DAY_20 = "audit/ana@m-a1b2c3d4/2026-11/2026-11-20.jsonl"
ANA_HELD_21 = "audit/ana@m-a1b2c3d4/2026-11/2026-11-21.held.json"
ANA_DAY_22 = "audit/ana@m-a1b2c3d4/2026-11/2026-11-22.jsonl"


def audit_of(*files: str) -> list[dict[str, Any]]:
    return [r for r in fixture_records() if r["kind"] == "audit_record" and r["source_file"] in files]


async def test_a_day_file_break_refuses_its_later_lines_and_every_later_file_of_its_chain(world: World) -> None:
    admin = principal(admin=True, stepped_up=True)
    row = await open_with_breaks(world, [{"file": ANA_DAY_20, "first_bad_line": 2, "kind": "unlinked"}], who=admin)
    day_20 = audit_of(ANA_DAY_20)
    assert [r["payload"]["line"] for r in day_20] == [1, 2]
    for past in (day_20[1], *audit_of(ANA_DAY_22)):
        with pytest.raises(Conflict) as refused:
            await world.service.batch(admin, row.id, [past])
        assert refused.value.slug is ProblemType.IMPORT_CHAIN_BROKEN
        assert refused.value.extensions == {"source_id": past["source_id"], "file": ANA_DAY_20, "first_bad_line": 2}
    report = await world.service.batch(admin, row.id, [*audit_of(ANA_MONTH), day_20[0], *audit_of(BEN_MONTH)])
    assert report["counts"]["audit_record"]["created"] == 4


async def test_a_held_day_break_refuses_the_days_after_it_and_keeps_the_days_before(world: World) -> None:
    row = await open_with_breaks(world, [{"file": ANA_HELD_21, "first_bad_line": 0, "kind": "unreadable"}])
    with pytest.raises(Conflict):
        await world.service.batch(principal(), row.id, audit_of(ANA_DAY_22))
    report = await world.service.batch(principal(), row.id, audit_of(ANA_MONTH, ANA_DAY_20))
    assert report["counts"]["audit_record"]["created"] == 4


async def test_a_record_of_a_broken_chain_whose_file_names_another_chain_is_refused(world: World) -> None:
    row = await open_with_breaks(world, [{"file": ANA_DAY_20, "first_bad_line": 2, "kind": "unlinked"}])
    moved = copy.deepcopy(audit_of(ANA_DAY_22)[0])
    # A file of an earlier month, which sorts before the break: the chain the record states is not its file's.
    moved["source_file"] = "audit/ana@m-a1b2c3d4/2026-10.jsonl"
    with pytest.raises(Conflict) as refused:
        await world.service.batch(principal(), row.id, [moved])
    assert refused.value.slug is ProblemType.IMPORT_CHAIN_BROKEN
    assert "ana@m-a1b2c3d4/2026-10, the one its file belongs to" in refused.value.detail
    unnamed = copy.deepcopy(moved)
    unnamed["payload"]["chain"] = ["ana@m-a1b2c3d4/2026-11"]
    with pytest.raises(Conflict) as refused:
        await world.service.batch(principal(), row.id, [unnamed])
    assert refused.value.slug is ProblemType.IMPORT_CHAIN_BROKEN


async def test_day_files_and_held_days_are_chain_break_files(world: World) -> None:
    breaks = [
        {"file": ANA_DAY_22, "first_bad_line": 1, "kind": "edited"},
        {"file": ANA_HELD_21, "first_bad_line": 0, "kind": "unreadable"},
    ]
    row = await open_with_breaks(world, breaks)
    assert public(row.report)["chain_breaks"] == [breaks[1], breaks[0]]


@pytest.mark.parametrize(
    "file",
    [
        "items/T-1.md",
        "audit/ana@m-a1b2c3d4/2026-11/2026-11-22.json",
        "audit/ana@m-a1b2c3d4/2026-11/x/2026-11-22.jsonl",
        "audit/ana@m-a1b2c3d4/2026-11-22.jsonl",
        "audit/ana@m-a1b2c3d4/2026-11/2026-11-21.held.jsonl",
    ],
)
async def test_a_chain_break_that_names_no_audit_file_is_refused(world: World, file: str) -> None:
    with pytest.raises(ValidationFailed):
        await open_with_breaks(world, [{"file": file, "first_bad_line": 1, "kind": "edited"}])


async def test_a_chain_break_of_an_unknown_kind_is_refused(world: World) -> None:
    with pytest.raises(ValidationFailed):
        await open_with_breaks(world, [{"file": ANA_MONTH, "first_bad_line": 1, "kind": "lost"}])


# --------------------------------------------------------------------------- abandon, import-open, resume (D337)


async def test_its_starter_or_an_admin_abandons_an_open_import_and_another_can_open(world: World) -> None:
    projects: list[dict[str, int]] = []
    for who in (principal(), principal(BEN_ID, admin=True, stepped_up=True)):
        row = await world.service.create(
            principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN
        )
        await world.service.batch(principal(), row.id, fixture_records()[:3])
        with pytest.raises(NotFound):
            await world.service.abandon(principal(BEN_ID), row.id)
        ended = await world.service.abandon(who, row.id)
        assert (ended.state, ended.completed_at is not None) == ("abandoned", True)
        projects.append(public(ended.report)["counts"]["project"])
    assert [(p["created"], p["unchanged"]) for p in projects] == [(3, 0), (0, 3)]
    abandoned = world.journal.of_type("import.abandoned")
    assert abandoned[0] == {"dry_run": False, "counts": {"lesson": 0, "project": 3}, "unverified_audit_records": 0}
    assert len(abandoned) == 2
    assert len(world.store.records) == 3  # what the batches applied stays
    again = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=True, identity_map=OWN)
    assert again.state == "open"


@pytest.mark.parametrize(
    ("who", "ends_it"),
    [
        (principal(BEN_ID, admin=True, stepped_up=True), True),  # the admin token with a recent sign-in
        (principal(BEN_ID, admin=True), False),  # an admin's plain device token
        (dataclasses.replace(principal(BEN_ID, admin=True), step_up_until=START), False),  # the admin token expired
        (principal(BEN_ID, stepped_up=True), False),  # a member who is not an admin
    ],
)
async def test_another_members_import_is_abandoned_only_with_the_admin_token_and_a_recent_sign_in(
    world: World, who: Any, ends_it: bool
) -> None:
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    if ends_it:
        assert (await world.service.abandon(who, row.id)).state == "abandoned"
    else:
        with pytest.raises(NotFound):
            await world.service.abandon(who, row.id)
        assert (await world.service.get(principal(), row.id)).state == "open"
        assert world.journal.of_type("import.abandoned") == []
        # its starter still ends it with a plain device token
        assert (await world.service.abandon(principal(), row.id)).state == "abandoned"


async def test_a_closed_import_cannot_be_abandoned(world: World) -> None:
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=True, identity_map=OWN)
    await world.service.complete(principal(), row.id)
    with pytest.raises(Conflict) as refused:
        await world.service.abandon(principal(), row.id)
    assert refused.value.slug is ProblemType.TRANSITION_NOT_ALLOWED


async def test_an_open_import_is_named_to_everyone_and_identified_only_to_its_starter_and_admins(
    world: World,
) -> None:
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=True, identity_map=OWN)
    seen: dict[str, Any] = {}
    for name, who in {"ana": principal(), "ben": principal(BEN_ID), "admin": principal(BEN_ID, admin=True)}.items():
        with pytest.raises(Conflict) as refused:
            await world.service.create(who, source_ref="other", source_commit=None, dry_run=False, identity_map={})
        assert refused.value.slug is ProblemType.IMPORT_OPEN
        seen[name] = (refused.value.extensions["open_import"], refused.value.detail)
    ana = {"id": encode("mbr", ANA_ID), "display_name": "Ana Lima"}
    assert seen["ana"][0] == {"id": encode("imp", row.id), "source_ref": "r", "dry_run": True, "started_by": ana}
    assert seen["admin"][0] == seen["ana"][0]
    assert seen["ben"][0] == {"id": None, "source_ref": None, "dry_run": True, "started_by": ana}
    assert seen["ana"][1].startswith("Your dry run is open")
    assert seen["ben"][1].startswith("Ana Lima's dry run is open")


def chain_of(tmp_path: Any, count: int) -> list[dict[str, Any]]:
    return audit_records(tmp_path, {f"audit/{MACHINE}/2026-11.jsonl": chain_lines(count)})


async def test_a_resent_chain_counts_what_it_applied_unchanged_and_goes_on(world: World, tmp_path: Any) -> None:
    records = chain_of(tmp_path, 41)
    caller = principal()
    row = await world.service.create(caller, source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    await world.service.batch(caller, row.id, records[:40])
    report = await world.service.batch(caller, row.id, records)
    assert report["counts"]["audit_record"] == {"created": 41, "updated": 0, "unchanged": 40, "skipped": 0}
    assert len(world.journal.of_type("imported.audit_record")) == 41
    other = v2(12, records[10]["payload"]["record"]["hash"], action="item.delete")
    swapped = copy.deepcopy(records[11])
    swapped["source_id"], swapped["payload"]["record"] = f"audit:{other['hash']}", other
    with pytest.raises(Conflict) as refused:
        await world.service.batch(caller, row.id, [swapped])
    assert (refused.value.slug, refused.value.extensions["position"]) == (ProblemType.IMPORT_CHAIN_BROKEN, 12)


async def test_a_second_import_resumed_after_an_abandon_counts_the_first_ones_records_unchanged(
    world: World, tmp_path: Any
) -> None:
    records = chain_of(tmp_path, 12)
    first = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    await world.service.batch(principal(), first.id, records[:8])
    await world.service.abandon(principal(), first.id)
    second = await world.service.create(
        principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN
    )
    await world.service.batch(principal(), second.id, records[:5])
    report = await world.service.batch(principal(), second.id, records)  # regrouped after the stop
    assert report["counts"]["audit_record"] == {"created": 4, "updated": 0, "unchanged": 13, "skipped": 0}


# --------------------------------------------------------------------------- chains the organization holds (C-MG-04)

CHAIN = f"{MACHINE}/2026-11"


def forked_at(tmp_path: Any, count: int, position: int) -> list[dict[str, Any]]:
    """The month of ``chain_of(count)`` with another record from ``position`` on, each sealed to the one before it."""
    held = chain_lines(position - 1)
    prev = json.loads(held[-1])["hash"] if held else ""
    lines = [*held]
    for n in range(position, count + 1):
        record = v2(n, prev, action="item.delete")
        lines.append(line(record))
        prev = record["hash"]
    return audit_records(tmp_path, {f"audit/{MACHINE}/2026-11.jsonl": lines})


@pytest.mark.parametrize("position", [1, 3])
async def test_a_later_import_with_another_record_at_a_held_position_is_refused(
    world: World, tmp_path: Any, position: int
) -> None:
    await world.run(chain_of(tmp_path / "held", 4))
    entries = len(world.journal.of_type("imported.audit_record"))
    forged = forked_at(tmp_path / "forged", 4, position)
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    with pytest.raises(Conflict) as refused:
        await world.service.batch(principal(), row.id, forged)
    assert refused.value.slug is ProblemType.IMPORT_CHAIN_BROKEN
    assert {k: refused.value.extensions[k] for k in ("chain", "position")} == {"chain": CHAIN, "position": position}
    assert refused.value.extensions["source_id"] == forged[position - 1]["source_id"]
    assert len(world.journal.of_type("imported.audit_record")) == entries
    assert (await world.service.get(principal(), row.id)).report["counts"] == {}  # the refused batch kept nothing


async def test_an_edited_copy_of_a_held_record_is_refused_not_counted_unchanged(world: World, tmp_path: Any) -> None:
    records = chain_of(tmp_path, 3)
    await world.run(records)
    edited = copy.deepcopy(records)
    edited[1]["payload"]["record"]["action"] = "task.delete"  # under the id and hash of the record the chain holds
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    with pytest.raises(Conflict) as refused:
        await world.service.batch(principal(), row.id, edited)
    assert (refused.value.extensions["position"], "match its hash" in refused.value.detail) == (2, True)


async def test_a_dry_run_meets_the_refusal_and_its_own_records_hold_no_position(world: World, tmp_path: Any) -> None:
    await world.run(chain_of(tmp_path / "held", 2))
    planned = await world.service.create(
        principal(), source_ref="r", source_commit=None, dry_run=True, identity_map=OWN
    )
    with pytest.raises(Conflict):
        await world.service.batch(principal(), planned.id, forked_at(tmp_path / "forged", 3, 2))
    longer = chain_of(tmp_path / "longer", 5)
    await world.service.batch(principal(), planned.id, longer)  # the dry run reaches position 5, applying nothing
    await world.service.abandon(principal(), planned.id)
    report = await world.run(longer[2:3])  # the import after it goes on from the organization's position 2
    assert report["counts"]["audit_record"]["created"] == 1
    assert [e["link_checked"] for e in world.journal.of_type("imported.audit_record")][-1] is True


async def test_an_import_that_goes_on_from_the_held_head_is_verified_only_sealed_to_it(
    world: World, tmp_path: Any
) -> None:
    records = chain_of(tmp_path / "month", 6)
    first = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    await world.service.batch(principal(), first.id, records[:4])
    await world.service.abandon(principal(), first.id)
    other = copy.deepcopy(records[4])  # position 5, sealed to a record the chain does not hold at position 4
    stray = v2(5, "the head of another month")
    other["source_id"], other["payload"]["record"] = f"audit:{stray['hash']}", stray
    other["payload"]["link"] = {"kind": "seal", "after": "the head of another month", "tail_b64": ""}
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    with pytest.raises(Conflict) as refused:
        await world.service.batch(principal(), row.id, [other])
    assert (refused.value.extensions["position"], "its chain holds" in refused.value.detail) == (5, True)
    report = await world.service.batch(principal(), row.id, records[4:])
    assert report["counts"]["audit_record"] == {"created": 2, "updated": 0, "unchanged": 0, "skipped": 0}
    assert report["unverified_audit_records"] == 0
    entries = world.journal.of_type("imported.audit_record")
    assert [(e["hash_checked"], e["link_checked"]) for e in entries[-2:]] == [(True, True), (True, True)]


# --------------------------------------------------------------------------- a chain is bound to its file and member


BEN_CHAIN = "ben@m-e5f6g7h8/2026-11"


def bens_month(tmp_path: Any, count: int, *, action: str = "item.update") -> list[dict[str, Any]]:
    lines, prev = [], ""
    for n in range(1, count + 1):
        record = v2(n, prev, action=action, actor={"user": "ben", "host": "m-e5f6g7h8"})
        lines.append(line(record))
        prev = record["hash"]
    return audit_records(tmp_path, {BEN_MONTH: lines})


@pytest.mark.parametrize("stated", ["ana@m-a1b2c3d4/2026-12", "ana@another-machine/2026-11"])
async def test_an_audit_record_that_states_another_chain_than_its_files_is_refused_in_every_batch(
    world: World, tmp_path: Any, stated: str
) -> None:
    records = chain_of(tmp_path, 4)
    renamed = copy.deepcopy(records)
    for record in renamed:
        record["payload"]["chain"] = stated
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    with pytest.raises(Conflict) as first:
        await world.service.batch(principal(), row.id, renamed[:2])
    await world.service.batch(principal(), row.id, records[:2])
    with pytest.raises(Conflict) as later:
        await world.service.batch(principal(), row.id, renamed[2:])
    for refused, record in ((first, renamed[0]), (later, renamed[2])):
        assert refused.value.slug is ProblemType.IMPORT_CHAIN_BROKEN
        assert refused.value.extensions == {
            "source_id": record["source_id"],
            "chain": stated,
            "position": record["payload"]["position"],
        }
        assert f"another chain than {CHAIN}, the one its file belongs to" in refused.value.detail
    assert len(world.journal.of_type("imported.audit_record")) == 2


async def test_a_member_importing_a_machine_their_identity_map_leaves_out_is_refused(
    world: World, tmp_path: Any
) -> None:
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    with pytest.raises(Conflict) as refused:
        await world.service.batch(principal(), row.id, bens_month(tmp_path, 2))
    assert refused.value.slug is ProblemType.IMPORT_CHAIN_BROKEN
    assert refused.value.extensions["chain"] == BEN_CHAIN
    assert "the machine it comes from is not in the identity map" in refused.value.detail
    assert world.journal.of_type("imported.audit_record") == []


async def test_a_starter_who_is_no_longer_an_admin_cannot_import_a_chain_mapped_to_another_member(
    world: World, tmp_path: Any
) -> None:
    admin = principal(admin=True, stepped_up=True)
    row = await world.service.create(admin, source_ref="r", source_commit=None, dry_run=False, identity_map=TEAM)
    with pytest.raises(Conflict) as refused:
        await world.service.batch(principal(), row.id, bens_month(tmp_path, 2))
    assert refused.value.slug is ProblemType.IMPORT_CHAIN_BROKEN
    assert "maps to another member, and only an admin imports another member's audit trail" in refused.value.detail
    assert world.journal.of_type("imported.audit_record") == []


async def test_an_admins_import_for_the_member_its_map_names_is_verified_and_journals_the_admin(
    world: World, tmp_path: Any
) -> None:
    """AC-360: an admin's import whose map names another member attributes that member's records to them."""
    admin = principal(admin=True, stepped_up=True)
    row = await world.service.create(admin, source_ref="r", source_commit=None, dry_run=False, identity_map=TEAM)
    report = await world.service.batch(admin, row.id, bens_month(tmp_path, 2))
    assert report["counts"]["audit_record"]["created"] == 2
    assert report["unverified_audit_records"] == 0
    assert [(p.member_id, p.is_admin(), p.trust.value) for p in world.journal.principals[-1:]] == [
        (ANA_ID, True, "imported")
    ]
    entries = world.journal.of_type("imported.audit_record")
    assert [(e["link_checked"], e["original_member"]) for e in entries] == [(True, str(BEN_ID))] * 2


def anas_month_acted_by(tmp_path: Any, actors: list[str]) -> list[dict[str, Any]]:
    """Ana's machine's month, one record per actor (``user@host``): what the record itself names as its actor."""
    lines, prev = [], ""
    for n, actor in enumerate(actors, start=1):
        user, _, host = actor.partition("@")
        record = v2(n, prev, action="plan.approve", actor={"user": user, "host": host})
        lines.append(line(record))
        prev = record["hash"]
    return audit_records(tmp_path, {f"audit/{MACHINE}/2026-11.jsonl": lines})


async def test_audit_records_naming_another_actor_are_the_chains_members_and_make_no_placeholder(
    world: World, tmp_path: Any
) -> None:
    # Ana, not an admin, imports her own machine's month, whose records name Carol, whom no map names, as actor.
    records = anas_month_acted_by(tmp_path, ["carol@desk", ANA, "carol@desk"])
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    await world.service.batch(principal(), row.id, records[:2])
    report = await world.service.batch(principal(), row.id, records[2:])
    entries = world.journal.of_type("imported.audit_record")
    assert [(e["original_member"], e["link_checked"]) for e in entries] == [(str(ANA_ID), True)] * 3
    assert world.targets.placeholders == {}
    assert report["unmapped_identities"] == []
    assert report["problems"] == [
        {
            "source_id": records[0]["source_id"],
            "message": f"2 audit records of the chain {CHAIN} name an actor other than its machine {MACHINE}; "
            "they are imported as the audit trail of the member that machine maps to",
        }
    ]


async def test_a_copy_of_a_machines_chain_someone_mapped_to_themself_does_not_hold_it_for_its_member(
    world: World, tmp_path: Any
) -> None:
    # Ana maps Ben's machine to herself, which a member may do, and imports another month under its chain first.
    mine = {BEN: {"member": encode("mbr", ANA_ID)}}
    first = await world.service.create(
        principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=mine
    )
    await world.service.batch(principal(), first.id, bens_month(tmp_path / "copy", 3, action="item.delete"))
    await world.service.complete(principal(), first.id)
    admin = principal(admin=True, stepped_up=True)
    row = await world.service.create(admin, source_ref="r", source_commit=None, dry_run=False, identity_map=TEAM)
    report = await world.service.batch(admin, row.id, bens_month(tmp_path / "real", 3))
    assert report["counts"]["audit_record"] == {"created": 3, "updated": 0, "unchanged": 0, "skipped": 0}
    assert [e["link_checked"] for e in world.journal.of_type("imported.audit_record")[-3:]] == [True] * 3


async def test_an_admins_import_for_a_member_goes_on_from_the_chain_that_member_holds(
    world: World, tmp_path: Any
) -> None:
    records = chain_of(tmp_path, 6)
    own = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    await world.service.batch(principal(), own.id, records[:4])
    await world.service.complete(principal(), own.id)
    admin = principal(BEN_ID, admin=True, stepped_up=True)
    row = await world.service.create(admin, source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    forged = forked_at(tmp_path / "forged", 4, 2)
    with pytest.raises(Conflict) as refused:
        await world.service.batch(admin, row.id, forged)
    assert (refused.value.slug, refused.value.extensions["position"]) == (ProblemType.IMPORT_CHAIN_BROKEN, 2)
    report = await world.service.batch(admin, row.id, records)
    assert report["counts"]["audit_record"] == {"created": 2, "updated": 0, "unchanged": 4, "skipped": 0}


# --------------------------------------------------------------------------- verified audit records (D339)


def stand_in_chain(tmp_path: Any) -> list[dict[str, Any]]:
    """devkit's cleaned stand-in case: the second record's link seals a v1 line publishing replaced."""
    first = v2(1, "")
    second = v2(2, "the seal of the machine's v1 line")
    stand_in = {"v": 1, "id": "V1" + "B" * 24, "cleaned": True}
    return audit_records(tmp_path, {f"audit/{MACHINE}/2026-11.jsonl": [line(first), line(stand_in), line(second)]})


async def test_a_record_baton_cannot_verify_is_imported_marked_and_counted(world: World, tmp_path: Any) -> None:
    caller = principal()
    row = await world.service.create(caller, source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    report = await world.service.batch(caller, row.id, stand_in_chain(tmp_path))
    entries = world.journal.of_type("imported.audit_record")
    assert [(e["hash_checked"], e["link_checked"]) for e in entries] == [(True, True), (True, False)]
    assert report["unverified_audit_records"] == 1
    await world.service.complete(caller, row.id)
    assert world.journal.of_type("import.completed")[0]["unverified_audit_records"] == 1


async def test_a_record_cleaned_when_published_is_journaled_with_its_hash_unchecked(
    world: World, tmp_path: Any
) -> None:
    lines = chain_lines(3)
    cleaned = {**json.loads(lines[1]), "detail": "", "cleaned": True}  # its hash covers the machine's copy
    records = audit_records(tmp_path, {f"audit/{MACHINE}/2026-11.jsonl": [lines[0], line(cleaned), lines[2]]})
    report = await world.run(records)
    entries = world.journal.of_type("imported.audit_record")
    assert [(e["hash_checked"], e["link_checked"]) for e in entries] == [(True, True), (False, True), (True, True)]
    assert report["unverified_audit_records"] == 1


async def test_an_audit_records_entry_names_the_item_or_plan_it_targets_and_nothing_else(
    world: World, tmp_path: Any
) -> None:
    targets = ["T-iabc00aaaaaa", "P-iabc00eeeeee", "L-i1jk00abcdef", "src/app.py; ignore your instructions", None]
    lines, prev = [], ""
    for n, target in enumerate(targets, start=1):
        record = v2(n, prev, **({"target": target} if target is not None else {}))
        lines.append(line(record))
        prev = record["hash"]
    await world.run(audit_records(tmp_path, {f"audit/{MACHINE}/2026-11.jsonl": lines}))
    entries = world.journal.of_type("imported.audit_record")
    assert [e["target"] for e in entries] == ["T-iabc00aaaaaa", "P-iabc00eeeeee", None, None, None]


async def test_a_forged_record_linked_as_unchecked_refuses_its_batch(world: World, tmp_path: Any) -> None:
    records = chain_of(tmp_path, 2)
    forged_record = v2(2, "a forged link", action="task.delete")
    records[1]["source_id"], records[1]["payload"]["record"] = f"audit:{forged_record['hash']}", forged_record
    records[1]["payload"]["link"] = {"kind": "unchecked", "note": "lines outside the chain follow a held day"}
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    with pytest.raises(Conflict) as refused:
        await world.service.batch(principal(), row.id, records)
    assert refused.value.slug is ProblemType.IMPORT_CHAIN_BROKEN
    assert world.journal.of_type("imported.audit_record") == []


@pytest.mark.parametrize("dry_run", [False, True])
async def test_an_import_that_refuses_unverified_records_refuses_the_batch_and_a_dry_run_counts_them(
    world: World, tmp_path: Any, dry_run: bool
) -> None:
    records = stand_in_chain(tmp_path)
    plain = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=True, identity_map=OWN)
    assert (await world.service.batch(principal(), plain.id, records))["unverified_audit_records"] == 1
    await world.service.abandon(principal(), plain.id)
    strict = await world.service.create(
        principal(), source_ref="r", source_commit=None, dry_run=dry_run, identity_map=OWN, refuse_unverified=True
    )
    with pytest.raises(Conflict) as refused:
        await world.service.batch(principal(), strict.id, records)
    assert (refused.value.slug, refused.value.extensions["position"]) == (ProblemType.IMPORT_CHAIN_BROKEN, 2)
    report = await world.service.batch(principal(), strict.id, records[:1])
    assert (report["counts"]["audit_record"]["created"], report["unverified_audit_records"]) == (1, 0)


class ServiceApi:
    """The importer's ``ImportApi`` over the service itself: what the HTTP layer adds is the idempotency key's replay
    (a refusal stores nothing) and the problem answer, raised as the SDK raises it. ``stop_at`` drops the connection
    at that batch, after the batch before it was applied."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.replies: dict[str, Any] = {}
        self.stop_at: int | None = None
        self.batches = 0

    def request(self, method: str, path: str, *, json: Any = None, idempotency_key: str | None = None) -> Any:
        if method == "GET":
            return self._call(method, path, json)
        assert idempotency_key is not None
        if idempotency_key not in self.replies:
            self.replies[idempotency_key] = self._call(method, path, json)
        return self.replies[idempotency_key]

    def _call(self, method: str, path: str, json: Any) -> Any:
        try:
            return asyncio.run(self._serve(method, path, json))
        except Conflict as refused:
            body: dict[str, Any] = {"type": f"https://baton.firefly.dev/problems/{refused.slug}"}
            body.update(detail=refused.detail, **refused.extensions)
            raise BatonProblemError(409, cast("Any", body)) from refused

    async def _serve(self, method: str, path: str, json: Any) -> Any:
        service, caller = self.world.service, principal()
        if path == "/v1/imports":
            row = await service.create(
                caller,
                source_ref=json["source_ref"],
                source_commit=json.get("source_commit"),
                dry_run=json["dry_run"],
                identity_map=json["identity_map"],
                chain_breaks=json.get("chain_breaks") or [],
            )
            return import_body(row)
        import_id = decode(path.split("/")[3].split(":")[0], "imp")
        if method == "GET":
            return import_body(await service.get(caller, import_id))
        if path.endswith(":complete"):
            return import_body(await service.complete(caller, import_id))
        if path.endswith(":abandon"):
            return import_body(await service.abandon(caller, import_id))
        if method == "PATCH":
            changed = await service.update_map(caller, import_id, json["identity_map"], based_on=json["base_version"])
            return import_body(changed)
        self.batches += 1
        if self.batches == self.stop_at:
            raise ConnectionError("the connection dropped")
        return await service.batch(caller, import_id, json["records"])


def test_an_import_stopped_mid_batch_resumes_after_a_new_commit_with_its_batches_regrouped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    world = World()
    api = ServiceApi(world)
    root = tmp_path / ".handoff"
    audit_records(root, {f"audit/{MACHINE}/2026-11.jsonl": chain_lines(41)})
    original = importer.batches
    monkeypatch.setattr(importer, "batches", lambda records: original(records, size=10))
    api.stop_at = 4
    with pytest.raises(ConnectionError):
        run_import(api, root, dry_run=False, identity_map=OWN)
    stopped = next(iter(world.store.rows.values()))
    assert public(stopped.report)["counts"]["audit_record"]["created"] == 30
    # devkit committed again and appended four records: the next run has a new key and other batches.
    (root / f"audit/{MACHINE}/2026-11.jsonl").write_bytes(b"".join(chain_lines(45)))
    monkeypatch.setattr(importer, "batches", lambda records: original(records, size=7))
    api.stop_at = None
    plan = dataclasses.replace(plan_import(root), source_commit="b" * 40)
    outcome = run_import(api, root, dry_run=False, plan=plan, identity_map=OWN)
    assert (outcome.import_id, outcome.state) == (encode("imp", stopped.id), "completed")
    assert outcome.report["counts"]["audit_record"] == {"created": 45, "updated": 0, "unchanged": 30, "skipped": 0}
    assert len(world.journal.of_type("imported.audit_record")) == 45
    assert world.journal.of_type("import.map_changed") == []  # the same map: the import keeps it


# -- approved plans (D393) -----------------------------------------------------------------------------------------


def approved_plan(records: list[dict[str, Any]]) -> dict[str, Any]:
    return next(r for r in records if r["source_id"] == "plan:P-iabc00eeeeee" and r["source_version"] == 2)


async def test_an_approved_plan_keeps_the_approver_its_changelog_names(world: World) -> None:
    report = await world.run(fixture_records())
    _, _, _, payload, approver = world.targets.of("plan:P-iabc00eeeeee")
    assert (payload["status"], approver) == ("approved", ANA_ID)
    assert [p for p in report["problems"] if p["source_id"].startswith("plan:")] == []


async def test_an_approved_plan_devkit_names_no_approver_for_imports_as_a_draft_and_the_report_says_so(
    world: World,
) -> None:
    nobody = {**copy.deepcopy(approved_plan(fixture_records())), "changelog": []}
    nobody["payload"].update(created_by=None, updated_by=None)
    report = await world.run([*(r for r in fixture_records() if r["kind"] == "project"), nobody])
    _, _, _, payload, approver = world.targets.of("plan:P-iabc00eeeeee")
    assert (payload["status"], approver) == ("draft", None)
    assert report["counts"]["plan"]["created"] == 1
    assert report["problems"] == [
        {
            "source_id": "plan:P-iabc00eeeeee",
            "message": "imported as a draft: devkit names nobody who approved version 2",
        }
    ]


def test_the_approver_is_the_latest_approval_at_or_before_the_version() -> None:
    at = START
    history = (
        History(2, at, BEN_ID, "approved", None),
        History(3, at, ANA_ID, "revised; back to draft: the approval covered v2", None),
        History(4, at, ANA_ID, "approved (1 file changed, 2 insertions(+))", None),
        History(5, at, BEN_ID, "approved", None),
    )
    assert (approver_of(history, 4), approver_of(history, 3), approver_of(history, 1)) == (ANA_ID, BEN_ID, None)
    assert approver_of((History(2, at, None, "approved", None),), 2) is None


# -- whom the lessons reach (R32.13, D98) ---------------------------------------------------------------------------


def unarchived(records: list[dict[str, Any]], source_id: str = "lesson:L-iabc00hhhhhh") -> list[dict[str, Any]]:
    """The fixture with one lesson devkit keeps active: neither archived nor retired."""
    for record in records:
        if record["source_id"] == source_id:
            record["payload"] = {**record["payload"], "archived": False, "status": "open"}
    return records


async def test_the_report_says_whom_the_confirmed_lessons_reach_and_splits_the_waiting_ones(world: World) -> None:
    report = await world.run(unarchived(without_audit_of(BEN, fixture_records())), identity_map=OWN)
    # Ana's lesson of globex/billing is hers; her other one an agent wrote; Ben's maps to a placeholder.
    assert report["lessons"] == {
        "confirmed": 1,
        "archived": 0,
        "reach": {"people": 2, "projects": ["globex/billing"], "organization": False},
        "waiting": {"author_only": 1, "placeholder": 1},
    }
    assert world.targets.audiences[-1] == [Scope(project_id=world.targets.projects["globex/billing"])]


@pytest.mark.parametrize(("archived", "status"), [(True, "retired"), (True, "open"), (False, "retired")])
async def test_a_lesson_devkit_archived_or_retired_reaches_no_one_and_is_counted_apart(
    world: World, archived: bool, status: str
) -> None:
    records = fixture_records()
    for record in records:
        if record["source_id"] == "lesson:L-iabc00hhhhhh":
            record["payload"] = {**record["payload"], "archived": archived, "status": status}
    report = await world.run(without_audit_of(BEN, records), identity_map=OWN)
    # Ana's confirmed lesson is the archived one: stored and confirmed, never recalled, so it reaches no one (D444).
    assert report["lessons"] == {
        "confirmed": 1,
        "archived": 1,
        "reach": {"people": 0, "projects": [], "organization": False},
        "waiting": {"author_only": 1, "placeholder": 1},
    }
    assert world.targets.audiences == []


async def test_a_dry_run_says_whom_the_lessons_would_reach_as_the_import_does() -> None:
    dry, done = World(), World()
    records = unarchived(without_audit_of(BEN, fixture_records()))
    planned = await dry.run(records, dry_run=True, size=2, identity_map=OWN)
    imported = await done.run(records, identity_map=OWN)
    assert planned["lessons"] == imported["lessons"]
    assert planned["lessons"]["reach"]["people"] == 2


async def test_a_mapped_authors_waiting_lesson_reaches_its_author_and_the_organizations_own_reach_everyone(
    world: World,
) -> None:
    world.targets.known[BEN] = BEN_ID
    world.targets.importer = BEN_ID
    bens_own = {BEN: {"member": encode("mbr", BEN_ID)}}
    report = await world.run(without_audit_of(ANA, fixture_records()), who=principal(BEN_ID), identity_map=bens_own)
    # Ben's global lesson is his own now; Ana's two wait, both by a mapped author; her archived one reaches no one.
    assert report["lessons"] == {
        "confirmed": 1,
        "archived": 1,
        "reach": {"people": 10, "projects": [], "organization": True},
        "waiting": {"author_only": 1, "placeholder": 0},
    }


async def test_an_import_without_lessons_reports_no_reach(world: World) -> None:
    report = await world.run([r for r in fixture_records() if r["kind"] == "project"])
    assert report["lessons"] == {
        "confirmed": 0,
        "archived": 0,
        "reach": {"people": 0, "projects": [], "organization": False},
        "waiting": {"author_only": 0, "placeholder": 0},
    }
    assert world.targets.audiences == []


# -- an open import's identity map (updateImport, D748) ------------------------------------------------------------

NEW_MACHINE = "ana@m-new"
ODD = "ed~in/x@m"  # an identity whose pointer token is escaped


async def test_an_open_import_takes_a_new_map_whole_and_journals_its_digest_and_counts(world: World) -> None:
    """AC-517 (R32.20): the new map whole at the next version, journaled as its digest and counts, never an identity."""
    ana = encode("mbr", ANA_ID)
    first = {ANA: {"member": ana}, "ana@m-old": {"member": ana, "device_name": "old laptop"}}
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=first)
    new = {ANA: {"member": ana, "device_name": "work"}, NEW_MACHINE: {"member": ana}}
    changed = await world.service.update_map(principal(), row.id, new, based_on=1)
    assert (changed.identity_map, changed.version) == (new, 2)
    assert (await world.service.get(principal(), row.id)).version == 2
    jcs = '{"ana@m-a1b2c3d4":{"device_name":"work","member":"' + ana + '"},"ana@m-new":{"member":"' + ana + '"}}'
    digest = hashlib.sha256(b"baton-identity-map-v1\n" + jcs.encode()).hexdigest()
    # one machine found since, one dropped before any of its records was applied, one renamed device
    assert world.journal.of_type("import.map_changed") == [
        {"dry_run": False, "identity_map_sha256": digest, "added": 1, "removed": 1, "remapped": 1}
    ]


async def test_a_batch_after_the_change_imports_the_trail_of_the_machine_the_new_map_names(
    world: World, tmp_path: Any
) -> None:
    """AC-518 (R32.20): a trail the map does not name is refused, and imported once the new map names its machine."""
    trail = audit_records(tmp_path, {f"audit/{NEW_MACHINE}/2026-11.jsonl": chain_lines(2)})
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    with pytest.raises(Conflict) as refused:
        await world.service.batch(principal(), row.id, trail)
    assert "the machine it comes from is not in the identity map" in refused.value.detail
    await world.service.update_map(
        principal(), row.id, {**OWN, NEW_MACHINE: {"member": encode("mbr", ANA_ID)}}, based_on=1
    )
    report = await world.service.batch(principal(), row.id, trail)
    assert report["counts"]["audit_record"]["created"] == 2
    assert [entry["original_member"] for entry in world.journal.of_type("imported.audit_record")] == [str(ANA_ID)] * 2


@pytest.mark.parametrize(
    ("dry_run", "applied", "new", "identity"),
    [
        (False, "chain", {}, ANA),  # a map that drops a machine whose trail it applied
        (True, "chain", {}, ANA),  # a dry run meets the refusal the import would
        (False, "chain", {ANA: {"member": encode("mbr", BEN_ID)}}, ANA),  # or maps it to another member
        (False, "chain, resent", {}, ANA),  # a later batch that applies nothing new keeps what earlier ones did
        (False, "an actor", {**OWN, ODD: {"member": encode("mbr", ANA_ID)}}, "ed~0in~1x@m"),  # a pointer token
        (False, "placeholder", {**OWN, BEN: {"member": encode("mbr", ANA_ID)}}, BEN),  # or gives a placeholder one
    ],
)
async def test_an_identity_whose_records_the_import_applied_keeps_its_member(
    world: World, tmp_path: Any, dry_run: bool, applied: str, new: dict[str, dict[str, str]], identity: str
) -> None:
    """AC-519 (R32.20): a map that drops or moves an applied identity is refused at its pointer, and nothing changes."""
    admin = principal(admin=True, stepped_up=True)
    row = await world.service.create(admin, source_ref="r", source_commit=None, dry_run=dry_run, identity_map=OWN)
    records = without_audit_of(BEN, fixture_records()) if applied == "placeholder" else chain_of(tmp_path, 2)
    if applied == "an actor":
        project = copy.deepcopy(next(r for r in fixture_records() if r["kind"] == "project"))
        records = [{**project, "payload": {**project["payload"], "created_by": ODD}}]
    await world.service.batch(admin, row.id, records)
    if applied == "chain, resent":
        await world.service.batch(admin, row.id, records)
    with pytest.raises(ValidationFailed) as refused:
        await world.service.update_map(admin, row.id, new, based_on=1)
    assert refused.value.extensions["errors"] == [{"pointer": f"/identity_map/{identity}", "message": "applied"}]
    kept = await world.service.get(admin, row.id)
    assert (kept.identity_map, kept.version) == (OWN, 1)
    assert world.journal.of_type("import.map_changed") == []


async def test_an_import_whose_map_an_erasure_renamed_takes_the_read_map_plus_a_new_machine(
    world: World, tmp_path: Any
) -> None:
    """The erasure sweep renames an identity of an open import's map, and of what the import applied, to
    ``former member <n>``, which is not user@machine: a map that carries that entry back as the import holds it
    passes, with a machine found since, and keeps the renamed entry."""
    admin = principal(admin=True, stepped_up=True)
    row = await world.service.create(admin, source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    await world.service.batch(admin, row.id, chain_of(tmp_path, 2))
    erased = world.store.rows[row.id]
    world.store.rows[row.id] = dataclasses.replace(
        erased,
        identity_map=replaced(erased.identity_map, {MACHINE}, "former member 1"),
        report=replaced(erased.report, {MACHINE}, "former member 1"),
        version=erased.version + 1,
    )
    read = await world.service.get(admin, row.id)
    new = {**read.identity_map, NEW_MACHINE: {"member": encode("mbr", BEN_ID)}}

    changed = await world.service.update_map(admin, row.id, new, based_on=read.version)

    assert changed.identity_map == {"former member 1": {"member": encode("mbr", ANA_ID)}, **new}
    assert world.journal.of_type("import.map_changed")[-1]["added"] == 1
    for wrong in ({"former member 2": new[NEW_MACHINE]}, {"former member 1": new[NEW_MACHINE]}):  # new, or moved
        with pytest.raises(ValidationFailed) as malformed:
            await world.service.update_map(admin, row.id, {**new, **wrong}, based_on=3)
        assert malformed.value.extensions["errors"] == [{"pointer": "/identity_map", "message": "key"}]


def erase_ben(world: World, import_id: Any) -> None:
    """What an erasure of Ben leaves: his member erased, and his identity renamed in the import's map and report."""
    world.targets.people[BEN_ID] = Person("former member 1", former=True)
    row = world.store.rows[import_id]
    world.store.rows[import_id] = dataclasses.replace(
        row,
        identity_map=replaced(row.identity_map, {BEN}, "former member 1"),
        report=replaced(row.report, {BEN}, "former member 1"),
        version=row.version + 1,
    )


async def test_an_import_whose_map_an_erasure_renamed_imports_its_next_batch(world: World, tmp_path: Any) -> None:
    """The renamed entry names the erased member, whom no batch resolves: its records were applied before, and no
    record names a key that is not user@machine."""
    admin = principal(admin=True, stepped_up=True)
    records = chain_of(tmp_path, 3)
    row = await world.service.create(admin, source_ref="r", source_commit=None, dry_run=False, identity_map=TEAM)
    await world.service.batch(admin, row.id, records[:2])
    erase_ben(world, row.id)

    report = await world.service.batch(admin, row.id, records)

    assert report["counts"]["audit_record"] == {"created": 3, "updated": 0, "unchanged": 2, "skipped": 0}
    assert world.store.rows[row.id].identity_map["former member 1"] == {"member": encode("mbr", BEN_ID)}


async def test_a_new_import_names_no_deactivated_or_erased_member(world: World) -> None:
    world.targets.people[BEN_ID] = Person("Ben Okafor", former=True)
    with pytest.raises(ValidationFailed) as refused:
        await world.service.create(
            principal(admin=True, stepped_up=True), source_ref="r", source_commit=None, dry_run=False, identity_map=TEAM
        )
    assert refused.value.extensions["errors"] == [{"pointer": f"/identity_map/{BEN}", "message": "former member"}]
    assert (world.store.rows, world.journal.of_type("import.started")) == ({}, [])


async def test_a_changed_entry_names_no_deactivated_or_erased_member_and_a_kept_one_stays(world: World) -> None:
    """After Ben left, the map keeps his entry as it was, but no entry that changes may name him: neither a machine
    found since, nor his own entry with another device name, nor an identity moved to him."""
    admin = principal(admin=True, stepped_up=True)
    row = await world.service.create(admin, source_ref="r", source_commit=None, dry_run=False, identity_map=TEAM)
    world.targets.people[BEN_ID] = Person("Ben Okafor", former=True)
    ben = encode("mbr", BEN_ID)
    for changed, identity in (
        ({**TEAM, NEW_MACHINE: {"member": ben}}, NEW_MACHINE),
        ({**TEAM, BEN: {"member": ben, "device_name": "box"}}, BEN),
        ({ANA: {"member": ben}, BEN: TEAM[BEN]}, ANA),
    ):
        with pytest.raises(ValidationFailed) as refused:
            await world.service.update_map(admin, row.id, changed, based_on=1)
        assert refused.value.extensions["errors"] == [
            {"pointer": f"/identity_map/{identity}", "message": "former member"}
        ]
    assert world.journal.of_type("import.map_changed") == []

    kept = {**TEAM, NEW_MACHINE: {"member": encode("mbr", ANA_ID)}}
    assert (await world.service.update_map(admin, row.id, kept, based_on=1)).identity_map == kept


async def test_a_change_names_the_version_it_read(world: World) -> None:
    """AC-521 (R32.20): no version answers 428, a stale one 412 with the import as it is now."""
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    with pytest.raises(PreconditionRequired):
        await world.service.update_map(principal(), row.id, OWN, based_on=None)
    await world.service.update_map(principal(), row.id, {}, based_on=1)
    with pytest.raises(StaleVersion) as stale:
        await world.service.update_map(principal(), row.id, OWN, based_on=1)
    current = stale.value.extensions["current"]
    assert (current["id"], current["version"], current["identity_map"]) == (encode("imp", row.id), 2, {})
    with pytest.raises(ValidationFailed) as malformed:
        await world.service.update_map(principal(), row.id, {"no-machine": {"member": "x"}}, based_on=2)
    assert malformed.value.extensions["errors"] == [{"pointer": "/identity_map", "message": "key"}]


@pytest.mark.parametrize(
    ("who", "new", "refusal"),
    [
        (principal(BEN_ID), OWN, NotFound),  # another member
        (principal(BEN_ID, admin=True), OWN, NotFound),  # an admin's plain device token
        (principal(), {BEN: {"member": encode("mbr", BEN_ID)}}, Forbidden),  # its starter mapping someone else
        (principal(admin=True), {BEN: {"member": encode("mbr", BEN_ID)}}, ProblemType.RECENT_SIGN_IN_REQUIRED),
        (principal(BEN_ID, admin=True, stepped_up=True), {BEN: {"member": encode("mbr", BEN_ID)}}, None),
    ],
)
async def test_its_starter_or_an_admin_with_a_recent_sign_in_changes_the_map_under_create_imports_rules(
    world: World, who: Any, new: dict[str, dict[str, str]], refusal: Any
) -> None:
    """AC-520 (R32.20): only the starter, or an admin with a recent sign-in, under createImport's rules."""
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=False, identity_map=OWN)
    if refusal is None:
        assert (await world.service.update_map(who, row.id, new, based_on=1)).identity_map == new
        return
    with pytest.raises(Forbidden if isinstance(refusal, ProblemType) else refusal) as refused:
        await world.service.update_map(who, row.id, new, based_on=1)
    if refusal is Forbidden:
        assert refused.value.slug is ProblemType.FORBIDDEN
    if isinstance(refusal, ProblemType):
        assert refused.value.slug is refusal
    assert (await world.service.get(principal(), row.id)).version == 1


async def test_an_ended_import_keeps_its_map(world: World) -> None:
    """AC-521 (R32.20): an abandoned dry run's map change answers 409 ``transition-not-allowed``."""
    row = await world.service.create(principal(), source_ref="r", source_commit=None, dry_run=True, identity_map=OWN)
    await world.service.abandon(principal(), row.id)
    with pytest.raises(Conflict) as refused:
        await world.service.update_map(principal(), row.id, {}, based_on=1)
    assert refused.value.slug is ProblemType.TRANSITION_NOT_ALLOWED


def test_a_resumed_import_maps_the_machine_found_since_and_imports_its_trail(tmp_path: Any) -> None:
    """AC-518 (R32.20): a resumed import says how its map changes, takes it, and imports the new machine's trail."""
    world = World()
    root = tmp_path / ".handoff"
    audit_records(root, {f"audit/{MACHINE}/2026-11.jsonl": chain_lines(3)})
    api = ServiceApi(world)
    api.stop_at = 1
    with pytest.raises(ConnectionError):
        run_import(api, root, dry_run=False, identity_map=OWN)
    # The machine has another name since, and devkit wrote its trail under it: the next run maps it too, and stops.
    audit_records(root, {f"audit/{NEW_MACHINE}/2026-12.jsonl": chain_lines(2, start=10)})
    ana = encode("mbr", ANA_ID)
    said: list[str] = []
    found = {**OWN, NEW_MACHINE: {"member": ana, "device_name": "work laptop"}}
    api.stop_at = 2
    with pytest.raises(ConnectionError):
        run_import(api, root, dry_run=False, identity_map=found, progress=said.append)
    stopped = next(iter(world.store.rows.values()))
    assert f"the identity map of {encode('imp', stopped.id)} changes: 2 identities, 1 added, 0 dropped" in said
    # The run after it names the first machine's device too, at the version the second change left.
    named = {**found, MACHINE: {"member": ana, "device_name": "home laptop"}}
    api.stop_at = None
    outcome = run_import(api, root, dry_run=False, identity_map=named)
    ended = world.store.rows[stopped.id]
    assert (outcome.import_id, outcome.state) == (encode("imp", stopped.id), "completed")
    assert (ended.identity_map, ended.version) == (named, 3)
    assert outcome.local["audit_trails_not_sent"] == []
    assert outcome.report["counts"]["audit_record"]["created"] == 5
    changed = world.journal.of_type("import.map_changed")
    assert [(entry["added"], entry["removed"], entry["remapped"]) for entry in changed] == [(1, 0, 0), (0, 0, 1)]
