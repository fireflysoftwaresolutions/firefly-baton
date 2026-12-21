"""The directory checkpoint sink: write once, never overwrite, skip bodies whose digest does not match (ADR 0004)."""

import datetime as dt
import json
import uuid
from pathlib import Path

import pytest

from baton_server.journal.adapters.sink.directory import DirectorySink
from baton_server.journal.domain.verification import Checkpoint, CheckpointReason
from baton_server.shared.kernel.events import ChainKind

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
CHAIN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-aaaaaaaaaaaa")


def checkpoint(last_seq: int, prev: str | None = None) -> Checkpoint:
    return Checkpoint(
        org_id=ORG,
        id=uuid.uuid4(),
        chain_id=CHAIN,
        chain_kind=ChainKind.PROJECT,
        reason=CheckpointReason.HOURLY,
        first_seq=1,
        first_prev_hash="0" * 64,
        last_seq=last_seq,
        last_hash=f"{last_seq:064x}",
        issued_at=dt.datetime(2026, 12, 21, 11, 0, tzinfo=dt.UTC),
        prev_checkpoint=prev,
    )


async def test_written_checkpoints_read_back_oldest_first(tmp_path: Path) -> None:
    sink = DirectorySink(tmp_path)
    first = checkpoint(10)
    second = checkpoint(20, first.digest)
    assert await sink.write(second) == f"file:{CHAIN}/20-{second.digest}.json"
    await sink.write(first)
    read = await sink.read_all(ORG, CHAIN)
    assert [item.last_seq for item in read] == [10, 20]
    assert read[1].prev_checkpoint == first.digest
    assert read[0].digest == first.digest


async def test_a_checkpoint_is_never_overwritten(tmp_path: Path) -> None:
    sink = DirectorySink(tmp_path)
    one = checkpoint(10)
    await sink.write(one)
    with pytest.raises(FileExistsError):
        await sink.write(one)


async def test_a_body_whose_digest_does_not_match_its_name_is_skipped(tmp_path: Path) -> None:
    sink = DirectorySink(tmp_path)
    one = checkpoint(10)
    await sink.write(one)
    path = tmp_path / str(CHAIN) / f"10-{one.digest}.json"
    body = json.loads(path.read_text())
    body["last_hash"] = "f" * 64
    path.chmod(0o640)  # the sink writes read-only files; an operator with write access tampers anyway
    path.write_text(json.dumps(body))
    assert await sink.read_all(ORG, CHAIN) == []


async def test_another_organizations_checkpoints_are_not_read(tmp_path: Path) -> None:
    sink = DirectorySink(tmp_path)
    await sink.write(checkpoint(10))
    assert await sink.read_all(uuid.uuid4(), CHAIN) == []


async def test_an_unreadable_directory_is_reported(tmp_path: Path) -> None:
    sink = DirectorySink(tmp_path / "missing")
    assert not await sink.healthy()
    with pytest.raises(FileNotFoundError):
        await sink.read_all(ORG, CHAIN)
