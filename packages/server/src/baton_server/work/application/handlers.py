"""The work context's command and query handlers on pyfly's buses.

Each is one unit of work (commands in READ COMMITTED inside the command gateway's unit, queries read-only); the
use case is the service's, and the handler renders its answer as the contract's body in the same unit.
"""

from __future__ import annotations

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_protocol.ids import encode
from baton_server.shared.kernel.pagination import Page
from baton_server.work.application.bodies import (
    Body,
    WorkBodies,
    anchor_body,
    body_check_body,
    dependency_body,
    label_body,
    merge_body,
    reconcile_body,
)
from baton_server.work.application.commands import (
    AddDependency,
    ApplyReconcile,
    ApprovePlan,
    CreateComment,
    CreateItem,
    CreateLabel,
    CreatePlan,
    DelegateItem,
    DeleteComment,
    GetItem,
    GetPlan,
    GetReconcileReport,
    ListChildren,
    ListComments,
    ListDependencies,
    ListItemChangelog,
    ListItems,
    ListLabels,
    ListPlanAnchors,
    ListPlanRevisions,
    ListPlans,
    MoveItemTemplate,
    RemoveDependency,
    ReportMerge,
    RevisePlan,
    Search,
    SupersedePlan,
    TransitionItem,
    UpdateComment,
    UpdateItem,
    VerifyPlanBody,
    WatchItem,
)
from baton_server.work.application.plans import PlanService
from baton_server.work.application.services import WorkService
from baton_server.work.domain.labels import Label
from baton_server.work.domain.plans import Anchor, Plan


class _WorkHandler:
    def __init__(self, work: WorkService, plans: PlanService, bodies: WorkBodies) -> None:
        super().__init__()
        self._work = work
        self._plans = plans
        self._bodies = bodies

    async def _added(self, command: AddDependency) -> Body:
        """The ``Dependency`` just added: the blocker the command named, among the item's blockers."""
        found = await self._work.add_dependency(command.principal, command.ref, command.blocker)
        for row in found.blocked_by:
            if command.blocker in (row.blocker_human_id, encode("itm", row.blocker_id)):
                return dependency_body(row)
        raise LookupError("an added dependency is among the item's blockers")

    @staticmethod
    def _labels(page: Page[Label]) -> Body:
        return {"items": [label_body(label) for label in page.items], "next_cursor": page.next_cursor}

    @staticmethod
    def _anchors(found: tuple[Plan, list[Anchor]]) -> list[Body]:
        plan, anchors = found
        return [anchor_body(plan, anchor) for anchor in anchors]


@command_handler
@service
class CreateItemHandler(_WorkHandler, CommandHandler[CreateItem, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: CreateItem) -> Body:
        return await self._bodies.item(await self._work.create_item(m.principal, m.item))


@command_handler
@service
class UpdateItemHandler(_WorkHandler, CommandHandler[UpdateItem, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: UpdateItem) -> Body:
        return await self._bodies.item(
            await self._work.update_item(m.principal, m.ref, m.update, based_on=m.based_on, reason=m.reason)
        )


@command_handler
@service
class TransitionItemHandler(_WorkHandler, CommandHandler[TransitionItem, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: TransitionItem) -> Body:
        return await self._bodies.item(await self._work.transition_item(m.principal, m.ref, m.transition))


@command_handler
@service
class DelegateItemHandler(_WorkHandler, CommandHandler[DelegateItem, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: DelegateItem) -> Body:
        return await self._bodies.item(
            await self._work.delegate_item(
                m.principal, m.ref, to_member_id=m.to_member_id, reason=m.reason, based_on=m.based_on
            )
        )


@command_handler
@service
class AddDependencyHandler(_WorkHandler, CommandHandler[AddDependency, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: AddDependency) -> Body:
        return await self._added(m)


@command_handler
@service
class RemoveDependencyHandler(_WorkHandler, CommandHandler[RemoveDependency, None]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: RemoveDependency) -> None:
        await self._work.remove_dependency(m.principal, m.ref, m.blocker)


@command_handler
@service
class CreateCommentHandler(_WorkHandler, CommandHandler[CreateComment, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: CreateComment) -> Body:
        return await self._bodies.comment(await self._work.add_comment(m.principal, m.ref, m.text))


@command_handler
@service
class UpdateCommentHandler(_WorkHandler, CommandHandler[UpdateComment, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: UpdateComment) -> Body:
        return await self._bodies.comment(
            await self._work.edit_comment(m.principal, m.comment_id, m.text, based_on=m.based_on)
        )


@command_handler
@service
class DeleteCommentHandler(_WorkHandler, CommandHandler[DeleteComment, None]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: DeleteComment) -> None:
        await self._work.delete_comment(m.principal, m.comment_id)


@command_handler
@service
class WatchItemHandler(_WorkHandler, CommandHandler[WatchItem, None]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: WatchItem) -> None:
        await self._work.watch(m.principal, m.ref, watching=m.watching)


@command_handler
@service
class CreateLabelHandler(_WorkHandler, CommandHandler[CreateLabel, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: CreateLabel) -> Body:
        return label_body(await self._work.create_label(m.principal, name=m.name, color=m.color))


@command_handler
@service
class ApplyReconcileHandler(_WorkHandler, CommandHandler[ApplyReconcile, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: ApplyReconcile) -> Body:
        return reconcile_body(
            await self._work.apply_reconcile(
                m.principal, m.project_id, fix_locks=m.fix_locks, close_merged=m.close_merged, reason=m.reason
            )
        )


@command_handler
@service
class ReportMergeHandler(_WorkHandler, CommandHandler[ReportMerge, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: ReportMerge) -> Body:
        return merge_body(
            await self._work.report_merge(
                m.principal,
                project_id=m.project_id,
                branch=m.branch,
                into=m.into,
                merge_commit=m.merge_commit,
                pull_request=m.pull_request,
                reason=m.reason,
            )
        )


@command_handler
@service
class CreatePlanHandler(_WorkHandler, CommandHandler[CreatePlan, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: CreatePlan) -> Body:
        return await self._bodies.plan(
            await self._plans.create_plan(
                m.principal,
                kind=m.kind,
                title=m.title,
                body=m.body,
                project_id=m.project_id,
                initiative_id=m.initiative_id,
                path_hint=m.path_hint,
                reason=m.reason,
            )
        )


@command_handler
@service
class RevisePlanHandler(_WorkHandler, CommandHandler[RevisePlan, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: RevisePlan) -> Body:
        return await self._bodies.plan(
            await self._plans.revise_plan(
                m.principal, m.ref, body=m.body, title=m.title, reason=m.reason, based_on=m.based_on
            )
        )


@command_handler
@service
class ApprovePlanHandler(_WorkHandler, CommandHandler[ApprovePlan, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: ApprovePlan) -> Body:
        return await self._bodies.plan(
            await self._plans.approve_plan(m.principal, m.ref, version=m.version, reason=m.reason)
        )


@command_handler
@service
class SupersedePlanHandler(_WorkHandler, CommandHandler[SupersedePlan, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: SupersedePlan) -> Body:
        return await self._bodies.plan(await self._plans.supersede_plan(m.principal, m.ref, by=m.by, reason=m.reason))


@command_handler
@service
class VerifyPlanBodyHandler(_WorkHandler, CommandHandler[VerifyPlanBody, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: VerifyPlanBody) -> Body:
        return body_check_body(await self._plans.verify_body(m.principal, m.ref, sha256=m.sha256))


@query_handler
@service
class GetItemHandler(_WorkHandler, QueryHandler[GetItem, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetItem) -> Body:
        return await self._bodies.item(await self._work.item(m.principal, m.ref))


@command_handler
@service
class MoveItemTemplateHandler(_WorkHandler, CommandHandler[MoveItemTemplate, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: MoveItemTemplate) -> Body:
        view = await self._work.move_item_template(
            m.principal, m.ref, template=m.template, fields=m.fields, based_on=m.based_on, reason=m.reason
        )
        return await self._bodies.item(view)


@query_handler
@service
class ListItemsHandler(_WorkHandler, QueryHandler[ListItems, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListItems) -> Body:
        return await self._bodies.item_page(
            m.principal.org_id, await self._work.list_items(m.principal, m.filters, limit=m.limit, cursor=m.cursor)
        )


@query_handler
@service
class ListChildrenHandler(_WorkHandler, QueryHandler[ListChildren, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListChildren) -> Body:
        return await self._bodies.item_page(
            m.principal.org_id, await self._work.children(m.principal, m.ref, limit=m.limit, cursor=m.cursor)
        )


@query_handler
@service
class ListItemChangelogHandler(_WorkHandler, QueryHandler[ListItemChangelog, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListItemChangelog) -> Body:
        return await self._bodies.changelog_page(
            m.principal.org_id, await self._work.changelog(m.principal, m.ref, limit=m.limit, cursor=m.cursor)
        )


@query_handler
@service
class ListDependenciesHandler(_WorkHandler, QueryHandler[ListDependencies, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListDependencies) -> Body:
        return WorkBodies.dependencies(await self._work.dependencies(m.principal, m.ref))


@query_handler
@service
class ListCommentsHandler(_WorkHandler, QueryHandler[ListComments, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListComments) -> Body:
        return await self._bodies.comment_page(
            m.principal.org_id, await self._work.comments(m.principal, m.ref, limit=m.limit, cursor=m.cursor)
        )


@query_handler
@service
class ListLabelsHandler(_WorkHandler, QueryHandler[ListLabels, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListLabels) -> Body:
        return self._labels(await self._work.labels(m.principal, limit=m.limit, cursor=m.cursor))


@query_handler
@service
class GetReconcileReportHandler(_WorkHandler, QueryHandler[GetReconcileReport, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetReconcileReport) -> Body:
        return reconcile_body(await self._work.reconcile_report(m.principal, m.project_id))


@query_handler
@service
class SearchHandler(_WorkHandler, QueryHandler[Search, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: Search) -> Body:
        return await self._bodies.search_page(
            m.principal.org_id,
            await self._work.search(
                m.principal, m.q, kinds=m.kinds, project_id=m.project_id, limit=m.limit, cursor=m.cursor
            ),
        )


@query_handler
@service
class GetPlanHandler(_WorkHandler, QueryHandler[GetPlan, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetPlan) -> Body:
        return await self._bodies.plan(await self._plans.plan(m.principal, m.ref, version=m.version))


@query_handler
@service
class ListPlansHandler(_WorkHandler, QueryHandler[ListPlans, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListPlans) -> Body:
        return await self._bodies.plan_page(
            m.principal.org_id,
            await self._plans.list_plans(
                m.principal,
                limit=m.limit,
                cursor=m.cursor,
                project_id=m.project_id,
                initiative_id=m.initiative_id,
                kind=m.kind,
                state=m.state,
                text=m.text,
            ),
        )


@query_handler
@service
class ListPlanRevisionsHandler(_WorkHandler, QueryHandler[ListPlanRevisions, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListPlanRevisions) -> Body:
        return await self._bodies.revision_page(
            m.principal.org_id, await self._plans.revisions(m.principal, m.ref, limit=m.limit, cursor=m.cursor)
        )


@query_handler
@service
class ListPlanAnchorsHandler(_WorkHandler, QueryHandler[ListPlanAnchors, list[Body]]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListPlanAnchors) -> list[Body]:
        return self._anchors(await self._plans.anchors(m.principal, m.ref))
