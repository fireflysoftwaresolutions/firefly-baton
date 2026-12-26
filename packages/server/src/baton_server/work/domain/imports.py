"""What a devkit work item's history becomes when it is imported (ADR 0015, R32.4, R32.5).

devkit writes each change of an item as ``v<version> · <time> · <actor> · <op>[: details] — why: <reason>``. An
imported item keeps its human id and devkit's version; each changelog entry newer than what baton holds becomes the
native entry of its op: a state change (``claim``, ``done``, ``cancel``, a lock that expired, …) an
``item.transitioned``, any other change an ``item.changed`` naming the fields an ``edit`` names. Payloads carry ids,
states and versions only, plus ``original_time`` and ``original_member`` (a member or an import placeholder, never
an identity text); devkit's reason is the entry's free text. devkit links become typed item links.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from baton_protocol.canonical import format_time
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.work.domain.items import ItemLink, ItemState, LinkKind

# devkit's op → baton's event and the state it leads to.
OPS: Final[dict[str, tuple[str, ItemState]]] = {
    "claim": ("start", ItemState.IN_PROGRESS),
    "start": ("start", ItemState.IN_PROGRESS),
    "release": ("release", ItemState.READY),
    "block": ("block", ItemState.BLOCKED),
    "unblock": ("unblock", ItemState.READY),
    "submit": ("submit", ItemState.IN_REVIEW),
    "review": ("submit", ItemState.IN_REVIEW),
    "done": ("done", ItemState.DONE),
    "close": ("done", ItemState.DONE),
    "cancel": ("cancel", ItemState.CANCELED),
    "reopen": ("reopen", ItemState.READY),
    "refine": ("refine", ItemState.READY),
    "defer": ("defer", ItemState.BACKLOG),
    "lock": ("lock_expired", ItemState.READY),
    "delegate": ("delegate", ItemState.READY),
}
_FIELD: Final = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_PULL: Final = re.compile(r"/(pull|pulls|merge_requests)/\d+")
_PLAN: Final = re.compile(r"^P-[0-9a-z]{5,13}$")
_REQUIREMENT: Final = re.compile(r"^(R|NFR|AC|UC)\d+(\.\d+)*$")
_ITEM: Final = re.compile(r"^[A-Z]{1,3}-[0-9a-z]{5,13}$")


@dataclass(frozen=True, slots=True)
class ImportedChange:
    """One devkit changelog entry, its actor mapped to a member or placeholder id."""

    version: int | None
    original_time: dt.datetime
    original_member: uuid.UUID | None
    change: str
    why: str | None


def op_of(change: str) -> str:
    """The op of a devkit change text: ``edit: title`` → ``edit``, ``lock of … expired`` → ``lock``."""
    head = change.strip().split(":", 1)[0].split(" ", 1)[0]
    return head.lower()


def edited_fields(change: str) -> list[str]:
    """The fields an ``edit: title, priority`` names, as snake_case wire names."""
    _, _, rest = change.partition(":")
    names = (part.strip().lower().replace(" ", "_") for part in rest.split(","))
    return sorted({name for name in names if _FIELD.match(name)})


def link_of(text: str, pointer: str) -> ItemLink:
    """A devkit link as an item link: a pull request or merge request URL, another URL, a plan, a requirement
    anchor, an item, or else a branch."""
    value = text.strip()
    if value.startswith(("https://", "http://")):
        kind = LinkKind.PULL_REQUEST if _PULL.search(value) else LinkKind.URL
    elif _PLAN.match(value):
        kind = LinkKind.PLAN
    elif _REQUIREMENT.match(value):
        kind = LinkKind.REQUIREMENT
    elif _ITEM.match(value):
        kind = LinkKind.ITEM
    else:
        kind = LinkKind.BRANCH
    return ItemLink.of(kind.value, value, pointer)


def original(at: dt.datetime | None, member: uuid.UUID | None) -> dict[str, Any]:
    return {
        "original_time": format_time(at) if at is not None else None,
        "original_member": str(member) if member is not None else None,
    }


def history_events(
    item_id: uuid.UUID,
    state: ItemState,
    changes: Sequence[ImportedChange],
    *,
    after_version: int,
    author_texts: Sequence[TextField | None],
) -> list[DomainEvent]:
    """The native entries of the changes newer than ``after_version``, oldest first, starting from ``state``.

    ``author_texts`` holds each change's reason, stored as a text (``None`` without one)."""
    events: list[DomainEvent] = []
    current = state
    for change, reason in zip(changes, author_texts, strict=True):
        if change.version is None or change.version <= after_version or op_of(change.change) == "create":
            continue
        payload: dict[str, Any] = {"version": change.version}
        found = OPS.get(op_of(change.change))
        if found is not None:
            event, target = found
            payload |= {"event": event, "from": current.value, "to": target.value}
            current = target
            entry_type = "item.transitioned"
        else:
            payload["changed"] = edited_fields(change.change) if op_of(change.change) == "edit" else []
            entry_type = "item.changed"
        payload |= original(change.original_time, change.original_member)
        texts = (reason,) if reason is not None else ()
        events.append(DomainEvent(entry_type, "item", item_id, payload, texts))
    return events
