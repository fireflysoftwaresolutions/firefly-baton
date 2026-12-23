"""What each kind of import record becomes, through ``ImportTargets``: one applier per record kind.

An applier reads the record's payload as the importer wrote it (``baton_import.parsers``), resolves what it
refers to (the project of a note, the scope of an item, the member an identity maps to) and calls the target.
A record whose references cannot be resolved is refused with a problem the report shows, and nothing is written
for it.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from baton_server.integration.devkit.ports import (
    Applied,
    History,
    Identity,
    ImportJournal,
    ImportTargets,
    LessonReach,
    Scope,
    Target,
)
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.web.representation import rfc3339_moment


class RefusedError(Exception):
    """The record cannot be applied; ``message`` goes to the report's problems."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def parse_time(value: Any) -> dt.datetime | None:
    """An RFC 3339 time with its offset the importer wrote (``2026-11-07T19:53:01Z``), read by ``rfc3339_moment`` as
    every client's time is; None for anything else, a time without an offset included."""
    return rfc3339_moment(value) if isinstance(value, str) else None


@dataclass
class Batch:
    """What the appliers of one batch share: who imports, the identities it resolved, and the projects and
    initiatives resolved or created so far."""

    principal: Principal
    import_id: uuid.UUID
    targets: ImportTargets
    journal: ImportJournal
    identities: Mapping[str, Identity]
    projects: dict[str, uuid.UUID] = field(default_factory=dict[str, uuid.UUID])
    initiatives: dict[str, uuid.UUID] = field(default_factory=dict[str, uuid.UUID])

    def member(self, identity: Any) -> uuid.UUID | None:
        found = self.identities.get(identity) if isinstance(identity, str) else None
        return found.member_id if found is not None else None

    def history(self, changelog: Sequence[Mapping[str, Any]]) -> tuple[History, ...]:
        lines: list[History] = []
        for entry in changelog:
            at = parse_time(entry.get("at"))
            if at is None:
                continue
            version = entry.get("version")
            lines.append(
                History(
                    version if isinstance(version, int) else None,
                    at,
                    self.member(entry.get("actor")),
                    str(entry.get("change") or ""),
                    entry.get("why") if isinstance(entry.get("why"), str) else None,
                )
            )
        return tuple(lines)

    def target(self, record: Mapping[str, Any], original_time: Any = None, original_identity: Any = None) -> Target:
        history = self.history(record.get("changelog") or [])
        first = history[0] if history else None
        return Target(
            principal=self.principal,
            import_id=self.import_id,
            source_id=str(record["source_id"]),
            source_version=int(record["source_version"]),
            original_time=parse_time(original_time) or (first.original_time if first else None),
            original_member=self.member(original_identity) or (first.original_member if first else None),
            history=history,
        )

    async def project_id(self, key: Any) -> uuid.UUID:
        if not isinstance(key, str):
            raise RefusedError("the record names no project")
        if key not in self.projects:
            self.projects.update(await self.targets.resolve_projects(self.principal, [key]))
        if key not in self.projects:
            raise RefusedError(f"its project “{key}” was not imported")
        return self.projects[key]

    async def initiative_id(self, slug: Any) -> uuid.UUID:
        if not isinstance(slug, str):
            raise RefusedError("the record names no initiative")
        if slug not in self.initiatives:
            self.initiatives.update(await self.targets.resolve_initiatives(self.principal, [slug]))
        if slug not in self.initiatives:
            raise RefusedError(f"its initiative “{slug}” was not imported")
        return self.initiatives[slug]

    async def scope(self, value: Any, *, allow_global: bool = False) -> Scope:
        if isinstance(value, Mapping):
            if "project" in value:
                return Scope(project_id=await self.project_id(value["project"]))
            if "initiative" in value:
                return Scope(initiative_id=await self.initiative_id(value["initiative"]))
            if "global" in value and allow_global:
                return Scope()
        raise RefusedError("its scope is neither a project nor an initiative")


def _payload(record: Mapping[str, Any]) -> Mapping[str, Any]:
    return record["payload"]


async def _project(batch: Batch, record: Mapping[str, Any]) -> Applied:
    payload = _payload(record)
    applied = await batch.targets.project(batch.target(record), payload)
    batch.projects[str(payload["key"])] = applied.target_id
    return applied


async def _note(batch: Batch, record: Mapping[str, Any]) -> Applied:
    payload = _payload(record)
    return await batch.targets.note(batch.target(record), await batch.project_id(payload.get("project")), payload)


async def _initiative(batch: Batch, record: Mapping[str, Any]) -> Applied:
    payload = _payload(record)
    keys = [key for key in payload.get("projects") or [] if isinstance(key, str)]
    resolved = {**await batch.targets.resolve_projects(batch.principal, keys), **batch.projects}
    project_ids = [resolved[key] for key in keys if key in resolved]
    applied = await batch.targets.initiative(batch.target(record), payload, project_ids)
    batch.initiatives[str(payload["slug"])] = applied.target_id
    return applied


async def _item(batch: Batch, record: Mapping[str, Any]) -> Applied:
    payload = _payload(record)
    scope = await batch.scope(payload.get("scope"))
    target = batch.target(record, payload.get("created"), payload.get("created_by"))
    return await batch.targets.item(target, scope, payload, batch.member(payload.get("assignee")))


# devkit's approval entry: ``v3 · <time> · <actor> · approved`` (``approved (2 files changed, …)`` with its diff stat).
_APPROVAL = re.compile(r"^approved\b")


def approver_of(history: Sequence[History], version: int) -> uuid.UUID | None:
    """The member of the changelog entry that approved the plan at or before ``version``: the latest one, since a
    revision that leaves the text alone keeps the approval; None when no entry records an approval or names who
    gave it."""
    approvals = [h for h in history if h.version is not None and h.version <= version and _APPROVAL.match(h.change)]
    return max(approvals, key=lambda h: h.version or 0).original_member if approvals else None


async def _plan(batch: Batch, record: Mapping[str, Any]) -> Applied:
    """An approved plan keeps the approval of the member devkit's changelog names for it; one devkit names nobody
    for is imported as a draft, and the report says so (D393)."""
    payload = _payload(record)
    scope = await batch.scope(payload.get("scope"))
    target = batch.target(record, payload.get("created"), payload.get("created_by"))
    approved = payload.get("status") == "approved"
    approver = approver_of(target.history, int(payload.get("version") or 1)) if approved else None
    if not approved or approver is not None:
        return await batch.targets.plan(target, scope, payload, approver)
    applied = await batch.targets.plan(target, scope, {**payload, "status": "draft"}, None)
    note = f"imported as a draft: devkit names nobody who approved version {payload.get('version') or 1}"
    return dataclasses.replace(applied, notes=(*applied.notes, note))


async def _lesson(batch: Batch, record: Mapping[str, Any]) -> Applied:
    """A lesson, with whom it reaches for the report (R32.13): a waiting one reaches its author's agents, or no one
    when its author is a placeholder; one devkit archived or retired reaches no one (D444)."""
    payload = _payload(record)
    scope = await batch.scope(payload.get("scope"), allow_global=True)
    identity = payload.get("author_identity")
    found = batch.identities.get(identity) if isinstance(identity, str) else None
    target = batch.target(record, None, identity)
    applied = await batch.targets.lesson(target, scope, payload, found.member_id if found else None)
    archived = bool(payload.get("archived")) or payload.get("status") == "retired"
    reach = LessonReach(scope, placeholder=found is None or found.placeholder, archived=archived)
    return dataclasses.replace(applied, reach=reach)


async def _policy(batch: Batch, record: Mapping[str, Any]) -> Applied:
    payload = _payload(record)
    scope = await batch.scope(payload.get("scope"))
    return await batch.targets.delivery_policy(batch.target(record, payload.get("updated")), scope, payload)


async def _session_line(batch: Batch, record: Mapping[str, Any]) -> Applied:
    payload = _payload(record)
    scope = await batch.scope(payload.get("scope"))
    target = batch.target(record, payload.get("original_time"), payload.get("identity"))
    return await batch.targets.session_line(target, scope, payload)


async def _operation(batch: Batch, record: Mapping[str, Any]) -> Applied:
    payload = _payload(record)
    return await batch.targets.operation(batch.target(record, payload.get("original_time")), payload)


# A work item's or a plan's human id (work.domain.ids): what an audit record's target names when it is one.
_WORK_TARGET = re.compile(r"^(?!L-)[A-Z]{1,3}-[0-9a-z]{11,13}$")


def audit_target(value: Any) -> str | None:
    """The item or plan an audit record targets, by its human id; None for anything else (a lesson, a path, free
    text), which never reaches the entry."""
    return value if isinstance(value, str) and _WORK_TARGET.match(value) else None


def machine_of(record: Mapping[str, Any]) -> str:
    """The ``user@machine`` of an audit record's chain (``<user>@<machine>/<YYYY-MM>``), which the service checked is
    the chain of the record's file."""
    return str(_payload(record)["chain"]).split("/", 1)[0]


def actor_of(record: Mapping[str, Any]) -> str | None:
    """The ``user@host`` an audit record names as its own actor, or None. It is the record's text, which whoever
    wrote the file chose: it never decides whose audit trail the record is."""
    identity = _payload(record).get("identity")
    return identity if isinstance(identity, str) and identity else None


def audit_entry(batch: Batch, record: Mapping[str, Any]) -> dict[str, Any]:
    """An ``imported.audit_record`` payload: the record's ids, hashes, action and time, the item or plan it targets,
    whether baton checked its hash and its link (``_verified``, from ``chain.verify``; a record without it counts as
    checked by nobody), and the member its chain's machine maps to: the member whose chain baton checked it against,
    never the actor the record names. None of the record's text is kept."""
    payload = _payload(record)
    original: Mapping[str, Any] = payload["record"]
    member = batch.member(machine_of(record))
    verified = record.get("_verified")
    return {
        "original_id": str(original.get("id") or ""),
        "original_hash": str(original.get("hash") or ""),
        "original_prev": str(original.get("prev") or ""),
        "action": str(original.get("action") or "")[:100],
        "target": audit_target(original.get("target")),
        "original_time": original.get("time") if isinstance(original.get("time"), str) else None,
        "original_member": str(member) if member is not None else None,
        "hash_checked": bool(getattr(verified, "hash_checked", False)),
        "link_checked": bool(getattr(verified, "link_checked", False)),
    }


APPLIERS: Mapping[str, Callable[[Batch, Mapping[str, Any]], Awaitable[Applied]]] = {
    "project": _project,
    "note": _note,
    "initiative": _initiative,
    "item": _item,
    "plan": _plan,
    "session_line": _session_line,
    "lesson": _lesson,
    "delivery_policy": _policy,
    "operation": _operation,
}


def identities_of(record: Mapping[str, Any]) -> set[str]:
    """Every ``user@machine`` identity a record names: its changelog's actors and its payload's people. An audit
    record's own actor is not one: the record is its chain's machine's, which the service resolves (``machine_of``),
    so an actor no map names never becomes a placeholder."""
    payload = record.get("payload") or {}
    found = {str(entry.get("actor")) for entry in record.get("changelog") or [] if entry.get("actor")}
    people = ("created_by", "updated_by", "assignee", "author_identity")
    for key in people if record.get("kind") == "audit_record" else (*people, "identity"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            found.add(value)
    lock = payload.get("lock")
    if isinstance(lock, Mapping) and isinstance(lock.get("claimed_by"), str) and lock.get("claimed_by"):
        found.add(str(lock["claimed_by"]))
    return {identity for identity in found if _is_identity(identity)}


def _is_identity(value: str) -> bool:
    user, at, machine = value.partition("@")
    return bool(user and at and machine) and " " not in value and len(value) <= 255
