"""Journal subjects that are text (a registry reference, a type key) next to UUID subjects: a text subject seals
into the chain as written and verifies; one longer than the column's 600 characters is refused; a UUID subject
keeps its canonical form, so the hash of an entry written before text subjects existed stays the same."""

import datetime as dt
import uuid

import pytest

from baton_server.journal.domain.entries import ChainHead, seal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import ChainRef, DomainEvent
from packages.server.tests.unit.journal.test_journal import ORG, PROJECT, Harness, attribution

CHAIN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")
ENTRY = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-eeeeeeeeeeee")
CLAIM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000c1")
AT = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)


def sealed(event: DomainEvent) -> str:
    entry = seal(
        head=ChainHead(CHAIN, 0, "0" * 64),
        org_id=ORG,
        entry_id=ENTRY,
        event=event,
        recorded_at=AT,
        project_id=None,
        attribution=Attribution(org_id=ORG, trust=TrustLevel.SYSTEM),
        text_ids=[],
    )
    return entry.hash


def test_a_uuid_subject_keeps_the_hash_it_had_before_text_subjects() -> None:
    event = DomainEvent("claim.granted", "claim", CLAIM, {"mode": "exclusive", "fencing_token": 7})
    assert sealed(event) == "085fb9862877dc242382b887625fffa20c77e66d4fbdc4ed7a78e958135b771c"


async def test_a_text_subject_seals_as_written_and_the_chain_verifies() -> None:
    harness = Harness()
    event = DomainEvent("schema.published", "schema", "org:playbook/vendor-review@3", {"ref": "x"})
    [entry] = await harness.journal.record(ORG, ChainRef.project(PROJECT), [event], attribution(), project_id=PROJECT)
    assert entry.subject_id == "org:playbook/vendor-review@3"
    assert entry.content()["subject"] == {"type": "schema", "id": "org:playbook/vendor-review@3"}
    result = await harness.service.verify_chain(ORG, await harness.project_chain())
    assert result.verified


def test_a_text_subject_longer_than_600_characters_is_refused() -> None:
    assert sealed(DomainEvent("schema.published", "schema", "s" * 600, {}))
    with pytest.raises(ValueError, match="600"):
        sealed(DomainEvent("schema.published", "schema", "s" * 601, {}))
