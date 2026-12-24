"""The work context's command and query handlers on pyfly's buses.

Each is one unit of work (commands in READ COMMITTED inside the command gateway's unit, queries read-only); the
use case is the service's, and the handler renders its answer as the contract's body in the same unit.
"""

from __future__ import annotations

from collections.abc import Awaitable

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_protocol.ids import encode
from baton_server.shared.kernel.errors import PersonRequired, StaleVersion, ValidationFailed
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.board import BoardService, MyWorkService
from baton_server.work.application.bodies import (
    Body,
    WorkBodies,
    anchor_body,
    board_limits_body,
    body_check_body,
    dependency_body,
    label_body,
    merge_body,
    reconcile_body,
)
from baton_server.work.application.commands import (
    AddDependency,
    ApplyDistribution,
    ApplyReconcile,
    ApprovePlan,
    AssignItem,
    ChangePlanWork,
    CreateComment,
    CreateItem,
    CreateLabel,
    CreatePlan,
    DelegateItem,
    DeleteComment,
    GetBoard,
    GetItem,
    GetPlan,
    GetPlanWork,
    GetReconcileReport,
    ListAssignments,
    ListBoardCards,
    ListChildren,
    ListComments,
    ListDependencies,
    ListItemChangelog,
    ListItems,
    ListLabels,
    ListPlanAnchors,
    ListPlanRevisions,
    ListPlans,
    MoveItem,
    MoveItemTemplate,
    PreviewDistribution,
    PutBoardLimits,
    RemoveDependency,
    RenewItemLock,
    ReportMerge,
    RevisePlan,
    Search,
    SupersedePlan,
    TakeItem,
    TransitionItem,
    UpdateComment,
    UpdateItem,
    UpdatePlanSettings,
    VerifyPlanBody,
    WatchItem,
)
from baton_server.work.application.distribution import DistributionService
from baton_server.work.application.plan_work import PlanWorkService
from baton_server.work.application.plans import PlanService
from baton_server.work.application.services import WorkService
from baton_server.work.application.views import ItemView
from baton_server.work.domain.labels import Label
from baton_server.work.domain.plans import Anchor, Plan


class _WorkHandler:
    def __init__(self, work: WorkService, plans: PlanService, bodies: WorkBodies) -> None:
        super().__init__()
        self._work = work
        self._plans = plans
        self._bodies = bodies

    async def _item_written(self, principal: Principal, ref: str, write: Awaitable[ItemView]) -> Body:
        """The item a versioned write left; a write against an old version is refused with 412 ``stale-version``
        carrying the current item as ``getItem`` reads it (R23.4), so the client can apply its change again."""
        try:
            view = await write
        except StaleVersion as stale:
            if "current" not in stale.extensions:
                stale.extensions["current"] = await self._bodies.item(await self._work.item(principal, ref))
            raise
        return await self._bodies.item(view)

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
        return await self._item_written(
            m.principal,
            m.ref,
            self._work.update_item(m.principal, m.ref, m.update, based_on=m.based_on, reason=m.reason),
        )


@command_handler
@service
class TransitionItemHandler(_WorkHandler, CommandHandler[TransitionItem, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: TransitionItem) -> Body:
        return await self._item_written(
            m.principal, m.ref, self._work.transition_item(m.principal, m.ref, m.transition)
        )


@command_handler
@service
class DelegateItemHandler(_WorkHandler, CommandHandler[DelegateItem, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: DelegateItem) -> Body:
        return await self._item_written(
            m.principal,
            m.ref,
            self._work.delegate_item(m.principal, m.ref, to=m.to, reason=m.reason, based_on=m.based_on),
        )


@command_handler
@service
class AssignItemHandler(_WorkHandler, CommandHandler[AssignItem, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: AssignItem) -> Body:
        view, assignment = await self._work.assign_item(
            m.principal,
            m.ref,
            m.change,
            based_on=m.based_on,
            confirmed_tool=m.confirmed_tool,
            session_is_own_chat=m.session_is_own_chat,
        )
        return await self._bodies.assignment_result(view, assignment.warnings)


@command_handler
@service
class TakeItemHandler(_WorkHandler, CommandHandler[TakeItem, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: TakeItem) -> Body:
        outcome = await self._work.take_item(
            m.principal, m.ref, for_person=m.for_person, note=m.note, based_on=m.based_on
        )
        org_id = m.principal.org_id
        [unit] = await self._bodies.units(org_id, [outcome.view])
        request = outcome.request
        if request is None:
            return {
                "outcome": "taken",
                "unit": unit,
                "request": None,
                "decider": None,
                "passed_over": [],
                "warnings": [w.body() for w in outcome.warnings],
            }
        [request_body] = await self._work.request_bodies(org_id, [request])
        take = request_body.get("take") or {}
        deciders = await self._bodies.member_refs(org_id, [outcome.decider] if outcome.decider else [])
        return {
            "outcome": "requested",
            "unit": unit,
            "request": request_body,
            "decider": deciders[0] if deciders else None,
            "passed_over": list(take.get("passed_over", [])),
            "warnings": [],
        }


@command_handler
@service
class RenewItemLockHandler(_WorkHandler, CommandHandler[RenewItemLock, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: RenewItemLock) -> Body:
        return await self._bodies.item(await self._work.renew_item_lock(m.principal, m.ref))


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
class SupersedePlanHandler(CommandHandler[SupersedePlan, Body]):
    """The open items and the runs in flight move to the superseding plan with the reason (R26.9)."""

    def __init__(self, plan_work: PlanWorkService, bodies: WorkBodies) -> None:
        super().__init__()
        self._plan_work = plan_work
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: SupersedePlan) -> Body:
        return await self._bodies.plan(await self._plan_work.supersede(m.principal, m.ref, by=m.by, reason=m.reason))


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
        return await self._bodies.item(await self._work.item(m.principal, m.ref, moment=m.moment))


@command_handler
@service
class MoveItemTemplateHandler(_WorkHandler, CommandHandler[MoveItemTemplate, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: MoveItemTemplate) -> Body:
        moved = self._work.move_item_template(
            m.principal, m.ref, template=m.template, fields=m.fields, based_on=m.based_on, reason=m.reason
        )
        return await self._item_written(m.principal, m.ref, moved)


@query_handler
@service
class ListItemsHandler(_WorkHandler, QueryHandler[ListItems, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListItems) -> Body:
        return await self._bodies.item_page(
            m.principal.org_id,
            await self._work.list_items(m.principal, m.filters, limit=m.limit, cursor=m.cursor, moment=m.moment),
        )


@query_handler
@service
class ListChildrenHandler(_WorkHandler, QueryHandler[ListChildren, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListChildren) -> Body:
        return await self._bodies.item_page(
            m.principal.org_id,
            await self._work.children(m.principal, m.ref, limit=m.limit, cursor=m.cursor, moment=m.moment),
        )


@query_handler
@service
class ListItemChangelogHandler(_WorkHandler, QueryHandler[ListItemChangelog, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListItemChangelog) -> Body:
        return await self._bodies.changelog_page(
            m.principal.org_id,
            await self._work.changelog(m.principal, m.ref, limit=m.limit, cursor=m.cursor, moment=m.moment),
        )


@query_handler
@service
class ListDependenciesHandler(_WorkHandler, QueryHandler[ListDependencies, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListDependencies) -> Body:
        return WorkBodies.dependencies(await self._work.dependencies(m.principal, m.ref, moment=m.moment))


@query_handler
@service
class ListCommentsHandler(_WorkHandler, QueryHandler[ListComments, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListComments) -> Body:
        return await self._bodies.comment_page(
            m.principal.org_id,
            await self._work.comments(m.principal, m.ref, limit=m.limit, cursor=m.cursor, moment=m.moment),
        )


@query_handler
@service
class ListLabelsHandler(_WorkHandler, QueryHandler[ListLabels, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListLabels) -> Body:
        return self._labels(await self._work.labels(m.principal, limit=m.limit, cursor=m.cursor, moment=m.moment))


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
        return await self._bodies.plan(await self._plans.plan(m.principal, m.ref, version=m.version, moment=m.moment))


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
                moment=m.moment,
            ),
        )


@query_handler
@service
class ListPlanRevisionsHandler(_WorkHandler, QueryHandler[ListPlanRevisions, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListPlanRevisions) -> Body:
        return await self._bodies.revision_page(
            m.principal.org_id,
            await self._plans.revisions(m.principal, m.ref, limit=m.limit, cursor=m.cursor, moment=m.moment),
        )


@query_handler
@service
class ListPlanAnchorsHandler(_WorkHandler, QueryHandler[ListPlanAnchors, list[Body]]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListPlanAnchors) -> list[Body]:
        return self._anchors(await self._plans.anchors(m.principal, m.ref, moment=m.moment))


class _PlanWorkHandler:
    def __init__(self, plan_work: PlanWorkService, bodies: WorkBodies) -> None:
        super().__init__()
        self._plan_work = plan_work
        self._bodies = bodies


@query_handler
@service
class ListAssignmentsHandler(QueryHandler[ListAssignments, Body]):
    def __init__(self, my_work: MyWorkService, bodies: WorkBodies) -> None:
        super().__init__()
        self._my_work = my_work
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, m: ListAssignments) -> Body:
        page = await self._my_work.assignments(m.principal, m.filters, limit=m.limit, cursor=m.cursor, moment=m.moment)
        return await self._bodies.assignments(m.principal.org_id, page)


@query_handler
@service
class GetPlanWorkHandler(_PlanWorkHandler, QueryHandler[GetPlanWork, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetPlanWork) -> Body:
        found = await self._plan_work.work(m.principal, m.ref, limit=m.limit, cursor=m.cursor, moment=m.moment)
        return await self._bodies.plan_work(m.principal.org_id, found)


@command_handler
@service
class ChangePlanWorkHandler(_PlanWorkHandler, CommandHandler[ChangePlanWork, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: ChangePlanWork) -> Body:
        change = self._plan_work.add_work if m.add else self._plan_work.remove_work
        found = await change(m.principal, m.ref, items=m.items, runs=m.runs, reason=m.reason)
        return await self._bodies.plan_work(m.principal.org_id, found)


@command_handler
@service
class UpdatePlanSettingsHandler(_PlanWorkHandler, CommandHandler[UpdatePlanSettings, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: UpdatePlanSettings) -> Body:
        view = await self._plan_work.update_settings(
            m.principal,
            m.ref,
            owner=m.owner,
            open_to_take=m.open_to_take,
            default_accountable=m.default_accountable,
            milestone=m.milestone,
            reason=m.reason,
            based_on=m.based_on,
        )
        return await self._bodies.plan(view)


class _BoardHandler:
    def __init__(self, board: BoardService, plans: PlanService, bodies: WorkBodies) -> None:
        super().__init__()
        self._board = board
        self._plans = plans
        self._bodies = bodies


def _present(moment: object) -> None:
    if moment is not None:
        raise ValidationFailed(
            "A distribution is previewed at the present; as_of is not kept for it.",
            errors=[("/query/as_of", "not kept for this read")],
        )


@query_handler
@service
class GetBoardHandler(_BoardHandler, QueryHandler[GetBoard, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: GetBoard) -> Body:
        board = await self._board.board(m.principal, m.filters, moment=m.moment)
        return await self._bodies.board(m.principal.org_id, board)


@query_handler
@service
class ListBoardCardsHandler(_BoardHandler, QueryHandler[ListBoardCards, Body]):
    @transactional(read_only=True)
    async def do_handle(self, m: ListBoardCards) -> Body:
        board, views, cursor = await self._board.cards(
            m.principal, m.filters, lane=m.lane, state=m.state, limit=m.limit, cursor=m.cursor, moment=m.moment
        )
        return await self._bodies.card_page(m.principal.org_id, board, views, cursor)


@command_handler
@service
class MoveItemHandler(_BoardHandler, CommandHandler[MoveItem, Body]):
    def __init__(self, board: BoardService, plans: PlanService, bodies: WorkBodies, work: WorkService) -> None:
        super().__init__(board, plans, bodies)
        self._work = work

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: MoveItem) -> Body:
        org_id = m.principal.org_id
        try:
            outcome = await self._board.move(m.principal, m.ref, m.move)
        except StaleVersion as stale:
            # A move based on an old version is refused with the current item and its card, as the board shows them
            # now (R23.4, R57.10), so the mover sees where the card went before moving it again.
            if "current" not in stale.extensions:
                view = await self._work.item(m.principal, m.ref)
                moves = await self._board.moves_of(m.principal, view)
                visible = await self._board.visible(m.principal)
                stale.extensions["current"] = {
                    "item": await self._bodies.item(view),
                    "card": await self._bodies.card(org_id, view, moves, visible),
                }
            raise
        moves = await self._board.moves_of(m.principal, outcome.view)
        request = None
        if outcome.take is not None and outcome.take.request is not None:
            [request] = await self._board.request_bodies(org_id, [outcome.take.request])
        return {
            "item": await self._bodies.item(outcome.view),
            "card": await self._bodies.card(org_id, outcome.view, moves, await self._board.visible(m.principal)),
            "take_request": request,
            "warnings": [{"code": code, "text": text} for code, text in outcome.warnings],
        }


@command_handler
@service
class PutBoardLimitsHandler(_BoardHandler, CommandHandler[PutBoardLimits, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: PutBoardLimits) -> Body:
        scope_id = await self._board.scope_id(m.principal, m.kind, m.scope)
        kind, found_id, limits, version = await self._board.put_limits(
            m.principal, kind=m.kind, scope_id=scope_id, limits=m.limits, based_on=m.based_on
        )
        return board_limits_body(kind, found_id, limits, version)


@query_handler
@service
class PreviewDistributionHandler(QueryHandler[PreviewDistribution, Body]):
    def __init__(self, distribution: DistributionService, bodies: WorkBodies) -> None:
        super().__init__()
        self._distribution = distribution
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, m: PreviewDistribution) -> Body:
        _present(m.moment)
        preview = await self._distribution.preview(
            m.principal, m.ref, by=m.by, reassign_not_started=m.reassign_not_started
        )
        return await self._bodies.distribution_preview(m.principal.org_id, preview)


@command_handler
@service
class ApplyDistributionHandler(CommandHandler[ApplyDistribution, Body]):
    def __init__(self, distribution: DistributionService, bodies: WorkBodies) -> None:
        super().__init__()
        self._distribution = distribution
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, m: ApplyDistribution) -> Body:
        try:
            applied = await self._distribution.apply(
                m.principal,
                m.ref,
                by=m.by,
                reassign_not_started=m.reassign_not_started,
                inputs_sha256=m.inputs_sha256,
                changes=m.changes,
                reason=m.reason,
                confirmed_tool=m.confirmed_tool,
                session_is_own_chat=m.session_is_own_chat,
                basis_position=m.basis_position,
            )
        except (StaleVersion, PersonRequired) as refused:
            fresh = refused.extensions.pop("fresh", None)
            if fresh is not None:
                refused.extensions["preview"] = await self._bodies.distribution_preview(m.principal.org_id, fresh)
            raise
        return await self._bodies.distribution_result(m.principal.org_id, applied)
