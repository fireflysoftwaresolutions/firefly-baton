"""A unit of work for unit tests: runs the work, records the settings, runs before-commit callbacks."""

from collections.abc import Awaitable, Callable

from baton_server.shared.kernel.transactions import TransactionSettings


class InlineUnitOfWork:
    def __init__(self) -> None:
        self.settings: list[TransactionSettings] = []
        self._pending: dict[str, Callable[[], Awaitable[None]]] = {}

    async def run[T](
        self, settings: TransactionSettings, work: Callable[[], Awaitable[T]], *, read_only: bool = False
    ) -> T:
        self.settings.append(settings)
        self._pending = {}
        result = await work()
        for callback in self._pending.values():
            await callback()
        self._pending = {}
        return result

    def before_commit(self, key: str, callback: Callable[[], Awaitable[None]]) -> None:
        self._pending.setdefault(key, callback)
