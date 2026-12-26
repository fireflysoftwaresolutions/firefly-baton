"""An in-memory pyfly transaction manager for unit tests of ``@transactional`` handlers and the command gateway.

``memory_transactions()`` binds it as the primary datasource for the block, so ``@transactional`` and
``TransactionTemplate`` open real pyfly units (propagation, rollback rules, synchronizations) with no database. The
manager records what happened to each unit, in order, and the transaction settings bound when it began, so a test
can assert that a refusal rolled back and its aftermath committed in a second unit, or which organization a unit
ran for.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from pyfly.data.transaction.definition import TransactionDefinition
from pyfly.data.transaction.manager import TransactionCapabilities
from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry
from pyfly.data.transaction.unit_of_work import UnitOfWork

from baton_server.shared.kernel.transactions import TransactionSettings, current_transaction_settings

PRIMARY = "primary"
_active: list["MemoryTransactionManager"] = []


@dataclass(frozen=True)
class Savepoint:
    unit_id: int
    number: int


@dataclass
class MemoryTransactionManager:
    """Every unit is a dict resource; ``log`` holds ``("begin", id, read_only)``, ``("commit", id)``,
    ``("rollback", id)`` and the savepoints' ``("savepoint" | "release" | "rollback to", id, number)`` in order."""

    log: list[tuple[Any, ...]] = field(default_factory=list[tuple[Any, ...]])
    settings: list[TransactionSettings | None] = field(default_factory=list[TransactionSettings | None])
    savepoints: list["Savepoint"] = field(default_factory=list["Savepoint"])

    @property
    def datasource(self) -> str:
        return PRIMARY

    @property
    def capabilities(self) -> TransactionCapabilities:
        return TransactionCapabilities(
            backend="memory",
            supports_savepoints=True,
            isolation_levels=frozenset({"READ COMMITTED", "REPEATABLE READ", "SERIALIZABLE"}),
        )

    async def begin(self, definition: TransactionDefinition) -> UnitOfWork:
        unit = UnitOfWork(self, PRIMARY, {}, definition=definition)
        self.log.append(("begin", unit.id, unit.read_only))
        self.settings.append(current_transaction_settings())
        return unit

    async def open_auto_unit(self, *, read_only: bool, autocommit: bool | None = None) -> UnitOfWork:
        unit = UnitOfWork(self, PRIMARY, {}, auto=True, read_only=read_only)
        self.log.append(("auto", unit.id, read_only))
        return unit

    async def commit(self, unit: UnitOfWork) -> None:
        self.log.append(("commit", unit.id))

    async def rollback(self, unit: UnitOfWork) -> None:
        self.log.append(("rollback", unit.id))

    async def release(self, unit: UnitOfWork) -> None:
        return None

    async def create_savepoint(self, unit: UnitOfWork) -> Any:
        """A savepoint is a numbered handle on the unit, opened under the unit's operation guard as pyfly asks."""
        async with unit.operation():
            handle = Savepoint(unit.id, len(self.savepoints) + 1)
            self.savepoints.append(handle)
            unit.savepoint_opened(handle)
        self.log.append(("savepoint", unit.id, handle.number))
        return handle

    async def release_savepoint(self, unit: UnitOfWork, savepoint: Any) -> None:
        self.log.append(("release", unit.id, savepoint.number))
        unit.savepoint_closed(savepoint)

    async def rollback_to_savepoint(self, unit: UnitOfWork, savepoint: Any) -> None:
        self.log.append(("rollback to", unit.id, savepoint.number))
        unit.savepoint_closed(savepoint)

    def resource_active(self, unit: UnitOfWork) -> bool:
        return True

    def marks_rollback_only(self, unit: UnitOfWork, error: Exception) -> bool:
        return False

    def is_disconnect(self, error: BaseException) -> bool:
        return False

    def outcomes(self) -> list[str]:
        """``commit`` or ``rollback`` per finished transaction, in order (auto units excluded)."""
        return [entry[0] for entry in self.log if entry[0] in ("commit", "rollback")]


@contextmanager
def memory_transactions() -> Iterator[MemoryTransactionManager]:
    manager = MemoryTransactionManager()
    registry = TransactionManagerRegistry(default=PRIMARY)
    registry.register(manager, default=True)
    _active.append(manager)
    try:
        with bind_registry(registry):
            yield manager
    finally:
        _active.remove(manager)


def active_transactions() -> MemoryTransactionManager:
    """The manager of the innermost ``memory_transactions()`` block (an autouse fixture opens one)."""
    return _active[-1]
