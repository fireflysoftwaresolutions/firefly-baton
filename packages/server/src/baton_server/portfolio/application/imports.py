"""The devkit importer's portfolio entry points (ADR 0015, D67, R32.1 to R32.5).

The import API's appliers call these inside one batch unit with the importing member's principal, whose trust is
already ``imported``; nothing here opens a transaction. Each is an upsert by the devkit key (a project's key, an
initiative's slug): the first import creates the record marked imported, a later one changes in place only what
differs and journals only when something changed. Every entry carries ``original_time`` and ``original_member``
(the member or placeholder the identity map gives, never a ``user@machine`` text). The importer's idempotency per
source version is its own (``import_records``).

What baton's model does not hold is refused, not dropped: a note section of a kind the contract does not list, an
initiative section of a kind only a note has. Every imported text is stored as its original member wrote it, or by
nobody when devkit names none or baton composed it (D372).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from baton_protocol.canonical import format_time
from baton_server.portfolio.application.access import require_scope
from baton_server.portfolio.application.milestones import MilestoneService
from baton_server.portfolio.application.services import REASON_LIMIT, PortfolioDeps, PortfolioService
from baton_server.portfolio.domain.access import ProjectGrant
from baton_server.portfolio.domain.delivery import DeliveryPolicy, document_sha256
from baton_server.portfolio.domain.initiatives import (
    LONG_TEXT_LIMIT,
    Initiative,
    InitiativeChanges,
    InitiativeStatus,
    Workstream,
)
from baton_server.portfolio.domain.notes import (
    INITIATIVE_SECTIONS,
    SECTION_LIMIT,
    InitiativeSection,
    NoteSection,
    OtherSection,
    SectionKey,
    SectionName,
    other_key,
)
from baton_server.portfolio.domain.projects import Project, ProjectChanges, Visibility
from baton_server.portfolio.domain.values import SCOPE_REASON_MINIMUM, UNSET, Unset, parse_enum
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope

IMPORT_REASON: Final = "Imported from a devkit handoff repository."
_FRONT: Final = ("status", "priority", "milestone", "due")
# The section an initiative's own field holds; decisions and gotchas, links and kind other are its sections (D130).
_INITIATIVE_FIELD_SECTIONS: Final = ("current_state",)
_NOTE_KINDS: Final = frozenset(name.value for name in SectionName)
_INITIATIVE_KINDS: Final = frozenset(name.value for name in INITIATIVE_SECTIONS)


def _is_other(kind: str) -> bool:
    """A section of kind other, as ``other`` or as the ``other-<slug>`` key the importer derives from its title."""
    return kind == "other" or kind.startswith("other-")


def _section_keys(
    sections: Sequence[tuple[int, str, str]],
    existing: Mapping[str, NoteSection] | Mapping[str, InitiativeSection],
    named: frozenset[str],
    refused: str,
) -> list[SectionKey]:
    """The key of each imported section (its index in the request, its kind, its title): a named kind as it is, a
    section of kind other by its title, the key a section already has under that title or a new one from it."""
    by_title = {s.title: s.section for s in existing.values() if isinstance(s.section, OtherSection) and s.title}
    taken = set(existing)
    keys: list[SectionKey] = []
    for index, kind, title in sections:
        if _is_other(kind):
            key: SectionKey = by_title.get(title.strip()) or other_key(title, taken)
        elif kind in named:
            key = SectionName(kind)
        else:
            raise ValidationFailed(refused, errors=[(f"/sections/{index}/kind", f"no section of kind {kind!r}")])
        taken.add(key.value)
        if isinstance(key, OtherSection):
            by_title[title.strip()] = key
        keys.append(key)
    return keys


@dataclass(frozen=True, slots=True)
class ImportHistory:
    """One devkit changelog entry, its actor mapped to a member or placeholder id."""

    version: int | None
    original_time: dt.datetime
    original_member: uuid.UUID | None
    change: str
    why: str | None


def provenance(original_time: dt.datetime | None, original_member: uuid.UUID | None) -> dict[str, Any]:
    return {
        "original_time": format_time(original_time) if original_time is not None else None,
        "original_member": str(original_member) if original_member is not None else None,
    }


def _with(events: Sequence[DomainEvent], origin: Mapping[str, Any]) -> list[DomainEvent]:
    return [dataclasses.replace(event, payload={**event.payload, **origin}) for event in events]


def _reason_of(history: Sequence[ImportHistory]) -> tuple[str, uuid.UUID | None]:
    """The reason of an imported version and its author: its newest changelog entry's why, else its change, as
    that entry's member wrote it; else a fixed one baton composed, which nobody wrote (D372)."""
    if history:
        last = history[-1]
        for text in (last.why, last.change):
            if text is not None and len(text.strip()) >= SCOPE_REASON_MINIMUM:
                return text.strip(), last.original_member
    return IMPORT_REASON, None


class PortfolioImports:
    """The import use cases over the portfolio's records; ``PortfolioApi`` publishes them."""

    def __init__(self, service: PortfolioService, milestones: MilestoneService | None = None) -> None:
        """``milestones`` finds or creates the milestone a note's front matter names; a slice without it keeps only
        the project's old milestone text."""
        self._service = service
        self._d: PortfolioDeps = service.deps
        self._milestones = milestones

    async def _text(
        self, principal: Principal, field: str, text: str, limit: int, author: uuid.UUID | None
    ) -> TextField:
        """A text stored as ``author`` wrote it: an imported text's original member, or nobody when devkit names
        none or baton composed it; the importing member only for its own act."""
        return await self._d.journal.store_text(principal.org_id, field, text, author_member_id=author, limit=limit)

    async def _record(
        self,
        principal: Principal,
        chain: ChainRef,
        events: Sequence[DomainEvent],
        origin: Mapping[str, Any],
        *,
        project_id: uuid.UUID | None,
    ) -> None:
        if events:
            await self._d.journal.record(
                principal.org_id, chain, _with(events, origin), principal.attribution(), project_id=project_id
            )

    async def _project(self, principal: Principal, project_id: uuid.UUID) -> Project:
        project = await self._d.projects.get(principal.org_id, project_id)
        if project is None:
            raise NotFound("project")
        return project

    async def _change_project(
        self, principal: Principal, project: Project, changes: ProjectChanges, origin: Mapping[str, Any]
    ) -> None:
        stored = project.version
        events = project.change(changes, based_on=stored)
        if not events[0].payload["changed"]:
            return
        await self._d.projects.save(project, based_on=stored)
        await self._record(principal, ChainRef.project(project.id), events, origin, project_id=project.id)

    # -- lookups -------------------------------------------------------------------------------------------------

    async def project_ids_by_key(self, principal: Principal, keys: Sequence[str]) -> dict[str, uuid.UUID]:
        require_scope(principal, Scope.IMPORT)
        found: dict[str, uuid.UUID] = {}
        for key in dict.fromkeys(keys):
            project = await self._d.projects.get_by_key(principal.org_id, key)
            if project is not None:
                found[key] = project.id
        return found

    async def initiative_ids_by_slug(self, principal: Principal, slugs: Sequence[str]) -> dict[str, uuid.UUID]:
        require_scope(principal, Scope.IMPORT)
        found: dict[str, uuid.UUID] = {}
        for slug in dict.fromkeys(slugs):
            initiative = await self._d.initiatives.get_by_slug(principal.org_id, slug)
            if initiative is not None:
                found[slug] = initiative.id
        return found

    # -- projects and notes --------------------------------------------------------------------------------------

    async def import_project(
        self,
        principal: Principal,
        *,
        key: str,
        name: str,
        remote_url: str | None,
        default_branch: str | None,
        stack: Sequence[str],
        commands: Mapping[str, str],
        tags: Sequence[str],
        original_time: dt.datetime | None,
        original_member: uuid.UUID | None,
    ) -> uuid.UUID:
        """A devkit project by its key, in the organization's default team; the member who imports it maintains it
        (D222)."""
        require_scope(principal, Scope.IMPORT)
        origin = provenance(original_time, original_member)
        existing = await self._d.projects.get_by_key(principal.org_id, key)
        if existing is not None:
            changes = ProjectChanges(
                name=name,
                remote_url=remote_url if remote_url is not None else UNSET,
                default_branch=default_branch if default_branch is not None else UNSET,
                stack=list(stack),
                commands=dict(commands),
                tags=list(tags),
            )
            await self._change_project(principal, existing, changes, origin)
            return existing.id
        project, events = Project.register(
            id=uuid7(),
            org_id=principal.org_id,
            key=key,
            name=name,
            team_id=await self._d.directory.default_team(principal.org_id),
            visibility=Visibility.ORGANIZATION,
            now=await self._d.clock.now(),
            remote_url=remote_url,
            default_branch=default_branch,
            stack=list(stack),
            commands=dict(commands),
            tags=list(tags),
            imported=True,
        )
        await self._d.projects.add(project)
        await self._record(principal, ChainRef.project(project.id), events, origin, project_id=project.id)
        await self._maintain(principal, project, origin)
        return project.id

    async def _maintain(self, principal: Principal, project: Project, origin: Mapping[str, Any]) -> None:
        """The importer maintains the project they imported (D222): outside its team through a maintainer grant
        with the import's reason; a member of the team keeps the role the team gives, since grants are for members
        outside it."""
        member = principal.member_id
        if member is None or project.team_id in await self._d.directory.teams_of(principal.org_id, member):
            return
        reason = await self._text(principal, "reason", IMPORT_REASON, REASON_LIMIT, member)
        grant, events = ProjectGrant.give(
            org_id=principal.org_id,
            project_id=project.id,
            member_id=member,
            role=ProjectRole.MAINTAINER,
            granted_by=member,
            reason=reason,
            now=await self._d.clock.now(),
        )
        await self._d.grants.put(grant)
        await self._record(principal, ChainRef.project(project.id), events, origin, project_id=project.id)

    async def import_note(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        front: Mapping[str, str | None],
        sections: Sequence[tuple[str, str, str]],
        original_time: dt.datetime | None,
        original_member: uuid.UUID | None,
    ) -> uuid.UUID:
        """A devkit handoff note: its front matter sets the project's status, priority, milestone and due date; each
        section is written, or revised when its text differs. A section of kind ``other`` takes the key of its
        title (``other-<slug>``), the key a section of the note already has under that title on a later import."""
        require_scope(principal, Scope.IMPORT)
        project = await self._project(principal, project_id)
        existing = {s.section.value: s for s in await self._d.notes.sections(principal.org_id, project_id)}
        keys = self._keys(sections, existing)
        origin = provenance(original_time, original_member)
        unknown = sorted(set(front) - set(_FRONT))
        if unknown:
            raise ValidationFailed("Unknown front matter.", errors=[(f"/front/{unknown[0]}", "not a note field")])
        if front:
            await self._change_project(principal, project, self._front(front), origin)
        milestone = front.get("milestone")
        if milestone and self._milestones is not None:  # the open milestone of that name (ADR 0045 decision 4)
            await self._milestones.find_or_create(principal, project_id, milestone, pointer="/front/milestone")
        now = await self._d.clock.now()
        for key, (_, title, text) in zip(keys, sections, strict=True):
            if len(text) > SECTION_LIMIT:
                raise ValidationFailed("A note section is at most 50,000 characters.", errors=[("/text", "too long")])
            heading = title if isinstance(key, OtherSection) else None
            current = existing.get(key.value)
            if current is not None and current.text.text == text:
                continue
            body = await self._text(principal, "text", text, SECTION_LIMIT, original_member)
            if current is None:
                await self._service.require_room(principal.org_id, project_id, key)
                current, events = NoteSection.write(
                    principal.org_id, project_id, key, body, None, now, by=principal.attribution(), title=heading
                )
                await self._d.notes.add(current)
                existing[key.value] = current
            else:
                stored = current.version
                events = current.revise(body, based_on=stored, now=now, by=principal.attribution())
                await self._d.notes.save(current, based_on=stored)
            await self._record(principal, ChainRef.project(project_id), events, origin, project_id=project_id)
        return project_id

    @staticmethod
    def _keys(sections: Sequence[tuple[str, str, str]], existing: Mapping[str, NoteSection]) -> list[SectionKey]:
        """The key of each imported section: a named kind as it is, a section of kind other by its title."""
        return _section_keys(
            [(index, kind, title) for index, (kind, title, _) in enumerate(sections)],
            existing,
            _NOTE_KINDS,
            "A note section is purpose, current_state, decisions_gotchas, links or other.",
        )

    @staticmethod
    def _front(front: Mapping[str, str | None]) -> ProjectChanges:
        due: dt.date | Unset | None = UNSET
        if "due" in front:
            value = front["due"]
            try:
                due = dt.date.fromisoformat(value) if value else None
            except ValueError:
                raise ValidationFailed("A due date is YYYY-MM-DD.", errors=[("/front/due", "not a date")]) from None
        status, priority = front.get("status"), front.get("priority")
        return ProjectChanges(
            status=status if status else UNSET,
            priority=priority if priority else UNSET,
            milestone=front.get("milestone", UNSET),
            due_date=due,
        )

    # -- initiatives ---------------------------------------------------------------------------------------------

    async def import_initiative(
        self,
        principal: Principal,
        *,
        slug: str,
        name: str,
        status: str | None,
        project_ids: Sequence[uuid.UUID],
        goal: str | None,
        scope_in: str | None,
        scope_out: str | None,
        sections: Sequence[tuple[str, str, str]],
        original_time: dt.datetime | None,
        original_member: uuid.UUID | None,
    ) -> uuid.UUID:
        """A devkit initiative by its slug with its member projects; of its sections, the current state is the
        initiative's own field, and decisions and gotchas, links and those of kind other are its sections, each
        written or revised only when its text or title differs, as its original member wrote it (D130)."""
        require_scope(principal, Scope.IMPORT)
        current_state: str | None = None
        authored: list[tuple[int, str, str, str]] = []
        for index, (kind, title, text) in enumerate(sections):
            if kind in _INITIATIVE_FIELD_SECTIONS:
                current_state = text
            elif kind in _INITIATIVE_KINDS or _is_other(kind):
                if len(text) > SECTION_LIMIT:
                    raise ValidationFailed(
                        "A section is at most 50,000 characters.", errors=[(f"/sections/{index}/text", "too long")]
                    )
                authored.append((index, kind, title, text))
            else:
                raise ValidationFailed(
                    "An initiative holds its goal, scope and current state, and sections of decisions and gotchas, "
                    "links or kind other.",
                    errors=[(f"/sections/{index}/kind", f"no initiative section of kind {kind!r}")],
                )
        wanted = list(dict.fromkeys(project_ids))
        known = await self._d.projects.many(principal.org_id, wanted)
        if any(project_id not in known for project_id in wanted):
            raise NotFound("project")
        parsed = parse_enum(InitiativeStatus, status, "/status") if status else None
        origin = provenance(original_time, original_member)
        existing = await self._d.initiatives.get_by_slug(principal.org_id, slug)
        if existing is None:
            initiative_id = await self._new_initiative(
                principal,
                slug,
                name,
                parsed,
                wanted,
                (goal, scope_in, scope_out, current_state),
                origin,
                original_member,
            )
        else:
            await self._change_initiative(
                principal, existing, name, parsed, (goal, scope_in, scope_out, current_state), origin, original_member
            )
            await self._members(principal, existing, wanted, origin)
            initiative_id = existing.id
        await self._initiative_sections(principal, initiative_id, authored, origin, original_member)
        return initiative_id

    async def _initiative_sections(
        self,
        principal: Principal,
        initiative_id: uuid.UUID,
        authored: Sequence[tuple[int, str, str, str]],
        origin: Mapping[str, Any],
        author: uuid.UUID | None,
    ) -> None:
        """Each imported section the initiative's fields do not hold, written when new and revised when its text or
        title changed; a section devkit no longer has stays, as a note's does."""
        if not authored:
            return
        existing = {s.section.value: s for s in await self._d.initiatives.sections(principal.org_id, initiative_id)}
        keys = _section_keys(
            [(index, kind, title) for index, kind, title, _ in authored],
            existing,
            _INITIATIVE_KINDS,
            "An initiative section is decisions_gotchas, links or other.",
        )
        for key, (_, _, title, text) in zip(keys, authored, strict=True):
            heading = title.strip() if isinstance(key, OtherSection) else None
            current = existing.get(key.value)
            if current is not None and current.text.text == text and (heading is None or heading == current.title):
                continue
            body = await self._text(principal, "text", text, SECTION_LIMIT, author)
            stored, events = await self._service.store_initiative_section(
                principal,
                initiative_id,
                key,
                body,
                based_on=current.version if current is not None else None,
                reason=None,
                title=heading,
                current=current,
            )
            existing[key.value] = stored
            await self._record(principal, ChainRef.initiative(initiative_id), events, origin, project_id=None)

    async def _optional(
        self, principal: Principal, field: str, text: str | None, author: uuid.UUID | None
    ) -> TextField | None:
        return await self._text(principal, field, text, LONG_TEXT_LIMIT, author) if text else None

    async def _new_initiative(
        self,
        principal: Principal,
        slug: str,
        name: str,
        status: InitiativeStatus | None,
        project_ids: Sequence[uuid.UUID],
        texts: tuple[str | None, str | None, str | None, str | None],
        origin: Mapping[str, Any],
        author: uuid.UUID | None,
    ) -> uuid.UUID:
        goal, scope_in, scope_out, current_state = texts
        initiative, workstreams, events = Initiative.create(
            id=uuid7(),
            org_id=principal.org_id,
            slug=slug,
            name=name,
            goal=await self._optional(principal, "goal", goal, author),
            scope_in=await self._optional(principal, "scope_in", scope_in, author),
            scope_out=await self._optional(principal, "scope_out", scope_out, author),
            project_ids=project_ids,
            now=await self._d.clock.now(),
            imported=True,
            status=status or InitiativeStatus.ACTIVE,
            current_state=await self._optional(principal, "current_state", current_state, author),
        )
        await self._d.initiatives.add(initiative)
        for workstream in workstreams:
            await self._d.initiatives.add_workstream(workstream)
        await self._record(principal, ChainRef.initiative(initiative.id), events, origin, project_id=None)
        return initiative.id

    async def _change_initiative(
        self,
        principal: Principal,
        initiative: Initiative,
        name: str,
        status: InitiativeStatus | None,
        texts: tuple[str | None, str | None, str | None, str | None],
        origin: Mapping[str, Any],
        author: uuid.UUID | None,
    ) -> None:
        fields: dict[str, Any] = {}
        if name.strip() != initiative.name:
            fields["name"] = name
        if status is not None and status is not initiative.status:
            fields["status"] = status.value
        for field, text in zip(("goal", "scope_in", "scope_out", "current_state"), texts, strict=True):
            stored: TextField | None = getattr(initiative, field)
            if (stored.text if stored else None) != (text or None):
                fields[field] = await self._optional(principal, field, text, author)
        if not fields:
            return
        reason = await self._text(principal, "reason", IMPORT_REASON, REASON_LIMIT, None)
        stored_version = initiative.version
        events = initiative.change(InitiativeChanges(**fields), based_on=stored_version, reason=reason)
        await self._d.initiatives.save(initiative, based_on=stored_version)
        await self._record(principal, ChainRef.initiative(initiative.id), events, origin, project_id=None)

    async def _members(
        self, principal: Principal, initiative: Initiative, wanted: Sequence[uuid.UUID], origin: Mapping[str, Any]
    ) -> None:
        """Mirror the devkit initiative's projects: join the new ones, leave the ones it no longer lists."""
        if not wanted:
            raise ValidationFailed("An initiative has at least one project.", errors=[("/projects", "empty")])
        now = await self._d.clock.now()
        streams = {w.project_id: w for w in await self._d.initiatives.workstreams(principal.org_id, initiative.id)}
        events: list[DomainEvent] = []
        for project_id in wanted:
            stream = streams.get(project_id)
            if stream is None:
                await self._d.initiatives.add_workstream(
                    Workstream.join(principal.org_id, initiative.id, project_id, now)
                )
            elif not stream.member:
                stored = stream.version
                stream.rejoin(now)
                await self._d.initiatives.save_workstream(stream, based_on=stored)
            else:
                continue
            events.append(initiative.joined(project_id))
        for project_id, stream in streams.items():
            if stream.member and project_id not in wanted:
                stored = stream.version
                stream.leave(now)
                await self._d.initiatives.save_workstream(stream, based_on=stored)
                events.append(initiative.left(project_id))
        await self._record(principal, ChainRef.initiative(initiative.id), events, origin, project_id=None)

    # -- delivery policies ---------------------------------------------------------------------------------------

    async def import_delivery_policy(
        self,
        principal: Principal,
        document: Mapping[str, Any],
        *,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        original_time: dt.datetime | None,
        original_member: uuid.UUID | None,
        history: Sequence[ImportHistory] = (),
        source_version: int | None = None,
    ) -> tuple[uuid.UUID, bool]:
        """A new version of the project's or initiative's delivery policy, unless the document's SHA-256 equals the
        current version's: then that version and False. The reason is the newest changelog entry's."""
        require_scope(principal, Scope.IMPORT)
        if (project_id is None) == (initiative_id is None):
            raise ValidationFailed(
                "A delivery policy belongs to one project or one initiative.", errors=[("/scope", "one of them")]
            )
        if project_id is not None:
            await self._project(principal, project_id)
            chain = ChainRef.project(project_id)
        else:
            assert initiative_id is not None  # noqa: S101 - exactly one is set, checked above
            if await self._d.initiatives.get(principal.org_id, initiative_id) is None:
                raise NotFound("initiative")
            chain = ChainRef.initiative(initiative_id)
        current = await self._d.delivery.current(principal.org_id, project_id=project_id, initiative_id=initiative_id)
        if current is not None and current.sha256 == document_sha256(document):
            return current.id, False
        why, author = _reason_of(history)
        reason = await self._text(principal, "reason", why, REASON_LIMIT, author)
        policy, events = DeliveryPolicy.revise(
            current,
            org_id=principal.org_id,
            project_id=project_id,
            initiative_id=initiative_id,
            document=document,
            based_on=current.version if current is not None else None,
            reason=reason,
            now=await self._d.clock.now(),
            version_id=uuid7(),
            imported=True,
            source_version=source_version,
        )
        await self._d.delivery.add(policy)
        await self._record(principal, chain, events, provenance(original_time, original_member), project_id=project_id)
        return policy.id, True
