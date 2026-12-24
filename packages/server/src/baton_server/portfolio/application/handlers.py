"""The portfolio's command and query handlers on pyfly's buses.

Each is one unit of work (commands in READ COMMITTED inside the command gateway's unit, queries read-only); the
use case is the service's, and the handler renders its answer as the contract's body in the same unit.
"""

from __future__ import annotations

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_server.portfolio.application.bodies import Body, PortfolioBodies, binding_body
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
from baton_server.portfolio.application.milestones import MilestoneService
from baton_server.portfolio.application.moves import ProjectMoves
from baton_server.portfolio.application.services import PortfolioService
from baton_server.portfolio.application.sources import SourceService
from baton_server.portfolio.domain.initiatives import InitiativeContract, Risk
from baton_server.portfolio.domain.milestones import MilestoneChanges
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest


class _PortfolioHandler:
    def __init__(self, portfolio: PortfolioService, bodies: PortfolioBodies) -> None:
        super().__init__()
        self._p = portfolio
        self._bodies = bodies

    async def _contract(self, m: WriteInitiativeContract) -> InitiativeContract:
        if m.contract_id is None:
            return await self._p.record_contract(
                m.principal,
                m.initiative_id,
                kind=m.kind,
                name=m.name,
                version_label=m.version_label,
                owner_project_id=m.owner_project_id,
                description=m.description,
            )
        return await self._p.update_contract(
            m.principal,
            m.initiative_id,
            m.contract_id,
            kind=m.kind,
            name=m.name,
            version_label=m.version_label,
            owner_project_id=m.owner_project_id,
            description=m.description,
            based_on=m.based_on,
            reason=m.reason,
        )

    async def _risk(self, m: WriteRisk) -> Risk:
        if m.risk_id is None:
            return await self._p.record_risk(
                m.principal,
                m.initiative_id,
                title=m.title,
                likelihood=m.likelihood,
                impact=m.impact,
                status=m.status,
                mitigation=m.mitigation,
            )
        return await self._p.update_risk(
            m.principal,
            m.initiative_id,
            m.risk_id,
            title=m.title,
            likelihood=m.likelihood,
            impact=m.impact,
            status=m.status,
            mitigation=m.mitigation,
            based_on=m.based_on,
            reason=m.reason,
        )


@command_handler
@service
class CreateProjectHandler(_PortfolioHandler, CommandHandler[CreateProject, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: CreateProject) -> Body:
        return await self._bodies.project(await self._p.register_project(m.principal, m.registration))


@command_handler
@service
class UpdateProjectHandler(_PortfolioHandler, CommandHandler[UpdateProject, Body]):
    """The deprecated ``milestone`` of the update finds the open milestone of that name or creates it, so the answer's
    ``next_milestone`` and the milestone operations see it (ADR 0045 decision 4)."""

    def __init__(self, portfolio: PortfolioService, bodies: PortfolioBodies, milestones: MilestoneService) -> None:
        super().__init__(portfolio, bodies)
        self._milestones = milestones

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: UpdateProject) -> Body:
        view = await self._p.update_project(m.principal, m.project_id, m.changes, m.based_on, m.reason, m.work_to)
        if isinstance(m.changes.milestone, str):
            await self._milestones.find_or_create(m.principal, m.project_id, m.changes.milestone, pointer="/milestone")
        return await self._bodies.project(view)


@command_handler
@service
class ArchiveProjectHandler(_PortfolioHandler, CommandHandler[ArchiveProject, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: ArchiveProject) -> Body:
        change = self._p.archive_project if m.archived else self._p.unarchive_project
        return await self._bodies.project(await change(m.principal, m.project_id, m.reason))


@command_handler
@service
class BindSourceHandler(_PortfolioHandler, CommandHandler[BindSource, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: BindSource) -> Body:
        return binding_body(
            await self._p.bind_source(
                m.principal,
                m.project_id,
                url=m.url,
                kind=m.kind,
                path_prefix=m.path_prefix,
                provider=m.provider,
                name=m.name,
                base_uri=m.base_uri,
            )
        )


@command_handler
@service
class UnbindSourceHandler(_PortfolioHandler, CommandHandler[UnbindSource, None]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: UnbindSource) -> None:
        await self._p.unbind_source(m.principal, m.project_id, m.binding_id)


@command_handler
@service
class PutProjectGrantHandler(_PortfolioHandler, CommandHandler[PutProjectGrant, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: PutProjectGrant) -> Body:
        grant = await self._p.put_grant(
            m.principal, m.project_id, m.member_id, role=m.role, reason=m.reason, work_to=m.work_to
        )
        return (await self._bodies.grants(m.principal.org_id, [grant]))[0]


@command_handler
@service
class DeleteProjectGrantHandler(CommandHandler[DeleteProjectGrant, None]):
    def __init__(self, moves: ProjectMoves) -> None:
        super().__init__()
        self._moves = moves

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: DeleteProjectGrant) -> None:
        await self._moves.delete_grant(m.principal, m.project_id, m.member_id)


@command_handler
@service
class RevokeProjectGrantHandler(_PortfolioHandler, CommandHandler[RevokeProjectGrant, None]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: RevokeProjectGrant) -> None:
        await self._p.revoke_grant(
            m.principal, m.project_id, m.member_id, reason=m.reason, work_to=m.work_to, keep_viewer=m.keep_viewer
        )


@command_handler
@service
class UpdateNoteSectionHandler(_PortfolioHandler, CommandHandler[UpdateNoteSection, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: UpdateNoteSection) -> Body:
        return await self._bodies.section(
            await self._p.write_note_section(
                m.principal, m.project_id, m.section, m.text, reason=m.reason, based_on=m.based_on, title=m.title
            )
        )


@command_handler
@service
class UpdateInitiativeSectionHandler(_PortfolioHandler, CommandHandler[UpdateInitiativeSection, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: UpdateInitiativeSection) -> Body:
        return await self._bodies.section(
            await self._p.write_initiative_section(
                m.principal, m.initiative_id, m.section, m.text, reason=m.reason, based_on=m.based_on, title=m.title
            )
        )


@command_handler
@service
class PutProjectPolicyHandler(_PortfolioHandler, CommandHandler[PutProjectPolicy, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: PutProjectPolicy) -> Body:
        return await self._bodies.policy(
            m.principal.org_id,
            await self._p.put_project_policy(
                m.principal, m.project_id, m.document, reason=m.reason, based_on=m.based_on
            ),
        )


@command_handler
@service
class PutPolicyDefaultsHandler(_PortfolioHandler, CommandHandler[PutPolicyDefaults, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: PutPolicyDefaults) -> Body:
        return await self._bodies.policy(
            m.principal.org_id,
            await self._p.put_policy_defaults(m.principal, m.document, reason=m.reason, based_on=m.based_on),
        )


@command_handler
@service
class PutDeliveryPolicyHandler(_PortfolioHandler, CommandHandler[PutDeliveryPolicy, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: PutDeliveryPolicy) -> Body:
        return await self._bodies.delivery(
            await self._p.put_delivery_policy(
                m.principal,
                m.document,
                reason=m.reason,
                based_on=m.based_on,
                project_id=m.project_id,
                initiative_id=m.initiative_id,
            )
        )


@command_handler
@service
class ReportOperationHandler(_PortfolioHandler, CommandHandler[ReportOperation, None]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: ReportOperation) -> None:
        await self._p.report_operation(m.principal, kind=m.kind, target=m.target, project_id=m.project_id, at=m.at)


@command_handler
@service
class CreateInitiativeHandler(_PortfolioHandler, CommandHandler[CreateInitiative, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: CreateInitiative) -> Body:
        return await self._bodies.initiative(
            await self._p.create_initiative(
                m.principal,
                slug=m.slug,
                name=m.name,
                project_ids=m.project_ids,
                goal=m.goal,
                scope_in=m.scope_in,
                scope_out=m.scope_out,
            )
        )


@command_handler
@service
class UpdateInitiativeHandler(_PortfolioHandler, CommandHandler[UpdateInitiative, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: UpdateInitiative) -> Body:
        return await self._bodies.initiative(
            await self._p.update_initiative(
                m.principal,
                m.initiative_id,
                reason=m.reason,
                based_on=m.based_on,
                name=m.name,
                status=m.status,
                goal=m.goal,
                scope_in=m.scope_in,
                scope_out=m.scope_out,
                current_state=m.current_state,
            )
        )


@command_handler
@service
class JoinInitiativeHandler(_PortfolioHandler, CommandHandler[JoinInitiative, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: JoinInitiative) -> Body:
        return await self._bodies.workstream(
            await self._p.join_initiative(m.principal, m.initiative_id, m.project_id, reason=m.reason)
        )


@command_handler
@service
class LeaveInitiativeHandler(_PortfolioHandler, CommandHandler[LeaveInitiative, None]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: LeaveInitiative) -> None:
        await self._p.leave_initiative(m.principal, m.initiative_id, m.project_id)


@command_handler
@service
class PutWorkstreamHandler(_PortfolioHandler, CommandHandler[PutWorkstream, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: PutWorkstream) -> Body:
        return await self._bodies.workstream(
            await self._p.put_workstream(
                m.principal,
                m.initiative_id,
                m.project_id,
                state=m.state,
                owner_member_id=m.owner_member_id,
                next_step=m.next_step,
                based_on=m.based_on,
                reason=m.reason,
            )
        )


@command_handler
@service
class WriteInitiativeContractHandler(_PortfolioHandler, CommandHandler[WriteInitiativeContract, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: WriteInitiativeContract) -> Body:
        return await self._bodies.contract(await self._contract(m))


@command_handler
@service
class WriteRiskHandler(_PortfolioHandler, CommandHandler[WriteRisk, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: WriteRisk) -> Body:
        return await self._bodies.risk(await self._risk(m))


@query_handler
@service
class ListProjectsHandler(_PortfolioHandler, QueryHandler[ListProjects, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListProjects) -> Body:
        return await self._bodies.project_page(
            m.principal.org_id,
            await self._p.list_projects(
                m.principal,
                limit=m.limit,
                cursor=m.cursor,
                status=m.status,
                team_id=m.team_id,
                tag=m.tag,
                text=m.text,
                moment=m.moment,
            ),
        )


@query_handler
@service
class GetProjectHandler(_PortfolioHandler, QueryHandler[GetProject, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetProject) -> Body:
        return await self._bodies.project(await self._p.project(m.principal, m.project_id, moment=m.moment), m.moment)


@query_handler
@service
class PreviewProjectMoveHandler(QueryHandler[PreviewProjectMove, Body]):
    def __init__(self, moves: ProjectMoves, bodies: PortfolioBodies) -> None:
        super().__init__()
        self._moves = moves
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, m: PreviewProjectMove) -> Body:
        if m.moment is not None:
            raise ValidationFailed(
                "A move is previewed at the present; as_of is not kept for it.",
                errors=[("/query/as_of", "not kept for this read")],
            )
        people = await self._moves.preview_move(m.principal, m.project_id, m.team_id)
        return await self._bodies.work_to_hand_over(m.principal.org_id, people)


@query_handler
@service
class PreviewProjectGrantRevokeHandler(QueryHandler[PreviewProjectGrantRevoke, Body]):
    def __init__(self, moves: ProjectMoves, bodies: PortfolioBodies) -> None:
        super().__init__()
        self._moves = moves
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, m: PreviewProjectGrantRevoke) -> Body:
        if m.moment is not None:
            raise ValidationFailed(
                "A revoke is previewed at the present; as_of is not kept for it.",
                errors=[("/query/as_of", "not kept for this read")],
            )
        people = await self._moves.preview_revoke(m.principal, m.project_id, m.member_id)
        return await self._bodies.work_to_hand_over(m.principal.org_id, people)


@query_handler
@service
class ResolveProjectHandler(_PortfolioHandler, QueryHandler[ResolveProject, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ResolveProject) -> Body:
        return await self._bodies.resolution(
            await self._p.resolve(m.principal, key=m.key, remote=m.remote, path=m.path, moment=m.moment)
        )


@query_handler
@service
class ListBindingsHandler(_PortfolioHandler, QueryHandler[ListBindings, list[Body]]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListBindings) -> list[Body]:
        return self._bodies.bindings(await self._p.bindings(m.principal, m.project_id, moment=m.moment))


@query_handler
@service
class ListProjectGrantsHandler(_PortfolioHandler, QueryHandler[ListProjectGrants, list[Body]]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListProjectGrants) -> list[Body]:
        return await self._bodies.grants(
            m.principal.org_id, await self._p.grants(m.principal, m.project_id, moment=m.moment)
        )


@query_handler
@service
class GetNoteHandler(_PortfolioHandler, QueryHandler[GetNote, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetNote) -> Body:
        note = await self._p.note(m.principal, m.project_id, moment=m.moment)
        return await self._bodies.note(m.principal.org_id, note)


@query_handler
@service
class GetProjectPolicyHandler(_PortfolioHandler, QueryHandler[GetProjectPolicy, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetProjectPolicy) -> Body:
        return await self._bodies.policy(
            m.principal.org_id, await self._p.project_policy(m.principal, m.project_id, moment=m.moment)
        )


@query_handler
@service
class ListPolicyVersionsHandler(_PortfolioHandler, QueryHandler[ListPolicyVersions, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListPolicyVersions) -> Body:
        return await self._bodies.policy_page(
            m.principal.org_id,
            m.project_id,
            await self._p.policy_versions(m.principal, m.project_id, limit=m.limit, cursor=m.cursor, moment=m.moment),
        )


@query_handler
@service
class GetPolicyDefaultsHandler(_PortfolioHandler, QueryHandler[GetPolicyDefaults, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetPolicyDefaults) -> Body:
        return await self._bodies.policy(
            m.principal.org_id, await self._p.policy_defaults(m.principal, moment=m.moment)
        )


@query_handler
@service
class GetDeliveryPolicyHandler(_PortfolioHandler, QueryHandler[GetDeliveryPolicy, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetDeliveryPolicy) -> Body:
        return await self._bodies.delivery(
            await self._p.delivery_policy(
                m.principal, project_id=m.project_id, initiative_id=m.initiative_id, moment=m.moment
            )
        )


@query_handler
@service
class ListInitiativesHandler(_PortfolioHandler, QueryHandler[ListInitiatives, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListInitiatives) -> Body:
        return await self._bodies.initiative_page(
            m.principal.org_id,
            await self._p.list_initiatives(
                m.principal, limit=m.limit, cursor=m.cursor, status=m.status, moment=m.moment
            ),
        )


@query_handler
@service
class GetInitiativeHandler(_PortfolioHandler, QueryHandler[GetInitiative, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetInitiative) -> Body:
        return await self._bodies.initiative(await self._p.initiative(m.principal, m.initiative_id, moment=m.moment))


class _SourceHandler:
    def __init__(self, sources: SourceService, bodies: PortfolioBodies) -> None:
        super().__init__()
        self._s = sources
        self._bodies = bodies


@query_handler
@service
class ListCorpusEntriesHandler(_SourceHandler, QueryHandler[ListCorpusEntries, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListCorpusEntries) -> Body:
        listing = await self._s.entries(
            m.principal, m.source_id, version=m.version, page=PageRequest.of(m.limit, m.cursor), moment=m.moment
        )
        return await self._bodies.corpus_page(m.principal.org_id, listing)


@command_handler
@service
class AddCorpusEntryHandler(_SourceHandler, CommandHandler[AddCorpusEntry, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: AddCorpusEntry) -> Body:
        entry = await self._s.add_entry(
            m.principal, m.source_id, uri=m.uri, result_id=m.result_id, title=m.title, retrieved_at=m.retrieved_at
        )
        return await self._bodies.corpus_entry(entry)


@command_handler
@service
class RemoveCorpusEntryHandler(_SourceHandler, CommandHandler[RemoveCorpusEntry, None]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: RemoveCorpusEntry) -> None:
        await self._s.remove_entry(m.principal, m.source_id, m.entry_id)


@query_handler
@service
class ListDocumentAliasesHandler(_SourceHandler, QueryHandler[ListDocumentAliases, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListDocumentAliases) -> Body:
        page = await self._s.aliases_of(m.principal, m.source_id, PageRequest.of(m.limit, m.cursor), moment=m.moment)
        return await self._bodies.alias_page(m.principal.org_id, page)


@command_handler
@service
class ReportDocumentAliasHandler(_SourceHandler, CommandHandler[ReportDocumentAlias, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: ReportDocumentAlias) -> Body:
        alias = await self._s.report_alias(m.principal, m.source_id, uri=m.uri, provider_id=m.provider_id)
        return await self._bodies.alias(alias)


class _MilestoneHandler:
    def __init__(self, milestones: MilestoneService, bodies: PortfolioBodies) -> None:
        super().__init__()
        self._m = milestones
        self._bodies = bodies


@query_handler
@service
class ListMilestonesHandler(_MilestoneHandler, QueryHandler[ListMilestones, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListMilestones) -> Body:
        page = await self._m.list(
            m.principal, m.project_id, state=m.state, limit=m.limit, cursor=m.cursor, moment=m.moment
        )
        return {
            "items": await self._bodies.milestones(m.principal.org_id, list(page.items)),
            "next_cursor": page.next_cursor,
        }


@query_handler
@service
class GetMilestoneHandler(_MilestoneHandler, QueryHandler[GetMilestone, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetMilestone) -> Body:
        view = await self._m.get(m.principal, m.milestone_id, moment=m.moment)
        return await self._bodies.milestone(m.principal.org_id, view)


@command_handler
@service
class CreateMilestoneHandler(_MilestoneHandler, CommandHandler[CreateMilestone, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: CreateMilestone) -> Body:
        view = await self._m.create(
            m.principal, m.project_id, name=m.name, due_date=m.due_date, description=m.description
        )
        return await self._bodies.milestone(m.principal.org_id, view)


@command_handler
@service
class UpdateMilestoneHandler(_MilestoneHandler, CommandHandler[UpdateMilestone, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: UpdateMilestone) -> Body:
        description = await self._m.description(m.principal, m.description)
        changes = MilestoneChanges(
            name=m.name,
            due_date=m.due_date,
            clear_due_date=m.clear_due_date,
            description=description,
            clear_description=m.clear_description,
        )
        view = await self._m.update(m.principal, m.milestone_id, changes, based_on=m.based_on)
        return await self._bodies.milestone(m.principal.org_id, view)


@command_handler
@service
class TransitionMilestoneHandler(_MilestoneHandler, CommandHandler[TransitionMilestone, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: TransitionMilestone) -> Body:
        view = await self._m.transition(
            m.principal, m.milestone_id, event=m.event, reason=m.reason, based_on=m.based_on
        )
        return await self._bodies.milestone(m.principal.org_id, view)
