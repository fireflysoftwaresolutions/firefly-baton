"""``postWatchEvents`` as a command on pyfly's CQRS bus, shared by REST and any other surface that reports a watch.
The handler is one READ COMMITTED unit; the command gateway opens it and retries it whole on a transient database
failure, so a batch is recorded all or nothing and each observation once per device and client sequence."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pyfly.container import service
from pyfly.cqrs import Command, CommandHandler, command_handler
from pyfly.data import Isolation, transactional

from baton_server.integration.watch.service import WatchService
from baton_server.shared.kernel.principal import Principal

type Body = dict[str, Any]


@dataclass(frozen=True)
class PostWatchEvents(Command[Body]):
    principal: Principal
    batch: Mapping[str, Any]


@command_handler
@service
class PostWatchEventsHandler(CommandHandler[PostWatchEvents, Body]):
    def __init__(self, watch: WatchService) -> None:
        super().__init__()
        self._watch = watch

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: PostWatchEvents) -> Body:
        return (await self._watch.observe(command.principal, command.batch)).wire()
