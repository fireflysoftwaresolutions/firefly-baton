"""Service accounts, delegations, agents, devices and tokens over REST (contracts/openapi.yaml tags service-accounts,
agents and devices).

Token-issuing operations answer the secret once and never store it (C-DB-05): the command gateway keeps the answer
without its ``token`` member, and a replay of the same key and body revokes the token issued under it and answers a
new one in the same shape (D54, ADR 0024).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from pyfly.container import rest_controller
from pyfly.cqrs import CommandBus, Query, QueryBus
from pyfly.cqrs.exceptions import CommandProcessingException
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

from baton_protocol.ids import decode
from baton_server.identity.adapters.web.bodies import (
    SECRET_FIELD,
    AgentUpdateBody,
    ConnectorTokenCreateBody,
    DelegationCreateBody,
    DeviceRevokeBody,
    DeviceUpdateBody,
    ServiceAccountCreateBody,
    ServiceAccountUpdateBody,
    ServiceTokenCreateBody,
    TokenRevokeBody,
    agent_body,
    body_id,
    delegation_body,
    device_body,
    page_body,
    path_id,
    project_ids,
    query_id,
    service_account_body,
    token_body,
    token_secret_body,
    unique_scopes,
)
from baton_server.identity.adapters.web.support import ADMIN, ADMIN_SCOPE, READ, WORK, ask, json_answer, versioned
from baton_server.identity.application.accounts import DelegationView
from baton_server.identity.application.api import IdentityApi
from baton_server.identity.application.messages import (
    CreateConnectorToken,
    CreateDelegatedToken,
    CreateDelegation,
    CreateServiceAccount,
    CreateServiceAccountToken,
    GetDevice,
    ListAgents,
    ListDelegations,
    ListDevices,
    ListServiceAccounts,
    ListTokens,
    ReissueToken,
    RevokeDelegation,
    RevokeDevice,
    RevokeToken,
    RotateToken,
    UpdateAgent,
    UpdateDevice,
    UpdateServiceAccount,
)
from baton_server.identity.application.tokens import TokenSecret
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.versions import parse_if_match
from baton_server.shared.web.as_of import ReadAt, StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.problems import unwrap

_DEVICE_STATUSES = ("active", "lost", "revoked")


def _delegation(view: DelegationView) -> dict[str, object]:
    members = {view.member.id: view.member} if view.member is not None else {}
    return delegation_body(view.delegation, members)


def _reissue(commands: CommandBus, principal: Principal) -> Callable[[Answer], Awaitable[Answer]]:
    """D54: the stored first answer names the token issued under the key; revoke it and answer its successor."""

    async def replay(first: Answer) -> Answer:
        token_id = decode(first.body["token_info"]["id"], "tok")
        try:
            issued: TokenSecret = await commands.send(ReissueToken(principal, token_id))
        except CommandProcessingException as wrapped:
            raise unwrap(wrapped) from wrapped
        return Answer(token_secret_body(issued), first.status, first.headers)

    return replay


@rest_controller
@request_mapping("/v1")
class AccountController:
    def __init__(
        self, commands: CommandGateway, buses: CommandBus, queries: QueryBus, identity: IdentityApi, reads: StateReads
    ) -> None:
        self._commands = commands
        self._buses = buses
        self._queries = queries
        self._identity = identity
        self._reads = reads

    async def _past_or_now[T](
        self, principal: Principal, as_of: str | None, query: Callable[[AsOf | None], Query[T]]
    ) -> tuple[T, ReadAt]:
        """The query in one ``REPEATABLE READ READ ONLY`` unit, now or as of ``as_of``, and where it stands."""
        return await self._reads.read(principal, parse_as_of(as_of), lambda moment: ask(self._queries, query(moment)))

    @get_mapping("/service-accounts")
    @pre_authorize(ADMIN)
    async def list_service_accounts(
        self,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> JSONResponse:
        principal, wanted = current_principal(), PageRequest.of(limit, cursor)
        page, at = await self._past_or_now(
            principal, as_of, lambda moment: ListServiceAccounts(principal, wanted, moment)
        )
        return JSONResponse(page_body(page, service_account_body), headers=at.headers())

    @post_mapping("/service-accounts")
    @pre_authorize(ADMIN)
    async def create_service_account(self, request: Request, body: Valid[Body[ServiceAccountCreateBody]]) -> Response:
        return await self._commands.send(
            request,
            CreateServiceAccount(current_principal(), body.name),
            lambda account: versioned(service_account_body(account), account.version, 201),
        )

    @patch_mapping("/service-accounts/{service_account_id:typeid}")
    @pre_authorize(ADMIN)
    async def update_service_account(
        self,
        request: Request,
        service_account_id: PathVar[str],
        body: Valid[Body[ServiceAccountUpdateBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = UpdateServiceAccount(
            current_principal(),
            path_id(service_account_id, "sva", "service account"),
            parse_if_match(if_match),
            active=body.status == "active",
            reason=body.reason,
        )
        return await self._commands.send(
            request, command, lambda account: versioned(service_account_body(account), account.version)
        )

    @post_mapping("/service-accounts/{service_account_id:typeid}/tokens")
    @pre_authorize(ADMIN_SCOPE)
    async def create_service_account_token(
        self, request: Request, service_account_id: PathVar[str], body: Valid[Body[ServiceTokenCreateBody]]
    ) -> Response:
        principal = current_principal()
        command = CreateServiceAccountToken(
            principal,
            path_id(service_account_id, "sva", "service account"),
            unique_scopes(list(body.scopes)),
            body.expires_in_days,
            project_ids=project_ids(body.project_ids, "/project_ids") or None,
        )
        return await self._commands.send(
            request,
            command,
            lambda issued: Answer(token_secret_body(issued), 201),
            omit=(SECRET_FIELD,),
            on_replay=_reissue(self._buses, principal),
        )

    @get_mapping("/delegations")
    @pre_authorize(READ)
    async def list_delegations(
        self,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> JSONResponse:
        principal, wanted = current_principal(), PageRequest.of(limit, cursor)
        page, at = await self._past_or_now(principal, as_of, lambda moment: ListDelegations(principal, wanted, moment))
        members = (await self._identity.references(principal.org_id, members=[d.member_id for d in page.items])).members
        body = page_body(page, lambda delegation: delegation_body(delegation, dict(members)))
        return JSONResponse(body, headers=at.headers())

    @post_mapping("/delegations")
    @pre_authorize(READ)
    async def create_delegation(self, request: Request, body: Valid[Body[DelegationCreateBody]]) -> Response:
        principal = current_principal()
        command = CreateDelegation(
            principal,
            body_id(body.service_account, "sva", "/service_account"),
            unique_scopes(list(body.scopes)),
            project_ids(body.projects, "/projects"),
            body.expires_in_days,
        )
        return await self._commands.send(request, command, lambda view: Answer(_delegation(view), 201))

    @post_mapping("/delegations/{delegation_id:typeid}:revoke")
    @pre_authorize(READ)
    async def revoke_delegation(self, request: Request, delegation_id: PathVar[str]) -> Response:
        principal = current_principal()
        command = RevokeDelegation(principal, path_id(delegation_id, "dlg", "delegation"))
        return await self._commands.send(request, command, lambda view: Answer(_delegation(view)))

    @post_mapping("/delegations/{delegation_id:typeid}/tokens")
    @pre_authorize(READ)
    async def create_delegated_token(self, request: Request, delegation_id: PathVar[str]) -> Response:
        principal = current_principal()
        command = CreateDelegatedToken(principal, path_id(delegation_id, "dlg", "delegation"))
        return await self._commands.send(
            request,
            command,
            lambda issued: Answer(token_secret_body(issued), 201),
            omit=(SECRET_FIELD,),
            on_replay=_reissue(self._buses, principal),
        )


@rest_controller
@request_mapping("/v1")
class DeviceController:
    def __init__(
        self, commands: CommandGateway, buses: CommandBus, queries: QueryBus, identity: IdentityApi, reads: StateReads
    ) -> None:
        self._commands = commands
        self._buses = buses
        self._queries = queries
        self._identity = identity
        self._reads = reads

    async def _past_or_now[T](
        self, principal: Principal, as_of: str | None, query: Callable[[AsOf | None], Query[T]]
    ) -> tuple[T, ReadAt]:
        """The query in one ``REPEATABLE READ READ ONLY`` unit, now or as of ``as_of``, and where it stands."""
        return await self._reads.read(principal, parse_as_of(as_of), lambda moment: ask(self._queries, query(moment)))

    @get_mapping("/agents")
    @pre_authorize(READ)
    async def list_agents(
        self,
        member: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> JSONResponse:
        principal, wanted, member_id = (
            current_principal(),
            PageRequest.of(limit, cursor),
            query_id(member, "mbr", "member"),
        )
        page, at = await self._past_or_now(
            principal, as_of, lambda moment: ListAgents(principal, wanted, member_id=member_id, moment=moment)
        )
        known = await self._identity.references(principal.org_id, agents=[agent.id for agent in page.items])
        return JSONResponse(page_body(page, lambda agent: agent_body(agent, known)), headers=at.headers())

    @patch_mapping("/agents/{agent_id:typeid}")
    @pre_authorize(WORK)
    async def update_agent(
        self,
        request: Request,
        agent_id: PathVar[str],
        body: Valid[Body[AgentUpdateBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        if not body.model_fields_set:
            raise ValidationFailed(
                "Change at least one of capacity, label, capabilities and surfaces.", errors=[("", "empty")]
            )
        principal = current_principal()
        command = UpdateAgent(
            principal,
            path_id(agent_id, "agt", "agent"),
            parse_if_match(if_match),
            label=body.label,
            capabilities=tuple(body.capabilities) if body.capabilities is not None else None,
            surfaces=tuple(body.surfaces) if body.surfaces is not None else None,
            capacity=body.capacity,
        )
        known = await self._identity.references(principal.org_id, agents=[command.agent_id])
        return await self._commands.send(
            request, command, lambda agent: versioned(agent_body(agent, known), agent.version)
        )

    @get_mapping("/devices")
    @pre_authorize(READ)
    async def list_devices(
        self,
        member: QueryParam[str | None] = None,
        status: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> JSONResponse:
        if status is not None and status not in _DEVICE_STATUSES:
            raise ValidationFailed("status is active, lost or revoked.", errors=[("/status", "unknown")])
        principal, wanted, member_id = (
            current_principal(),
            PageRequest.of(limit, cursor),
            query_id(member, "mbr", "member"),
        )
        page, at = await self._past_or_now(
            principal,
            as_of,
            lambda moment: ListDevices(principal, wanted, member_id=member_id, status=status, moment=moment),
        )
        owners = [device.member_id for device in page.items if device.member_id is not None]
        members = dict((await self._identity.references(principal.org_id, members=owners)).members)
        return JSONResponse(page_body(page, lambda device: device_body(device, members)), headers=at.headers())

    @get_mapping("/devices/{device_id:typeid}")
    @pre_authorize(READ)
    async def get_device(self, device_id: PathVar[str], as_of: QueryParam[str | None] = None) -> JSONResponse:
        principal, wanted = current_principal(), path_id(device_id, "dev", "device")
        device, at = await self._past_or_now(principal, as_of, lambda moment: GetDevice(principal, wanted, moment))
        owners = [device.member_id] if device.member_id is not None else []
        members = dict((await self._identity.references(principal.org_id, members=owners)).members)
        answer = json_answer(versioned(device_body(device, members), device.version))
        answer.headers.update(at.headers())
        return answer

    @patch_mapping("/devices/{device_id:typeid}")
    @pre_authorize(READ)
    async def update_device(
        self,
        request: Request,
        device_id: PathVar[str],
        body: Valid[Body[DeviceUpdateBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = UpdateDevice(
            current_principal(), path_id(device_id, "dev", "device"), parse_if_match(if_match), body.name
        )
        return await self._commands.send(
            request, command, lambda device: versioned(device_body(device), device.version)
        )

    @post_mapping("/devices/{device_id:typeid}:revoke")
    @pre_authorize(READ)
    async def revoke_device(
        self, request: Request, device_id: PathVar[str], body: Valid[Body[DeviceRevokeBody]]
    ) -> Response:
        command = RevokeDevice(current_principal(), path_id(device_id, "dev", "device"), body.reason, lost=body.lost)
        return await self._commands.send(
            request, command, lambda device: versioned(device_body(device), device.version)
        )

    @get_mapping("/tokens")
    @pre_authorize(READ)
    async def list_tokens(
        self,
        device: QueryParam[str | None] = None,
        kind: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> JSONResponse:
        try:
            token_kind = TokenKind(kind) if kind is not None else None
        except ValueError:
            raise ValidationFailed("kind is a token kind.", errors=[("/kind", "unknown")]) from None
        principal, wanted, device_id = (
            current_principal(),
            PageRequest.of(limit, cursor),
            query_id(device, "dev", "device"),
        )
        page, at = await self._past_or_now(
            principal,
            as_of,
            lambda moment: ListTokens(principal, wanted, device_id=device_id, kind=token_kind, moment=moment),
        )
        return JSONResponse(page_body(page, token_body), headers=at.headers())

    @post_mapping("/tokens/{token_id:typeid}:revoke")
    @pre_authorize(READ)
    async def revoke_token(
        self, request: Request, token_id: PathVar[str], body: Valid[Body[TokenRevokeBody]]
    ) -> Response:
        command = RevokeToken(
            current_principal(),
            path_id(token_id, "tok", "token"),
            body.reason,
            compromised=body.compromised,
            usable_from=body.usable_from,
        )
        return await self._commands.send(request, command, lambda token: Answer(token_body(token)))

    @post_mapping("/tokens/current:rotate")
    @pre_authorize(READ)
    async def rotate_token(self, request: Request) -> Response:
        principal = current_principal()
        return await self._commands.send(
            request,
            RotateToken(principal),
            lambda issued: Answer(token_secret_body(issued)),
            omit=(SECRET_FIELD,),
            on_replay=_reissue(self._buses, principal),
        )

    @post_mapping("/connector-tokens")
    @pre_authorize(READ)
    async def create_connector_token(self, request: Request, body: Valid[Body[ConnectorTokenCreateBody]]) -> Response:
        principal = current_principal()
        command = CreateConnectorToken(
            principal,
            body.name,
            unique_scopes(list(body.scopes)),
            project_ids=project_ids(body.project_ids, "/project_ids") or None,
        )
        return await self._commands.send(
            request,
            command,
            lambda issued: Answer(token_secret_body(issued), 201),
            omit=(SECRET_FIELD,),
            on_replay=_reissue(self._buses, principal),
        )
