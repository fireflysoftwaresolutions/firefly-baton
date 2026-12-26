"""The ``imports`` operations as commands and queries on pyfly's buses, and their handlers: each command one READ
COMMITTED unit (an import batch is one transaction of at most 500 records, data-model.md), each query a read-only
one. The answers are the contract's ``Import``, ``ImportPage`` and ``ImportReport``; ``abandonImport`` answers the
``Import`` it ended, ``updateImport`` the ``Import`` with its new map and version."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pyfly.container import service
from pyfly.cqrs import Command, CommandHandler, Query, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_server.integration.devkit.ports import ImportRow
from baton_server.integration.devkit.service import ImportService, import_body
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal

type Body = dict[str, Any]


@dataclass(frozen=True)
class CreateImport(Command[Body]):
    principal: Principal
    body: Mapping[str, Any]


@dataclass(frozen=True)
class ImportBatch(Command[Body]):
    principal: Principal
    import_id: uuid.UUID
    records: Sequence[Mapping[str, Any]]


@dataclass(frozen=True)
class CompleteImport(Command[Body]):
    principal: Principal
    import_id: uuid.UUID


@dataclass(frozen=True)
class AbandonImport(Command[Body]):
    principal: Principal
    import_id: uuid.UUID


@dataclass(frozen=True)
class UpdateImport(Command[ImportRow]):
    principal: Principal
    import_id: uuid.UUID
    identity_map: Mapping[str, Mapping[str, str]]
    based_on: int | None


@dataclass(frozen=True)
class GetImport(Query[Body]):
    principal: Principal
    import_id: uuid.UUID


@dataclass(frozen=True)
class ListImports(Query[Body]):
    principal: Principal
    limit: int | None
    cursor: str | None


@command_handler
@service
class CreateImportHandler(CommandHandler[CreateImport, Body]):
    def __init__(self, imports: ImportService) -> None:
        super().__init__()
        self._imports = imports

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateImport) -> Body:
        body = command.body
        row = await self._imports.create(
            command.principal,
            source_ref=str(body["source_ref"]),
            source_commit=body.get("source_commit"),
            dry_run=bool(body["dry_run"]),
            identity_map=body.get("identity_map") or {},
            chain_breaks=body.get("chain_breaks") or [],
            refuse_unverified=bool(body.get("refuse_unverified", False)),
        )
        return import_body(row)


@command_handler
@service
class ImportBatchHandler(CommandHandler[ImportBatch, Body]):
    def __init__(self, imports: ImportService) -> None:
        super().__init__()
        self._imports = imports

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ImportBatch) -> Body:
        return await self._imports.batch(command.principal, command.import_id, command.records)


@command_handler
@service
class CompleteImportHandler(CommandHandler[CompleteImport, Body]):
    def __init__(self, imports: ImportService) -> None:
        super().__init__()
        self._imports = imports

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CompleteImport) -> Body:
        return import_body(await self._imports.complete(command.principal, command.import_id))


@command_handler
@service
class AbandonImportHandler(CommandHandler[AbandonImport, Body]):
    def __init__(self, imports: ImportService) -> None:
        super().__init__()
        self._imports = imports

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: AbandonImport) -> Body:
        return import_body(await self._imports.abandon(command.principal, command.import_id))


@command_handler
@service
class UpdateImportHandler(CommandHandler[UpdateImport, ImportRow]):
    def __init__(self, imports: ImportService) -> None:
        super().__init__()
        self._imports = imports

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateImport) -> ImportRow:
        return await self._imports.update_map(
            command.principal, command.import_id, command.identity_map, based_on=command.based_on
        )


@query_handler
@service
class GetImportHandler(QueryHandler[GetImport, Body]):
    def __init__(self, imports: ImportService) -> None:
        super().__init__()
        self._imports = imports

    @transactional(read_only=True)
    async def do_handle(self, query: GetImport) -> Body:
        return import_body(await self._imports.get(query.principal, query.import_id))


@query_handler
@service
class ListImportsHandler(QueryHandler[ListImports, Body]):
    def __init__(self, imports: ImportService) -> None:
        super().__init__()
        self._imports = imports

    @transactional(read_only=True)
    async def do_handle(self, query: ListImports) -> Body:
        page = await self._imports.page(query.principal, PageRequest.of(query.limit, query.cursor))
        return {"items": [import_body(row) for row in page.items], "next_cursor": page.next_cursor}
