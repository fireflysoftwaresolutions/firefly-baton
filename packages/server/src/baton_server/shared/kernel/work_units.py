"""The contract's ``WorkUnit`` (R26.10, R54.2, R57.15): one item or step with its roles, as every answer that lists
work gives it: My work, a plan's work, a distribution, a take's answer and a project's overview.

Every producer builds its units here, so each sends every member, a step's run's item, its run's goal and the step it
waits for included (D580), and each title whole, sanitized for one line (D581): an item's title and a step's name
keep their 200 characters, and the console ellipsizes a long one while MCP text cuts it in its own slot. A producer
renders the role holders with its own references (``UnitRoles``) and reads a step's run's item as the reader may see
it (``RunItem``); the builder adds no read.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from baton_protocol.ids import encode
from baton_server.shared.kernel.text import sanitize_inline, sanitize_slot

TITLE_LIMIT: Final = 200
"""An item's title and a step's name are 1 to 200 characters where they are written, and come whole."""

type Body = dict[str, Any]


@dataclass(frozen=True, slots=True)
class UnitRoles:
    """A unit's role holders as their contract bodies: ``AssigneeRef`` for the responsible, the consulted and the
    informed (the person first on an agent, R46.5), ``MemberRef`` for the accountable."""

    responsible: Mapping[str, Any] | None
    accountable: Mapping[str, Any] | None
    consulted: Sequence[Mapping[str, Any]]
    informed: Sequence[Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class RunItem:
    """The item a step's run serves, as the step's row names it, when the reader may see it (R57.15, D473): its id,
    title and due date, and whether that date is past in its project's time zone."""

    human_id: str
    title: str
    due_date: dt.date | None
    overdue: bool


def unit_title(value: str) -> str:
    """A title or a name of a unit, whole up to ``TITLE_LIMIT``, on one line with baton's mark escaped."""
    return sanitize_slot(value, TITLE_LIMIT)


def _roles(roles: UnitRoles) -> Body:
    return {
        "responsible": dict(roles.responsible) if roles.responsible is not None else None,
        "accountable": dict(roles.accountable) if roles.accountable is not None else None,
        "consulted": [dict(holder) for holder in roles.consulted],
        "informed": [dict(holder) for holder in roles.informed],
    }


def item_work_unit(
    *,
    human_id: str,
    title: str,
    project_id: uuid.UUID | None,
    plan: str | None,
    state: str,
    roles: UnitRoles,
    due_date: dt.date | None,
    overdue: bool,
    milestone: Mapping[str, Any] | None,
    capability: str | None,
    estimate_minutes: int | None,
    take_requests_open: int,
    version: int,
    item_type: tuple[str, str] | None = None,
) -> Body:
    """An item as a ``WorkUnit``: the step members null, and its type (key and display name) when the producer
    names it, as My work does."""
    typed: Body = {}
    if item_type is not None:
        key, name = item_type
        typed = {"item_type": {"key": key, "name": sanitize_inline(name)}}
    return {
        "unit": f"item:{human_id}",
        "kind": "item",
        "id": human_id,
        "number": None,
        "title": unit_title(title),
        "run": None,
        **typed,
        "item": None,
        "run_goal": None,
        "waits_for": None,
        "project": encode("prj", project_id) if project_id is not None else None,
        "plan": plan,
        "state": state,
        **_roles(roles),
        "due_date": due_date.isoformat() if due_date is not None else None,
        "overdue": overdue,
        "milestone": dict(milestone) if milestone is not None else None,
        "capability": capability,
        "estimate_minutes": estimate_minutes,
        "take_requests_open": take_requests_open,
        "version": version,
    }


def step_work_unit(
    *,
    step_id: uuid.UUID,
    number: int,
    name: str,
    run_id: uuid.UUID,
    project_id: uuid.UUID | None,
    plan: str | None,
    state: str,
    roles: UnitRoles,
    capability: str | None,
    estimate_minutes: int | None,
    take_requests_open: int,
    version: int,
    item: RunItem | None,
    run_goal: Mapping[str, Any] | None,
    waits_for: tuple[int, str] | None,
) -> Body:
    """A run step as a ``WorkUnit``: its name and state, its roles, its kind of work as its capability, its run's item
    with that item's due date (null when the run has none or the reader may not see it), its run's goal as authored
    text, and the first open step it waits for while pending (D516)."""
    step = encode("stp", step_id)
    return {
        "unit": f"step:{step}",
        "kind": "step",
        "id": step,
        "number": number,
        "title": unit_title(name),
        "run": encode("run", run_id),
        "item_type": None,
        "item": {"id": item.human_id, "title": unit_title(item.title)} if item is not None else None,
        "run_goal": dict(run_goal) if run_goal is not None else None,
        "waits_for": {"number": waits_for[0], "name": unit_title(waits_for[1])} if waits_for is not None else None,
        "project": encode("prj", project_id) if project_id is not None else None,
        "plan": plan,
        "state": state,
        **_roles(roles),
        "due_date": item.due_date.isoformat() if item is not None and item.due_date is not None else None,
        "overdue": item.overdue if item is not None else False,
        "milestone": None,
        "capability": capability,
        "estimate_minutes": estimate_minutes,
        "take_requests_open": take_requests_open,
        "version": version,
    }
