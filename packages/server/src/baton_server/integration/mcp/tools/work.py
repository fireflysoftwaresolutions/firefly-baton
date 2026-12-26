"""Work items, plans and search (contracts/mcp.md: ``baton_tasks``, ``baton_task_add``, ``baton_task_start``,
``baton_task_update``, ``baton_plans``, ``baton_plan_get``, ``baton_plan_new``, ``baton_search``).

Each sends the work context's command or query of its REST operation (``listItems``, ``createItem``,
``transitionItem``, ``updateItem``, ``listPlans``, ``getPlan``, ``createPlan``, ``search``), with work items and
plans named by their human ids (``T-…``, ``P-…``) as the API names them. ``baton_tasks`` without filters lists the
caller's Now items. ``baton_task_start`` takes the item's lock linked to the branch (R24.1). Changes of scope carry
their reason (R23.3).

``baton_plan_new`` saves a new draft, version 1, owned by the caller or the agent's person (R26.8, D241), so a person
who works only in a chat saves the plan an empty Plans page asks for. Its text names the plan in its slots and never
repeats the body: the caller just wrote it, and framing it back would spend the model's tokens on its own words.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, member_name, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.projects import project_id
from baton_server.integration.mcp.tools.support import model
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.web.representation import body_id
from baton_server.work.adapters.web.controller import item_update, new_item
from baton_server.work.adapters.web.models import PlanCreate, WorkItemCreate, WorkItemUpdate
from baton_server.work.application.commands import (
    CreateItem,
    CreatePlan,
    GetPlan,
    ListItems,
    ListPlans,
    Search,
    TransitionItem,
    UpdateItem,
)
from baton_server.work.application.services import ItemFilters, TransitionInput

ME = "me"
NOW = "now"
START = "start"


def item_line(item: Mapping[str, Any]) -> str:
    assignee = cast("Mapping[str, Any]", item.get("assignee") or {})
    who = cast("Mapping[str, Any]", assignee.get("member") or {}).get("display_name")
    return (
        f"- {name(item.get('id'))} {name(item.get('title'), 200)} ({name(item.get('type'))}, "
        f"{name(item.get('state'))}, {name(item.get('bucket'))}, {name(item.get('priority'))})"
        + (f", assigned to {name(who)}" if who else "")
    )


def items_text(page: Mapping[str, Any], budget: int) -> str:
    items = cast("list[Mapping[str, Any]]", page.get("items") or [])
    lines = Lines(budget).add(f"{len(items)} work items." if items else "No work items match.")
    lines.extend(item_line(item) for item in items)
    if page.get("next_cursor"):
        lines.add(f"More: call baton_tasks again with cursor {name(page['next_cursor'], 200)}.")
    return lines.text()


def item_text(verb: str, item: Mapping[str, Any]) -> str:
    lines = Lines(1500).add(f"{verb} {item_line(item).removeprefix('- ')}.")
    lock = cast("Mapping[str, Any] | None", item.get("lock"))
    if lock:
        lines.add(f"Locked for you on branch {name(lock.get('linked_branch') or '-', 200)}.")
    return lines.text()


def plans_text(page: Mapping[str, Any], budget: int) -> str:
    plans = cast("list[Mapping[str, Any]]", page.get("items") or [])
    lines = Lines(budget).add(f"{len(plans)} plans." if plans else "No plans match.")
    for plan in plans:
        lines.add(
            f"- {name(plan.get('id'))} {name(plan.get('title'), 200)} ({name(plan.get('kind'))}, "
            f"{name(plan.get('state'))}, version {name(plan.get('version'))})"
        )
    if page.get("next_cursor"):
        lines.add(f"More: call baton_plans again with cursor {name(page['next_cursor'], 200)}.")
    return lines.text()


def plan_text(plan: Mapping[str, Any], budget: int) -> str:
    lines = Lines(budget).add(
        f"Plan {name(plan.get('id'))} {name(plan.get('title'), 200)} ({name(plan.get('kind'))}, "
        f"{name(plan.get('state'))}, version {name(plan.get('version'))})."
    )
    if plan.get("body"):
        lines.add(quoted(plan["body"], max(100, budget - 400)))
    return lines.text()


def saved_plan_text(plan: Mapping[str, Any]) -> str:
    """A new plan in its slots: id, title, kind, state, version, owner and how many requirement anchors baton read."""
    owner = plan.get("owner")
    anchors = len(cast("list[Any]", plan.get("anchors") or []))
    where = f" in project {name(plan['project'])}" if plan.get("project") else ""
    return (
        Lines(1000)
        .add(
            f"Saved plan {name(plan.get('id'))} {name(plan.get('title'), 200)} ({name(plan.get('kind'))}, "
            f"{name(plan.get('state'))}, version {name(plan.get('version'))}), "
            + (f"owned by {member_name(owner)}" if owner else "no owner")
            + f"{where}; {anchors} requirement anchors. Approving and revising it stay in the console and the CLI."
        )
        .text()
    )


def search_text(page: Mapping[str, Any], budget: int) -> str:
    hits = cast("list[Mapping[str, Any]]", page.get("items") or [])
    lines = Lines(budget).add(f"{len(hits)} matches." if hits else "Nothing matches.")
    for hit in hits:
        lines.add(f"- {name(hit.get('kind'))} {name(hit.get('ref'))}: {name(hit.get('title'), 200)}")
        if hit.get("snippet"):
            lines.add(f"  {quoted(hit['snippet'], 200)}")
    if page.get("next_cursor"):
        lines.add(f"More: call baton_search again with cursor {name(page['next_cursor'], 200)}.")
    return lines.text()


@component
class WorkTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {
            "baton_tasks": self.tasks,
            "baton_task_add": self.add,
            "baton_task_start": self.start,
            "baton_task_update": self.update,
            "baton_plans": self.plans,
            "baton_plan_get": self.plan,
            "baton_plan_new": self.plan_new,
            "baton_search": self.search,
        }

    async def tasks(self, call: ToolCall) -> ToolAnswer:
        filters = ("project", "state", "bucket", "assignee", "label", "q")
        mine = not any(call.get(key) is not None for key in filters)
        query = ListItems(
            call.principal,
            ItemFilters(
                project_id=await project_id(self._kit, call),
                state=call.text("state"),
                bucket=NOW if mine else call.text("bucket"),
                assignee=ME if mine else call.text("assignee"),
                label=call.text("label"),
                text=call.text("q"),
            ),
            limit=call.get("limit"),
            cursor=call.text("cursor"),
        )
        page = await self._kit.ask(query)
        return ToolAnswer(page, items_text(page, call.spec.text_budget), position_meta())

    async def add(self, call: ToolCall) -> ToolAnswer:
        body = model(WorkItemCreate, {key: value for key, value in call.arguments.items() if key != "idempotency_key"})
        created = await self._kit.send(call, CreateItem(call.principal, new_item(body)))
        return ToolAnswer(created, item_text("Added", created), position_meta())

    async def start(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call, branch=call.text("branch"))
        transition = TransitionInput(
            event=START, branch=call.text("branch"), session_id=session, base_version=call.get("base_version")
        )
        started = await self._kit.send(call, TransitionItem(call.principal, str(call.get("item")), transition))
        return ToolAnswer(started, item_text("Started", started), position_meta())

    async def update(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        ref = str(call.get("item"))
        event, changes = call.text("event"), call.mapping("changes")
        if event is None and not changes:
            raise ValidationFailed("Name an event, changes, or both.", errors=[("/event", "event or changes")])
        result: dict[str, Any] = {}
        if changes:
            update = item_update(model(WorkItemUpdate, changes, "/changes"))
            result = await self._kit.send(
                call, UpdateItem(call.principal, ref, update, call.get("base_version"), call.text("reason"))
            )
        if event is not None:
            transition = TransitionInput(
                event=event,
                reason=call.text("reason"),
                session_id=session,
                evidence=list(call.ids("evidence", "res")),
                base_version=result.get("version") if result else call.get("base_version"),
            )
            result = await self._kit.send(call, TransitionItem(call.principal, ref, transition))
        return ToolAnswer(result, item_text("Updated", result), position_meta())

    async def plans(self, call: ToolCall) -> ToolAnswer:
        query = ListPlans(
            call.principal,
            limit=None,
            cursor=call.text("cursor"),
            project_id=await project_id(self._kit, call),
            kind=call.text("kind"),
            text=call.text("q"),
        )
        page = await self._kit.ask(query)
        return ToolAnswer(page, plans_text(page, call.spec.text_budget), position_meta())

    async def plan(self, call: ToolCall) -> ToolAnswer:
        plan = await self._kit.ask(GetPlan(call.principal, str(call.get("plan")), call.get("version")))
        return ToolAnswer(plan, plan_text(plan, call.spec.text_budget), position_meta())

    async def plan_new(self, call: ToolCall) -> ToolAnswer:
        body = model(PlanCreate, {key: value for key, value in call.arguments.items() if key != "idempotency_key"})
        command = CreatePlan(
            call.principal,
            body.kind,
            body.title,
            body.body,
            project_id=body_id(body.project, "prj", "/project"),
            initiative_id=body_id(body.initiative, "ini", "/initiative"),
            path_hint=body.path_hint,
            reason=body.reason,
        )
        plan = await self._kit.send(call, command)
        return ToolAnswer(plan, saved_plan_text(plan), position_meta())

    async def search(self, call: ToolCall) -> ToolAnswer:
        kinds = call.text("kinds")
        query = Search(
            call.principal,
            str(call.get("q")),
            kinds=tuple(kind.strip() for kind in kinds.split(",") if kind.strip()) if kinds else None,
            project_id=await project_id(self._kit, call),
            limit=None,
            cursor=call.text("cursor"),
        )
        page = await self._kit.ask(query)
        return ToolAnswer(page, search_text(page, call.spec.text_budget), position_meta())
