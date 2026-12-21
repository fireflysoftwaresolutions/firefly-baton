"""The organization, teams, members and invitations over REST (contracts/openapi.yaml tags organization, teams and
members). Every handler carries the ``@pre_authorize`` of its operation's ``x-baton-authorization``; the handler
behind it checks ownership, team leads and the step-up window."""

from __future__ import annotations

import uuid

from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import (
    Body,
    Header,
    PathVar,
    QueryParam,
    Valid,
    delete_mapping,
    get_mapping,
    patch_mapping,
    post_mapping,
    put_mapping,
    request_mapping,
)
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_server.identity.adapters.web.bodies import (
    InvitationCreateBody,
    MemberDeactivateBody,
    MemberMergeBody,
    MemberUpdateBody,
    OrganizationUpdateBody,
    TeamCreateBody,
    TeamMemberPutBody,
    TeamUpdateBody,
    body_id,
    invitation_body,
    member_body,
    merge_preview_body,
    organization_body,
    page_body,
    path_id,
    query_id,
    team_body,
    team_member_body,
    team_view_body,
)
from baton_server.identity.adapters.web.support import (
    ADMIN,
    ADMIN_SCOPE,
    READ,
    READ_BY_ADMIN,
    ask,
    json_answer,
    versioned,
)
from baton_server.identity.application.api import IdentityApi
from baton_server.identity.application.messages import (
    AddTeamMember,
    CreateInvitation,
    CreateTeam,
    DeactivateMember,
    DeleteInvitation,
    GetMember,
    GetOrganization,
    GetTeam,
    ListInvitations,
    ListMembers,
    ListTeams,
    MergeMember,
    PreviewMemberMerge,
    ReactivateMember,
    RemoveTeamMember,
    UpdateMember,
    UpdateOrganization,
    UpdateTeam,
)
from baton_server.identity.application.people import TeamView
from baton_server.identity.domain.organization import Member
from baton_server.identity.domain.teams import TeamRole
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.versions import parse_if_match
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal

_MEMBER_STATUSES = ("invited", "active", "deactivated", "erased")


async def _members_of(identity: IdentityApi, view: TeamView) -> dict[uuid.UUID, Member]:
    references = await identity.references(view.team.org_id, members=[item.member_id for item in view.members])
    return dict(references.members)


@rest_controller
@request_mapping("/v1/organization")
class OrganizationController:
    def __init__(self, commands: CommandGateway, queries: QueryBus) -> None:
        self._commands = commands
        self._queries = queries

    @get_mapping("")
    @pre_authorize(READ)
    async def get_organization(self) -> JSONResponse:
        organization = await ask(self._queries, GetOrganization(current_principal()))
        return json_answer(versioned(organization_body(organization), organization.version))

    @patch_mapping("")
    @pre_authorize(ADMIN)
    async def update_organization(
        self, request: Request, body: Valid[Body[OrganizationUpdateBody]], if_match: Header[str | None] = None
    ) -> Response:
        command = UpdateOrganization(
            principal=current_principal(),
            based_on=parse_if_match(if_match),
            reason=body.reason,
            name=body.name,
            retention_months=body.retention_months,
            stale_end_minutes=body.stale_end_minutes,
            idle_after_minutes=body.idle_after_minutes,
            member_auto_join_group=body.member_auto_join_group,
            member_auto_join_group_given="member_auto_join_group" in body.model_fields_set,
            surfaces=body.surfaces.switches() if body.surfaces is not None else {},
            legal_hold=body.legal_hold,
            legal_hold_reason=body.legal_hold_reason,
            privacy_notice=body.privacy_notice.notice() if body.privacy_notice is not None else None,
        )
        return await self._commands.send(
            request, command, lambda organization: versioned(organization_body(organization), organization.version)
        )


@rest_controller
@request_mapping("/v1/teams")
class TeamController:
    def __init__(self, commands: CommandGateway, queries: QueryBus, identity: IdentityApi) -> None:
        self._commands = commands
        self._queries = queries
        self._identity = identity

    @get_mapping("")
    @pre_authorize(READ)
    async def list_teams(
        self, cursor: QueryParam[str | None] = None, limit: QueryParam[int | None] = None
    ) -> JSONResponse:
        page = await ask(self._queries, ListTeams(current_principal(), PageRequest.of(limit, cursor)))
        return JSONResponse(page_body(page, team_body))

    @post_mapping("")
    @pre_authorize(ADMIN)
    async def create_team(self, request: Request, body: Valid[Body[TeamCreateBody]]) -> Response:
        return await self._commands.send(
            request,
            CreateTeam(current_principal(), body.name),
            lambda view: versioned(team_body(view.team, ()), view.team.version, 201),
        )

    @get_mapping("/{team_id:typeid}")
    @pre_authorize(READ)
    async def get_team(self, team_id: PathVar[str]) -> JSONResponse:
        view = await ask(self._queries, GetTeam(current_principal(), path_id(team_id, "team", "team")))
        members = await _members_of(self._identity, view)
        return json_answer(versioned(team_view_body(view, members), view.team.version))

    @patch_mapping("/{team_id:typeid}")
    @pre_authorize(ADMIN)
    async def update_team(
        self,
        request: Request,
        team_id: PathVar[str],
        body: Valid[Body[TeamUpdateBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = UpdateTeam(
            current_principal(),
            path_id(team_id, "team", "team"),
            parse_if_match(if_match),
            name=body.name,
            archived=body.archived,
        )
        return await self._commands.send(
            request, command, lambda view: versioned(team_body(view.team), view.team.version)
        )

    @put_mapping("/{team_id:typeid}/members/{member_id:typeid}")
    @pre_authorize(ADMIN_SCOPE)
    async def add_team_member(
        self, request: Request, team_id: PathVar[str], member_id: PathVar[str], body: Valid[Body[TeamMemberPutBody]]
    ) -> Response:
        principal = current_principal()
        member = path_id(member_id, "mbr", "member")
        command = AddTeamMember(principal, path_id(team_id, "team", "team"), member, TeamRole(body.role))
        known = await self._identity.references(principal.org_id, members=[member])
        return await self._commands.send(
            request, command, lambda membership: Answer(team_member_body(membership, dict(known.members)))
        )

    @delete_mapping("/{team_id:typeid}/members/{member_id:typeid}")
    @pre_authorize(ADMIN_SCOPE)
    async def remove_team_member(self, request: Request, team_id: PathVar[str], member_id: PathVar[str]) -> Response:
        command = RemoveTeamMember(
            current_principal(), path_id(team_id, "team", "team"), path_id(member_id, "mbr", "member")
        )
        return await self._commands.send(request, command, lambda _: Answer(None, 204))


@rest_controller
@request_mapping("/v1")
class MemberController:
    def __init__(self, commands: CommandGateway, queries: QueryBus) -> None:
        self._commands = commands
        self._queries = queries

    @get_mapping("/members")
    @pre_authorize(READ)
    async def list_members(
        self,
        status: QueryParam[str | None] = None,
        team: QueryParam[str | None] = None,
        q: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
    ) -> JSONResponse:
        from baton_server.shared.kernel.errors import ValidationFailed

        if status is not None and status not in _MEMBER_STATUSES:
            raise ValidationFailed("status is invited, active, deactivated or erased.", errors=[("/status", "unknown")])
        if q is not None and not 1 <= len(q) <= 100:
            raise ValidationFailed("q is 1 to 100 characters.", errors=[("/q", "length")])
        principal = current_principal()
        query = ListMembers(
            principal,
            PageRequest.of(limit, cursor),
            status=status,
            team_id=query_id(team, "team", "team"),
            name_prefix=q,
        )
        page = await ask(self._queries, query)
        return JSONResponse(page_body(page, lambda member: member_body(member, principal)))

    @get_mapping("/members/{member_id:typeid}")
    @pre_authorize(READ)
    async def get_member(self, member_id: PathVar[str]) -> JSONResponse:
        principal = current_principal()
        member = await ask(self._queries, GetMember(principal, path_id(member_id, "mbr", "member")))
        return json_answer(versioned(member_body(member, principal), member.version))

    @patch_mapping("/members/{member_id:typeid}")
    @pre_authorize(ADMIN_SCOPE)
    async def update_member(
        self,
        request: Request,
        member_id: PathVar[str],
        body: Valid[Body[MemberUpdateBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        principal = current_principal()
        command = UpdateMember(
            principal,
            path_id(member_id, "mbr", "member"),
            parse_if_match(if_match),
            org_role=OrgRole(body.org_role) if body.org_role is not None else None,
            display_name=body.display_name,
            time_zone=body.time_zone,
        )
        return await self._commands.send(
            request, command, lambda member: versioned(member_body(member, principal), member.version)
        )

    @post_mapping("/members/{member_id:typeid}:deactivate")
    @pre_authorize(ADMIN)
    async def deactivate_member(
        self, request: Request, member_id: PathVar[str], body: Valid[Body[MemberDeactivateBody]]
    ) -> Response:
        principal = current_principal()
        command = DeactivateMember(
            principal,
            path_id(member_id, "mbr", "member"),
            body.reason,
            successor_id=body_id(body.successor, "mbr", "/successor") if body.successor is not None else None,
        )
        return await self._commands.send(
            request, command, lambda member: versioned(member_body(member, principal), member.version)
        )

    @post_mapping("/members/{member_id:typeid}:reactivate")
    @pre_authorize(ADMIN)
    async def reactivate_member(self, request: Request, member_id: PathVar[str]) -> Response:
        principal = current_principal()
        command = ReactivateMember(principal, path_id(member_id, "mbr", "member"))
        return await self._commands.send(
            request, command, lambda member: versioned(member_body(member, principal), member.version)
        )

    @get_mapping("/members/{member_id:typeid}:merge-preview")
    @pre_authorize(READ_BY_ADMIN)
    async def preview_member_merge(self, member_id: PathVar[str], into: QueryParam[str]) -> JSONResponse:
        query = PreviewMemberMerge(
            current_principal(), path_id(member_id, "mbr", "member"), body_id(into, "mbr", "/into")
        )
        return JSONResponse(merge_preview_body(await ask(self._queries, query)))

    @post_mapping("/members/{member_id:typeid}:merge")
    @pre_authorize(ADMIN)
    async def merge_member(
        self, request: Request, member_id: PathVar[str], body: Valid[Body[MemberMergeBody]]
    ) -> Response:
        principal = current_principal()
        command = MergeMember(
            principal, path_id(member_id, "mbr", "member"), body_id(body.into, "mbr", "/into"), body.reason
        )
        return await self._commands.send(
            request, command, lambda member: versioned(member_body(member, principal), member.version)
        )

    @get_mapping("/invitations")
    @pre_authorize(ADMIN)
    async def list_invitations(
        self, cursor: QueryParam[str | None] = None, limit: QueryParam[int | None] = None
    ) -> JSONResponse:
        page = await ask(self._queries, ListInvitations(current_principal(), PageRequest.of(limit, cursor)))
        return JSONResponse(page_body(page, invitation_body))

    @post_mapping("/invitations")
    @pre_authorize(ADMIN)
    async def create_invitation(self, request: Request, body: Valid[Body[InvitationCreateBody]]) -> Response:
        command = CreateInvitation(
            current_principal(),
            body.email,
            OrgRole(body.org_role),
            team_id=body_id(body.team, "team", "/team") if body.team is not None else None,
            team_role=TeamRole(body.team_role) if body.team_role is not None else None,
        )
        return await self._commands.send(request, command, lambda invitation: Answer(invitation_body(invitation), 201))

    @delete_mapping("/invitations/{invitation_id:typeid}")
    @pre_authorize(ADMIN)
    async def delete_invitation(self, request: Request, invitation_id: PathVar[str]) -> Response:
        command = DeleteInvitation(current_principal(), path_id(invitation_id, "inv", "invitation"))
        return await self._commands.send(request, command, lambda _: Answer(None, 204))
