"""``/v1/items``, ``/v1/comments``, ``/v1/labels``, ``/v1/plans``, ``/v1/search``, the project's reconcile report and
``/v1/merges`` (R24 to R26): each operation sends its command or query on pyfly's buses, the mutating ones through
the command gateway (one unit with the idempotency key). Authorization follows each operation's
``x-baton-authorization``; project roles, the item lock and plan approvers are the handlers' to check.

An item names its template version and carries the template's typed fields; the registry validates both
(ADR 0033), and ``moveItemTemplate`` moves an item onto a newer version of its type with a reason (R41.5).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from pyfly.container import rest_controller
from pyfly.cqrs import Query, QueryBus
from pyfly.cqrs.exceptions import QueryProcessingException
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
from starlette.responses import JSONResponse, PlainTextResponse, Response

from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.assignment import UNCHANGED, Unchanged
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.versions import etag
from baton_server.shared.web.as_of import StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.problems import unwrap
from baton_server.shared.web.representation import (
    accountable_id,
    based_on,
    body_id,
    body_ids,
    json_answer,
    path_id,
    query_bool,
    query_id,
)
from baton_server.work.adapters.web.models import (
    AssigneeWrite,
    AssignmentChange,
    BoardLimitsPut,
    BoardMoveBody,
    CommentWrite,
    DependencyCreate,
    DistributionApplyBody,
    ItemDelegate,
    ItemTemplateMove,
    ItemTransition,
    LabelCreate,
    MergeReport,
    PlanApprove,
    PlanBodyCheck,
    PlanCreate,
    PlanRevise,
    PlanSettingsUpdate,
    PlanSupersede,
    PlanWorkChange,
    ReconcileApply,
    TakeRequestCreate,
    WorkItemCreate,
    WorkItemUpdate,
)
from baton_server.work.application.assignments import AssigneeSpec, RoleChange
from baton_server.work.application.board import AssignmentFilters, BoardFilters, BoardMove, parse_holder, parse_role
from baton_server.work.application.bodies import board_markdown, plan_work_markdown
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
from baton_server.work.application.distribution import parse_by
from baton_server.work.application.ports import BoardScopeKind, WipLimit
from baton_server.work.application.services import ItemFilters, ItemUpdate, NewItem, TransitionInput
from baton_server.work.domain.items import ItemState
from baton_server.work.domain.values import UNSET

READ = "hasPermission('scope:read')"
WORK = "hasPermission('scope:work')"
PLANS = "hasPermission('scope:plans')"
INBOX = "hasPermission('scope:inbox')"
ITEM = "work item"
"""The kind of every 404 getItem answers: an unknown id and an item the caller may not see read alike (CWE-204)."""


_TEMPLATE = re.compile(r"^(baton|org):item-type/[a-z][a-z0-9-]{0,39}@[1-9][0-9]{0,8}$")
_PLAN_REF = re.compile(r"^P-[0-9a-z]{11,13}$")


def _template(value: str | None) -> str | None:
    if value is not None and not _TEMPLATE.match(value):
        raise ValidationFailed("template is an exact item-type version.", errors=[("/template", "not a template")])
    return value


def _plan_ref(value: str | None) -> str | None:
    if value is not None and not _PLAN_REF.match(value):
        raise ValidationFailed("plan is a plan's P- id.", errors=[("/query/plan", "a P- id")])
    return value


def _responsible_filter(value: str | None) -> dict[str, uuid.UUID]:
    """The ``responsible`` filter's id by its prefix (a person, an agent or a team); ``me`` and ``unassigned``
    name no id."""
    if value is None or value in ("me", "unassigned"):
        return {}
    for prefix in ("mbr", "agt", "team"):
        if value.startswith(f"{prefix}_"):
            found = query_id(value, prefix, "responsible")
            return {prefix: found} if found is not None else {}
    raise ValidationFailed(
        "responsible is a mbr_, agt_ or team_ id, me or unassigned.",
        errors=[("/query/responsible", "a mbr_, agt_ or team_ id, me or unassigned")],
    )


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
        plan=body.plan,
        milestone_id=body_id(body.milestone, "mst", "/milestone"),
        accountable_member_id=body_id(body.accountable, "mbr", "/accountable"),
        capability=body.capability,
    )


def board_filters(
    request: Request,
    project: str | None,
    initiative: str | None,
    plan_board: str | None,
    team: str | None,
    mine: str | None,
    by: str | None,
) -> BoardFilters:
    """``getBoard``'s address: the scope, the grouping and the R57.4 filters (labels repeat)."""
    query = request.query_params
    responsible = query.get("responsible")
    responsible_id: tuple[str, uuid.UUID] | None = None
    if responsible is not None and responsible not in ("me", "unassigned"):
        prefix = responsible.split("_", 1)[0]
        if prefix not in ("mbr", "agt", "team"):
            raise ValidationFailed(
                "responsible is me, unassigned or a holder's id.", errors=[("/query/responsible", "holder")]
            )
        found = query_id(responsible, prefix, "responsible")
        if found is None:
            raise ValidationFailed("responsible is a holder's id.", errors=[("/query/responsible", "holder")])
        responsible_id = (prefix, found)
    accountable = query.get("accountable")
    due = query.get("due_within_days")
    done = query.get("done_days")
    per_cell = query.get("per_cell")
    return BoardFilters(
        project_id=query_id(project, "prj", "project"),
        initiative_id=query_id(initiative, "ini", "initiative"),
        plan_board=plan_board,
        team_id=query_id(team, "team", "team"),
        mine=query_bool(mine, "mine") or False,
        by=by or "none",
        plan=query.get("plan"),
        milestone_id=query_id(query.get("milestone"), "mst", "milestone"),
        type=query.get("type"),
        labels=tuple(query.getlist("label")),
        priority=query.get("priority"),
        bucket=query.get("bucket"),
        responsible=responsible if responsible in ("me", "unassigned") else None,
        responsible_id=responsible_id,
        accountable=query_id(accountable, "mbr", "accountable") if accountable not in (None, "me") else None,
        accountable_me=accountable == "me",
        overdue=query_bool(query.get("overdue"), "overdue"),
        due_within_days=_int(due, "due_within_days", 0, 365),
        blocked=query_bool(query.get("blocked"), "blocked"),
        q=query.get("q"),
        hidden=tuple(part for part in (query.get("columns") or "").split(",") if part),
        show_canceled=query_bool(query.get("show_canceled"), "show_canceled") or False,
        done_days=_int(done, "done_days", 1, 90) or 14,
        per_cell=_int(per_cell, "per_cell", 1, 100) or 50,
    )


def _int(value: str | None, name: str, low: int, high: int) -> int | None:
    if value is None:
        return None
    try:
        number = int(value)
    except ValueError:
        raise ValidationFailed(f"{name} is a number.", errors=[(f"/query/{name}", "a number")]) from None
    if not low <= number <= high:
        raise ValidationFailed(f"{name} is {low} to {high}.", errors=[(f"/query/{name}", "range")])
    return number


def _board_id(kind: str, value: str) -> str:
    if kind == "team":
        found = body_id(value, "team", "/board/id")
        return str(found)
    return value


def _plan_work_change(plan_id: str, body: PlanWorkChange, *, add: bool) -> ChangePlanWork:
    if not body.items and not body.runs:
        raise ValidationFailed("Name the items or the runs to change.", errors=[("/items", "items or runs")])
    return ChangePlanWork(
        current_principal(),
        plan_id,
        tuple(body.items or ()),
        tuple(body_ids(body.runs or [], "run", "/runs")),
        body.reason,
        add=add,
    )


def holder_spec(value: AssigneeWrite | str, pointer: str) -> AssigneeSpec:
    """One holder of a request: an ``AssigneeWrite`` object, or a ``mbr_``, ``team_`` or ``agt_`` id."""
    if isinstance(value, str):
        prefix = value.split("_", 1)[0]
        if prefix not in ("mbr", "team", "agt"):
            raise ValidationFailed("Name a member, a team or an agent.", errors=[(pointer, "not a holder")])
        holder = body_id(value, prefix, pointer)
        return AssigneeSpec(
            member_id=holder if prefix == "mbr" else None,
            team_id=holder if prefix == "team" else None,
            agent_id=holder if prefix == "agt" else None,
        )
    if value.lane is not None:
        raise ValidationFailed("A lane is responsible only for a step.", errors=[(f"{pointer}/lane", "steps only")])
    return AssigneeSpec(
        member_id=body_id(value.member, "mbr", f"{pointer}/member"),
        team_id=body_id(value.team, "team", f"{pointer}/team"),
        agent_id=body_id(value.agent, "agt", f"{pointer}/agent"),
    )


def role_change(body: AssignmentChange) -> RoleChange:
    """``AssignmentChange``: absent roles stay; ``responsible: null`` hands the work back, ``accountable: null``
    leaves the item with nobody accountable."""
    sent = body.model_fields_set
    responsible: AssigneeSpec | Unchanged | None = UNCHANGED
    if "responsible" in sent:
        responsible = holder_spec(body.responsible, "/responsible") if body.responsible is not None else None
    accountable: uuid.UUID | Unchanged | None = UNCHANGED
    if "accountable" in sent:
        accountable = accountable_id(body.accountable)

    def specs(values: list[AssigneeWrite] | None, pointer: str) -> tuple[AssigneeSpec, ...]:
        return tuple(holder_spec(value, f"{pointer}/{n}") for n, value in enumerate(values or []))

    return RoleChange(
        responsible=responsible,
        accountable=accountable,
        consulted_add=specs(body.consulted_add, "/consulted_add"),
        consulted_remove=specs(body.consulted_remove, "/consulted_remove"),
        informed_add=specs(body.informed_add, "/informed_add"),
        informed_remove=specs(body.informed_remove, "/informed_remove"),
        reason=body.reason,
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
        milestone_id=given("milestone", body_id(body.milestone, "mst", "/milestone")),
        capability=given("capability", body.capability),
    )


@rest_controller
@request_mapping("/v1")
class WorkController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus, reads: StateReads) -> None:
        self._gateway = gateway
        self._queries = queries
        self._reads = reads

    async def _past_or_now(
        self, principal: Principal, as_of: str | None, query: Callable[[AsOf | None], Query[Any]]
    ) -> Response:
        """The read in one ``REPEATABLE READ READ ONLY`` unit, now or as of ``as_of``, with its journal position."""
        found, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(query(moment))
        )
        return JSONResponse(found, headers=at.headers())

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
        plan: QueryParam[str | None] = None,
        milestone: QueryParam[str | None] = None,
        responsible: QueryParam[str | None] = None,
        accountable: QueryParam[str | None] = None,
        due_within_days: QueryParam[int | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        holder = _responsible_filter(responsible)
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
            plan=_plan_ref(plan),
            milestone_id=query_id(milestone, "mst", "milestone"),
            responsible=responsible if responsible in ("me", "unassigned") else None,
            responsible_member_id=holder.get("mbr"),
            responsible_agent_id=holder.get("agt"),
            responsible_team_id=holder.get("team"),
            accountable="me" if accountable == "me" else None,
            accountable_member_id=query_id(accountable, "mbr", "accountable")
            if accountable not in (None, "me")
            else None,
            due_within_days=due_within_days,
        )
        principal = current_principal()
        return await self._past_or_now(
            principal, as_of, lambda moment: ListItems(principal, filters, limit, cursor, moment=moment)
        )

    @post_mapping("/items")
    @pre_authorize(WORK)
    async def create_item(self, request: Request, body: Valid[Body[WorkItemCreate]]) -> Response:
        command = CreateItem(current_principal(), new_item(body))
        return await self._gateway.send(request, command, lambda answer: _versioned(answer, 201))

    @get_mapping("/items/{item_id}")
    @pre_authorize(READ)
    async def get_item(self, item_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal = current_principal()
        try:
            body, at = await self._reads.read(
                principal,
                parse_as_of(as_of),
                lambda moment: self._queries.query(GetItem(principal, item_id, moment=moment)),
            )
        except (QueryProcessingException, NotFound) as wrapped:
            refused = unwrap(wrapped)
            if isinstance(refused, NotFound) and refused.kind != ITEM:
                raise NotFound(ITEM) from None  # an item of a project the caller may not see answers as an unknown id
            raise
        answer = json_answer(body, version=body["version"])
        answer.headers.update(at.headers())
        return answer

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
        command = DelegateItem(
            current_principal(), item_id, holder_spec(body.to, "/to"), body.reason, body.base_version
        )
        return await self._gateway.send(request, command, _versioned)

    @get_mapping("/plans/{plan_id}/work")
    @pre_authorize(READ)
    async def get_plan_work(
        self,
        plan_id: PathVar[str],
        format: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        if format not in (None, "json", "markdown"):
            raise ValidationFailed("format is json or markdown.", errors=[("/query/format", "json or markdown")])
        principal = current_principal()
        body, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(GetPlanWork(principal, plan_id, limit, cursor, moment=moment)),
        )
        if format == "markdown":
            return PlainTextResponse(plan_work_markdown(body), media_type="text/markdown", headers=at.headers())
        answer = json_answer(body)
        answer.headers.update(at.headers())
        return answer

    @get_mapping("/assignments")
    @pre_authorize(READ)
    async def list_assignments(
        self,
        holder: QueryParam[str | None] = None,
        role: QueryParam[str | None] = None,
        project: QueryParam[str | None] = None,
        plan: QueryParam[str | None] = None,
        open: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        """My work: the items and plan steps someone holds a role on, by due date with undated units last; at one
        date items before steps, a run's steps by number (R57.1, R57.15)."""
        principal = current_principal()
        filters = AssignmentFilters(
            holder=parse_holder(holder, "/query/holder"),
            role=parse_role(role, "/query/role"),
            project_id=query_id(project, "prj", "project"),
            plan=_plan_ref(plan),
            open=query_bool(open, "open") is not False,
        )
        body, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(ListAssignments(principal, filters, limit, cursor, moment=moment)),
        )
        answer = json_answer(body)
        answer.headers.update(at.headers())
        return answer

    @post_mapping("/plans/{plan_id}/work")
    @pre_authorize(PLANS)
    async def add_plan_work(
        self, request: Request, plan_id: PathVar[str], body: Valid[Body[PlanWorkChange]]
    ) -> Response:
        return await self._gateway.send(request, _plan_work_change(plan_id, body, add=True), Answer)

    @post_mapping("/plans/{plan_id}/work:remove")
    @pre_authorize(PLANS)
    async def remove_plan_work(
        self, request: Request, plan_id: PathVar[str], body: Valid[Body[PlanWorkChange]]
    ) -> Response:
        return await self._gateway.send(request, _plan_work_change(plan_id, body, add=False), Answer)

    @patch_mapping("/plans/{plan_id}/settings")
    @pre_authorize(PLANS)
    async def update_plan_settings(
        self,
        request: Request,
        plan_id: PathVar[str],
        body: Valid[Body[PlanSettingsUpdate]],
        if_match: Header[str | None] = None,
    ) -> Response:
        sent = body.model_fields_set
        command = UpdatePlanSettings(
            current_principal(),
            plan_id,
            owner=body_id(body.owner, "mbr", "/owner") if "owner" in sent and body.owner else UNSET,
            open_to_take=body.open_to_take if "open_to_take" in sent and body.open_to_take is not None else UNSET,
            default_accountable=body_id(body.default_accountable, "mbr", "/default_accountable")
            if "default_accountable" in sent
            else UNSET,
            milestone=body_id(body.milestone, "mst", "/milestone") if "milestone" in sent else UNSET,
            reason=body.reason,
            based_on=based_on(if_match, body.base_version),
        )
        return await self._gateway.send(request, command, Answer)

    @get_mapping("/board")
    @pre_authorize(READ)
    async def get_board(
        self,
        request: Request,
        project: QueryParam[str | None] = None,
        initiative: QueryParam[str | None] = None,
        plan_board: QueryParam[str | None] = None,
        team: QueryParam[str | None] = None,
        mine: QueryParam[str | None] = None,
        by: QueryParam[str | None] = None,
        format: QueryParam[str | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        filters = board_filters(request, project, initiative, plan_board, team, mine, by)
        body, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(GetBoard(principal, filters, moment))
        )
        if format == "markdown":
            return PlainTextResponse(board_markdown(body), media_type="text/markdown", headers=at.headers())
        answer = json_answer(body)
        answer.headers.update(at.headers())
        return answer

    @get_mapping("/board/cards")
    @pre_authorize(READ)
    async def list_board_cards(
        self,
        request: Request,
        lane: QueryParam[str],
        state: QueryParam[str],
        project: QueryParam[str | None] = None,
        initiative: QueryParam[str | None] = None,
        plan_board: QueryParam[str | None] = None,
        team: QueryParam[str | None] = None,
        mine: QueryParam[str | None] = None,
        by: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        filters = board_filters(request, project, initiative, plan_board, team, mine, by)
        body, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(
                ListBoardCards(principal, filters, lane, state, limit, cursor, moment=moment)
            ),
        )
        answer = json_answer(body)
        answer.headers.update(at.headers())
        return answer

    @put_mapping("/board/limits")
    @pre_authorize(WORK)
    async def put_board_limits(
        self,
        request: Request,
        body: Valid[Body[BoardLimitsPut]],
        project: QueryParam[str | None] = None,
        plan_board: QueryParam[str | None] = None,
        team: QueryParam[str | None] = None,
        if_match: Header[str | None] = None,
    ) -> Response:
        named = [(BoardScopeKind.PROJECT, project), (BoardScopeKind.PLAN, plan_board), (BoardScopeKind.TEAM, team)]
        given = [(kind, value) for kind, value in named if value is not None]
        if len(given) != 1:
            raise ValidationFailed("Name one board: project, plan_board or team.", errors=[("/query/project", "one")])
        kind, scope = given[0]
        limits = tuple(WipLimit(ItemState(column.state), column.limit, column.lane_limit) for column in body.columns)
        command = PutBoardLimits(current_principal(), kind, scope, limits, based_on(if_match, body.base_version))
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/items/{item_id}:move")
    @pre_authorize(WORK)
    async def move_item(self, request: Request, item_id: PathVar[str], body: Valid[Body[BoardMoveBody]]) -> Response:
        sent = body.model_fields_set
        responsible: AssigneeSpec | Unchanged | None = UNCHANGED
        if "responsible" in sent:
            responsible = holder_spec(body.responsible, "/responsible") if body.responsible is not None else None
        move = BoardMove(
            event=body.event,
            reason=body.reason,
            responsible=responsible,
            assignment_reason=body.assignment_reason,
            after=body.after,
            before=body.before,
            board_kind=body.board.kind if body.board is not None else None,
            board_id=_board_id(body.board.kind, body.board.id) if body.board is not None else None,
            session_id=body_id(body.session, "ses", "/session"),
            base_version=body.base_version,
        )
        return await self._gateway.send(request, MoveItem(current_principal(), item_id, move), Answer)

    @get_mapping("/plans/{plan_id}/distribution")
    @pre_authorize(READ)
    async def preview_distribution(
        self,
        plan_id: PathVar[str],
        by: QueryParam[str | None] = None,
        reassign_not_started: QueryParam[str | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        """A preview of a write, computed from the present: as of a past moment the handler answers 422."""
        principal = current_principal()
        by_keys, reassign = parse_by(by), query_bool(reassign_not_started, "reassign_not_started") or False
        return await self._past_or_now(
            principal,
            as_of,
            lambda moment: PreviewDistribution(principal, plan_id, by_keys, reassign, moment=moment),
        )

    @post_mapping("/plans/{plan_id}/distribution")
    @pre_authorize(WORK)
    async def apply_distribution(
        self, request: Request, plan_id: PathVar[str], body: Valid[Body[DistributionApplyBody]]
    ) -> Response:
        changes = tuple(
            (change.unit, holder_spec(change.responsible, f"/changes/{n}/responsible"))
            for n, change in enumerate(body.changes)
        )
        command = ApplyDistribution(
            current_principal(),
            plan_id,
            tuple(sorted(set(body.basis.by))),
            body.basis.reassign_not_started,
            body.basis.inputs_sha256,
            changes,
            body.reason,
            basis_position=body.basis.position,
        )
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/items/{item_id}:assign")
    @pre_authorize(WORK)
    async def assign_item(
        self,
        request: Request,
        item_id: PathVar[str],
        body: Valid[Body[AssignmentChange]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = AssignItem(current_principal(), item_id, role_change(body), based_on(if_match, body.base_version))
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/items/{item_id}:take")
    @pre_authorize(INBOX)
    async def take_item(self, request: Request, item_id: PathVar[str]) -> Response:
        body = await _optional_body(request, TakeRequestCreate)
        command = TakeItem(current_principal(), item_id, body.for_ == "person", body.note, body.base_version)
        return await self._gateway.send(request, command, Answer)

    @post_mapping("/items/{item_id}/lock:renew")
    @pre_authorize(WORK)
    async def renew_item_lock(self, request: Request, item_id: PathVar[str]) -> Response:
        return await self._gateway.send(request, RenewItemLock(current_principal(), item_id), _versioned)

    @get_mapping("/items/{item_id}/changelog")
    @pre_authorize(READ)
    async def list_item_changelog(
        self,
        item_id: PathVar[str],
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        return await self._past_or_now(
            principal, as_of, lambda moment: ListItemChangelog(principal, item_id, limit, cursor, moment=moment)
        )

    @get_mapping("/items/{item_id}/dependencies")
    @pre_authorize(READ)
    async def list_dependencies(self, item_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal = current_principal()
        return await self._past_or_now(
            principal, as_of, lambda moment: ListDependencies(principal, item_id, moment=moment)
        )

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
        self,
        item_id: PathVar[str],
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        return await self._past_or_now(
            principal, as_of, lambda moment: ListChildren(principal, item_id, limit, cursor, moment=moment)
        )

    # -- comments and watchers -----------------------------------------------------------------------------------

    @get_mapping("/items/{item_id}/comments")
    @pre_authorize(READ)
    async def list_comments(
        self,
        item_id: PathVar[str],
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        return await self._past_or_now(
            principal, as_of, lambda moment: ListComments(principal, item_id, limit, cursor, moment=moment)
        )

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
        self,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        return await self._past_or_now(
            principal, as_of, lambda moment: ListLabels(principal, limit, cursor, moment=moment)
        )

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
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        project_id, initiative_id = query_id(project, "prj", "project"), query_id(initiative, "ini", "initiative")
        return await self._past_or_now(
            principal,
            as_of,
            lambda moment: ListPlans(
                principal,
                limit=limit,
                cursor=cursor,
                project_id=project_id,
                initiative_id=initiative_id,
                kind=kind,
                state=state,
                text=q,
                moment=moment,
            ),
        )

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
    async def get_plan(
        self, plan_id: PathVar[str], version: QueryParam[int | None] = None, as_of: QueryParam[str | None] = None
    ) -> Response:
        principal = current_principal()
        body, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(GetPlan(principal, plan_id, version, moment=moment)),
        )
        return JSONResponse(body, headers={**at.headers(), "ETag": etag(body["version"])})

    @get_mapping("/plans/{plan_id}/revisions")
    @pre_authorize(READ)
    async def list_plan_revisions(
        self,
        plan_id: PathVar[str],
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        return await self._past_or_now(
            principal, as_of, lambda moment: ListPlanRevisions(principal, plan_id, limit, cursor, moment=moment)
        )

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
    async def list_plan_anchors(self, plan_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal = current_principal()
        return await self._past_or_now(
            principal, as_of, lambda moment: ListPlanAnchors(principal, plan_id, moment=moment)
        )

    @post_mapping("/plans/{plan_id}:verify-body")
    @pre_authorize(PLANS)
    async def verify_plan_body(
        self, request: Request, plan_id: PathVar[str], body: Valid[Body[PlanBodyCheck]]
    ) -> Response:
        return await self._gateway.send(request, VerifyPlanBody(current_principal(), plan_id, body.sha256), Answer)


async def _optional_body[B: BaseModel](request: Request, model: type[B]) -> B:
    """A JSON body the contract makes optional: none reads as the model's defaults; a malformed one is 422."""
    raw = await request.body()
    try:
        return model.model_validate_json(raw) if raw.strip() else model()
    except PydanticValidationError as invalid:
        errors = [("/" + "/".join(str(part) for part in error["loc"]), error["msg"]) for error in invalid.errors()]
        raise ValidationFailed("The body does not match the operation.", errors=errors) from None
