"""Every identity unit test runs on pyfly units of the in-memory transaction manager."""

from collections.abc import Iterator

import pytest

from packages.server.tests.unit.shared.transactions import MemoryTransactionManager, memory_transactions


@pytest.fixture(autouse=True)
def transactions() -> Iterator[MemoryTransactionManager]:
    with memory_transactions() as manager:
        yield manager
