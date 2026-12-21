"""The checkpoint sink on pyfly's local archive: each checkpoint is an object addressed by its digest, listed by
the chain's immutable slots, read back in order, written once however often it is retried, and verified by the
journal against the sink rather than the database's copy (C-BE-26)."""

import dataclasses
import datetime as dt
import os
import uuid
from pathlib import Path

import pytest
from pyfly.audit.local_archive import LocalArchiveAdapter

from baton_server.journal.adapters.sink.archive import ArchiveCheckpointSink, checkpoint_content
from baton_server.journal.adapters.sink.configured import NoSink, sink_for
from baton_server.journal.application.services import CheckpointWriter, JournalService
from baton_server.journal.domain.entries import recompute_hash
from baton_server.journal.domain.verification import Checkpoint, CheckpointReason, Failure
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import ChainKind, ChainRef
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.journal.fakes import CheckpointStoreView
from packages.server.tests.unit.journal.test_journal import ORG, PROJECT, Harness, attribution, claim_event

pytestmark = pytest.mark.skipif(os.name != "posix", reason="pyfly's local archive needs POSIX directory handles")

CHAIN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c4a1")
AT = dt.datetime(2026, 12, 21, 11, 0, tzinfo=dt.UTC)


def checkpoint(last_seq: int, prev: str | None = None, chain: uuid.UUID = CHAIN) -> Checkpoint:
    return Checkpoint(
        org_id=ORG,
        id=uuid.uuid4(),
        chain_id=chain,
        chain_kind=ChainKind.PROJECT,
        reason=CheckpointReason.HOURLY,
        first_seq=1,
        first_prev_hash="0" * 64,
        last_seq=last_seq,
        last_hash=f"{last_seq:064x}",
        issued_at=AT + dt.timedelta(hours=last_seq),
        prev_checkpoint=prev,
    )


def archive_sink(root: Path) -> ArchiveCheckpointSink:
    archive = LocalArchiveAdapter(root, sink_id="baton-checkpoints")
    return ArchiveCheckpointSink(archive, archive, backend=archive)


async def test_the_object_is_addressed_by_the_checkpoints_digest(tmp_path: Path) -> None:
    sink = archive_sink(tmp_path / "sink")
    first = checkpoint(10)
    assert await sink.write(first) == f"archive:{first.digest}"
    assert (tmp_path / "sink" / "objects" / first.digest).read_bytes() == checkpoint_content(first)


async def test_checkpoints_are_read_back_oldest_first_with_their_bodies(tmp_path: Path) -> None:
    sink = archive_sink(tmp_path / "sink")
    first = checkpoint(10)
    second = checkpoint(20, first.digest)
    third = checkpoint(30, second.digest)
    for written in (first, second, third):
        await sink.write(written)
    found = await sink.read_all(ORG, CHAIN)
    assert [(item.last_seq, item.digest) for item in found] == [
        (10, first.digest),
        (20, second.digest),
        (30, third.digest),
    ]
    assert await sink.read_all(ORG, uuid.uuid4()) == []


async def test_a_retried_write_takes_no_second_slot(tmp_path: Path) -> None:
    sink = archive_sink(tmp_path / "sink")
    first = checkpoint(10)
    await sink.write(first)
    await sink.write(first)
    assert [item.digest for item in await sink.read_all(ORG, CHAIN)] == [first.digest]


async def test_a_slot_taken_by_another_writer_moves_the_write_to_the_next_slot(tmp_path: Path) -> None:
    root = tmp_path / "sink"
    sink = archive_sink(root)
    first, second = checkpoint(10), checkpoint(20)
    await sink.write(first)
    # A concurrent writer that read the same free slot: the slot it lost to is refused, the next one is free.
    other = archive_sink(root)
    real_next_free = other._next_free

    async def stale(org_id: uuid.UUID, chain_id: uuid.UUID, digest: str) -> int | None:
        await real_next_free(org_id, chain_id, digest)
        return 1

    other._next_free = stale
    await other.write(second)
    assert [item.last_seq for item in await sink.read_all(ORG, CHAIN)] == [10, 20]


async def test_many_checkpoints_find_their_free_slot(tmp_path: Path) -> None:
    sink = archive_sink(tmp_path / "sink")
    previous: str | None = None
    for last_seq in range(1, 38):
        written = checkpoint(last_seq, previous)
        await sink.write(written)
        previous = written.digest
    found = await sink.read_all(ORG, CHAIN)
    assert [item.last_seq for item in found] == list(range(1, 38))


async def test_an_unreadable_archive_is_an_os_error(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x")
    sink = archive_sink(blocker)
    with pytest.raises(OSError, match="cannot be read"):
        await sink.read_all(ORG, CHAIN)
    assert await sink.healthy() is False


async def test_the_journal_verifies_against_the_archive_and_catches_a_rewritten_chain(tmp_path: Path) -> None:
    harness = Harness()
    sink = archive_sink(tmp_path / "sink")
    harness.writer = CheckpointWriter(CheckpointStoreView(harness.memory), sink, harness.clock)
    service = JournalService(
        harness.memory, harness.memory, harness.checkpoints, sink, harness.memory, harness.writer, harness.clock
    )
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(1), claim_event(2)], attribution())
    chain = await harness.project_chain()
    await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    assert (await service.verify_chain(ORG, chain)).verified
    # An operator rewrites entry 2 and recomputes its hash and the head: only the archived checkpoint knows.
    entries = harness.memory.entries_by_chain[chain]
    forged = dataclasses.replace(entries[1], payload={"mode": "shared", "fencing_token": 2})
    forged = dataclasses.replace(forged, hash=recompute_hash(forged.content(), forged.prev_hash))
    entries[1] = forged
    harness.memory.heads[chain] = dataclasses.replace(harness.memory.heads[chain], hash=forged.hash)
    result = await service.verify_chain(ORG, chain)
    assert (result.verified, result.failure, result.at_seq) == (False, Failure.CHECKPOINT_MISMATCH, 2)


def test_without_a_configured_directory_there_is_no_sink() -> None:
    assert isinstance(sink_for("none", None), NoSink)
    assert isinstance(sink_for("directory", "  "), NoSink)


async def test_no_sink_fails_every_verification_rather_than_trusting_the_database() -> None:
    harness = Harness()
    service = JournalService(
        harness.memory, harness.memory, harness.checkpoints, NoSink(), harness.memory, harness.writer, harness.clock
    )
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(1)], attribution())
    result = await service.verify_chain(ORG, await harness.project_chain())
    assert (result.verified, result.failure) == (False, Failure.SINK_UNREADABLE)


async def test_an_export_without_a_readable_sink_carries_the_stored_checkpoints() -> None:
    harness = Harness()
    writer = CheckpointWriter(harness.checkpoints, NoSink(), harness.clock)
    service = JournalService(
        harness.memory, harness.memory, harness.checkpoints, NoSink(), harness.memory, writer, harness.clock
    )
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(1), claim_event(2)], attribution())
    chain = await harness.project_chain()
    auditor = Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.JOURNAL_EXPORT}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=uuid.uuid4(),
        org_role=OrgRole.AUDITOR,
    )
    lines = [line async for line in await service.export(auditor, chain, None, None)]
    assert [line["entry"]["seq"] for line in lines if "entry" in line] == [1, 2]
    (stored,) = [line for line in lines if "checkpoint" in line]
    assert (stored["checkpoint"]["reason"], stored["checkpoint"]["last_seq"]) == ("export", 2)
    assert writer.failed_writes == 1
