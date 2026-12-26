"""``/v1/imports`` (tag ``imports``, ADR 0015): open an import, change its identity map, send its batches, complete or
abandon it, read it and list them. The mutating operations go through the command gateway (one unit with the
idempotency key, retried whole on a transient database failure); authorization follows each operation's
``x-baton-authorization``, and the service checks who may map whom (C-MG-02)."""

from __future__ import annotations

from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import (
    Body,
    Header,
    PathVar,
    QueryParam,
    Valid,
    get_mapping,
    patch_mapping,
    post_mapping,
    request_mapping,
)
from starlette.requests import Request
from starlette.responses import Response

from baton_server.integration.devkit.commands import (
    AbandonImport,
    CompleteImport,
    CreateImport,
    GetImport,
    ImportBatch,
    ListImports,
    UpdateImport,
)
from baton_server.integration.devkit.models import ImportBatchBody, ImportCreateBody, ImportUpdateBody
from baton_server.integration.devkit.ports import ImportRow
from baton_server.integration.devkit.service import import_body
from baton_server.shared.kernel.versions import etag
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import based_on, json_answer, path_id

IMPORT = "hasPermission('scope:import')"


def _created(body: dict[str, object]) -> Answer:
    return Answer(body, 201)


def _versioned(row: ImportRow) -> Answer:
    return Answer(import_body(row), 200, {"ETag": etag(row.version)})


@rest_controller
@request_mapping("/v1")
class ImportController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus) -> None:
        self._gateway = gateway
        self._queries = queries

    @get_mapping("/imports")
    @pre_authorize(IMPORT)
    async def list_imports(
        self, cursor: QueryParam[str | None] = None, limit: QueryParam[int | None] = None
    ) -> Response:
        return json_answer(await self._queries.query(ListImports(current_principal(), limit, cursor)))

    @post_mapping("/imports")
    @pre_authorize(IMPORT)
    async def create_import(self, request: Request, body: Valid[Body[ImportCreateBody]]) -> Response:
        return await self._gateway.send(request, CreateImport(current_principal(), body.wire()), _created)

    @get_mapping("/imports/{import_id}")
    @pre_authorize(IMPORT)
    async def get_import(self, import_id: PathVar[str]) -> Response:
        query = GetImport(current_principal(), path_id(import_id, "imp", "import"))
        return json_answer(await self._queries.query(query))

    @patch_mapping("/imports/{import_id}")
    @pre_authorize(IMPORT)
    async def update_import(
        self,
        request: Request,
        import_id: PathVar[str],
        body: Valid[Body[ImportUpdateBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        identity_map = {identity: target.wire() for identity, target in body.identity_map.items()}
        command = UpdateImport(
            current_principal(),
            path_id(import_id, "imp", "import"),
            identity_map,
            based_on(if_match, body.base_version),
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/imports/{import_id}/batches")
    @pre_authorize(IMPORT)
    async def import_batch(
        self, request: Request, import_id: PathVar[str], body: Valid[Body[ImportBatchBody]]
    ) -> Response:
        records = [record.wire() for record in body.records]
        command = ImportBatch(current_principal(), path_id(import_id, "imp", "import"), records)
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/imports/{import_id}:complete")
    @pre_authorize(IMPORT)
    async def complete_import(self, request: Request, import_id: PathVar[str]) -> Response:
        command = CompleteImport(current_principal(), path_id(import_id, "imp", "import"))
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/imports/{import_id}:abandon")
    @pre_authorize(IMPORT)
    async def abandon_import(self, request: Request, import_id: PathVar[str]) -> Response:
        command = AbandonImport(current_principal(), path_id(import_id, "imp", "import"))
        return await self._gateway.send(request, command, Answer)
