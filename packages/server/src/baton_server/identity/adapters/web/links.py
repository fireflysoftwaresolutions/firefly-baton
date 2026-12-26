"""A provider's group mappings and the identity links that move members to it, over REST (contracts/openapi.yaml tags
``organization`` and ``auth``, ADR 0049 decisions 3 and 6).

Replacing the mappings and creating links are console-session writes signed in within 15 minutes; revoking a link
needs an admin from the console. A member reads and starts only their own link, from the console session they signed
in with the old way; starting it reads the provider's discovery and key set between its query and its command,
outside any unit, and answers the provider's authorization URL, which is never kept in an idempotency answer.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import Body, Header, PathVar, QueryParam, Valid, get_mapping, post_mapping, put_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.web.bodies import body_id, path_id
from baton_server.identity.adapters.web.support import (
    ADMIN,
    READ,
    READ_BY_ADMIN,
    ask,
    json_answer,
    set_login_cookie,
    versioned,
)
from baton_server.identity.application.group_mappings import MappingInput, MappingsView
from baton_server.identity.application.identity_links import LinksCreated, LinkView, MyLinkView, PreparedLink
from baton_server.identity.application.outbound import OrganizationProviderClient, ProviderStepFailed
from baton_server.identity.application.ports import LinkState
from baton_server.identity.application.references import member_ref
from baton_server.identity.application.sign_in_messages import (
    CreateIdentityLinks,
    GetMyIdentityLink,
    ListGroupMappings,
    ListIdentityLinks,
    PrepareMyIdentityLink,
    PutGroupMappings,
    RevokeIdentityLink,
    StartMyIdentityLink,
)
from baton_server.identity.domain.console import LoginStart
from baton_server.identity.domain.organization import Member
from baton_server.identity.domain.teams import TeamRole
from baton_server.shared.kernel.errors import Unavailable, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.versions import parse_if_match
from baton_server.shared.web.as_of import StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal

type Json = dict[str, Any]
Reason = Field(min_length=10, max_length=500)
FORMER_MEMBER = "former member"


class GroupMappingPutBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    group: str = Field(min_length=1, max_length=200)
    group_name: str | None = Field(default=None, max_length=200)
    team: str
    role: Literal["member", "lead"]


class GroupMappingsPutBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    items: list[GroupMappingPutBody] = Field(max_length=200)
    reason: str = Reason


class IdentityLinksCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    members: list[str] | None = Field(default=None, min_length=1, max_length=500)
    all_unlinked: bool = False
    reason: str = Reason


def _time(value: dt.datetime | None) -> str | None:
    return format_time(value) if value is not None else None


def mappings_body(view: MappingsView) -> Json:
    return {
        "items": [
            {
                "id": encode("gmp", mapping.id),
                "group": mapping.group_value,
                "group_name": mapping.group_name,
                "team": {"id": encode("team", team.id), "name": team.name, "archived": team.archived_at is not None},
                "role": mapping.role.value,
            }
            for mapping, team in view.items
        ],
        "groups_supported": view.groups_supported,
        "note": view.note,
        "version": view.version,
    }


def _ref(people: Mapping[uuid.UUID, Member], member_id: uuid.UUID) -> Json:
    found = people.get(member_id)
    if found is None:
        return {"id": encode("mbr", member_id), "display_name": FORMER_MEMBER, "former": True}
    return member_ref(found)


def link_body(view: LinkView) -> Json:
    link = view.link
    return {
        "id": encode("lnk", link.id),
        "member": _ref(view.people, link.member_id),
        "provider": encode("idp", link.provider_id),
        "state": view.state.value,
        "url": view.url,
        "created_by": _ref(view.people, link.created_by_member_id),
        "created_at": _time(link.created_at),
        "expires_at": format_time(link.expires_at),
        "used_at": _time(link.used_at),
    }


def links_created_body(created: LinksCreated) -> Json:
    return {
        "items": [link_body(view) for view in created.links],
        "skipped": [
            {"member": _ref(created.people, member_id), "reason": reason} for member_id, reason in created.skipped
        ],
    }


def my_link_body(view: MyLinkView) -> Json:
    stored = view.provider
    return {
        "id": encode("lnk", view.link.link.id),
        "organization": {"slug": view.organization.slug, "name": view.organization.name},
        "provider": {"id": encode("idp", stored.provider.id), "kind": stored.kind.value, "name": stored.provider.name},
        "member": _ref(view.link.people, view.link.link.member_id),
        "state": view.link.state.value,
        "expires_at": format_time(view.link.link.expires_at),
    }


@rest_controller
@request_mapping("/v1/organization")
class GroupMappingAndLinkController:
    def __init__(self, commands: CommandGateway, queries: QueryBus, reads: StateReads) -> None:
        self._commands = commands
        self._queries = queries
        self._reads = reads

    # -- group mappings -------------------------------------------------------------------------------------------

    @get_mapping("/identity-providers/{provider_id:typeid}/group-mappings")
    @pre_authorize(READ_BY_ADMIN)
    async def list_group_mappings(self, provider_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal = current_principal()
        wanted = path_id(provider_id, "idp", "identity provider")
        view, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: ask(self._queries, ListGroupMappings(principal, wanted, moment)),
        )
        response = json_answer(versioned(mappings_body(view), view.version))
        response.headers.update(at.headers())
        return response

    @put_mapping("/identity-providers/{provider_id:typeid}/group-mappings")
    @pre_authorize(ADMIN)
    async def put_group_mappings(
        self,
        request: Request,
        provider_id: PathVar[str],
        body: Valid[Body[GroupMappingsPutBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        items = [
            MappingInput(
                group=item.group,
                group_name=item.group_name,
                team_id=body_id(item.team, "team", f"/items/{index}/team"),
                role=TeamRole(item.role),
            )
            for index, item in enumerate(body.items)
        ]
        command = PutGroupMappings(
            current_principal(),
            path_id(provider_id, "idp", "identity provider"),
            parse_if_match(if_match),
            items,
            body.reason,
        )
        return await self._commands.send(request, command, lambda view: versioned(mappings_body(view), view.version))

    # -- identity links -------------------------------------------------------------------------------------------

    @get_mapping("/identity-links")
    @pre_authorize(READ_BY_ADMIN)
    async def list_identity_links(
        self,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
    ) -> JSONResponse:
        if state is not None and state not in {item.value for item in LinkState}:
            raise ValidationFailed("state is open, used, revoked or expired.", errors=[("/state", "not a state")])
        principal = current_principal()
        page = PageRequest.of(limit, cursor)
        wanted = LinkState(state) if state is not None else None
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: ask(self._queries, ListIdentityLinks(principal, page, wanted, moment)),
        )
        body = {"items": [link_body(view) for view in found.items], "next_cursor": found.next_cursor}
        return JSONResponse(body, headers=at.headers())

    @post_mapping("/identity-links")
    @pre_authorize(ADMIN)
    async def create_identity_links(self, request: Request, body: Valid[Body[IdentityLinksCreateBody]]) -> Response:
        members = (
            [body_id(value, "mbr", f"/members/{index}") for index, value in enumerate(body.members)]
            if body.members is not None
            else None
        )
        if members is not None and len(set(members)) != len(members):
            raise ValidationFailed("Name each member once.", errors=[("/members", "not unique")])
        command = CreateIdentityLinks(current_principal(), members, body.all_unlinked, body.reason)
        return await self._commands.send(request, command, lambda created: Answer(links_created_body(created), 201))

    @post_mapping("/identity-links/{link_id:typeid}:revoke")
    @pre_authorize(READ_BY_ADMIN)
    async def revoke_identity_link(self, request: Request, link_id: PathVar[str]) -> Response:
        command = RevokeIdentityLink(current_principal(), path_id(link_id, "lnk", "identity link"))
        return await self._commands.send(request, command, lambda view: Answer(link_body(view), 200))


@rest_controller
@request_mapping("/v1/me")
class MyIdentityLinkController:
    def __init__(
        self,
        commands: CommandGateway,
        queries: QueryBus,
        client: OrganizationProviderClient,
        properties: BatonProperties,
    ) -> None:
        self._commands = commands
        self._queries = queries
        self._client = client
        self._properties = properties

    @get_mapping("/identity-links/{link_id:typeid}")
    @pre_authorize(READ)
    async def get_my_identity_link(self, link_id: PathVar[str]) -> JSONResponse:
        principal = current_principal()
        view: MyLinkView = await ask(
            self._queries, GetMyIdentityLink(principal, path_id(link_id, "lnk", "identity link"))
        )
        return JSONResponse(my_link_body(view), headers={"Cache-Control": "no-store"})

    @post_mapping("/identity-links/{link_id:typeid}:start")
    @pre_authorize(READ)
    async def start_my_identity_link(self, request: Request, link_id: PathVar[str]) -> Response:
        principal = current_principal()
        prepared: PreparedLink = await ask(
            self._queries, PrepareMyIdentityLink(principal, path_id(link_id, "lnk", "identity link"))
        )
        try:
            await self._client.prepare(prepared.provider_id, prepared.settings)
        except ProviderStepFailed:
            raise Unavailable(
                "The organization's identity provider cannot be reached; try again in a minute.",
                retry_after_seconds=60,
            ) from None
        browsers: list[str] = []

        def render(started: LoginStart) -> Answer:
            browsers.append(started.browser)
            return Answer({"authorization_url": started.location}, 200)

        response = await self._commands.send(
            request, StartMyIdentityLink(principal, prepared), render, omit=("authorization_url",)
        )
        # The login cookie binds the link's callback to this browser; a replay answers no URL and sets none.
        for browser in browsers[-1:]:
            set_login_cookie(response, self._properties, browser)
        return response
