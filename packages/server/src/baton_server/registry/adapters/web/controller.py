"""``/v1/schemas``, ``/v1/item-types`` and ``/v1/playbooks`` (R41, R45, R48): each operation sends its command or query
on pyfly's buses, the mutating ones through the command gateway (one unit with the idempotency key).
Authorization follows each operation's ``x-baton-authorization``: publishing and withdrawing take ``read`` and the
handler applies the role rule (an admin with a fresh sign-in, or a maintainer of a project playbook with one, ADR
0042 and D128); item types need an admin. ``getSchemaVersion`` answers the document alone for
``Accept: application/schema+json``. Every read runs in ``StateReads``: it answers ``Baton-Journal-Position`` and,
with ``as_of``, the registry as it stood at that moment with ``Baton-As-Of`` (ADR 0036).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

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
from starlette.responses import JSONResponse, Response

from baton_server.registry.adapters.web.models import (
    ItemTypeCreate,
    ItemTypeUpdate,
    SchemaPublish,
    SchemaValidation,
    SchemaWithdraw,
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
from baton_server.registry.domain.item_types import require_key
from baton_server.registry.domain.refs import Namespace, SchemaFamily, SchemaKind, SchemaRef, require_name
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.versions import etag
from baton_server.shared.web.as_of import ReadAt, StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import based_on, body_id, json_answer, query_bool, query_id

READ = "hasPermission('scope:read')"
ADMIN = "hasPermission('scope:admin') and hasPermission('role:admin')"
SCHEMA_JSON = "application/schema+json"


def _kind(value: str) -> SchemaKind:
    try:
        return SchemaKind(value)
    except ValueError:
        raise NotFound("schema") from None


def _namespace(value: str | None, *, default: Namespace | None, pointer: str) -> Namespace | None:
    if value is None:
        return default
    try:
        return Namespace(value)
    except ValueError:
        raise ValidationFailed("A namespace is baton or org.", errors=[(pointer, "baton or org")]) from None


def _name(value: str) -> str:
    try:
        return require_name(value)
    except ValidationFailed:
        raise NotFound("schema") from None


def _ref(value: str, pointer: str) -> SchemaRef:
    return SchemaRef.parse(value, pointer=pointer)


def _versioned(body: dict[str, Any], status: int = 200) -> Answer:
    return Answer(body, status, {"ETag": f'"{body["version"]}"'})


def _schema_tag(body: dict[str, Any]) -> str:
    """A version never changes, except that it may be withdrawn once."""
    return f'"{body["digest"][:16]}{"-withdrawn" if body.get("withdrawn_at") else ""}"'


def _read(found: Any, at: ReadAt, **headers: str) -> JSONResponse:
    return JSONResponse(found, headers={**headers, **at.headers()})


@rest_controller
@request_mapping("/v1")
class RegistryController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus, reads: StateReads) -> None:
        self._gateway = gateway
        self._queries = queries
        self._reads = reads

    # -- schemas -------------------------------------------------------------------------------------------------

    @get_mapping("/schemas")
    @pre_authorize(READ)
    async def list_schemas(
        self,
        kind: QueryParam[str | None] = None,
        namespace: QueryParam[str | None] = None,
        name: QueryParam[str | None] = None,
        project: QueryParam[str | None] = None,
        latest: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        if kind is not None and kind not in {k.value for k in SchemaKind}:
            raise ValidationFailed("Not a registry kind.", errors=[("/kind", "not a kind")])
        principal = current_principal()
        query = ListSchemas(
            principal,
            limit=limit,
            cursor=cursor,
            kind=SchemaKind(kind) if kind is not None else None,
            namespace=_namespace(namespace, default=None, pointer="/namespace"),
            name=require_name(name, "/name") if name is not None else None,
            project_id=query_id(project, "prj", "project"),
            latest=bool(query_bool(latest, "latest")),
        )
        found, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(replace(query, moment=moment))
        )
        return _read(found, at)

    @post_mapping("/schemas/{kind}/{name}/versions")
    @pre_authorize(READ)
    async def publish_schema_version(
        self, request: Request, kind: PathVar[str], name: PathVar[str], body: Valid[Body[SchemaPublish]]
    ) -> Response:
        command = PublishSchemaVersion(
            current_principal(),
            _kind(kind),
            _name(name),
            body.document,
            body.reason,
            project_id=body_id(body.project, "prj", "/project"),
            based_on=_ref(body.based_on, "/based_on") if body.based_on is not None else None,
        )
        return await self._gateway.send(request, command, lambda answer: Answer(answer, 201))

    @get_mapping("/schemas/{kind}/{name}/versions")
    @pre_authorize(READ)
    async def list_schema_versions(
        self,
        kind: PathVar[str],
        name: PathVar[str],
        namespace: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        chosen = _namespace(namespace, default=Namespace.ORG, pointer="/namespace") or Namespace.ORG
        family = SchemaFamily(chosen, _kind(kind), _name(name))
        principal = current_principal()
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(ListSchemaVersions(principal, family, limit, cursor, moment)),
        )
        return _read(found, at)

    @get_mapping("/schemas/{kind}/{name}/versions/{version}")
    @pre_authorize(READ)
    async def get_schema_version(
        self,
        kind: PathVar[str],
        name: PathVar[str],
        version: PathVar[int],
        namespace: QueryParam[str | None] = None,
        accept: Header[str | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        chosen = _namespace(namespace, default=Namespace.ORG, pointer="/namespace") or Namespace.ORG
        if version < 1:
            raise NotFound("schema version")
        ref = SchemaFamily(chosen, _kind(kind), _name(name)).at(version)
        principal = current_principal()
        body, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(GetSchemaVersion(principal, ref, moment))
        )
        headers = {"ETag": _schema_tag(body), **at.headers()}
        if accept is not None and SCHEMA_JSON in accept:
            return JSONResponse(body["document"], media_type=SCHEMA_JSON, headers=headers)
        return JSONResponse(body, headers=headers)

    @post_mapping("/schemas/{kind}/{name}/versions/{version}:withdraw")
    @pre_authorize(READ)
    async def withdraw_schema_version(
        self,
        request: Request,
        kind: PathVar[str],
        name: PathVar[str],
        version: PathVar[int],
        body: Valid[Body[SchemaWithdraw]],
    ) -> Response:
        if version < 1:
            raise NotFound("schema version")
        ref = SchemaFamily(Namespace.ORG, _kind(kind), _name(name)).at(version)
        command = WithdrawSchemaVersion(current_principal(), ref, _ref(body.fixed_by, "/fixed_by"), body.reason)
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/schemas:validate")
    @pre_authorize(READ)
    async def validate_against_schema(self, body: Valid[Body[SchemaValidation]]) -> Response:
        query = ValidateAgainstSchema(current_principal(), _ref(body.schema_, "/schema"), body.pointer, body.instance)
        return json_answer(await self._queries.query(query))

    # -- item types ----------------------------------------------------------------------------------------------

    @get_mapping("/item-types")
    @pre_authorize(READ)
    async def list_item_types(
        self, hidden: QueryParam[str | None] = None, as_of: QueryParam[str | None] = None
    ) -> Response:
        principal = current_principal()
        shown = bool(query_bool(hidden, "hidden"))
        found, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(ListItemTypes(principal, shown, moment))
        )
        return _read(found, at)

    @post_mapping("/item-types")
    @pre_authorize(ADMIN)
    async def create_item_type(self, request: Request, body: Valid[Body[ItemTypeCreate]]) -> Response:
        command = CreateItemType(current_principal(), body.key, body.name, body.prefix, body.template, body.reason)
        return await self._gateway.send(request, command, lambda answer: _versioned(answer, 201))

    @get_mapping("/item-types/{type_key}")
    @pre_authorize(READ)
    async def get_item_type(self, type_key: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal = current_principal()
        key = _type_key(type_key)
        body, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(GetItemType(principal, key, moment))
        )
        return _read(body, at, ETag=etag(body["version"]))

    @patch_mapping("/item-types/{type_key}")
    @pre_authorize(ADMIN)
    async def update_item_type(
        self,
        request: Request,
        type_key: PathVar[str],
        body: Valid[Body[ItemTypeUpdate]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = UpdateItemType(
            current_principal(),
            _type_key(type_key),
            based_on(if_match, body.base_version),
            body.reason,
            name=body.name,
            hidden=body.hidden,
            template=body.template,
        )
        return await self._gateway.send(request, command, _versioned)

    # -- playbooks -----------------------------------------------------------------------------------------------

    @get_mapping("/playbooks")
    @pre_authorize(READ)
    async def list_playbooks(
        self,
        item_type: QueryParam[str | None] = None,
        project: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        query = ListPlaybooks(
            principal,
            limit=limit,
            cursor=cursor,
            item_type=require_key(item_type, "/item_type") if item_type is not None else None,
            project_id=query_id(project, "prj", "project"),
        )
        found, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(replace(query, moment=moment))
        )
        return _read(found, at)

    @get_mapping("/playbooks/{namespace}/{name}")
    @pre_authorize(READ)
    async def get_playbook(
        self,
        namespace: PathVar[str],
        name: PathVar[str],
        version: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        try:
            chosen = Namespace(namespace)
        except ValueError:
            raise NotFound("playbook") from None
        if version is not None and version < 1:
            raise ValidationFailed("A version is 1 or more.", errors=[("/version", "below 1")])
        family = SchemaFamily(chosen, SchemaKind.PLAYBOOK, _name(name))
        principal = current_principal()
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(GetPlaybook(principal, family, version, moment)),
        )
        return _read(found, at)


def _type_key(value: str) -> str:
    try:
        return require_key(value)
    except ValidationFailed:
        raise NotFound("item type") from None
