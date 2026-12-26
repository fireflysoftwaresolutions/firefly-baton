"""The registry's command and query handlers on pyfly's buses.

Each is one unit of work (commands in READ COMMITTED inside the command gateway's unit, queries read-only); the
use case is the service's, and the handler renders its answer as the contract's body in the same unit.
"""

from __future__ import annotations

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_server.registry.application.bodies import (
    Body,
    RegistryBodies,
    item_type_body,
    playbook_body,
    validation_body,
)
from baton_server.registry.application.commands import (
    CreateItemType,
    GetItemType,
    GetPlaybook,
    GetSchemaVersion,
    ListItemTypes,
    ListPlaybooks,
    ListSchemas,
    ListSchemaVersions,
    PublishSchemaVersion,
    UpdateItemType,
    ValidateAgainstSchema,
    WithdrawSchemaVersion,
)
from baton_server.registry.application.services import RegistryService
from baton_server.shared.kernel.pagination import PageRequest


class _RegistryHandler:
    def __init__(self, registry: RegistryService, bodies: RegistryBodies) -> None:
        super().__init__()
        self._r = registry
        self._bodies = bodies


@query_handler
@service
class ListSchemasHandler(_RegistryHandler, QueryHandler[ListSchemas, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListSchemas) -> Body:
        page = await self._r.list_documents(
            m.principal,
            PageRequest.of(m.limit, m.cursor),
            kind=m.kind,
            namespace=m.namespace,
            name=m.name,
            project_id=m.project_id,
            latest=m.latest,
            moment=m.moment,
        )
        return await self._bodies.page(m.principal.org_id, page)


@query_handler
@service
class ListSchemaVersionsHandler(_RegistryHandler, QueryHandler[ListSchemaVersions, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListSchemaVersions) -> Body:
        page = await self._r.list_versions(m.principal, m.family, PageRequest.of(m.limit, m.cursor), moment=m.moment)
        return await self._bodies.page(m.principal.org_id, page)


@query_handler
@service
class GetSchemaVersionHandler(_RegistryHandler, QueryHandler[GetSchemaVersion, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetSchemaVersion) -> Body:
        return await self._bodies.version(await self._r.get(m.principal, m.ref, moment=m.moment))


@query_handler
@service
class ValidateAgainstSchemaHandler(_RegistryHandler, QueryHandler[ValidateAgainstSchema, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ValidateAgainstSchema) -> Body:
        return validation_body(await self._r.validate(m.principal, m.ref, m.pointer, m.instance))


@command_handler
@service
class PublishSchemaVersionHandler(_RegistryHandler, CommandHandler[PublishSchemaVersion, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: PublishSchemaVersion) -> Body:
        published = await self._r.publish(
            m.principal,
            m.kind,
            m.name,
            m.document,
            reason=m.reason,
            project_id=m.project_id,
            based_on=m.based_on,
        )
        return await self._bodies.version(published)


@command_handler
@service
class WithdrawSchemaVersionHandler(_RegistryHandler, CommandHandler[WithdrawSchemaVersion, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: WithdrawSchemaVersion) -> Body:
        return await self._bodies.version(
            await self._r.withdraw(m.principal, m.ref, fixed_by=m.fixed_by, reason=m.reason)
        )


@query_handler
@service
class ListItemTypesHandler(_RegistryHandler, QueryHandler[ListItemTypes, list[Body]]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListItemTypes) -> list[Body]:
        return [
            item_type_body(view)
            for view in await self._r.list_item_types(m.principal, hidden=m.hidden, moment=m.moment)
        ]


@query_handler
@service
class GetItemTypeHandler(_RegistryHandler, QueryHandler[GetItemType, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetItemType) -> Body:
        return item_type_body(await self._r.item_type(m.principal, m.key, moment=m.moment))


@command_handler
@service
class CreateItemTypeHandler(_RegistryHandler, CommandHandler[CreateItemType, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: CreateItemType) -> Body:
        view = await self._r.create_item_type(
            m.principal, key=m.key, name=m.name, prefix=m.prefix, template=m.template, reason=m.reason
        )
        return item_type_body(view)


@command_handler
@service
class UpdateItemTypeHandler(_RegistryHandler, CommandHandler[UpdateItemType, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: UpdateItemType) -> Body:
        view = await self._r.update_item_type(
            m.principal,
            m.key,
            based_on=m.based_on,
            reason=m.reason,
            name=m.name,
            hidden=m.hidden,
            template=m.template,
        )
        return item_type_body(view)


@query_handler
@service
class ListPlaybooksHandler(_RegistryHandler, QueryHandler[ListPlaybooks, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListPlaybooks) -> Body:
        page = await self._r.list_playbooks(
            m.principal,
            PageRequest.of(m.limit, m.cursor),
            item_type=m.item_type,
            project_id=m.project_id,
            moment=m.moment,
        )
        return self._bodies.playbooks(page)


@query_handler
@service
class GetPlaybookHandler(_RegistryHandler, QueryHandler[GetPlaybook, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetPlaybook) -> Body:
        return playbook_body(await self._r.playbook(m.principal, m.family, m.version, moment=m.moment))
