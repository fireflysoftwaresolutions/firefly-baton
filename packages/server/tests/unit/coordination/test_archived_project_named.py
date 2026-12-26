"""A claim in an archived project is refused naming the project (R21.5): the path's project, as the portfolio reads
it, carries no name, so the refusal reads the project's own record for it."""

from __future__ import annotations

import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.coordination.application.ports import PathProject
from baton_server.shared.kernel.errors import Forbidden
from packages.server.tests.unit.coordination.builders import PROJECT
from packages.server.tests.unit.coordination.test_claim_service import ANA, World


async def test_a_claim_on_a_path_of_archived_legacy_is_refused_with_legacy_is_archived() -> None:
    """AC-87: An archived project accepts no claims: Ana's claim on a path of archived Legacy is refused with "Legacy
    is archived", and nothing is granted or journaled."""
    world = World()
    world.store.project_names[PROJECT] = "Legacy"

    async def archived(org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject:
        return PathProject(PROJECT, world.store.policy, archived=True)

    world.store.project_of_path = archived

    with pytest.raises(Forbidden) as refused:
        await world.claim(ANA, "ledger/close.py")

    assert (refused.value.slug, refused.value.detail) == (
        ProblemType.ARCHIVED_PROJECT,
        "Legacy is archived: it accepts no claims.",
    )
    assert (world.store.rows, world.types()) == ({}, [])
