"""``/v1/items``, ``/v1/comments``, ``/v1/labels``, ``/v1/plans``, ``/v1/search``, the project's reconcile report and
``/v1/merges`` (R24 to R26): each operation sends its command or query on pyfly's buses, the mutating ones through
the command gateway (one unit with the idempotency key). Authorization follows each operation's
``x-baton-authorization``; project roles, the item lock and plan approvers are the handlers' to check.

An item names its template version and carries the template's typed fields; the registry validates both
(ADR 0033), and ``moveItemTemplate`` moves an item onto a newer version of its type with a reason (R41.5).
"""

from __future__ import annotations

import re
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
    delete_mapping,
    get_mapping,
    patch_mapping,
    post_mapping,
    put_mapping,
    request_mapping,
)
from starlette.requests import Request
from starlette.responses import Response

from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import (
    based_on,
    body_id,
    body_ids,
    json_answer,
    path_id,
    query_bool,
    query_id,
)
from baton_server.work.adapters.web.models import (
    CommentWrite,
    DependencyCreate,
    ItemDelegate,
    ItemTemplateMove,
    ItemTransition,
    LabelCreate,
    MergeReport,
    PlanApprove,
    PlanBodyCheck,
    PlanCreate,
    PlanRevise,
    PlanSupersede,
    ReconcileApply,
    WorkItemCreate,
    WorkItemUpdate,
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
from baton_server.work.application.services import ItemFilters, ItemUpdate, NewItem, TransitionInput
from baton_server.work.domain.values import UNSET

READ = "hasPermission('scope:read')"
WORK = "hasPermission('scope:work')"
PLANS = "hasPermission('scope:plans')"


_TEMPLATE = re.compile(r"^(baton|org):item-type/[a-z][a-z0-9-]{0,39}@[1-9][0-9]{0,8}$")


def _template(value: str | None) -> str | None:
    if value is not None and not _TEMPLATE.match(value):
        raise ValidationFailed("template is an exact item-type version.", errors=[("/template", "not a template")])
    return value


def _versioned(body: dict[str, Any], status: int = 200) -> Answer:
    return Answer(body, status, {"ETag": f'"{body["version"]}"'})


def _no_content(_: object) -> Answer:
    return Answer(None, 204)


def new_item(body: WorkItemCreate) -> NewItem:
    return NewItem(
        type=body.type,
        title=body.title,
        project_id=body_id(body.project, "prj", "/project"),
        initiative_id=body_id(body.initiative, "ini", "/initiative"),
        state=body.state or "ready",
        bucket=body.bucket or "next",
        priority=body.priority or "normal",
        assignee_member_id=body_id(body.assignee_member, "mbr", "/assignee_member"),
        assignee_team_id=body_id(body.assignee_team, "team", "/assignee_team"),
        assignee_agent_id=body_id(body.assignee_agent, "agt", "/assignee_agent"),
        due_date=body.due_date,
        description=body.description.sections() if body.description is not None else {},
        criteria=[(c.text, c.checked) for c in body.criteria or []],
        estimate_minutes=body.estimate_minutes,
        parent=body.parent,
        labels=list(body.labels or []),
        external_refs=list(body.external_refs or []),
        links=[(link.kind, link.ref) for link in body.links or []],
        reason=body.reason,
        template=body.template,
        fields=dict(body.fields or {}),
    )


def item_update(body: WorkItemUpdate) -> ItemUpdate:
    """Only the fields the body names change; a nullable field sent as null is cleared."""
    sent = body.model_fields_set

    def given[T](name: str, value: T) -> T | Any:
        return value if name in sent else UNSET

    return ItemUpdate(
        title=given("title", body.title) if body.title is not None else UNSET,
        bucket=given("bucket", body.bucket) if body.bucket is not None else UNSET,
        priority=given("priority", body.priority) if body.priority is not None else UNSET,
        assignee_member_id=given("assignee_member", body_id(body.assignee_member, "mbr", "/assignee_member")),
        assignee_team_id=given("assignee_team", body_id(body.assignee_team, "team", "/assignee_team")),
        assignee_agent_id=given("assignee_agent", body_id(body.assignee_agent, "agt", "/assignee_agent")),
        due_date=given("due_date", body.due_date),
        description=body.description.sections() if body.description is not None else UNSET,
        criteria=[(c.text, c.checked) for c in body.criteria] if body.criteria is not None else UNSET,
        estimate_minutes=given("estimate_minutes", body.estimate_minutes),
        parent=given("parent", body.parent),
        initiative_id=given("initiative", body_id(body.initiative, "ini", "/initiative")),
        labels=list(body.labels) if body.labels is not None else UNSET,
        external_refs=list(body.external_refs) if body.external_refs is not None else UNSET,
        links=[(link.kind, link.ref) for link in body.links] if body.links is not None else UNSET,
        fields=dict(body.fields) if body.fields is not None else UNSET,
    )


@rest_controller
@request_mapping("/v1")
class WorkController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus) -> None:
        self._gateway = gateway
        self._queries = queries

    # -- items ---------------------------------------------------------------------------------------------------

    @get_mapping("/items")
    @pre_authorize(READ)
    async def list_items(
        self,
        project: QueryParam[str | None] = None,
        initiative: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
        open: QueryParam[str | None] = None,
        bucket: QueryParam[str | None] = None,
        assignee: QueryParam[str | None] = None,
        label: QueryParam[str | None] = None,
        type: QueryParam[str | None] = None,
        template: QueryParam[str | None] = None,
        blocked: QueryParam[str | None] = None,
        overdue: QueryParam[str | None] = None,
        parent: QueryParam[str | None] = None,
        linked_branch: QueryParam[str | None] = None,
        q: QueryParam[str | None] = None,
        sort: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
    ) -> Response:
        filters = ItemFilters(
            project_id=query_id(project, "prj", "project"),
            initiative_id=query_id(initiative, "ini", "initiative"),
            state=state,
            open=query_bool(open, "open"),
            bucket=bucket,
            assignee="me" if assignee == "me" else None,
            assignee_member_id=query_id(assignee, "mbr", "assignee") if assignee not in (None, "me") else None,
            label=label,
            type=type,
            blocked=query_bool(blocked, "blocked"),
            overdue=query_bool(overdue, "overdue"),
            parent=parent,
            linked_branch=linked_branch,
            text=q,
            sort=sort or "priority",
            template=_template(template),
        )
        return json_answer(await self._queries.query(ListItems(current_principal(), filters, limit, cursor)))

    @post_mapping("/items")
    @pre_authorize(WORK)
    async def create_item(self, request: Request, body: Valid[Body[WorkItemCreate]]) -> Response:
        command = CreateItem(current_principal(), new_item(body))
        return await self._gateway.send(request, command, lambda answer: _versioned(answer, 201))

    @get_mapping("/items/{item_id}")
    @pre_authorize(READ)
    async def get_item(self, item_id: PathVar[str]) -> Response:
        body = await self._queries.query(GetItem(current_principal(), item_id))
        return json_answer(body, version=body["version"])

    @patch_mapping("/items/{item_id}")
    @pre_authorize(WORK)
    async def update_item(
        self,
        request: Request,
        item_id: PathVar[str],
        body: Valid[Body[WorkItemUpdate]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = UpdateItem(
            current_principal(), item_id, item_update(body), based_on(if_match, body.base_version), body.reason
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/items/{item_id}:move-template")
    @pre_authorize(WORK)
    async def move_item_template(
        self,
        request: Request,
        item_id: PathVar[str],
        body: Valid[Body[ItemTemplateMove]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = MoveItemTemplate(
            current_principal(),
            item_id,
            body.template,
            dict(body.fields or {}),
            based_on(if_match, body.base_version),
            body.reason,
        )
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/items/{item_id}/transitions")
    @pre_authorize(WORK)
    async def transition_item(
        self, request: Request, item_id: PathVar[str], body: Valid[Body[ItemTransition]]
    ) -> Response:
        transition = TransitionInput(
            event=body.event,
            reason=body.reason,
            branch=body.branch,
            session_id=body_id(body.session, "ses", "/session"),
            evidence=list(body_ids(body.evidence or [], "res", "/evidence")),
            unchecked_ok=list(body.unchecked_ok or []),
            base_version=body.base_version,
        )
        return await self._gateway.send(request, TransitionItem(current_principal(), item_id, transition), _versioned)

    @post_mapping("/items/{item_id}:delegate")
    @pre_authorize(WORK)
    async def delegate_item(self, request: Request, item_id: PathVar[str], body: Valid[Body[ItemDelegate]]) -> Response:
        to = body_id(body.to, "mbr", "/to")
        assert to is not None  # noqa: S101 - required by the body model
        command = DelegateItem(current_principal(), item_id, to, body.reason, body.base_version)
        return await self._gateway.send(request, command, _versioned)

    @get_mapping("/items/{item_id}/changelog")
    @pre_authorize(READ)
    async def list_item_changelog(
        self, item_id: PathVar[str], cursor: QueryParam[str | None] = None, limit: QueryParam[int | None] = None
    ) -> Response:
        return json_answer(await self._queries.query(ListItemChangelog(current_principal(), item_id, limit, cursor)))

    @get_mapping("/items/{item_id}/dependencies")
    @pre_authorize(READ)
    async def list_dependencies(self, item_id: PathVar[str]) -> Response:
        return json_answer(await self._queries.query(ListDependencies(current_principal(), item_id)))

    @post_mapping("/items/{item_id}/dependencies")
    @pre_authorize(WORK)
    async def add_dependency(
        self, request: Request, item_id: PathVar[str], body: Valid[Body[DependencyCreate]]
    ) -> Response:
        command = AddDependency(current_principal(), item_id, body.blocker)
        return await self._gateway.send(request, command, lambda answer: Answer(answer, 201))

    @delete_mapping("/items/{item_id}/dependencies/{blocker_id}")
    @pre_authorize(WORK)
    async def remove_dependency(self, request: Request, item_id: PathVar[str], blocker_id: PathVar[str]) -> Response:
        command = RemoveDependency(current_principal(), item_id, blocker_id)
        return await self._gateway.send(request, command, _no_content)

    @get_mapping("/items/{item_id}/children")
    @pre_authorize(READ)
    async def list_children(
        self, item_id: PathVar[str], cursor: QueryParam[str | None] = None, limit: QueryParam[int | None] = None
    ) -> Response:
        return json_answer(await self._queries.query(ListChildren(current_principal(), item_id, limit, cursor)))

    # -- comments and watchers -----------------------------------------------------------------------------------

    @get_mapping("/items/{item_id}/comments")
    @pre_authorize(READ)
    async def list_comments(
        self, item_id: PathVar[str], cursor: QueryParam[str | None] = None, limit: QueryParam[int | None] = None
    ) -> Response:
        return json_answer(await self._queries.query(ListComments(current_principal(), item_id, limit, cursor)))

    @post_mapping("/items/{item_id}/comments")
    @pre_authorize(WORK)
    async def create_comment(
        self, request: Request, item_id: PathVar[str], body: Valid[Body[CommentWrite]]
    ) -> Response:
        command = CreateComment(current_principal(), item_id, body.text)
        return await self._gateway.send(request, command, lambda answer: _versioned(answer, 201))

    @patch_mapping("/comments/{comment_id}")
    @pre_authorize(WORK)
    async def update_comment(
        self,
        request: Request,
        comment_id: PathVar[str],
        body: Valid[Body[CommentWrite]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = UpdateComment(
            current_principal(),
            path_id(comment_id, "cmt", "comment"),
            body.text,
            based_on(if_match, body.base_version),
        )
        return await self._gateway.send(request, command, _versioned)

    @delete_mapping("/comments/{comment_id}")
    @pre_authorize(WORK)
    async def delete_comment(self, request: Request, comment_id: PathVar[str]) -> Response:
        command = DeleteComment(current_principal(), path_id(comment_id, "cmt", "comment"))
        return await self._gateway.send(request, command, _no_content)

    @put_mapping("/items/{item_id}/watchers/me")
    @pre_authorize(WORK)
    async def watch_item(self, request: Request, item_id: PathVar[str]) -> Response:
        return await self._gateway.send(request, WatchItem(current_principal(), item_id, True), _no_content)

    @delete_mapping("/items/{item_id}/watchers/me")
    @pre_authorize(WORK)
    async def unwatch_item(self, request: Request, item_id: PathVar[str]) -> Response:
        return await self._gateway.send(request, WatchItem(current_principal(), item_id, False), _no_content)

    # -- labels --------------------------------------------------------------------------------------------------

    @get_mapping("/labels")
    @pre_authorize(READ)
    async def list_labels(
        self, cursor: QueryParam[str | None] = None, limit: QueryParam[int | None] = None
    ) -> Response:
        return json_answer(await self._queries.query(ListLabels(current_principal(), limit, cursor)))

    @post_mapping("/labels")
    @pre_authorize(WORK)
    async def create_label(self, request: Request, body: Valid[Body[LabelCreate]]) -> Response:
        command = CreateLabel(current_principal(), body.name, body.color)
        return await self._gateway.send(request, command, lambda answer: Answer(answer, 201))

    # -- reconcile and merges ------------------------------------------------------------------------------------

    @get_mapping("/projects/{project_id}/reconcile")
    @pre_authorize(READ)
    async def get_reconcile_report(self, project_id: PathVar[str]) -> Response:
        query = GetReconcileReport(current_principal(), path_id(project_id, "prj", "project"))
        return json_answer(await self._queries.query(query))

    @post_mapping("/projects/{project_id}/reconcile")
    @pre_authorize(WORK)
    async def apply_reconcile(
        self, request: Request, project_id: PathVar[str], body: Valid[Body[ReconcileApply]]
    ) -> Response:
        command = ApplyReconcile(
            current_principal(),
            path_id(project_id, "prj", "project"),
            body.reason,
            fix_locks=body.fix_locks,
            close_merged=body.close_merged,
        )
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/merges")
    @pre_authorize(WORK)
    async def report_merge(self, request: Request, body: Valid[Body[MergeReport]]) -> Response:
        project_id = body_id(body.project, "prj", "/project")
        assert project_id is not None  # noqa: S101 - required by the body model
        command = ReportMerge(
            current_principal(),
            project_id,
            body.branch,
            body.into,
            body.merge_commit,
            pull_request=body.pull_request,
            reason=body.reason,
        )
        return await self._gateway.send(request, command, Answer)

    # -- search --------------------------------------------------------------------------------------------------

    @get_mapping("/search")
    @pre_authorize(READ)
    async def search(
        self,
        q: QueryParam[str],
        kinds: QueryParam[str | None] = None,
        project: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
    ) -> Response:
        query = Search(
            current_principal(),
            q,
            kinds=tuple(kind.strip() for kind in kinds.split(",") if kind.strip()) if kinds else None,
            project_id=query_id(project, "prj", "project"),
            limit=limit,
            cursor=cursor,
        )
        return json_answer(await self._queries.query(query))

    # -- plans ---------------------------------------------------------------------------------------------------

    @get_mapping("/plans")
    @pre_authorize(READ)
    async def list_plans(
        self,
        project: QueryParam[str | None] = None,
        initiative: QueryParam[str | None] = None,
        kind: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
        q: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
    ) -> Response:
        query = ListPlans(
            current_principal(),
            limit=limit,
            cursor=cursor,
            project_id=query_id(project, "prj", "project"),
            initiative_id=query_id(initiative, "ini", "initiative"),
            kind=kind,
            state=state,
            text=q,
        )
        return json_answer(await self._queries.query(query))

    @post_mapping("/plans")
    @pre_authorize(PLANS)
    async def create_plan(self, request: Request, body: Valid[Body[PlanCreate]]) -> Response:
        command = CreatePlan(
            current_principal(),
            body.kind,
            body.title,
            body.body,
            project_id=body_id(body.project, "prj", "/project"),
            initiative_id=body_id(body.initiative, "ini", "/initiative"),
            path_hint=body.path_hint,
            reason=body.reason,
        )
        return await self._gateway.send(request, command, lambda answer: _versioned(answer, 201))

    @get_mapping("/plans/{plan_id}")
    @pre_authorize(READ)
    async def get_plan(self, plan_id: PathVar[str], version: QueryParam[int | None] = None) -> Response:
        body = await self._queries.query(GetPlan(current_principal(), plan_id, version))
        return json_answer(body, version=body["version"])

    @get_mapping("/plans/{plan_id}/revisions")
    @pre_authorize(READ)
    async def list_plan_revisions(
        self, plan_id: PathVar[str], cursor: QueryParam[str | None] = None, limit: QueryParam[int | None] = None
    ) -> Response:
        return json_answer(await self._queries.query(ListPlanRevisions(current_principal(), plan_id, limit, cursor)))

    @post_mapping("/plans/{plan_id}/revisions")
    @pre_authorize(PLANS)
    async def revise_plan(
        self,
        request: Request,
        plan_id: PathVar[str],
        body: Valid[Body[PlanRevise]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = RevisePlan(
            current_principal(), plan_id, body.body, body.reason, based_on(if_match, body.base_version), body.title
        )
        return await self._gateway.send(request, command, lambda answer: _versioned(answer, 201))

    @post_mapping("/plans/{plan_id}:approve")
    @pre_authorize(PLANS)
    async def approve_plan(self, request: Request, plan_id: PathVar[str], body: Valid[Body[PlanApprove]]) -> Response:
        command = ApprovePlan(current_principal(), plan_id, body.version, body.reason)
        return await self._gateway.send(request, command, _versioned)

    @post_mapping("/plans/{plan_id}:supersede")
    @pre_authorize(PLANS)
    async def supersede_plan(
        self, request: Request, plan_id: PathVar[str], body: Valid[Body[PlanSupersede]]
    ) -> Response:
        command = SupersedePlan(current_principal(), plan_id, body.by, body.reason)
        return await self._gateway.send(request, command, _versioned)

    @get_mapping("/plans/{plan_id}/anchors")
    @pre_authorize(READ)
    async def list_plan_anchors(self, plan_id: PathVar[str]) -> Response:
        return json_answer(await self._queries.query(ListPlanAnchors(current_principal(), plan_id)))

    @post_mapping("/plans/{plan_id}:verify-body")
    @pre_authorize(PLANS)
    async def verify_plan_body(
        self, request: Request, plan_id: PathVar[str], body: Valid[Body[PlanBodyCheck]]
    ) -> Response:
        return await self._gateway.send(request, VerifyPlanBody(current_principal(), plan_id, body.sha256), Answer)
