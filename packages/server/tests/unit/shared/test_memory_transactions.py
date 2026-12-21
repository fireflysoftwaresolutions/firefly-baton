"""The in-memory transaction manager the unit tests run on behaves as pyfly's units do: a nested scope gets a
savepoint, and its failure rolls back to that savepoint while the outer unit still commits."""

import pytest
from pyfly.data import transactional
from pyfly.data.transaction import Propagation

from packages.server.tests.unit.shared.transactions import memory_transactions


@transactional(propagation=Propagation.NESTED)
async def inner(fail: bool) -> str:
    if fail:
        raise ValueError("inner failure")
    return "inner done"


@transactional
async def outer(fail_inner: bool) -> str:
    try:
        return await inner(fail_inner)
    except ValueError:
        return "outer kept going"


async def test_a_failed_nested_scope_rolls_back_to_its_savepoint_and_the_unit_commits() -> None:
    with memory_transactions() as manager:
        assert await outer(fail_inner=True) == "outer kept going"
    kinds = [entry[0] for entry in manager.log]
    assert kinds == ["begin", "savepoint", "rollback to", "commit"]


async def test_a_nested_scope_that_succeeds_releases_its_savepoint() -> None:
    with memory_transactions() as manager:
        assert await outer(fail_inner=False) == "inner done"
    assert [entry[0] for entry in manager.log] == ["begin", "savepoint", "release", "commit"]


async def test_a_failure_outside_any_savepoint_rolls_the_unit_back() -> None:
    @transactional
    async def failing() -> None:
        raise RuntimeError("unit failure")

    with memory_transactions() as manager, pytest.raises(RuntimeError):
        await failing()
    assert manager.outcomes() == ["rollback"]
