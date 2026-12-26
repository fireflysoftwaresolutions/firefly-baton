"""The work board (contracts/mcp.md: ``baton_work_board``, ``baton_board_move``, ``baton_task_renew``), on the work
context's ``getBoard``, ``moveItem`` and ``renewItemLock``.

``baton_work_board`` is the work board of ADR 0045, not the live board of sessions (``baton_board``): its scope is a
project, a plan, a team or the caller's own work (``mine``, the default when no scope is named), with at most
``per_cell`` cards in each cell (5 unless asked, so the answer stays within its budget; the console pages the rest).
``baton_board_move`` moves a card as the agent: its own work, its person's, their agents', their team's or nobody's;
another person's card answers the rule's 403 ``person-required`` (R57.7, R46.7). ``baton_task_renew`` renews the
caller's lock of an item (R24.2).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, assignee_name, member_name, name, until
from baton_server.integration.mcp.tools.assignments import warning_lines
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.support import model
from baton_server.shared.kernel.assignment import UNCHANGED
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.web.representation import body_id
from baton_server.work.adapters.web.controller import holder_spec
from baton_server.work.adapters.web.models import AssigneeWrite
from baton_server.work.application.board import BoardFilters, BoardMove
from baton_server.work.application.commands import GetBoard, MoveItem, RenewItemLock

PER_CELL = 5
HOLDER_PREFIXES = ("mbr", "agt", "team")


def card_line(card: Mapping[str, Any]) -> str:
    blocked = cast("list[Any]", card.get("blocked_by") or [])
    steps = cast("Mapping[str, Any] | None", card.get("steps"))
    return (
        f"- {name(card.get('id'))} {name(card.get('title'), 120)} ({name(card.get('type'))}, "
        f"{name(card.get('priority'))}"
        + (f", due {name(card.get('due_date'), 20)}" if card.get("due_date") else "")
        + (", overdue" if card.get("overdue") else "")
        + (f", blocked by {name(', '.join(str(ref) for ref in blocked), 120)}" if blocked else "")
        + (f", steps {steps.get('done')} of {steps.get('counted')}" if steps else "")
        + (", you asked to take it" if card.get("take_requested") else "")
        + ")"
    )


def column_label(column: Mapping[str, Any]) -> str:
    count = column.get("count", 0)
    if column.get("over_limit"):
        return f"{name(column.get('label'))} {count} of {column.get('limit')}, over its limit"
    return f"{name(column.get('label'))} {count}"


def board_text(board: Mapping[str, Any], budget: int) -> str:
    scope = cast("Mapping[str, Any]", board.get("scope") or {})
    columns = cast("list[Mapping[str, Any]]", board.get("columns") or [])
    lanes = cast("list[Mapping[str, Any]]", board.get("lanes") or [])
    labels = {str(column.get("state")): name(column.get("label")) for column in columns}
    lines = Lines(budget).add(
        f"Work board of {name(scope.get('label'), 120)} ({name(scope.get('kind'))}"
        + (f", lanes by {name(board.get('by'))}" if board.get("by") not in (None, "none") else "")
        + "): "
        + ("; ".join(column_label(column) for column in columns) or "no columns")
        + "."
    )
    if board.get("read_only"):
        lines.add(f"Read only ({name(board.get('read_only_reason') or 'viewer')}): cards do not move here.")
    for lane in lanes:
        cells = [cell for cell in cast("list[Mapping[str, Any]]", lane.get("cells") or []) if cell.get("count")]
        if not cells:
            continue
        load = cast("Mapping[str, Any] | None", lane.get("load"))
        lines.add(
            f"{name(lane.get('label'), 120)}"
            + (f" (load {load.get('open')} of {load.get('capacity')})" if load else "")
            + ":"
        )
        for cell in cells:
            cards = cast("list[Mapping[str, Any]]", cell.get("cards") or [])
            shown = f"{labels.get(str(cell.get('state')), name(cell.get('state')))} {cell.get('count')}"
            lines.add(f" {shown}" + (f", {len(cards)} shown" if len(cards) < int(cell.get("count") or 0) else "") + ":")
            lines.extend(card_line(card) for card in cards)
    if not any(lane.get("cells") for lane in lanes) or all(
        not cell.get("count") for lane in lanes for cell in cast("list[Mapping[str, Any]]", lane.get("cells") or [])
    ):
        lines.add("No cards on this board.")
    return lines.text()


def move_text(moved: Mapping[str, Any]) -> str:
    item = cast("Mapping[str, Any]", moved.get("item") or {})
    card = cast("Mapping[str, Any]", moved.get("card") or {})
    lines = Lines(2000).add(
        f"Moved {name(item.get('id'))} {name(item.get('title'), 160)}: {name(card.get('state') or item.get('state'))}, "
        f"responsible {assignee_name(card.get('responsible'))}."
    )
    request = cast("Mapping[str, Any] | None", moved.get("take_request"))
    if request:
        lines.add(f"It opened take request {name(request.get('id'))} instead of assigning it; its decider answers it.")
    return lines.extend(warning_lines(moved)).text()


def renewed_text(item: Mapping[str, Any]) -> str:
    lock = cast("Mapping[str, Any]", item.get("lock") or {})
    return (
        Lines(2000)
        .add(
            f"Renewed your lock of {name(item.get('id'))} {name(item.get('title'), 160)}, held by "
            f"{member_name(lock.get('holder'))} {until(lock.get('lease_end'))}."
        )
        .text()
    )


def responsible_filter(value: str | None) -> tuple[str | None, tuple[str, Any] | None]:
    """The ``responsible`` filter: ``me``, ``unassigned``, or a person's, an agent's or a team's id."""
    if value is None or value in ("me", "unassigned"):
        return value, None
    prefix = value.split("_", 1)[0]
    if prefix not in HOLDER_PREFIXES:
        raise ValidationFailed(
            "responsible is me, unassigned or a mbr_, agt_ or team_ id.", errors=[("/responsible", "holder")]
        )
    found = body_id(value, prefix, "/responsible")
    return None, (prefix, found)


@component
class WorkBoardTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {
            "baton_work_board": self.board,
            "baton_board_move": self.move,
            "baton_task_renew": self.renew,
        }

    async def board(self, call: ToolCall) -> ToolAnswer:
        project = call.id("project", "prj")
        team = call.id("team", "team")
        plan = call.text("plan")
        mine = call.get("mine") is True or (project is None and team is None and plan is None)
        responsible, responsible_id = responsible_filter(call.text("responsible"))
        overdue, blocked = call.get("overdue"), call.get("blocked")
        filters = BoardFilters(
            project_id=project,
            plan_board=plan,
            team_id=team,
            mine=mine,
            by=call.text("by") or "none",
            milestone_id=call.id("milestone", "mst"),
            type=call.text("type"),
            responsible=responsible,
            responsible_id=responsible_id,
            overdue=overdue if isinstance(overdue, bool) else None,
            blocked=blocked if isinstance(blocked, bool) else None,
            per_cell=int(call.get("per_cell") or PER_CELL),
        )
        board = await self._kit.ask(GetBoard(call.principal, filters))
        return ToolAnswer(board, board_text(board, call.spec.text_budget), position_meta())

    async def move(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.optional_session(call)
        responsible: Any = UNCHANGED
        if "responsible" in call.arguments:
            given = call.get("responsible")
            responsible = (
                holder_spec(model(AssigneeWrite, cast("Mapping[str, Any]", given), "/responsible"), "/responsible")
                if given is not None
                else None
            )
        move = BoardMove(
            event=call.text("event"),
            reason=call.text("reason"),
            responsible=responsible,
            assignment_reason=call.text("assignment_reason"),
            after=call.text("after"),
            before=call.text("before"),
            session_id=session,
            base_version=call.get("base_version"),
        )
        moved = await self._kit.send(call, MoveItem(call.principal, str(call.get("item")), move))
        return ToolAnswer(moved, move_text(moved), position_meta())

    async def renew(self, call: ToolCall) -> ToolAnswer:
        await self._kit.optional_session(call)
        item = await self._kit.send(call, RenewItemLock(call.principal, str(call.get("item"))))
        return ToolAnswer(item, renewed_text(item), position_meta())
