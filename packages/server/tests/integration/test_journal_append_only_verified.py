"""The journal is append-only (R9.2), end to end on PostgreSQL 17: a project's chain of 100 sealed entries, the
service's runtime role refused an UPDATE and a DELETE of entry 50's row, and verification of the 100 entries passes
after them."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.sink.directory import DirectorySink
from packages.server.tests.integration.test_checkpoint_chain import REPOSITORIES, grow, service, verified
from packages.server.tests.integration.units import slice_of


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=4) as started:
        yield started


async def test_the_runtime_role_cannot_update_or_delete_entry_50_and_the_100_entries_still_verify(
    context: ApplicationContext, baton: Any, organization: Any, tmp_path: Path
) -> None:
    """AC-478: both statements on entry 50 are refused by the database, and verification of the chain's 100 entries
    passes after them (the contract has no operation that changes an entry: ``test_journal_append_only.py``)."""
    chain = await grow(organization, 100)
    for statement in (
        "UPDATE baton.journal_entries SET type = 'test.tampered' WHERE org_id = $1 AND chain_id = $2 AND seq = 50",
        "DELETE FROM baton.journal_entries WHERE org_id = $1 AND chain_id = $2 AND seq = 50",
    ):
        async with baton.transaction("baton_app", organization.id) as connection:
            with pytest.raises(asyncpg.InsufficientPrivilegeError, match="permission denied"):
                await connection.execute(statement, organization.id, chain)

    result = await verified(organization, service(DirectorySink(tmp_path)), chain)
    assert (result.verified, result.failure, result.first_seq, result.entries, result.last_seq) == (
        True,
        None,
        1,
        100,
        100,
    )
