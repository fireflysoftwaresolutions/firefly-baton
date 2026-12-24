"""The hash-chained journal: appends, texts, verification, checkpoints, export, retention and erasure (R9)."""

import dataclasses
import hashlib
import json
import uuid

import pytest

from baton_server.journal.application.api import ChainBatch, Journal
from baton_server.journal.application.services import CheckpointWriter, JournalService
from baton_server.journal.domain.entries import commitment, recompute_hash
from baton_server.journal.domain.verification import CheckpointReason, Failure, checkpoint_due
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.journal.fakes import (
    CheckpointStoreView,
    MemoryJournal,
    MemoryReaders,
    MemorySink,
    MemorySubjects,
    exported,
)
from packages.server.tests.unit.shared.clock import FixedClock

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")


def attribution(member: uuid.UUID | None = ANA) -> Attribution:
    return Attribution(org_id=ORG, trust=TrustLevel.DEVICE_HOOK, member_id=member)


def claim_event(n: int, reason: str | None = None) -> DomainEvent:
    texts = (TextField("reason", reason, ANA),) if reason else ()
    return DomainEvent("claim.granted", "claim", uuid.UUID(int=n), {"mode": "exclusive", "fencing_token": n}, texts)


class Harness:
    def __init__(self) -> None:
        self.memory = MemoryJournal()
        self.clock = FixedClock()
        self.sink = MemorySink()
        self.checkpoints = CheckpointStoreView(self.memory)
        self.writer = CheckpointWriter(self.checkpoints, self.sink, self.clock)
        self.journal = Journal(self.memory, self.clock, reader=self.memory, texts=self.memory, text_writer=self.memory)
        self.readers = MemoryReaders()
        self.readers.projects[ANA] = frozenset({PROJECT})
        self.subjects = MemorySubjects()
        self.service = JournalService(
            self.memory,
            self.memory,
            self.checkpoints,
            self.sink,
            self.memory,
            self.writer,
            self.clock,
            subjects=self.subjects,
            readers=self.readers,
        )

    async def project_chain(self) -> uuid.UUID:
        return await self.memory.chain_id(ORG, ChainRef.project(PROJECT))


def auditor(*scopes: Scope) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(scopes),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=ANA,
        org_role=OrgRole.AUDITOR,
    )


async def test_entries_chain_with_the_contract_formula() -> None:
    harness = Harness()
    entries = await harness.journal.record(
        ORG, ChainRef.project(PROJECT), [claim_event(1), claim_event(2)], attribution(), project_id=PROJECT
    )
    assert [entry.seq for entry in entries] == [1, 2]
    prev = "0" * 64
    for entry in entries:
        canonical = json.dumps(entry.content(), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        expected = hashlib.sha256(b"baton-journal-v1\n" + canonical + b"\n" + prev.encode()).hexdigest()
        assert entry.prev_hash == prev
        assert entry.hash == expected
        prev = expected
    content = entries[0].content()
    assert content["recorded_at"] == "2026-12-21T10:00:00.000000Z"
    assert content["attribution"]["member"] == str(ANA)
    assert content["payload"] == {"fencing_token": 1, "mode": "exclusive"}
    assert content["project"] == str(PROJECT)


async def test_free_text_is_a_salted_commitment_outside_the_payload() -> None:
    harness = Harness()
    (entry,) = await harness.journal.record(
        ORG, ChainRef.project(PROJECT), [claim_event(1, "refund refactor")], attribution()
    )
    (field, text_id, digest) = entry.content()["texts"][0].values()
    assert field == "reason"
    stored = harness.memory.texts[uuid.UUID(text_id)]
    assert digest == commitment(stored.salt, "refund refactor").hex()
    assert "refund refactor" not in json.dumps(entry.content())


async def test_a_stored_text_is_referenced_not_copied() -> None:
    harness = Harness()
    stored = await harness.journal.store_text(ORG, "reason", "keep this", author_member_id=ANA, limit=500)
    event = DomainEvent("claim.granted", "claim", uuid.UUID(int=1), {}, (stored,))
    (entry,) = await harness.journal.record(ORG, ChainRef.project(PROJECT), [event], attribution())
    assert len(harness.memory.texts) == 1
    assert entry.text_refs[0][1] == stored.text_id
    assert entry.texts == ()


async def test_two_chains_lock_their_heads_in_sorted_order() -> None:
    harness = Harness()
    first = await harness.memory.chain_id(ORG, ChainRef.project(PROJECT))
    second = await harness.memory.chain_id(ORG, ChainRef.organization(ORG))
    harness.memory.lock_order.clear()
    await harness.journal.record_many(
        ORG,
        [
            ChainBatch(ChainRef.organization(ORG), [claim_event(1)], attribution()),
            ChainBatch(ChainRef.project(PROJECT), [claim_event(2)], attribution()),
        ],
    )
    assert harness.memory.lock_order == sorted([first, second])


async def test_an_entry_attributed_to_another_organization_is_refused() -> None:
    harness = Harness()
    foreign = Attribution(org_id=uuid.uuid4(), trust=TrustLevel.SYSTEM)
    with pytest.raises(ValueError, match="own organization"):
        await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(1)], foreign)


async def test_observers_see_each_sealed_batch() -> None:
    harness = Harness()
    seen: list[int] = []

    class Observer:
        async def observe(self, entries: object) -> None:
            seen.extend(entry.seq for entry in entries)  # type: ignore[attr-defined]

    harness.journal.add_observer(Observer())
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(1), claim_event(2)], attribution())
    assert seen == [1, 2]


async def write_some(harness: Harness, count: int = 3) -> uuid.UUID:
    await harness.journal.record(
        ORG, ChainRef.project(PROJECT), [claim_event(n, f"reason {n}") for n in range(1, count + 1)], attribution()
    )
    return await harness.project_chain()


async def test_an_untouched_chain_verifies() -> None:
    harness = Harness()
    chain = await write_some(harness)
    result = await harness.service.verify_chain(ORG, chain)
    assert result.verified
    assert result.entries == 3
    assert result.last_seq == 3


async def test_an_altered_payload_is_found_at_its_sequence() -> None:
    harness = Harness()
    chain = await write_some(harness)
    entries = harness.memory.entries_by_chain[chain]
    entries[1] = dataclasses.replace(entries[1], payload={"mode": "shared"})
    result = await harness.service.verify_chain(ORG, chain)
    assert (result.verified, result.failure, result.at_seq) == (False, Failure.ALTERED, 2)


async def test_a_removed_entry_is_found_as_missing() -> None:
    """AC-44: A deleted entry is detected."""
    harness = Harness()
    chain = await write_some(harness)
    del harness.memory.entries_by_chain[chain][1]
    result = await harness.service.verify_chain(ORG, chain)
    assert (result.failure, result.at_seq) == (Failure.MISSING, 2)


async def test_a_cut_tail_is_found_as_a_head_mismatch() -> None:
    harness = Harness()
    chain = await write_some(harness)
    harness.memory.entries_by_chain[chain].pop()
    result = await harness.service.verify_chain(ORG, chain)
    assert result.failure is Failure.HEAD_MISMATCH


async def test_a_copied_entry_is_found_as_reordered_at_its_sequence() -> None:
    harness = Harness()
    chain = await write_some(harness)
    entries = harness.memory.entries_by_chain[chain]
    entries.insert(2, entries[1])
    result = await harness.service.verify_chain(ORG, chain)
    assert (result.verified, result.failure, result.at_seq) == (False, Failure.REORDERED, 2)


async def test_a_head_whose_hash_was_changed_is_a_head_mismatch() -> None:
    harness = Harness()
    chain = await write_some(harness)
    harness.memory.heads[chain] = dataclasses.replace(harness.memory.heads[chain], hash="0" * 64)
    result = await harness.service.verify_chain(ORG, chain)
    assert (result.verified, result.failure) == (False, Failure.HEAD_MISMATCH)


async def test_a_prefix_whose_last_entry_was_removed_is_missing_that_entry() -> None:
    harness = Harness()
    chain = await write_some(harness)
    del harness.memory.entries_by_chain[chain][1]
    result = await harness.service.verify_chain(ORG, chain, to_seq=2)
    assert (result.verified, result.failure, result.at_seq) == (False, Failure.MISSING, 2)


async def test_a_prefix_that_ends_on_a_checkpoint_checks_that_checkpoint() -> None:
    harness = Harness()
    chain = await write_some(harness)
    await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    await write_some(harness, 2)
    # An operator rewrites entry 2 and re-hashes every later entry and the head, as AB-56 does.
    rehash_from(harness, chain, 1)
    result = await harness.service.verify_chain(ORG, chain, to_seq=3)
    assert (result.verified, result.failure, result.at_seq) == (False, Failure.CHECKPOINT_MISMATCH, 3)


async def test_a_prefix_asked_past_a_cut_head_still_checks_the_checkpoints_beyond_the_head() -> None:
    harness = Harness()
    chain = await write_some(harness, 6)
    await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    # An operator cuts the chain back to two entries and moves the head with it.
    entries = harness.memory.entries_by_chain[chain]
    del entries[2:]
    harness.memory.heads[chain] = dataclasses.replace(harness.memory.heads[chain], seq=2, hash=entries[-1].hash)
    result = await harness.service.verify_chain(ORG, chain, to_seq=4)
    assert (result.verified, result.failure, result.at_seq) == (False, Failure.CHECKPOINT_MISMATCH, 6)


def rehash_from(harness: Harness, chain: uuid.UUID, changed_index: int) -> None:
    entries = harness.memory.entries_by_chain[chain]
    prev = entries[changed_index - 1].hash
    for index in range(changed_index, len(entries)):
        changed = dataclasses.replace(
            entries[index], payload={"mode": "shared"} if index == changed_index else entries[index].payload
        )
        changed = dataclasses.replace(changed, prev_hash=prev, hash=recompute_hash(changed.content(), prev))
        entries[index] = changed
        prev = changed.hash
    harness.memory.heads[chain] = dataclasses.replace(harness.memory.heads[chain], hash=prev)


async def test_a_recomputed_chain_fails_against_the_external_checkpoint() -> None:
    harness = Harness()
    chain = await write_some(harness)
    await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    # An operator rewrites entry 2 and re-hashes every later entry and the head, as AB-56 does.
    entries = harness.memory.entries_by_chain[chain]
    prev = entries[0].hash
    for index in range(1, len(entries)):
        changed = dataclasses.replace(
            entries[index], payload={"mode": "shared"} if index == 1 else entries[index].payload
        )
        changed = dataclasses.replace(changed, prev_hash=prev, hash=recompute_hash(changed.content(), prev))
        entries[index] = changed
        prev = changed.hash
    harness.memory.heads[chain] = dataclasses.replace(harness.memory.heads[chain], hash=prev)
    result = await harness.service.verify_chain(ORG, chain)
    assert (result.verified, result.failure, result.at_seq) == (False, Failure.CHECKPOINT_MISMATCH, 3)


async def test_a_removed_checkpoint_breaks_the_checkpoint_chain() -> None:
    harness = Harness()
    chain = await write_some(harness, 2)
    first = await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    await write_some(harness, 1)
    second = await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    await write_some(harness, 1)
    await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    del harness.sink.written[second.sink_name]
    result = await harness.service.verify_chain(ORG, chain)
    assert (result.verified, result.failure) == (False, Failure.CHECKPOINT_CHAIN_BROKEN)
    assert result.at_checkpoint is not None
    assert result.at_checkpoint != first.id


async def test_an_unreadable_sink_fails_the_verification() -> None:
    harness = Harness()
    chain = await write_some(harness)

    async def unreadable(org_id: uuid.UUID, chain_id: uuid.UUID) -> list[object]:
        raise OSError("sink offline")

    harness.sink.read_all = unreadable  # type: ignore[method-assign]
    result = await harness.service.verify_chain(ORG, chain)
    assert (result.verified, result.failure) == (False, Failure.SINK_UNREADABLE)


async def test_verification_names_the_anchoring_checkpoint() -> None:
    harness = Harness()
    chain = await write_some(harness)
    checkpoint = await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    # A sink body carries no id: the verifier names the database checkpoint with the same digest.
    sunk = next(iter(harness.sink.written))
    harness.sink.written[sunk] = dataclasses.replace(harness.sink.written[sunk], id=uuid.uuid4())
    result = await harness.service.verify_chain(ORG, chain)
    assert result.verified
    assert result.anchored_by == checkpoint.id
    assert result.checkpoints_checked == 1


async def test_erasure_keeps_the_chain_verifying() -> None:
    """AC-45 (in part: views and exports): Erasure keeps the journal verifiable."""
    harness = Harness()
    chain = await write_some(harness)
    assert await harness.service.erase_member_texts(ORG, ANA) == 3
    result = await harness.service.verify_chain(ORG, chain)
    assert result.verified
    bodies = await harness.journal.texts(ORG, list(harness.memory.texts))
    assert all(view.body is None and view.erased for view in bodies.values())


async def test_retention_keeps_the_chain_verifying_from_the_first_retained_entry() -> None:
    """AC-49 (in part: the removal recorded): Retention removes old entries and the chain still verifies."""
    harness = Harness()
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(1), claim_event(2)], attribution())
    harness.clock.advance(days=400)
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(3)], attribution())
    removed = await harness.service.apply_retention(ORG, retention_months=13)
    chain = await harness.project_chain()
    assert removed == [(chain, 2)]
    head = harness.memory.heads[chain]
    assert head.first_retained_seq == 3
    result = await harness.service.verify_chain(ORG, chain)
    assert result.verified
    assert result.entries == 1


async def retained_with_checkpoints(harness: Harness) -> tuple[uuid.UUID, list[str]]:
    """Two hourly checkpoints, then retention removes entries 1 and 2 and writes its own checkpoint."""
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(1)], attribution())
    chain = await harness.project_chain()
    await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(2)], attribution())
    await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    harness.clock.advance(days=400)
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(3)], attribution())
    assert await harness.service.apply_retention(ORG, retention_months=13) == [(chain, 2)]
    by_seq = sorted(harness.sink.written.values(), key=lambda checkpoint: (checkpoint.last_seq, checkpoint.issued_at))
    return chain, [checkpoint.sink_name for checkpoint in by_seq]


async def test_after_retention_the_checkpoints_before_its_own_are_not_checked() -> None:
    harness = Harness()
    chain, (_, second_hourly, retention) = await retained_with_checkpoints(harness)
    assert harness.sink.written[retention].reason is CheckpointReason.RETENTION
    del harness.sink.written[second_hourly]
    result = await harness.service.verify_chain(ORG, chain)
    assert result.verified
    assert result.checkpoints_checked == 1


async def test_a_retention_that_removed_every_entry_checks_its_checkpoint_against_the_kept_hash() -> None:
    harness = Harness()
    chain = await write_some(harness)
    harness.clock.advance(days=400)
    assert await harness.service.apply_retention(ORG, retention_months=13) == [(chain, 3)]
    assert harness.memory.heads[chain].first_retained_seq == 4
    assert (await harness.service.verify_chain(ORG, chain)).verified
    (retention,) = harness.sink.written
    harness.sink.written[retention] = dataclasses.replace(harness.sink.written[retention], last_hash="0" * 64)
    result = await harness.service.verify_chain(ORG, chain)
    assert (result.verified, result.failure, result.at_seq) == (False, Failure.CHECKPOINT_MISMATCH, 3)


async def test_a_legal_hold_blocks_retention() -> None:
    harness = Harness()
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(1)], attribution())
    harness.clock.advance(days=400)
    harness.memory.hold = True
    assert await harness.service.apply_retention(ORG, retention_months=3) == []
    assert len(harness.memory.entries_by_chain[await harness.project_chain()]) == 1


def test_checkpoints_are_due_hourly_for_changed_chains_and_every_ten_thousand_entries() -> None:
    assert checkpoint_due(head_seq=10_000, last_checkpoint_seq=0, changed_since_hour=False) is CheckpointReason.COUNT
    assert checkpoint_due(head_seq=5, last_checkpoint_seq=3, changed_since_hour=True) is CheckpointReason.HOURLY
    assert checkpoint_due(head_seq=5, last_checkpoint_seq=5, changed_since_hour=True) is None
    assert checkpoint_due(head_seq=9_999, last_checkpoint_seq=0, changed_since_hour=False) is None


async def test_checkpoints_link_to_the_previous_digest_and_go_to_the_sink() -> None:
    harness = Harness()
    chain = await write_some(harness)
    first = await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    await write_some(harness, 1)
    second = await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    assert first.prev_checkpoint is None
    assert second.prev_checkpoint == first.digest
    assert first.sink_name in harness.sink.written
    assert harness.memory.sink_refs[first.id] == f"memory:{first.sink_name}"


async def test_a_failing_sink_is_counted_retried_and_reported() -> None:
    harness = Harness()
    chain = await write_some(harness)
    harness.sink.fail = True
    checkpoint = await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    harness.clock.advance(hours=2, seconds=1)
    state = await harness.service.sink_state(ORG)
    assert not state.healthy
    assert state.failed_writes == 1
    assert state.stale_chains == (chain,)
    harness.sink.fail = False
    assert await harness.writer.retry_unwritten() == 0
    assert checkpoint.sink_name in harness.sink.written


async def test_the_export_streams_a_header_entries_and_checkpoints() -> None:
    harness = Harness()
    chain = await write_some(harness)
    lines = await exported(harness.service, auditor(Scope.JOURNAL_EXPORT), chain)
    assert lines[0] == {
        "format": "baton-journal-export",
        "v": 1,
        "org": str(ORG),
        "chain": str(chain),
        "from_seq": 1,
        "to_seq": 3,
    }
    assert [line["entry"]["seq"] for line in lines[1:4]] == [1, 2, 3]
    assert "checkpoint" in lines[-1]
    assert lines[1]["texts"]  # an auditor with journal:export sees texts


async def test_an_export_without_text_rights_holds_no_text() -> None:
    harness = Harness()
    chain = await write_some(harness)
    reader = Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.JOURNAL_EXPORT}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=ANA,
        org_role=OrgRole.MEMBER,
    )
    lines = await exported(harness.service, reader, chain)
    assert all("texts" not in line for line in lines)
    assert "reason 1" not in json.dumps(lines)


async def test_reading_the_journal_needs_its_scope() -> None:
    harness = Harness()
    chain = await write_some(harness)
    with pytest.raises(Forbidden):
        await harness.service.verify(auditor(Scope.READ), chain)
    with pytest.raises(Forbidden):
        await exported(harness.service, auditor(Scope.JOURNAL_READ), chain)
