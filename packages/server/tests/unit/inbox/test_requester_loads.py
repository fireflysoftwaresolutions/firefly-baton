"""A take request's requester load (R56.9, R59.6): the work context counts the person's open items and steps over the
projects the reader may see, and identity gives their capacity; a person with nothing open has a load of 0."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from typing import Any, cast

from pyfly.container import Provider

from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.bindings import WorkRequesterLoads
from baton_server.inbox.application.ports import PersonLoad
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.api import WorkApi
from baton_server.work.application.ports import LoadCount
from packages.server.tests.unit.inbox.test_inbox_services import ANA, BEN, CARL, principal
from packages.server.tests.unit.knowledge.test_knowledge_bindings import provided

GONE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f0f0")  # a former member: identity knows no work facts of theirs


class Work:
    def __init__(self, counts: Mapping[uuid.UUID, LoadCount]) -> None:
        self.counts = dict(counts)
        self.asked: list[tuple[uuid.UUID | None, list[uuid.UUID]]] = []

    async def load(self, reader: Principal, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, LoadCount]:
        self.asked.append((reader.member_id, sorted(member_ids)))
        return {member: self.counts[member] for member in member_ids if member in self.counts}


class Fact:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity


class Identity:
    def __init__(self, capacities: Mapping[uuid.UUID, int]) -> None:
        self.capacities = dict(capacities)

    async def work_facts(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Any]:
        return {member: Fact(self.capacities[member]) for member in member_ids if member in self.capacities}


async def test_a_requesters_load_counts_their_open_work_as_the_reader_sees_it_against_their_capacity() -> None:
    work = Work({BEN: LoadCount(items=2, steps=1)})
    identity = cast("IdentityApi", Identity({BEN: 5, CARL: 4}))
    loads = WorkRequesterLoads(cast("Provider[WorkApi]", provided(work)), identity)
    found = await loads.loads(principal(ANA), [BEN, CARL, GONE])
    assert found == {BEN: PersonLoad(open=3, capacity=5), CARL: PersonLoad(open=0, capacity=4)}
    assert work.asked == [(ANA, sorted([BEN, CARL]))]
