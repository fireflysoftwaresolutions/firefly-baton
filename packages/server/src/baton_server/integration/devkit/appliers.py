"""What each kind of import record becomes, through ``ImportTargets``: one applier per record kind.

An applier reads the record's payload as the importer wrote it (``baton_import.parsers``), resolves what it
refers to (the project of a note, the scope of an item, the member an identity maps to) and calls the target.
A record whose references cannot be resolved is refused with a problem the report shows, and nothing is written
for it.
"""

from __future__ import annotations

import datetime as dt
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
    Scope,
    Target,
)
from baton_server.shared.kernel.principal import Principal


class RefusedError(Exception):
    """The record cannot be applied; ``message`` goes to the report's problems."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def parse_time(value: Any) -> dt.datetime | None:
    """An RFC 3339 time the importer wrote (``2026-11-07T19:53:01Z``), or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=dt.UTC)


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


async def _plan(batch: Batch, record: Mapping[str, Any]) -> Applied:
    payload = _payload(record)
    scope = await batch.scope(payload.get("scope"))
    target = batch.target(record, payload.get("created"), payload.get("created_by"))
    return await batch.targets.plan(target, scope, payload)


async def _lesson(batch: Batch, record: Mapping[str, Any]) -> Applied:
    payload = _payload(record)
    scope = await batch.scope(payload.get("scope"), allow_global=True)
    author = batch.member(payload.get("author_identity"))
    target = batch.target(record, None, payload.get("author_identity"))
    return await batch.targets.lesson(target, scope, payload, author)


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


def audit_entry(batch: Batch, record: Mapping[str, Any]) -> dict[str, Any]:
    """An ``imported.audit_record`` payload: the record's ids, hashes, action and time, and the member its machine
    identity maps to. None of the record's text is kept."""
    payload = _payload(record)
    original: Mapping[str, Any] = payload["record"]
    member = batch.member(payload.get("identity"))
    return {
        "original_id": str(original.get("id") or ""),
        "original_hash": str(original.get("hash") or ""),
        "original_prev": str(original.get("prev") or ""),
        "action": str(original.get("action") or "")[:100],
        "original_time": original.get("time") if isinstance(original.get("time"), str) else None,
        "original_member": str(member) if member is not None else None,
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
    """Every ``user@machine`` identity a record names: its changelog's actors and its payload's people."""
    payload = record.get("payload") or {}
    found = {str(entry.get("actor")) for entry in record.get("changelog") or [] if entry.get("actor")}
    for key in ("created_by", "updated_by", "assignee", "author_identity", "identity"):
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
