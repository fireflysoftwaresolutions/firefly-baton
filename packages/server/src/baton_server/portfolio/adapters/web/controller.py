"""``/v1/projects``, ``/v1/policy-defaults``, ``/v1/operations`` and ``/v1/initiatives`` (R2, R8, R21, R22, R30):
each operation sends its command or query on pyfly's buses, the mutating ones through the command gateway (one
unit with the idempotency key). Authorization follows each operation's ``x-baton-authorization``; project roles,
team leads and the admin's step-up are the handlers' to check.

Sources of every kind bind here with their provider, name and synced library (ADR 0031); a research corpus's
entries and a library's document aliases live under ``/v1/sources/{sourceId}`` (R42.4, ADR 0042). The note in
Markdown (``format=markdown``) is rendered by the team views.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from pyfly.container import rest_controller
from pyfly.cqrs import Query, QueryBus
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

from baton_server.journal.application.api import AsOf
from baton_server.portfolio.adapters.web.models import (
    ArchiveReason,
    CorpusEntryCreate,
    DeliveryPolicyPut,
    DocumentAliasCreate,
    InitiativeContractWrite,
    InitiativeCreate,
    InitiativeJoin,
    InitiativeUpdate,
    MilestoneCreate,
    MilestoneTransition,
    MilestoneUpdate,
    NoteSectionUpdate,
    OperationReport,
    PolicyPut,
    ProjectCreate,
    ProjectGrantPut,
    ProjectGrantRevoke,
    ProjectUpdate,
    RiskWrite,
    SourceBind,
    WorkstreamPut,
)
from baton_server.portfolio.application.commands import (
    AddCorpusEntry,
    ArchiveProject,
    BindSource,
    CreateInitiative,
    CreateMilestone,
    CreateProject,
    DeleteProjectGrant,
    GetDeliveryPolicy,
    GetInitiative,
    GetMilestone,
    GetNote,
    GetPolicyDefaults,
    GetProject,
    GetProjectPolicy,
    JoinInitiative,
    LeaveInitiative,
    ListBindings,
    ListCorpusEntries,
    ListDocumentAliases,
    ListInitiatives,
    ListMilestones,
    ListPolicyVersions,
    ListProjectGrants,
    ListProjects,
    PreviewProjectGrantRevoke,
    PreviewProjectMove,
    PutDeliveryPolicy,
    PutPolicyDefaults,
    PutProjectGrant,
    PutProjectPolicy,
    PutWorkstream,
    RemoveCorpusEntry,
    ReportDocumentAlias,
    ReportOperation,
    ResolveProject,
    RevokeProjectGrant,
    TransitionMilestone,
    UnbindSource,
    UpdateInitiative,
    UpdateInitiativeSection,
    UpdateMilestone,
    UpdateNoteSection,
    UpdateProject,
    WriteInitiativeContract,
    WriteRisk,
)
from baton_server.portfolio.application.services import ProjectRegistration
from baton_server.portfolio.domain.projects import ProjectChanges
from baton_server.portfolio.domain.values import UNSET
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.versions import etag
from baton_server.shared.web.as_of import StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import based_on, body_id, body_ids, json_answer, path_id, query_id

READ = "hasPermission('scope:read')"
WORK = "hasPermission('scope:work')"
ADMIN = "hasPermission('scope:admin')"
ORG_ADMIN = "hasPermission('scope:admin') and hasPermission('role:admin')"


def _versioned(body: dict[str, Any], status: int = 200) -> Answer:
    return Answer(body, status, {"ETag": f'"{body["version"]}"'})


def _created(body: dict[str, Any]) -> Answer:
    return _versioned(body, 201)


def _no_content(_: object) -> Answer:
    return Answer(None, 204)


def project_changes(body: ProjectUpdate) -> ProjectChanges:
    sent = body.model_fields_set

    def kept(name: str, value: Any) -> Any:
        return value if name in sent and value is not None else UNSET

    def nullable(name: str, value: Any) -> Any:
        return value if name in sent else UNSET

    return ProjectChanges(
        name=kept("name", body.name),
        team_id=kept("team", body_id(body.team, "team", "/team")),
        visibility=kept("visibility", body.visibility),
        status=kept("status", body.status),
        priority=kept("priority", body.priority),
        milestone=nullable("milestone", body.milestone),
        due_date=nullable("due_date", body.due_date),
        tags=kept("tags", body.tags),
        stack=kept("stack", body.stack),
        commands=kept("commands", body.commands),
        default_branch=kept("default_branch", body.default_branch),
        remote_url=kept("remote_url", body.remote_url),
        time_zone=nullable("time_zone", body.time_zone),
        default_item_type=nullable("default_item_type", body.default_item_type),
        open_to_take_default=kept("open_to_take_default", body.open_to_take_default),
    )


@rest_controller
@request_mapping("/v1")
class PortfolioController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus, reads: StateReads) -> None:
        self._gateway = gateway
        self._queries = queries
        self._reads = reads

    async def _past_or_now(
        self,
        principal: Principal,
        as_of: str | None,
        query: Callable[[AsOf | None], Query[Any]],
        *,
        versioned: bool = False,
    ) -> Response:
        """The read in one ``REPEATABLE READ READ ONLY`` unit, now or as of ``as_of``, with its journal position; a
        versioned record also answers its ``ETag``."""
        found, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(query(moment))
        )
        headers = at.headers()
        if versioned:
            headers["ETag"] = etag(int(found["version"]))
        return JSONResponse(found, headers=headers)

    # -- projects ------------------------------------------------------------------------------------------------

    @get_mapping("/projects")
    @pre_authorize(READ)
    async def list_projects(
        self,
        status: QueryParam[str | None] = None,
        team: QueryParam[str | None] = None,
        tag: QueryParam[str | None] = None,
        q: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal, team_id = current_principal(), query_id(team, "team", "team")
        return await self._past_or_now(
            principal, as_of, lambda moment: ListProjects(principal, limit, cursor, status, team_id, tag, q, moment)
        )

    @post_mapping("/projects")
    @pre_authorize(WORK)
    async def create_project(self, request: Request, body: Valid[Body[ProjectCreate]]) -> Response:
        registration = ProjectRegistration(
            key=body.key,
            name=body.name,
            team_id=body_id(body.team, "team", "/team"),
            visibility=body.visibility or "organization",
            remote_url=body.remote_url,
            default_branch=body.default_branch,
            stack=body.stack,
            commands=body.commands,
            tags=body.tags,
        )
        return await self._gateway.send(request, CreateProject(current_principal(), registration), _created)

    @get_mapping("/projects:resolve")
    @pre_authorize(READ)
    async def resolve_project(
        self,
        key: QueryParam[str | None] = None,
        remote: QueryParam[str | None] = None,
        path: QueryParam[str | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        return await self._past_or_now(
            principal, as_of, lambda moment: ResolveProject(principal, key, remote, path, moment)
        )

    @get_mapping("/projects/{project_id:typeid}:move-preview")
    @pre_authorize(READ)
    async def preview_project_move(self, project_id: PathVar[str], team: QueryParam[str]) -> Response:
        """A preview of a move made now (D850): ``as_of`` answers 422 before the handler (``ReadPositionFilter``)."""
        principal, found = current_principal(), path_id(project_id, "prj", "project")
        team_id = query_id(team, "team", "team")
        if team_id is None:
            raise ValidationFailed("Name the team the project would move to.", errors=[("/query/team", "required")])
        body, at = await self._reads.read(
            principal, None, lambda _: self._queries.query(PreviewProjectMove(principal, found, team_id))
        )
        answer = json_answer(body)
        answer.headers.update(at.headers())
        return answer

    @get_mapping("/projects/{project_id:typeid}")
    @pre_authorize(READ)
    async def get_project(self, project_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, found = current_principal(), path_id(project_id, "prj", "project")
        body, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(GetProject(principal, found, moment))
        )
        answer = json_answer(body, version=body["version"])
        answer.headers.update(at.headers())
        return answer

    @patch_mapping("/projects/{project_id}")
    @pre_authorize(WORK)
    async def update_project(
        self,
        request: Request,
        project_id: PathVar[str],
        body: Valid[Body[ProjectUpdate]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = UpdateProject(
            current_principal(),
            path_id(project_id, "prj", "project"),
            project_changes(body),
            based_on(if_match, body.base_version),
            body.reason,
            body_id(body.work_to, "mbr", "/work_to"),
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/projects/{project_id}:archive")
    @pre_authorize(WORK)
    async def archive_project(self, request: Request, project_id: PathVar[str]) -> Response:
        body = await _optional_body(request, ArchiveReason)
        command = ArchiveProject(current_principal(), path_id(project_id, "prj", "project"), True, body.reason)
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/projects/{project_id}:unarchive")
    @pre_authorize(WORK)
    async def unarchive_project(self, request: Request, project_id: PathVar[str]) -> Response:
        body = await _optional_body(request, ArchiveReason)
        command = ArchiveProject(current_principal(), path_id(project_id, "prj", "project"), False, body.reason)
        return await self._gateway.send(request, command, _versioned)

    # -- milestones ---------------------------------------------------------------------------------------------

    @get_mapping("/projects/{project_id}/milestones")
    @pre_authorize(READ)
    async def list_milestones(
        self,
        project_id: PathVar[str],
        state: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal, found = current_principal(), path_id(project_id, "prj", "project")
        body, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(ListMilestones(principal, found, state, limit, cursor, moment)),
        )
        answer = json_answer(body)
        answer.headers.update(at.headers())
        return answer

    @post_mapping("/projects/{project_id}/milestones")
    @pre_authorize(WORK)
    async def create_milestone(
        self, request: Request, project_id: PathVar[str], body: Valid[Body[MilestoneCreate]]
    ) -> Response:
        command = CreateMilestone(
            current_principal(), path_id(project_id, "prj", "project"), body.name, body.due_date, body.description
        )
        return await self._gateway.send(request, command, lambda answer: _versioned(answer, 201))

    @get_mapping("/milestones/{milestone_id}")
    @pre_authorize(READ)
    async def get_milestone(self, milestone_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, found = current_principal(), path_id(milestone_id, "mst", "milestone")
        body, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(GetMilestone(principal, found, moment))
        )
        answer = json_answer(body, version=body["version"])
        answer.headers.update(at.headers())
        return answer

    @patch_mapping("/milestones/{milestone_id}")
    @pre_authorize(WORK)
    async def update_milestone(
        self,
        request: Request,
        milestone_id: PathVar[str],
        body: Valid[Body[MilestoneUpdate]],
        if_match: Header[str | None] = None,
    ) -> Response:
        sent = body.model_fields_set
        command = UpdateMilestone(
            current_principal(),
            path_id(milestone_id, "mst", "milestone"),
            name=body.name,
            due_date=body.due_date,
            clear_due_date="due_date" in sent and body.due_date is None,
            description=body.description,
            clear_description="description" in sent and body.description is None,
            based_on=based_on(if_match, body.base_version),
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/milestones/{milestone_id}/transitions")
    @pre_authorize(WORK)
    async def transition_milestone(
        self, request: Request, milestone_id: PathVar[str], body: Valid[Body[MilestoneTransition]]
    ) -> Response:
        command = TransitionMilestone(
            current_principal(), path_id(milestone_id, "mst", "milestone"), body.event, body.reason, body.base_version
        )
        return await self._gateway.send(request, command, _versioned)

    # -- sources and grants --------------------------------------------------------------------------------------

    @get_mapping("/projects/{project_id}/sources")
    @pre_authorize(READ)
    async def list_bindings(self, project_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, project = current_principal(), path_id(project_id, "prj", "project")
        return await self._past_or_now(principal, as_of, lambda moment: ListBindings(principal, project, moment))

    @post_mapping("/projects/{project_id}/sources")
    @pre_authorize(WORK)
    async def bind_source(self, request: Request, project_id: PathVar[str], body: Valid[Body[SourceBind]]) -> Response:
        command = BindSource(
            current_principal(),
            path_id(project_id, "prj", "project"),
            body.url,
            body.kind,
            body.path_prefix,
            provider=body.provider,
            name=body.name,
            base_uri=body.base_uri,
        )
        return await self._gateway.send(request, command, lambda answer: Answer(answer, 201))

    # -- research corpora and document aliases --------------------------------------------------------------

    @get_mapping("/sources/{source_id}/corpus-entries")
    @pre_authorize(READ)
    async def list_corpus_entries(
        self,
        source_id: PathVar[str],
        corpus_version: QueryParam[int | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal, source = current_principal(), path_id(source_id, "src", "source")
        return await self._past_or_now(
            principal, as_of, lambda moment: ListCorpusEntries(principal, source, corpus_version, limit, cursor, moment)
        )

    @post_mapping("/sources/{source_id}/corpus-entries")
    @pre_authorize(WORK)
    async def add_corpus_entry(
        self, request: Request, source_id: PathVar[str], body: Valid[Body[CorpusEntryCreate]]
    ) -> Response:
        command = AddCorpusEntry(
            current_principal(),
            path_id(source_id, "src", "source"),
            body.title,
            body.retrieved_at,
            uri=body.uri,
            result_id=body_id(body.result, "res", "/result"),
        )
        return await self._gateway.send(request, command, lambda answer: Answer(answer, 201))

    @delete_mapping("/sources/{source_id}/corpus-entries/{corpus_entry_id}")
    @pre_authorize(WORK)
    async def remove_corpus_entry(
        self, request: Request, source_id: PathVar[str], corpus_entry_id: PathVar[str]
    ) -> Response:
        command = RemoveCorpusEntry(
            current_principal(), path_id(source_id, "src", "source"), path_id(corpus_entry_id, "cpe", "corpus entry")
        )
        return await self._gateway.send(request, command, _no_content)

    @get_mapping("/sources/{source_id}/document-aliases")
    @pre_authorize(READ)
    async def list_document_aliases(
        self,
        source_id: PathVar[str],
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal, source = current_principal(), path_id(source_id, "src", "source")
        return await self._past_or_now(
            principal, as_of, lambda moment: ListDocumentAliases(principal, source, limit, cursor, moment)
        )

    @post_mapping("/sources/{source_id}/document-aliases")
    @pre_authorize(WORK)
    async def report_document_alias(
        self, request: Request, source_id: PathVar[str], body: Valid[Body[DocumentAliasCreate]]
    ) -> Response:
        command = ReportDocumentAlias(
            current_principal(), path_id(source_id, "src", "source"), body.uri, body.provider_id
        )
        return await self._gateway.send(request, command, lambda answer: Answer(answer, 201))

    @delete_mapping("/projects/{project_id}/sources/{binding_id}")
    @pre_authorize(WORK)
    async def unbind_source(self, request: Request, project_id: PathVar[str], binding_id: PathVar[str]) -> Response:
        command = UnbindSource(
            current_principal(), path_id(project_id, "prj", "project"), path_id(binding_id, "bnd", "binding")
        )
        return await self._gateway.send(request, command, _no_content)

    @get_mapping("/projects/{project_id}/grants")
    @pre_authorize(READ)
    async def list_project_grants(self, project_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, project = current_principal(), path_id(project_id, "prj", "project")
        return await self._past_or_now(principal, as_of, lambda moment: ListProjectGrants(principal, project, moment))

    @put_mapping("/projects/{project_id}/grants/{member_id}")
    @pre_authorize(WORK)
    async def put_project_grant(
        self, request: Request, project_id: PathVar[str], member_id: PathVar[str], body: Valid[Body[ProjectGrantPut]]
    ) -> Response:
        command = PutProjectGrant(
            current_principal(),
            path_id(project_id, "prj", "project"),
            path_id(member_id, "mbr", "member"),
            body.role,
            body.reason,
            body_id(body.work_to, "mbr", "/work_to"),
        )
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/projects/{project_id}/grants/{member_id:typeid}:revoke")
    @pre_authorize(WORK)
    async def revoke_project_grant(
        self,
        request: Request,
        project_id: PathVar[str],
        member_id: PathVar[str],
        body: Valid[Body[ProjectGrantRevoke]],
    ) -> Response:
        command = RevokeProjectGrant(
            current_principal(),
            path_id(project_id, "prj", "project"),
            path_id(member_id, "mbr", "member"),
            body.reason,
            body_id(body.work_to, "mbr", "/work_to"),
            body.keep_viewer,
        )
        return await self._gateway.send(request, command, _no_content)

    @get_mapping("/projects/{project_id}/grants/{member_id:typeid}:revoke-preview")
    @pre_authorize(READ)
    async def preview_project_grant_revoke(self, project_id: PathVar[str], member_id: PathVar[str]) -> Response:
        """A preview of a revoke made now (D850): ``as_of`` answers 422 before the handler."""
        principal = current_principal()
        project, member = path_id(project_id, "prj", "project"), path_id(member_id, "mbr", "member")
        body, at = await self._reads.read(
            principal, None, lambda _: self._queries.query(PreviewProjectGrantRevoke(principal, project, member))
        )
        answer = json_answer(body)
        answer.headers.update(at.headers())
        return answer

    @delete_mapping("/projects/{project_id}/grants/{member_id}")
    @pre_authorize(WORK)
    async def delete_project_grant(
        self, request: Request, project_id: PathVar[str], member_id: PathVar[str]
    ) -> Response:
        command = DeleteProjectGrant(
            current_principal(), path_id(project_id, "prj", "project"), path_id(member_id, "mbr", "member")
        )
        return await self._gateway.send(request, command, _no_content)

    # -- the note ------------------------------------------------------------------------------------------------

    @get_mapping("/projects/{project_id}/note")
    @pre_authorize(READ)
    async def get_note(
        self, project_id: PathVar[str], format: QueryParam[str | None] = None, as_of: QueryParam[str | None] = None
    ) -> Response:
        if format not in (None, "json"):
            raise ValidationFailed(
                "The note answers JSON here; its Markdown form is the project report's.",
                errors=[("/query/format", "json")],
            )
        principal, project = current_principal(), path_id(project_id, "prj", "project")
        return await self._past_or_now(principal, as_of, lambda moment: GetNote(principal, project, moment))

    @put_mapping("/projects/{project_id}/note/sections/{section}")
    @pre_authorize(WORK)
    async def update_note_section(
        self,
        request: Request,
        project_id: PathVar[str],
        section: PathVar[str],
        body: Valid[Body[NoteSectionUpdate]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = UpdateNoteSection(
            current_principal(),
            path_id(project_id, "prj", "project"),
            section,
            body.text,
            body.reason,
            based_on(if_match, body.base_version),
            body.title,
        )
        return await self._gateway.send(request, command, _versioned)

    # -- policies ------------------------------------------------------------------------------------------------

    @get_mapping("/projects/{project_id}/policy")
    @pre_authorize(READ)
    async def get_project_policy(self, project_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, project = current_principal(), path_id(project_id, "prj", "project")
        return await self._past_or_now(
            principal, as_of, lambda moment: GetProjectPolicy(principal, project, moment), versioned=True
        )

    @put_mapping("/projects/{project_id}/policy")
    @pre_authorize(READ)
    async def put_project_policy(
        self,
        request: Request,
        project_id: PathVar[str],
        body: Valid[Body[PolicyPut]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = PutProjectPolicy(
            current_principal(),
            path_id(project_id, "prj", "project"),
            body.document,
            body.reason,
            based_on(if_match, body.base_version),
        )
        return await self._gateway.send(request, command, _versioned)

    @get_mapping("/projects/{project_id}/policy/versions")
    @pre_authorize(READ)
    async def list_policy_versions(
        self,
        project_id: PathVar[str],
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal, project = current_principal(), path_id(project_id, "prj", "project")
        return await self._past_or_now(
            principal, as_of, lambda moment: ListPolicyVersions(principal, project, limit, cursor, moment)
        )

    @get_mapping("/policy-defaults")
    @pre_authorize(READ)
    async def get_policy_defaults(self, as_of: QueryParam[str | None] = None) -> Response:
        principal = current_principal()
        return await self._past_or_now(
            principal, as_of, lambda moment: GetPolicyDefaults(principal, moment), versioned=True
        )

    @put_mapping("/policy-defaults")
    @pre_authorize(ORG_ADMIN)
    async def put_policy_defaults(
        self, request: Request, body: Valid[Body[PolicyPut]], if_match: Header[str | None] = None
    ) -> Response:
        command = PutPolicyDefaults(
            current_principal(), body.document, body.reason, based_on(if_match, body.base_version)
        )
        return await self._gateway.send(request, command, _versioned)

    @get_mapping("/projects/{project_id}/delivery-policy")
    @pre_authorize(READ)
    async def get_delivery_policy(self, project_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, project = current_principal(), path_id(project_id, "prj", "project")
        return await self._past_or_now(
            principal,
            as_of,
            lambda moment: GetDeliveryPolicy(principal, project_id=project, moment=moment),
            versioned=True,
        )

    @put_mapping("/projects/{project_id}/delivery-policy")
    @pre_authorize(WORK)
    async def put_delivery_policy(
        self,
        request: Request,
        project_id: PathVar[str],
        body: Valid[Body[DeliveryPolicyPut]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = PutDeliveryPolicy(
            current_principal(),
            body.document,
            body.reason,
            based_on(if_match, body.base_version),
            project_id=path_id(project_id, "prj", "project"),
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/operations")
    @pre_authorize(WORK)
    async def report_operation(self, request: Request, body: Valid[Body[OperationReport]]) -> Response:
        command = ReportOperation(
            current_principal(), body.kind, body.target, body_id(body.project, "prj", "/project"), body.at
        )
        return await self._gateway.send(request, command, _no_content)

    # -- initiatives ---------------------------------------------------------------------------------------------

    @get_mapping("/initiatives")
    @pre_authorize(READ)
    async def list_initiatives(
        self,
        status: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        return await self._past_or_now(
            principal, as_of, lambda moment: ListInitiatives(principal, limit, cursor, status, moment)
        )

    @post_mapping("/initiatives")
    @pre_authorize(WORK)
    async def create_initiative(self, request: Request, body: Valid[Body[InitiativeCreate]]) -> Response:
        command = CreateInitiative(
            current_principal(),
            body.slug,
            body.name,
            body_ids(body.projects, "prj", "/projects"),
            body.goal,
            body.scope_in,
            body.scope_out,
        )
        return await self._gateway.send(request, command, _created)

    @get_mapping("/initiatives/{initiative_id}")
    @pre_authorize(READ)
    async def get_initiative(self, initiative_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, initiative = current_principal(), path_id(initiative_id, "ini", "initiative")
        return await self._past_or_now(
            principal, as_of, lambda moment: GetInitiative(principal, initiative, moment), versioned=True
        )

    @patch_mapping("/initiatives/{initiative_id}")
    @pre_authorize(WORK)
    async def update_initiative(
        self,
        request: Request,
        initiative_id: PathVar[str],
        body: Valid[Body[InitiativeUpdate]],
        if_match: Header[str | None] = None,
    ) -> Response:
        def kept(value: str | None) -> Any:
            return value if value is not None else UNSET

        command = UpdateInitiative(
            current_principal(),
            path_id(initiative_id, "ini", "initiative"),
            body.reason,
            based_on(if_match, body.base_version),
            name=kept(body.name),
            status=kept(body.status),
            goal=kept(body.goal),
            scope_in=kept(body.scope_in),
            scope_out=kept(body.scope_out),
            current_state=kept(body.current_state),
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/initiatives/{initiative_id}/projects")
    @pre_authorize(WORK)
    async def join_initiative(
        self, request: Request, initiative_id: PathVar[str], body: Valid[Body[InitiativeJoin]]
    ) -> Response:
        project_id = body_id(body.project, "prj", "/project")
        assert project_id is not None  # noqa: S101 - required by the body model
        command = JoinInitiative(
            current_principal(), path_id(initiative_id, "ini", "initiative"), project_id, body.reason
        )
        return await self._gateway.send(request, command, _created)

    @delete_mapping("/initiatives/{initiative_id}/projects/{project_id}")
    @pre_authorize(WORK)
    async def leave_initiative(
        self, request: Request, initiative_id: PathVar[str], project_id: PathVar[str]
    ) -> Response:
        command = LeaveInitiative(
            current_principal(), path_id(initiative_id, "ini", "initiative"), path_id(project_id, "prj", "project")
        )
        return await self._gateway.send(request, command, _no_content)

    @put_mapping("/initiatives/{initiative_id}/workstreams/{project_id}")
    @pre_authorize(WORK)
    async def put_workstream(
        self,
        request: Request,
        initiative_id: PathVar[str],
        project_id: PathVar[str],
        body: Valid[Body[WorkstreamPut]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = PutWorkstream(
            current_principal(),
            path_id(initiative_id, "ini", "initiative"),
            path_id(project_id, "prj", "project"),
            body.state,
            based_on(if_match, body.base_version),
            owner_member_id=body_id(body.owner, "mbr", "/owner"),
            next_step=body.next_step,
            reason=body.reason,
        )
        return await self._gateway.send(request, command, _versioned)

    @put_mapping("/initiatives/{initiative_id}/sections/{section}")
    @pre_authorize(WORK)
    async def update_initiative_section(
        self,
        request: Request,
        initiative_id: PathVar[str],
        section: PathVar[str],
        body: Valid[Body[NoteSectionUpdate]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = UpdateInitiativeSection(
            current_principal(),
            path_id(initiative_id, "ini", "initiative"),
            section,
            body.text,
            body.reason,
            based_on(if_match, body.base_version),
            body.title,
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/initiatives/{initiative_id}/contracts")
    @pre_authorize(WORK)
    async def create_initiative_contract(
        self, request: Request, initiative_id: PathVar[str], body: Valid[Body[InitiativeContractWrite]]
    ) -> Response:
        command = self._contract(initiative_id, body, None, None)
        return await self._gateway.send(request, command, _created)

    @put_mapping("/initiatives/{initiative_id}/contracts/{contract_id}")
    @pre_authorize(WORK)
    async def update_initiative_contract(
        self,
        request: Request,
        initiative_id: PathVar[str],
        contract_id: PathVar[str],
        body: Valid[Body[InitiativeContractWrite]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = self._contract(initiative_id, body, contract_id, based_on(if_match, body.base_version))
        return await self._gateway.send(request, command, _versioned)

    @staticmethod
    def _contract(
        initiative_id: str, body: InitiativeContractWrite, contract_id: str | None, version: int | None
    ) -> WriteInitiativeContract:
        owner = body_id(body.owner_project, "prj", "/owner_project")
        assert owner is not None  # noqa: S101 - required by the body model
        return WriteInitiativeContract(
            current_principal(),
            path_id(initiative_id, "ini", "initiative"),
            body.kind,
            body.name,
            body.version_label,
            owner,
            body.description,
            contract_id=path_id(contract_id, "icn", "contract") if contract_id is not None else None,
            based_on=version,
            reason=body.reason,
        )

    @post_mapping("/initiatives/{initiative_id}/risks")
    @pre_authorize(WORK)
    async def create_risk(
        self, request: Request, initiative_id: PathVar[str], body: Valid[Body[RiskWrite]]
    ) -> Response:
        return await self._gateway.send(request, self._risk(initiative_id, body, None, None), _created)

    @put_mapping("/initiatives/{initiative_id}/risks/{risk_id}")
    @pre_authorize(WORK)
    async def update_risk(
        self,
        request: Request,
        initiative_id: PathVar[str],
        risk_id: PathVar[str],
        body: Valid[Body[RiskWrite]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = self._risk(initiative_id, body, risk_id, based_on(if_match, body.base_version))
        return await self._gateway.send(request, command, _versioned)

    @staticmethod
    def _risk(initiative_id: str, body: RiskWrite, risk_id: str | None, version: int | None) -> WriteRisk:
        return WriteRisk(
            current_principal(),
            path_id(initiative_id, "ini", "initiative"),
            body.title,
            body.likelihood,
            body.impact,
            body.status,
            body.mitigation,
            risk_id=path_id(risk_id, "rsk", "risk") if risk_id is not None else None,
            based_on=version,
            reason=body.reason,
        )

    @get_mapping("/initiatives/{initiative_id}/delivery-policy")
    @pre_authorize(READ)
    async def get_initiative_delivery_policy(
        self, initiative_id: PathVar[str], as_of: QueryParam[str | None] = None
    ) -> Response:
        principal, initiative = current_principal(), path_id(initiative_id, "ini", "initiative")
        return await self._past_or_now(
            principal,
            as_of,
            lambda moment: GetDeliveryPolicy(principal, initiative_id=initiative, moment=moment),
            versioned=True,
        )

    @put_mapping("/initiatives/{initiative_id}/delivery-policy")
    @pre_authorize(WORK)
    async def put_initiative_delivery_policy(
        self,
        request: Request,
        initiative_id: PathVar[str],
        body: Valid[Body[DeliveryPolicyPut]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = PutDeliveryPolicy(
            current_principal(),
            body.document,
            body.reason,
            based_on(if_match, body.base_version),
            initiative_id=path_id(initiative_id, "ini", "initiative"),
        )
        return await self._gateway.send(request, command, _versioned)


async def _optional_body[B: BaseModel](request: Request, model: type[B]) -> B:
    """A JSON body the contract makes optional: none reads as the model's defaults; a malformed one is 422."""
    raw = await request.body()
    try:
        return model.model_validate_json(raw) if raw.strip() else model()
    except PydanticValidationError as invalid:
        errors = [("/" + "/".join(str(part) for part in error["loc"]), error["msg"]) for error in invalid.errors()]
        raise ValidationFailed("The body does not match the operation.", errors=errors) from None
