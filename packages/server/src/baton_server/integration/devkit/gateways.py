"""``ImportTargets`` over the other contexts' published application APIs (layout.md rule 3): identity for the
identity map and retention, portfolio for projects, notes, initiatives, delivery policies and operations, work for
items and plans, knowledge for lessons, execution for session log lines. Each is resolved when first used
(``Provider``), so building the importer resolves no context.

What devkit writes and baton keeps differ in a few places, settled here: a note's ``## `` sections become the
note's section kinds (``other`` with its title for the ones baton has no kind for; the generated Tasks and the
Session log are baton's own), an initiative's Goal and Scope (``- In:`` and ``- Out:`` lines) its goal and scope and
its other sections the initiative's sections, kinds as a note's, a project's command lines named commands
(``devkit_1``, ``devkit_2``, in devkit's order), dates ``YYYY-MM-DD`` dates, and a session line of an initiative,
which baton's session log cannot hold without a project, a refusal the report shows.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

from pyfly.container import Provider, component

from baton_server.execution.application.api import ExecutionApi
from baton_server.identity.application.api import IdentityApi, IdentityMapping
from baton_server.integration.devkit.appliers import RefusedError, parse_time
from baton_server.integration.devkit.ports import Applied, Audience, Identity, ImportTargets, Person, Scope, Target
from baton_server.knowledge.application.api import ImportHistory as KnowledgeHistory
from baton_server.knowledge.application.api import KnowledgeApi
from baton_server.portfolio.application.api import ImportHistory as PortfolioHistory
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.work.application.api import ImportHistory as WorkHistory
from baton_server.work.application.api import WorkApi

NOTE_SECTIONS = {
    "Purpose": "purpose",
    "Current state": "current_state",
    "Decisions and gotchas": "decisions_gotchas",
    "Links": "links",
}
# An initiative's sections besides its goal and scope: the current state is the initiative's own field, decisions
# and gotchas and links its named sections, and every other heading a section of kind other (ADR 0015, amendment).
INITIATIVE_SECTIONS = {
    "Current state": "current_state",
    "Decisions and gotchas": "decisions_gotchas",
    "Links": "links",
}
GENERATED_SECTIONS = frozenset({"Tasks", "Session log"})
MAX_SECTIONS = 30
# How many of the sections left out a report line names; the line counts the rest.
NAMED_LEFT_OUT = 5
# The portfolio's limits on a project's commands (``validate_commands``).
MAX_COMMANDS = 30
MAX_COMMAND_LENGTH = 1000


def _date(value: Any) -> dt.date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return dt.date.fromisoformat(value[:10])
    except ValueError:
        return None


def _slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50]
    return slug if slug and slug[0].isalnum() else "section"


def sections_of(
    sections: Mapping[str, str], kinds: Mapping[str, str], what: str
) -> tuple[list[tuple[str, str, str]], tuple[str, ...]]:
    """(section key, title, text) of every authored section: its kind when baton has one, else
    other-<slug of the title>, with -2, -3 on a clash (ADR 0015, amendment). Empty sections and the
    ones baton computes (Tasks, Session log) are left out; so are the sections past the ``MAX_SECTIONS`` a
    note or an initiative holds, with a note for the report that names them (``what``: "note", "initiative")."""
    out: list[tuple[str, str, str]] = []
    taken: set[str] = set()
    for title, text in sections.items():
        if title in GENERATED_SECTIONS or not text.strip():
            continue
        key = kinds.get(title) or f"other-{_slug(title)}"
        base, n = key, 1
        while key in taken:
            n += 1
            key = f"{base}-{n}"
        taken.add(key)
        out.append((key, title[:120], text))
    kept, left_out = out[:MAX_SECTIONS], [title for _, title, _ in out[MAX_SECTIONS:]]
    if not left_out:
        return kept, ()
    named = ", ".join(sanitize_inline(title, 60) for title in left_out[:NAMED_LEFT_OUT])
    more = f" and {len(left_out) - NAMED_LEFT_OUT} more" if len(left_out) > NAMED_LEFT_OUT else ""
    return kept, (f"the {what}'s sections after the first {MAX_SECTIONS} are not kept: {named}{more}",)


def _history[H](
    kind: Callable[[int | None, dt.datetime, uuid.UUID | None, str, str | None], H], target: Target
) -> list[H]:
    """The record's history as the target context's own ``ImportHistory`` (contexts import no integration module)."""
    return [kind(h.version, h.original_time, h.original_member, h.change, h.why) for h in target.history]


def commands_of(lines: Sequence[Any]) -> tuple[dict[str, str], tuple[str, ...]]:
    """devkit's project commands are command lines without names (``uv sync``); baton's are named, with names of
    lowercase letters, digits and ``_`` (the portfolio's rule). Each line keeps its text and is named ``devkit_<n>``
    in devkit's order; empty lines are dropped, and lines past the portfolio's limits (its number of commands, a
    command's length) are left out with a note for the report."""
    commands: dict[str, str] = {}
    notes: list[str] = []
    for number, line in enumerate(lines, 1):
        if not isinstance(line, str) or not line.strip():
            continue
        if len(line) > MAX_COMMAND_LENGTH:
            notes.append(
                f"the project's command {number} is longer than {MAX_COMMAND_LENGTH} characters and is not kept"
            )
            continue
        if len(commands) == MAX_COMMANDS:
            notes.append(f"the project's commands after the first {MAX_COMMANDS} are not kept")
            break
        commands[f"devkit_{len(commands) + 1}"] = line
    return commands, tuple(notes)


@component
class ContextImports(ImportTargets):
    def __init__(
        self,
        identity: Provider[IdentityApi],
        portfolio: Provider[PortfolioApi],
        work: Provider[WorkApi],
        knowledge: Provider[KnowledgeApi],
        execution: Provider[ExecutionApi],
    ) -> None:
        self._identity = identity
        self._portfolio = portfolio
        self._work = work
        self._knowledge = knowledge
        self._execution = execution

    async def retention_months(self, org_id: uuid.UUID) -> int:
        return (await self._identity.get().organization(org_id)).retention_months

    async def identities(
        self, principal: Principal, identities: Sequence[str], identity_map: Mapping[str, Mapping[str, str]]
    ) -> Mapping[str, Identity]:
        mapping = {
            key: IdentityMapping(member=str(value["member"]), device_name=value.get("device_name") or None)
            for key, value in identity_map.items()
        }
        resolved = await self._identity.get().resolve_import_identities(principal, identities, mapping)
        return {key: Identity(found.member_id, found.device_id, found.placeholder) for key, found in resolved.items()}

    async def person(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Person | None:
        found = (await self._identity.get().members(org_id, [member_id])).get(member_id)
        return Person(found.display_name, found.former) if found is not None else None

    async def people_named(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Person]:
        found = await self._identity.get().members(org_id, member_ids)
        return {member_id: Person(member.display_name, member.former) for member_id, member in found.items()}

    async def members_named(self, org_id: uuid.UUID, references: Collection[str]) -> Mapping[str, uuid.UUID]:
        return await self._identity.get().import_members(org_id, references)

    async def resolve_projects(self, principal: Principal, keys: Sequence[str]) -> Mapping[str, uuid.UUID]:
        return await self._portfolio.get().project_ids_by_key(principal, keys)

    async def lesson_audience(self, principal: Principal, scopes: Sequence[Scope]) -> Audience:
        portfolio = self._portfolio.get()
        organization = any(scope.project_id is None and scope.initiative_id is None for scope in scopes)
        project_ids = {scope.project_id for scope in scopes if scope.project_id is not None}
        initiative_ids = {scope.initiative_id for scope in scopes if scope.initiative_id is not None}
        if initiative_ids:
            initiatives = await portfolio.initiatives(principal)
            for initiative_id in initiative_ids:
                found = initiatives.get(initiative_id)
                project_ids |= found.project_ids if found is not None else frozenset()
        people = await self._identity.get().people_roles(principal.org_id)
        seeing = set(await portfolio.audience(principal.org_id, project_ids, people, organization=organization))
        if principal.member_id is not None:
            seeing.add(principal.member_id)  # the importer, who may see what it imports (D98)
        projects = await portfolio.projects(principal.org_id, project_ids)
        names = tuple(p.name for p in sorted(projects.values(), key=lambda p: (p.name, str(p.id))))
        return Audience(len(seeing), names, organization)

    async def resolve_initiatives(self, principal: Principal, slugs: Sequence[str]) -> Mapping[str, uuid.UUID]:
        return await self._portfolio.get().initiative_ids_by_slug(principal, slugs)

    async def project(self, target: Target, payload: Mapping[str, Any]) -> Applied:
        commands, notes = commands_of(list(payload.get("commands") or []))
        project_id = await self._portfolio.get().import_project(
            target.principal,
            key=str(payload["key"]),
            name=str(payload["name"]),
            remote_url=payload.get("remote_url") or None,
            default_branch=payload.get("default_branch") or None,
            stack=list(payload.get("stack") or []),
            commands=commands,
            tags=list(payload.get("tags") or []),
            original_time=target.original_time,
            original_member=target.original_member,
        )
        return Applied("created", project_id, notes=notes)

    async def note(self, target: Target, project_id: uuid.UUID, payload: Mapping[str, Any]) -> Applied:
        front = dict(payload.get("front") or {})
        due = _date(front.get("due"))
        sections, notes = sections_of(payload.get("sections") or {}, NOTE_SECTIONS, "note")
        note_id = await self._portfolio.get().import_note(
            target.principal,
            project_id,
            front={**front, "due": due.isoformat() if due is not None else None},
            sections=sections,
            original_time=target.original_time,
            original_member=target.original_member,
        )
        return Applied("created", note_id, notes=notes)

    async def initiative(self, target: Target, payload: Mapping[str, Any], project_ids: Sequence[uuid.UUID]) -> Applied:
        sections = dict(payload.get("sections") or {})
        goal = sections.pop("Goal", "").strip() or None
        scope_in = sections.pop("Scope", "").strip() or None
        kept, notes = sections_of(sections, INITIATIVE_SECTIONS, "initiative")
        initiative_id = await self._portfolio.get().import_initiative(
            target.principal,
            slug=str(payload["slug"]),
            name=str(payload["name"]),
            status=payload.get("status"),
            project_ids=list(project_ids),
            goal=goal,
            scope_in=scope_in,
            scope_out=None,
            sections=kept,
            original_time=target.original_time,
            original_member=target.original_member,
        )
        return Applied("created", initiative_id, notes=notes)

    async def item(
        self, target: Target, scope: Scope, payload: Mapping[str, Any], assignee: uuid.UUID | None
    ) -> Applied:
        item_id = await self._work.get().import_item(
            target.principal,
            human_id=str(payload["human_id"]),
            type=str(payload["type"]),
            project_id=scope.project_id,
            initiative_id=scope.initiative_id,
            title=str(payload["title"]),
            state=str(payload["state"]),
            bucket=str(payload["bucket"]),
            priority=str(payload["priority"]),
            assignee_member_id=assignee,
            due_date=_date(payload.get("due")),
            body=str(payload.get("body") or ""),
            links=list(payload.get("links") or []),
            version=int(payload["version"]),
            created_at=parse_time(payload.get("created")),
            updated_at=parse_time(payload.get("updated")),
            original_member=target.original_member,
            history=_history(WorkHistory, target),
        )
        return Applied("created", item_id)

    async def plan(
        self, target: Target, scope: Scope, payload: Mapping[str, Any], approver: uuid.UUID | None
    ) -> Applied:
        """A plan the importer may not supersede stays as it was, and the report names it."""
        imported = await self._work.get().import_plan(
            target.principal,
            human_id=payload.get("human_id"),
            path=str(payload["path"]),
            title=str(payload["title"]),
            kind=str(payload["kind"]),
            project_id=scope.project_id,
            initiative_id=scope.initiative_id,
            status=str(payload["status"]),
            version=int(payload["version"]),
            body=str(payload.get("body") or ""),
            supersedes=payload.get("supersedes"),
            created_at=parse_time(payload.get("created")),
            original_member=target.original_member,
            approved_by=approver,
            history=_history(WorkHistory, target),
        )
        kept = imported.not_superseded
        notes = (
            (f"{kept} is not superseded: only a maintainer of its project or initiative supersedes it",) if kept else ()
        )
        return Applied("created", imported.plan_id, notes=notes)

    async def lesson(
        self, target: Target, scope: Scope, payload: Mapping[str, Any], author: uuid.UUID | None
    ) -> Applied:
        scope_kind = "project" if scope.project_id else "initiative" if scope.initiative_id else "global"
        lesson_id, confirmed = await self._knowledge.get().import_lesson(
            target.principal,
            human_id=str(payload["human_id"]),
            author_member_id=author,
            agent_authored=bool(payload.get("agent_authored")),
            scope_kind=scope_kind,
            project_id=scope.project_id,
            initiative_id=scope.initiative_id,
            title=str(payload["title"]),
            kind=str(payload["kind"]),
            severity=str(payload["severity"]),
            status=str(payload["status"]),
            archived=bool(payload.get("archived")),
            occurrences=int(payload.get("occurrences") or 1),
            prevention=payload.get("prevention"),
            prevention_ref=payload.get("prevention_ref"),
            sections=dict(payload.get("sections") or {}),
            anchors={key: list(values) for key, values in (payload.get("anchors") or {}).items()},
            first_seen=_date(payload.get("first_seen")),
            last_seen=_date(payload.get("last_seen")),
            original_time=target.original_time,
            original_member=target.original_member,
            history=_history(KnowledgeHistory, target),
        )
        return Applied("created", lesson_id, confirmed=confirmed)

    async def delivery_policy(self, target: Target, scope: Scope, payload: Mapping[str, Any]) -> Applied:
        version_id, written = await self._portfolio.get().import_delivery_policy(
            target.principal,
            dict(payload["document"]),
            project_id=scope.project_id,
            initiative_id=scope.initiative_id,
            original_time=target.original_time,
            original_member=target.original_member,
            history=_history(PortfolioHistory, target),
            source_version=target.source_version,
        )
        return Applied("created" if written else "unchanged", version_id)

    async def session_line(self, target: Target, scope: Scope, payload: Mapping[str, Any]) -> Applied:
        if scope.project_id is None:
            raise RefusedError("baton keeps session log lines per project; this line belongs to an initiative")
        if target.original_time is None:
            raise RefusedError("the line has no time")
        line_id = await self._execution.get().import_session_line(
            target.principal,
            project_id=scope.project_id,
            text=str(payload.get("text") or ""),
            original_time=target.original_time,
            original_member=target.original_member,
            branch=payload.get("branch"),
        )
        return Applied("created", line_id)

    async def operation(self, target: Target, payload: Mapping[str, Any]) -> Applied:
        entry_id = await self._portfolio.get().report_operation(
            target.principal,
            kind=str(payload["kind"]),
            target=str(payload.get("text") or "")[:300] or None,
            project_id=None,
            at=target.original_time,
            original_member=target.original_member,
        )
        return Applied("created", entry_id)
