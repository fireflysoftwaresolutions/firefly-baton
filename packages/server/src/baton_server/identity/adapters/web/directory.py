"""The organization, teams, members and invitations over REST (contracts/openapi.yaml tags organization, teams and
members). Every handler carries the ``@pre_authorize`` of its operation's ``x-baton-authorization``; the handler
behind it checks ownership, team leads and the step-up window."""

from __future__ import annotations

import datetime as dt
import uuid

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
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
    AwayPeriodCreateBody,
    InvitationCreateBody,
    MemberDeactivateBody,
    MemberEmailQueryBody,
    MemberMergeBody,
    MemberUpdateBody,
    MemberWorkProfileBody,
    OrganizationUpdateBody,
    TeamCreateBody,
    TeamMemberPutBody,
    TeamMemberRemoveBody,
    TeamUpdateBody,
    away_period_body,
    body_id,
    invitation_body,
    member_body,
    merge_preview_body,
    organization_body,
    page_body,
    path_id,
    profile_body,
    query_id,
    team_body,
    team_member_body,
    team_view_body,
)
from baton_server.identity.adapters.web.support import (
    ADMIN,
    READ,
    READ_BY_ADMIN,
    WORK,
    ask,
    json_answer,
    versioned,
)
from baton_server.identity.application.api import IdentityApi, References
from baton_server.identity.application.messages import (
    AddAwayPeriod,
    AddTeamMember,
    CreateInvitation,
    CreateTeam,
    DeactivateMember,
    DeleteInvitation,
    FindMemberByEmail,
    GetMember,
    GetOrganization,
    GetTeam,
    ListAwayPeriods,
    ListInvitations,
    ListMembers,
    ListTeams,
    MergeMember,
    PreviewMemberMerge,
    PreviewTeamMemberRemoval,
    ReactivateMember,
    RemoveAwayPeriod,
    RemoveTeamMember,
    SetMemberWork,
    UpdateMember,
    UpdateOrganization,
    UpdateTeam,
)
from baton_server.identity.application.teams import TeamView
from baton_server.identity.domain.availability import AwayPeriod
from baton_server.identity.domain.organization import Member
from baton_server.identity.domain.teams import TeamRole
from baton_server.journal.application.api import AsOf, TextView
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.versions import parse_if_match
from baton_server.shared.web.as_of import ReadAt, StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import based_on

_MEMBER_STATUSES = ("invited", "active", "deactivated", "erased")


async def _members_of(identity: IdentityApi, view: TeamView) -> dict[uuid.UUID, Member]:
    references = await identity.references(view.team.org_id, members=[item.member_id for item in view.members])
    return dict(references.members)


@rest_controller
@request_mapping("/v1/organization")
class OrganizationController:
    def __init__(self, commands: CommandGateway, queries: QueryBus, reads: StateReads) -> None:
        self._commands = commands
        self._queries = queries
        self._reads = reads

    @get_mapping("")
    @pre_authorize(READ)
    async def get_organization(self, as_of: QueryParam[str | None] = None) -> JSONResponse:
        principal = current_principal()
        organization, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: ask(self._queries, GetOrganization(principal, moment))
        )
        return _at(json_answer(versioned(organization_body(organization), organization.version)), at)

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
            surface_contact=body.surface_contact.contact() if body.surface_contact is not None else None,
        )
        return await self._commands.send(
            request, command, lambda organization: versioned(organization_body(organization), organization.version)
        )


@rest_controller
@request_mapping("/v1/teams")
class TeamController:
    def __init__(self, commands: CommandGateway, queries: QueryBus, identity: IdentityApi, reads: StateReads) -> None:
        self._commands = commands
        self._queries = queries
        self._identity = identity
        self._reads = reads

    @get_mapping("")
    @pre_authorize(READ)
    async def list_teams(
        self,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> JSONResponse:
        principal = current_principal()
        request = PageRequest.of(limit, cursor)
        page, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: ask(self._queries, ListTeams(principal, request, moment))
        )
        everyone = [membership.member_id for view in page.items for membership in view.members]
        known = await self._identity.references(principal.org_id, members=list(dict.fromkeys(everyone)))
        members = dict(known.members)
        return JSONResponse(page_body(page, lambda view: team_view_body(view, members)), headers=at.headers())

    @post_mapping("")
    @pre_authorize(ADMIN)
    async def create_team(self, request: Request, body: Valid[Body[TeamCreateBody]]) -> Response:
        principal = current_principal()
        leads = (
            tuple(body_id(lead, "mbr", f"/leads/{index}") for index, lead in enumerate(body.leads))
            if body.leads is not None
            else None
        )
        known = await self._identity.references(
            principal.org_id, members=list(leads or ([principal.member_id] if principal.member_id else []))
        )
        return await self._commands.send(
            request,
            CreateTeam(principal, body.name, leads),
            lambda view: versioned(team_body(view.team, view.members, dict(known.members)), view.team.version, 201),
        )

    @get_mapping("/{team_id:typeid}")
    @pre_authorize(READ)
    async def get_team(self, team_id: PathVar[str], as_of: QueryParam[str | None] = None) -> JSONResponse:
        principal = current_principal()
        wanted = path_id(team_id, "team", "team")
        view, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: ask(self._queries, GetTeam(principal, wanted, moment))
        )
        members = await _members_of(self._identity, view)
        return _at(json_answer(versioned(team_view_body(view, members), view.team.version)), at)

    @get_mapping("/{team_id:typeid}/members/{member_id:typeid}:removal-preview")
    @pre_authorize(READ)
    async def preview_team_member_removal(
        self, team_id: PathVar[str], member_id: PathVar[str], as_of: QueryParam[str | None] = None
    ) -> JSONResponse:
        principal = current_principal()
        team, member = path_id(team_id, "team", "team"), path_id(member_id, "mbr", "member")
        body, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: ask(self._queries, PreviewTeamMemberRemoval(principal, team, member, moment)),
        )
        return JSONResponse(dict(body), headers=at.headers())

    @patch_mapping("/{team_id:typeid}")
    @pre_authorize(READ)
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
    @pre_authorize(READ)
    async def add_team_member(
        self, request: Request, team_id: PathVar[str], member_id: PathVar[str], body: Valid[Body[TeamMemberPutBody]]
    ) -> Response:
        principal = current_principal()
        member = path_id(member_id, "mbr", "member")
        command = AddTeamMember(
            principal,
            path_id(team_id, "team", "team"),
            member,
            TeamRole(body.role),
            reason=body.reason,
            work_to=body_id(body.work_to, "mbr", "/work_to") if body.work_to is not None else None,
        )
        known = await self._identity.references(principal.org_id, members=[member])
        return await self._commands.send(
            request, command, lambda membership: Answer(team_member_body(membership, dict(known.members)))
        )

    @delete_mapping("/{team_id:typeid}/members/{member_id:typeid}")
    @pre_authorize(READ)
    async def remove_team_member(self, request: Request, team_id: PathVar[str], member_id: PathVar[str]) -> Response:
        """The body is optional in the contract, but its reason is required: without one the service answers 422
        ``reason-required``."""
        body = await _optional_body(request, TeamMemberRemoveBody)
        command = RemoveTeamMember(
            current_principal(),
            path_id(team_id, "team", "team"),
            path_id(member_id, "mbr", "member"),
            reason=body.reason,
            work_to=body_id(body.work_to, "mbr", "/work_to") if body.work_to is not None else None,
        )
        return await self._commands.send(request, command, lambda _: Answer(None, 204))


async def _optional_body[B: BaseModel](request: Request, model: type[B]) -> B:
    """A JSON body the contract makes optional: none reads as the model's defaults; a malformed one is 422."""
    raw = await request.body()
    try:
        return model.model_validate_json(raw) if raw.strip() else model()
    except PydanticValidationError as invalid:
        errors = [("/" + "/".join(str(part) for part in error["loc"]), error["msg"]) for error in invalid.errors()]
        raise ValidationFailed("The body does not match the operation.", errors=errors) from None


def _at(response: JSONResponse, at: ReadAt) -> JSONResponse:
    """The answer with the journal position it reflects (and the moment, for ``as_of``)."""
    response.headers.update(at.headers())
    return response


def _query_date(value: str | None, name: str) -> dt.date | None:
    """A calendar day (``2027-01-05``), or None when absent."""
    if value is None:
        return None
    if len(value) == 10:
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            pass
    raise ValidationFailed(f"{name} is a date.", errors=[(f"/query/{name}", "a date")])


def _author(known: References, notes: dict[uuid.UUID, TextView], text_id: uuid.UUID | None) -> dict[str, object] | None:
    note = notes.get(text_id) if text_id is not None else None
    return known.member(note.author_member_id) if note is not None else None


@rest_controller
@request_mapping("/v1")
class MemberController:
    def __init__(self, commands: CommandGateway, queries: QueryBus, identity: IdentityApi, reads: StateReads) -> None:
        self._commands = commands
        self._queries = queries
        self._identity = identity
        self._reads = reads

    @get_mapping("/members")
    @pre_authorize(READ)
    async def list_members(
        self,
        status: QueryParam[str | None] = None,
        team: QueryParam[str | None] = None,
        q: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> JSONResponse:
        if status is not None and status not in _MEMBER_STATUSES:
            raise ValidationFailed("status is invited, active, deactivated or erased.", errors=[("/status", "unknown")])
        if q is not None and not 1 <= len(q) <= 100:
            raise ValidationFailed("q is 1 to 100 characters.", errors=[("/q", "length")])
        principal = current_principal()
        request = PageRequest.of(limit, cursor)
        team_id = query_id(team, "team", "team")

        def query(moment: AsOf | None) -> ListMembers:
            return ListMembers(principal, request, status=status, team_id=team_id, name_prefix=q, moment=moment)

        page, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: ask(self._queries, query(moment))
        )
        return JSONResponse(page_body(page, lambda profile: profile_body(profile, principal)), headers=at.headers())

    @post_mapping("/members:find-by-email")
    @pre_authorize(READ)
    async def find_member_by_email(self, body: Valid[Body[MemberEmailQueryBody]]) -> JSONResponse:
        """``findMemberByEmail`` (D254): the email comes in the body, so it stays out of URLs and request logs."""
        principal = current_principal()
        page, at = await self._reads.read(
            principal, None, lambda _: ask(self._queries, FindMemberByEmail(principal, body.email))
        )
        return JSONResponse(page_body(page, lambda profile: profile_body(profile, principal)), headers=at.headers())

    @get_mapping("/members/{member_id:typeid}")
    @pre_authorize(READ)
    async def get_member(self, member_id: PathVar[str], as_of: QueryParam[str | None] = None) -> JSONResponse:
        principal = current_principal()
        wanted = path_id(member_id, "mbr", "member")
        profile, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: ask(self._queries, GetMember(principal, wanted, moment))
        )
        return _at(json_answer(versioned(profile_body(profile, principal), profile.member.version)), at)

    @put_mapping("/members/{member_id:typeid}/work-profile")
    @pre_authorize(WORK)
    async def set_member_work(
        self,
        request: Request,
        member_id: PathVar[str],
        body: Valid[Body[MemberWorkProfileBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        principal = current_principal()
        command = SetMemberWork(
            principal,
            path_id(member_id, "mbr", "member"),
            based_on(if_match, body.base_version),
            capacity=body.capacity,
            capabilities=tuple(body.capabilities) if body.capabilities is not None else None,
        )
        return await self._commands.send(
            request, command, lambda profile: versioned(profile_body(profile, principal), profile.member.version)
        )

    @get_mapping("/members/{member_id:typeid}/away-periods")
    @pre_authorize(READ)
    async def list_away_periods(
        self,
        request: Request,
        member_id: PathVar[str],
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> JSONResponse:
        principal = current_principal()
        subject = path_id(member_id, "mbr", "member")
        day = _query_date(request.query_params.get("from"), "from")
        page_request = PageRequest.of(limit, cursor)
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: ask(
                self._queries, ListAwayPeriods(principal, subject, page_request, from_day=day, moment=moment)
            ),
        )
        authors = [note.author_member_id for note in found.notes.values() if note.author_member_id is not None]
        known = await self._identity.references(principal.org_id, members=[subject, *authors])
        person = known.member(subject)
        return JSONResponse(
            page_body(
                found.page,
                lambda period: away_period_body(
                    period,
                    person or {},
                    found.notes.get(period.note_text_id) if period.note_text_id is not None else None,
                    _author(known, found.notes, period.note_text_id),
                ),
            ),
            headers=at.headers(),
        )

    @post_mapping("/members/{member_id:typeid}/away-periods")
    @pre_authorize(WORK)
    async def add_away_period(
        self, request: Request, member_id: PathVar[str], body: Valid[Body[AwayPeriodCreateBody]]
    ) -> Response:
        principal = current_principal()
        subject = path_id(member_id, "mbr", "member")
        command = AddAwayPeriod(principal, subject, body.starts_on, body.ends_on, body.note)
        known = await self._identity.references(
            principal.org_id, members=[subject, *([principal.member_id] if principal.member_id else [])]
        )
        author = known.member(principal.member_id)

        def answer(added: tuple[AwayPeriod, TextView | None]) -> Answer:
            period, note = added
            return Answer(away_period_body(period, known.member(subject) or {}, note, author), 201)

        return await self._commands.send(request, command, answer)

    @delete_mapping("/members/{member_id:typeid}/away-periods/{away_period_id:typeid}")
    @pre_authorize(WORK)
    async def remove_away_period(
        self, request: Request, member_id: PathVar[str], away_period_id: PathVar[str]
    ) -> Response:
        command = RemoveAwayPeriod(
            current_principal(), path_id(member_id, "mbr", "member"), path_id(away_period_id, "awy", "away period")
        )
        return await self._commands.send(request, command, lambda _: Answer(None, 204))

    @patch_mapping("/members/{member_id:typeid}")
    @pre_authorize(ADMIN)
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
        principal = current_principal()
        page = await ask(self._queries, ListInvitations(principal, PageRequest.of(limit, cursor)))
        inviters = {item.invited_by for item in page.items if item.invited_by is not None}
        known = await self._identity.references(principal.org_id, members=inviters) if inviters else None
        members = dict(known.members) if known is not None else {}
        return JSONResponse(page_body(page, lambda invitation: invitation_body(invitation, members)))

    @post_mapping("/invitations")
    @pre_authorize(ADMIN)
    async def create_invitation(self, request: Request, body: Valid[Body[InvitationCreateBody]]) -> Response:
        principal = current_principal()
        command = CreateInvitation(
            principal,
            body.email,
            OrgRole(body.org_role),
            team_id=body_id(body.team, "team", "/team") if body.team is not None else None,
            team_role=TeamRole(body.team_role) if body.team_role is not None else None,
        )
        # The inviter is the caller (an admin, checked above): their name is read before the unit.
        known = (
            await self._identity.references(principal.org_id, members=[principal.member_id])
            if principal.member_id is not None
            else None
        )
        members = dict(known.members) if known is not None else {}
        return await self._commands.send(
            request, command, lambda invitation: Answer(invitation_body(invitation, members), 201)
        )

    @delete_mapping("/invitations/{invitation_id:typeid}")
    @pre_authorize(ADMIN)
    async def delete_invitation(self, request: Request, invitation_id: PathVar[str]) -> Response:
        command = DeleteInvitation(current_principal(), path_id(invitation_id, "inv", "invitation"))
        return await self._commands.send(request, command, lambda _: Answer(None, 204))
