"""An archived project is read-only and accepts no claims (R21.5): a claim on a part of it is refused with
``archived-project``, and nothing is granted, queued or journaled for it."""

from __future__ import annotations

import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.coordination.application.ports import PathProject
from baton_server.shared.kernel.errors import Forbidden
from packages.server.tests.unit.coordination.builders import PROJECT
from packages.server.tests.unit.coordination.test_claim_service import ANA, World


def archive(world: World) -> None:
    """The project the source's paths belong to is Legacy, archived."""

    async def archived(org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject:
        return PathProject(PROJECT, world.store.policy, archived=True, name="Legacy")

    world.store.project_of_path = archived


async def test_a_claim_on_a_path_of_an_archived_project_is_refused_and_leaves_nothing() -> None:
    """AC-87 (in part: the project's name in the answer): An archived project accepts no claims."""
    world = World()
    archive(world)

    with pytest.raises(Forbidden) as refused:
        await world.claim(ANA, "ledger/close.py", wait=True)

    assert refused.value.slug == ProblemType.ARCHIVED_PROJECT
    assert (world.store.rows, world.types()) == ({}, [])
