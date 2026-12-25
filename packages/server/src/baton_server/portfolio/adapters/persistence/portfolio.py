"""Projects, sources and their bindings, project grants, note sections, initiatives with their workstreams,
contracts and risks, and the coordination and delivery policies on PostgreSQL (data-model.md, "Portfolio"), as
pyfly ``@repository`` classes, one per port and each the one writer of its tables.

Every list pages by keyset in its ``x-baton-sort`` order. ``save(record, based_on=n)`` is a guarded update that
raises ``StaleVersion``; ``add`` turns the unique keys a caller chooses (project key, initiative slug) into
``DuplicateRecord``, a version stored meanwhile (note sections, policies) into ``StaleVersion``, and the binding
exclusion constraint into ``BindingOverlap``. Texts are referenced by id and read back as ``TextField`` values.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository, Specification
from pyfly.data.relational.upsert import insert_if_absent, upsert
from sqlalchemy import Select, Table, and_, any_, delete, exists, func, insert, literal, or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError

from baton_server.portfolio.adapters.persistence.models import (
    CorpusEntryModel,
    DeliveryPolicyModel,
    DocumentAliasModel,
    InitiativeContractModel,
    InitiativeModel,
    InitiativeProjectModel,
    InitiativeRiskModel,
    InitiativeSectionModel,
    NoteSectionModel,
    PolicyModel,
    ProjectGrantModel,
    ProjectModel,
    SourceBindingModel,
    SourceModel,
)
from baton_server.portfolio.application.ports import (
    BindingRepository,
    BoundProject,
    BoundSource,
    CorpusRepository,
    DeliveryPolicyRepository,
    DocumentAliasRepository,
    DuplicateRecord,
    GrantRepository,
    InitiativeQuery,
    InitiativeRepository,
    NoteRepository,
    PolicyDocument,
    PolicyRepository,
    ProjectAccessRow,
    ProjectHistory,
    ProjectQuery,
    ProjectRepository,
    SourceBindings,
    SourceRepository,
)
from baton_server.portfolio.domain.access import ProjectGrant
from baton_server.portfolio.domain.corpus import AliasConflict, CorpusEntry, DocumentAlias
from baton_server.portfolio.domain.delivery import DeliveryPolicy, document_sha256
from baton_server.portfolio.domain.initiatives import (
    ContractKind,
    Initiative,
    InitiativeContract,
    InitiativeStatus,
    Level,
    Risk,
    RiskStatus,
    Workstream,
    WorkstreamState,
)
from baton_server.portfolio.domain.notes import InitiativeSection, NoteSection, SectionKey, SectionName, section_key
from baton_server.portfolio.domain.policies import PolicyVersion
from baton_server.portfolio.domain.projects import Priority, Project, ProjectStatus, Visibility
from baton_server.portfolio.domain.sources import Binding, BindingOverlap, PathCase, Provider, Source, SourceKind
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.shared.persistence.attribution import attribution_columns, attribution_of
from baton_server.shared.persistence.pages import bound, page_of, position, sort
from baton_server.shared.persistence.positions import AsOfKey, AsOfReader, Moment, keyset_as_of
from baton_server.shared.persistence.records import required_text_id, text_fields, text_id, write_versioned
from baton_server.shared.persistence.retryable import sqlstate

NIL = uuid.UUID(int=0)
SECTION_ORDER = (SectionName.PURPOSE, SectionName.CURRENT_STATE, SectionName.DECISIONS_GOTCHAS, SectionName.LINKS)


def _table(model: type[Any]) -> Table:
    table = model.__table__
    if not isinstance(table, Table):
        raise TypeError(f"{model.__name__} is not mapped to a table")
    return table


def _unique(error: IntegrityError, constraint: str) -> bool:
    """Whether ``error`` is a unique violation (23505) of ``constraint``."""
    cause = getattr(error.orig, "__cause__", None)
    return sqlstate(error) == "23505" and constraint in (
        getattr(cause, "constraint_name", None),
        getattr(error.orig, "constraint_name", None),
    )


def _changes(values: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {name: value for name, value in values.items() if name not in keys}


# -- projects -----------------------------------------------------------------------------------------------------
ARCHIVED_BY = "archived_by_"


def _project(row: ProjectModel, texts: Mapping[uuid.UUID, TextField] | None = None) -> Project:
    """A project; ``texts`` holds its archive reason when it has one (``_projects`` reads them)."""
    reason = (texts or {}).get(row.archived_reason_text_id) if row.archived_reason_text_id is not None else None
    return Project(
        id=row.id,
        org_id=row.org_id,
        key=row.key,
        name=row.name,
        team_id=row.team_id,
        visibility=Visibility(row.visibility),
        created_at=row.created_at,
        status=ProjectStatus(row.status),
        priority=Priority(row.priority),
        milestone=row.milestone,
        due_date=row.due_date,
        tags=list(row.tags),
        stack=list(row.stack),
        commands=dict(row.commands),
        remote_url=row.remote_url,
        default_branch=row.default_branch,
        imported=row.imported,
        archived_at=row.archived_at,
        version=row.version,
        time_zone=row.time_zone,
        default_item_type=row.default_item_type,
        open_to_take_default=row.open_to_take_default,
        archived_from_status=ProjectStatus(row.archived_from_status) if row.archived_from_status is not None else None,
        archived_reason=reason,
        archived_by=attribution_of(row.org_id, row, prefix=ARCHIVED_BY),
    )


def _project_values(project: Project) -> dict[str, Any]:
    return {
        "org_id": project.org_id,
        "id": project.id,
        "key": project.key,
        "name": project.name,
        "team_id": project.team_id,
        "visibility": project.visibility.value,
        "status": project.status.value,
        "priority": project.priority.value,
        "milestone": project.milestone,
        "due_date": project.due_date,
        "tags": list(project.tags),
        "stack": list(project.stack),
        "commands": dict(project.commands),
        "remote_url": project.remote_url,
        "default_branch": project.default_branch,
        "imported": project.imported,
        "created_at": project.created_at,
        "archived_at": project.archived_at,
        "time_zone": project.time_zone,
        "default_item_type": project.default_item_type,
        "open_to_take_default": project.open_to_take_default,
        "archived_from_status": project.archived_from_status.value
        if project.archived_from_status is not None
        else None,
        "archived_reason_text_id": text_id(project.archived_reason, "projects.archived_reason_text_id"),
        **attribution_columns(project.archived_by, prefix=ARCHIVED_BY),
    }


@repository
class SqlProjects(Repository[ProjectModel, tuple[uuid.UUID, uuid.UUID]], ProjectRepository, ProjectHistory):
    """Projects, and as ``ProjectHistory`` a project as of a past moment (its settings, archive fields and team,
    from ``projects`` and its history, ADR 0036)."""

    async def _projects(self, org_id: uuid.UUID, rows: Sequence[ProjectModel]) -> list[Project]:
        texts = await text_fields(self._require_session(), org_id, [row.archived_reason_text_id for row in rows])
        return [_project(row, texts) for row in rows]

    async def get(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: Moment | None = None) -> Project | None:
        """The project; as of ``moment``, the version valid then (None when it did not exist then)."""
        if moment is not None:
            row = await AsOfReader(self._require_session()).one(
                ProjectModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == project_id)
            )
        else:
            row = await self._require_session().get(ProjectModel, (org_id, project_id), populate_existing=True)
        return (await self._projects(org_id, [row]))[0] if row is not None else None

    async def get_by_key(self, org_id: uuid.UUID, key: str, *, moment: Moment | None = None) -> Project | None:
        """The project of the key; as of ``moment``, the project that had the key then."""
        if moment is not None:
            row = await AsOfReader(self._require_session()).one(
                ProjectModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.key == key)
            )
        else:
            row = await self._require_session().scalar(
                select(ProjectModel).where(ProjectModel.org_id == org_id, ProjectModel.key == key)
            )
        return (await self._projects(org_id, [row]))[0] if row is not None else None

    async def add(self, project: Project) -> None:
        try:
            await self._require_session().execute(
                insert(ProjectModel).values(**_project_values(project), version=project.version)
            )
        except IntegrityError as error:
            if _unique(error, "projects_key_uq"):
                raise DuplicateRecord("/key") from error
            raise

    async def save(self, project: Project, *, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        await write_versioned(
            self._require_session(),
            ProjectModel,
            {"org_id": project.org_id, "id": project.id},
            {**_changes(_project_values(project), "org_id", "id", "created_at"), "version": project.version},
            based_on=based_on,
        )

    async def list(
        self, org_id: uuid.UUID, query: ProjectQuery, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[Project]:
        """Ordered by ``(key, id)``; ``text`` matches key or name case-insensitively, ``tag`` one tag exactly. As of
        ``moment``, the projects that matched then, as they stood, with cursors of the same form."""
        order = sort("key", descending=False)
        after = position(page, ProjectModel, org_id=org_id, sort_property="key")
        visible = list(query.visible)

        def criteria(root: Any) -> list[Any]:
            found: list[Any] = [root.org_id == org_id, root.id.in_(visible)]
            if query.status is not None:
                found.append(root.status == query.status.value)
            if query.team_id is not None:
                found.append(root.team_id == query.team_id)
            if query.tag is not None:
                found.append(literal(query.tag) == any_(root.tags))
            if query.text:
                pattern = "%" + query.text.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
                found.append(
                    or_(
                        func.lower(root.key).like(pattern, escape="\\"),
                        func.lower(root.name).like(pattern, escape="\\"),
                    )
                )
            return found

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*criteria(root))

        if not visible:
            return Page([], None)
        if moment is not None:
            rows, cursor = await keyset_as_of(
                self._require_session(),
                ProjectModel,
                moment,
                lambda t: and_(*criteria(t.c)),
                page,
                org_id=org_id,
                keys=[AsOfKey("key")],
            )
            return Page(await self._projects(org_id, rows), cursor)
        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        projects = {project.id: project for project in await self._projects(org_id, list(window.items))}
        return page_of(window, lambda row: projects[row.id], sort_property="key")

    async def access_rows(self, org_id: uuid.UUID) -> Sequence[ProjectAccessRow]:
        rows = await self._require_session().execute(
            select(ProjectModel.id, ProjectModel.team_id, ProjectModel.visibility, ProjectModel.status)
            .where(ProjectModel.org_id == org_id)
            .order_by(ProjectModel.id)
        )
        return [
            ProjectAccessRow(row.id, row.team_id, Visibility(row.visibility), ProjectStatus(row.status)) for row in rows
        ]

    async def lock(self, org_id: uuid.UUID, project_id: uuid.UUID) -> None:
        """The project row ``FOR UPDATE`` until the unit ends: counts taken under it (a project's milestones, at
        most 200) cannot pass their limit together."""
        await self._require_session().execute(
            select(ProjectModel.id)
            .where(ProjectModel.org_id == org_id, ProjectModel.id == project_id)
            .with_for_update()
        )

    async def many(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> Mapping[uuid.UUID, Project]:
        if not project_ids:
            return {}
        if moment is not None:
            wanted = list(project_ids)
            past = await AsOfReader(self._require_session()).models(
                ProjectModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(wanted))
            )
            return {project.id: project for project in await self._projects(org_id, past)}
        rows = await self._require_session().scalars(
            select(ProjectModel).where(ProjectModel.org_id == org_id, ProjectModel.id.in_(list(project_ids)))
        )
        return {project.id: project for project in await self._projects(org_id, list(rows))}


# -- sources and bindings -----------------------------------------------------------------------------------------
def _source(row: SourceModel) -> Source:
    return Source(
        id=row.id,
        org_id=row.org_id,
        kind=SourceKind(row.kind),
        normalized_url=row.normalized_url,
        display_url=row.display_url,
        created_at=row.created_at,
        provider=Provider(row.provider),
        path_case=PathCase(row.path_case),
        base_uri=row.base_uri,
        corpus_version=row.corpus_version,
        base_source_id=row.base_source_id,
    )


@repository
class SqlSources(Repository[SourceModel, tuple[uuid.UUID, uuid.UUID]], SourceRepository):
    async def get(self, org_id: uuid.UUID, source_id: uuid.UUID, *, moment: Moment | None = None) -> Source | None:
        """The source; as of ``moment``, as it stood then (its corpus version then included)."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                SourceModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == source_id)
            )
            return _source(past) if past is not None else None
        row = await self._require_session().get(SourceModel, (org_id, source_id), populate_existing=True)
        return _source(row) if row is not None else None

    async def find(
        self, org_id: uuid.UUID, kind: SourceKind, normalized_url: str, *, moment: Moment | None = None
    ) -> Source | None:
        """The source of this kind and URL; as of ``moment``, as it stood then."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                SourceModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.kind == kind.value, t.c.normalized_url == normalized_url),
            )
            return _source(past) if past is not None else None
        row = await self._require_session().scalar(
            select(SourceModel).where(
                SourceModel.org_id == org_id,
                SourceModel.kind == kind.value,
                SourceModel.normalized_url == normalized_url,
            )
        )
        return _source(row) if row is not None else None

    async def ensure(self, source: Source) -> Source:
        """Insert the source or, when its ``(kind, normalized_url)`` exists, return the stored one
        (``sources_url_uq``; concurrent first uses agree on one row)."""
        await insert_if_absent(
            self._require_session(),
            _table(SourceModel),
            {
                "org_id": source.org_id,
                "id": source.id,
                "kind": source.kind.value,
                "normalized_url": source.normalized_url,
                "display_url": source.display_url,
                "created_at": source.created_at,
                "provider": source.provider.value,
                "path_case": source.path_case.value,
                "base_uri": source.base_uri,
                "base_source_id": source.base_source_id,
                "corpus_version": source.corpus_version,
            },
            key=("org_id", "kind", "normalized_url"),
        )
        stored = await self.find(source.org_id, source.kind, source.normalized_url)
        if stored is None:
            raise LookupError("the source row was not stored")
        return stored


# -- corpora and document aliases ----------------------------------------------------------------------------------
ADDED_BY = "added_by_"
REPORTED_BY = "reported_by_"


def _corpus_entry(row: CorpusEntryModel) -> CorpusEntry:
    added_by = attribution_of(row.org_id, row, prefix=ADDED_BY)
    if added_by is None:
        raise LookupError(f"corpus entry {row.id} has no attribution")
    return CorpusEntry(
        id=row.id,
        org_id=row.org_id,
        source_id=row.source_id,
        title=row.title,
        retrieved_at=row.client_retrieved_at,
        added_in_version=row.added_in_version,
        added_by=added_by,
        added_at=row.added_at,
        uri=row.uri,
        result_id=row.result_id,
        removed_in_version=row.removed_in_version,
    )


@repository
class SqlCorpus(Repository[CorpusEntryModel, tuple[uuid.UUID, uuid.UUID]], CorpusRepository):
    """``corpus_entries`` and the corpus version on ``sources``: an entry is never deleted, only ended."""

    async def advance_version(self, org_id: uuid.UUID, source_id: uuid.UUID) -> int:
        """The corpus's next version, in one statement that locks the source row, so two writers never take the
        same version."""
        advanced = await self._require_session().scalar(
            update(SourceModel)
            .where(SourceModel.org_id == org_id, SourceModel.id == source_id, SourceModel.kind == "corpus")
            .values(corpus_version=SourceModel.corpus_version + 1)
            .returning(SourceModel.corpus_version)
            .execution_options(synchronize_session=False)
        )
        if advanced is None:
            raise LookupError(f"source {source_id} is not a corpus of this organization")
        return int(advanced)

    async def get(self, org_id: uuid.UUID, entry_id: uuid.UUID) -> CorpusEntry | None:
        row = await self._require_session().get(CorpusEntryModel, (org_id, entry_id), populate_existing=True)
        return _corpus_entry(row) if row is not None else None

    async def add(self, entry: CorpusEntry) -> None:
        await self._require_session().execute(
            insert(CorpusEntryModel).values(
                org_id=entry.org_id,
                id=entry.id,
                source_id=entry.source_id,
                uri=entry.uri,
                result_id=entry.result_id,
                title=entry.title,
                client_retrieved_at=entry.retrieved_at,
                added_in_version=entry.added_in_version,
                removed_in_version=entry.removed_in_version,
                added_at=entry.added_at,
                **attribution_columns(entry.added_by, prefix=ADDED_BY),
            )
        )

    async def save(self, entry: CorpusEntry) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """Stores ``removed_in_version``, the only column that changes."""
        await self._require_session().execute(
            update(CorpusEntryModel)
            .where(CorpusEntryModel.org_id == entry.org_id, CorpusEntryModel.id == entry.id)
            .values(removed_in_version=entry.removed_in_version)
            .execution_options(synchronize_session=False)
        )

    async def entries(
        self, org_id: uuid.UUID, source_id: uuid.UUID, version: int, page: PageRequest
    ) -> Page[CorpusEntry]:
        """The entries of corpus ``version`` by ``added_at``, then ``id`` (``corpus_entries_version_ix``). A version
        is a past moment of its own: an entry changes in place only to record the version that removed it."""
        order = sort("added_at", descending=False)
        after = position(page, CorpusEntryModel, org_id=org_id, sort_property="added_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(
                root.org_id == org_id,
                root.source_id == source_id,
                root.added_in_version <= version,
                or_(root.removed_in_version.is_(None), root.removed_in_version > version),
            )

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        return page_of(window, _corpus_entry, sort_property="added_at")


def _alias(row: DocumentAliasModel) -> DocumentAlias:
    reported_by = attribution_of(row.org_id, row, prefix=REPORTED_BY)
    if reported_by is None:
        raise LookupError(f"document alias {row.id} has no attribution")
    return DocumentAlias(
        id=row.id,
        org_id=row.org_id,
        source_id=row.source_id,
        uri_key=row.uri_key,
        provider_id=row.provider_id,
        reported_by=reported_by,
        created_at=row.created_at,
    )


@repository
class SqlDocumentAliases(Repository[DocumentAliasModel, tuple[uuid.UUID, uuid.UUID]], DocumentAliasRepository):
    """``document_aliases``: one provider id per URI key of a source (``document_aliases_uri_uq``)."""

    async def by_uri(self, org_id: uuid.UUID, source_id: uuid.UUID, uri_key: str) -> DocumentAlias | None:
        row = await self._require_session().scalar(
            select(DocumentAliasModel).where(
                DocumentAliasModel.org_id == org_id,
                DocumentAliasModel.source_id == source_id,
                DocumentAliasModel.uri_key == uri_key,
            )
        )
        return _alias(row) if row is not None else None

    async def by_provider_id(
        self, org_id: uuid.UUID, source_ids: Collection[uuid.UUID], provider_id: str
    ) -> DocumentAlias | None:
        """The oldest alias of one of these libraries that pairs this provider id (``document_aliases_provider_ix``,
        one probe per library)."""
        if not source_ids:
            return None
        row = await self._require_session().scalar(
            select(DocumentAliasModel)
            .where(
                DocumentAliasModel.org_id == org_id,
                DocumentAliasModel.source_id.in_(sorted(set(source_ids))),
                DocumentAliasModel.provider_id == provider_id,
            )
            .order_by(DocumentAliasModel.created_at, DocumentAliasModel.id)
            .limit(1)
        )
        return _alias(row) if row is not None else None

    async def add(self, alias: DocumentAlias) -> None:
        """Insert; ``AliasConflict`` when another request paired the URI first."""
        try:
            async with self._require_session().begin_nested():
                await self._require_session().execute(
                    insert(DocumentAliasModel).values(
                        org_id=alias.org_id,
                        id=alias.id,
                        source_id=alias.source_id,
                        uri_key=alias.uri_key,
                        provider_id=alias.provider_id,
                        created_at=alias.created_at,
                        **attribution_columns(alias.reported_by, prefix=REPORTED_BY),
                    )
                )
        except IntegrityError as error:
            if _unique(error, "document_aliases_uri_uq"):
                raise AliasConflict from error
            raise

    async def list(
        self, org_id: uuid.UUID, source_id: uuid.UUID, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[DocumentAlias]:
        """By ``created_at``, then ``id`` (listDocumentAliases' ``x-baton-sort``); as of ``moment``, those then."""
        if moment is not None:
            rows, cursor = await keyset_as_of(
                self._require_session(),
                DocumentAliasModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.source_id == source_id),
                page,
                org_id=org_id,
                keys=[AsOfKey("created_at")],
            )
            return Page([_alias(row) for row in rows], cursor)
        order = sort("created_at", descending=False)
        after = position(page, DocumentAliasModel, org_id=org_id, sort_property="created_at")
        spec: Specification[DocumentAliasModel] = Specification(
            lambda root, statement: statement.where(root.org_id == org_id, root.source_id == source_id)
        )
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        return page_of(window, _alias, sort_property="created_at")


def _prefix_range(prefix: str) -> Any:
    """``'' → '(,)'``; ``'a/b' → '[a/b/,a/b0)'``: every path under the prefix, in the C collation."""
    if prefix == "":
        return func.baton.textrange(None, None, "()")
    return func.baton.textrange(prefix + "/", prefix + "0", "[)")


def _binding(row: SourceBindingModel, normalized_url: str) -> Binding:
    return Binding(
        id=row.id,
        org_id=row.org_id,
        project_id=row.project_id,
        source_id=row.source_id,
        path_prefix=row.path_prefix,
        created_at=row.created_at,
        normalized_url=normalized_url,
        unbound_at=row.unbound_at,
    )


def _with_source() -> Select[*tuple[Any, ...]]:
    return select(SourceBindingModel, SourceModel).join(
        SourceModel,
        and_(SourceModel.org_id == SourceBindingModel.org_id, SourceModel.id == SourceBindingModel.source_id),
    )


@repository
class SqlBindings(Repository[SourceBindingModel, tuple[uuid.UUID, uuid.UUID]], BindingRepository):
    async def get(self, org_id: uuid.UUID, binding_id: uuid.UUID) -> Binding | None:
        row = (
            await self._require_session().execute(
                _with_source().where(SourceBindingModel.org_id == org_id, SourceBindingModel.id == binding_id)
            )
        ).first()
        return _binding(row[0], row[1].normalized_url) if row is not None else None

    async def _bound_then(
        self, org_id: uuid.UUID, moment: Moment, where: Any, order_by: Any
    ) -> list[tuple[SourceBindingModel, SourceModel]]:
        """Bindings live at ``moment`` with their sources as they stood then, in ``order_by``'s order."""
        reader = AsOfReader(self._require_session())
        bindings = await reader.models(
            SourceBindingModel, moment, lambda t: and_(where(t), t.c.unbound_at.is_(None)), order_by=order_by
        )
        wanted = sorted({binding.source_id for binding in bindings})
        sources = {
            source.id: source
            for source in await reader.models(
                SourceModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(wanted))
            )
        }
        return [(binding, sources[binding.source_id]) for binding in bindings if binding.source_id in sources]

    async def live_for_project(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[BoundSource]:
        """Live bindings of a project with their sources, ordered by ``(created_at, id)``; as of ``moment``, those
        live then."""
        if moment is not None:
            pairs = await self._bound_then(
                org_id,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.project_id == project_id),
                lambda c: [c.created_at, c.id],
            )
            return [BoundSource(_binding(b, source.normalized_url), _source(source)) for b, source in pairs]
        rows = await self._require_session().execute(
            _with_source()
            .where(
                SourceBindingModel.org_id == org_id,
                SourceBindingModel.project_id == project_id,
                SourceBindingModel.unbound_at.is_(None),
            )
            .order_by(SourceBindingModel.created_at, SourceBindingModel.id)
        )
        return [BoundSource(_binding(row[0], row[1].normalized_url), _source(row[1])) for row in rows]

    async def live_for_source(
        self, org_id: uuid.UUID, source_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[Binding]:
        """Live bindings of a source by ``(path_prefix, id)``; as of ``moment``, those live then."""
        if moment is not None:
            pairs = await self._bound_then(
                org_id,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.source_id == source_id),
                lambda c: [c.path_prefix, c.id],
            )
            return [_binding(b, source.normalized_url) for b, source in pairs]
        rows = await self._require_session().execute(
            _with_source()
            .where(
                SourceBindingModel.org_id == org_id,
                SourceBindingModel.source_id == source_id,
                SourceBindingModel.unbound_at.is_(None),
            )
            .order_by(SourceBindingModel.path_prefix, SourceBindingModel.id)
        )
        return [_binding(row[0], row[1].normalized_url) for row in rows]

    async def live_with_source(self, org_id: uuid.UUID, source_id: uuid.UUID) -> SourceBindings | None:
        """The source, its live bindings by ``(path_prefix, id)`` and the access row and name of each project they
        bind, in one statement: a check's paths need all three, and their claims' views the source again."""
        rows = (
            await self._require_session().execute(
                select(
                    SourceModel,
                    SourceBindingModel,
                    ProjectModel.id,
                    ProjectModel.name,
                    ProjectModel.team_id,
                    ProjectModel.visibility,
                    ProjectModel.status,
                )
                .select_from(SourceModel)
                .outerjoin(
                    SourceBindingModel,
                    and_(
                        SourceBindingModel.org_id == SourceModel.org_id,
                        SourceBindingModel.source_id == SourceModel.id,
                        SourceBindingModel.unbound_at.is_(None),
                    ),
                )
                .outerjoin(
                    ProjectModel,
                    and_(
                        ProjectModel.org_id == SourceBindingModel.org_id,
                        ProjectModel.id == SourceBindingModel.project_id,
                    ),
                )
                .where(SourceModel.org_id == org_id, SourceModel.id == source_id)
                .order_by(SourceBindingModel.path_prefix, SourceBindingModel.id)
                .execution_options(populate_existing=True)
            )
        ).all()
        if not rows:
            return None
        source = _source(rows[0][0])
        bindings = [_binding(row[1], source.normalized_url) for row in rows if row[1] is not None]
        projects = {
            project_id: BoundProject(
                ProjectAccessRow(project_id, team_id, Visibility(visibility), ProjectStatus(status)), name
            )
            for _, _, project_id, name, team_id, visibility, status in rows
            if project_id is not None
        }
        return SourceBindings(source, bindings, projects)

    async def add(self, binding: Binding) -> None:
        """``BindingOverlap`` when ``source_bindings_disjoint`` refuses the prefix (23P01)."""
        try:
            await self._require_session().execute(
                insert(SourceBindingModel).values(
                    org_id=binding.org_id,
                    id=binding.id,
                    project_id=binding.project_id,
                    source_id=binding.source_id,
                    path_prefix=binding.path_prefix,
                    prefix_range=_prefix_range(binding.path_prefix),
                    created_at=binding.created_at,
                    unbound_at=binding.unbound_at,
                )
            )
        except IntegrityError as error:
            if sqlstate(error) == "23P01":
                raise BindingOverlap() from error
            raise

    async def save(self, binding: Binding) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """Stores ``unbound_at``."""
        await self._require_session().execute(
            update(SourceBindingModel)
            .where(SourceBindingModel.org_id == binding.org_id, SourceBindingModel.id == binding.id)
            .values(unbound_at=binding.unbound_at)
            .execution_options(synchronize_session=False)
        )


# -- grants and notes ---------------------------------------------------------------------------------------------
def _grant(row: ProjectGrantModel, texts: Mapping[uuid.UUID, TextField]) -> ProjectGrant:
    """A grant; ``texts`` holds the reason of its latest change (``_grants`` reads them)."""
    return ProjectGrant(
        org_id=row.org_id,
        project_id=row.project_id,
        member_id=row.member_id,
        role=ProjectRole(row.role),
        granted_by=row.granted_by,
        granted_at=row.granted_at,
        reason=texts.get(row.reason_text_id) if row.reason_text_id is not None else None,
    )


@repository
class SqlGrants(Repository[ProjectGrantModel, tuple[uuid.UUID, uuid.UUID, uuid.UUID]], GrantRepository):
    async def _grants(self, org_id: uuid.UUID, rows: Iterable[ProjectGrantModel]) -> list[ProjectGrant]:
        """The grants of ``rows`` with the reasons they were given with, read in one query."""
        found = list(rows)
        texts = await text_fields(self._require_session(), org_id, [row.reason_text_id for row in found])
        return [_grant(row, texts) for row in found]

    async def for_project(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[ProjectGrant]:
        """In ``listProjectGrants`` order: ``(granted_at, member)``; as of ``moment``, the grants then."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                ProjectGrantModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.project_id == project_id),
                order_by=lambda c: [c.granted_at, c.member_id],
            )
            return await self._grants(org_id, past)
        rows = await self._require_session().scalars(
            select(ProjectGrantModel)
            .where(ProjectGrantModel.org_id == org_id, ProjectGrantModel.project_id == project_id)
            .order_by(ProjectGrantModel.granted_at, ProjectGrantModel.member_id)
        )
        return await self._grants(org_id, rows)

    async def for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[ProjectGrant]:
        rows = await self._require_session().scalars(
            select(ProjectGrantModel)
            .where(ProjectGrantModel.org_id == org_id, ProjectGrantModel.member_id == member_id)
            .order_by(ProjectGrantModel.project_id)
        )
        return await self._grants(org_id, rows)

    async def get(self, org_id: uuid.UUID, project_id: uuid.UUID, member_id: uuid.UUID) -> ProjectGrant | None:
        row = await self._require_session().get(
            ProjectGrantModel, (org_id, project_id, member_id), populate_existing=True
        )
        return (await self._grants(org_id, [row]))[0] if row is not None else None

    async def put(self, grant: ProjectGrant) -> None:
        """Insert or replace the grant of ``(project, member)``, with the reason of this change."""
        await upsert(
            self._require_session(),
            _table(ProjectGrantModel),
            {
                "org_id": grant.org_id,
                "project_id": grant.project_id,
                "member_id": grant.member_id,
                "role": grant.role.value,
                "granted_by": grant.granted_by,
                "granted_at": grant.granted_at,
                "reason_text_id": text_id(grant.reason, "project_grants.reason_text_id"),
            },
            key=("org_id", "project_id", "member_id"),
        )

    async def remove(self, org_id: uuid.UUID, project_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        result = await self._require_session().execute(
            delete(ProjectGrantModel).where(
                ProjectGrantModel.org_id == org_id,
                ProjectGrantModel.project_id == project_id,
                ProjectGrantModel.member_id == member_id,
            )
        )
        return result.rowcount == 1  # type: ignore[attr-defined]


UPDATED_BY = "updated_by_"
CREATED_BY = "created_by_"


def _writer_columns(section: NoteSection | InitiativeSection) -> dict[str, Any]:
    """The writer's attribution, with the member the section names when it has no attribution (the text's author)."""
    columns = attribution_columns(section.updated_by, prefix=UPDATED_BY)
    if columns["updated_by_member_id"] is None:
        columns["updated_by_member_id"] = section.updated_by_member_id
    return columns


@repository
class SqlNotes(Repository[NoteSectionModel, tuple[uuid.UUID, uuid.UUID, str]], NoteRepository):
    async def _sections(self, org_id: uuid.UUID, rows: Sequence[NoteSectionModel]) -> list[NoteSection]:
        texts = await text_fields(self._require_session(), org_id, [row.text_id for row in rows])
        return [
            NoteSection(
                org_id=row.org_id,
                project_id=row.project_id,
                section=section_key(row.section),
                text=texts[row.text_id],
                version=row.version,
                updated_at=row.updated_at,
                updated_by=attribution_of(org_id, row, prefix=UPDATED_BY),
                title=row.title,
            )
            for row in rows
        ]

    async def sections(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[NoteSection]:
        """The sections written so far: purpose, current state, decisions and gotchas, links, then the sections of
        kind other by their first write (``created_at``, then the key); as of ``moment``, as they stood then."""
        if moment is not None:
            rows = await AsOfReader(self._require_session()).models(
                NoteSectionModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.project_id == project_id)
            )
        else:
            rows = list(
                await self._require_session().scalars(
                    select(NoteSectionModel).where(
                        NoteSectionModel.org_id == org_id, NoteSectionModel.project_id == project_id
                    )
                )
            )
        order = {row.section: (row.created_at, row.section) for row in rows}
        found = await self._sections(org_id, rows)

        def rank(section: NoteSection) -> tuple[int, Any]:
            named = section.section
            if isinstance(named, SectionName):
                return SECTION_ORDER.index(named), ()
            return len(SECTION_ORDER), order[named.value]

        return sorted(found, key=rank)

    async def section(self, org_id: uuid.UUID, project_id: uuid.UUID, section: SectionKey) -> NoteSection | None:
        row = await self._require_session().get(
            NoteSectionModel, (org_id, project_id, section.value), populate_existing=True
        )
        found = await self._sections(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def add(self, section: NoteSection) -> None:
        """``StaleVersion`` with the stored version when the section was written meanwhile."""
        session = self._require_session()
        wrote = await insert_if_absent(
            session,
            _table(NoteSectionModel),
            {
                "org_id": section.org_id,
                "project_id": section.project_id,
                "section": section.section.value,
                "text_id": required_text_id(section.text, "note_sections.text_id"),
                "version": section.version,
                "updated_at": section.updated_at,
                "title": section.title,
                **_writer_columns(section),
            },
            key=("org_id", "project_id", "section"),
        )
        if not wrote:
            stored = await session.scalar(
                select(NoteSectionModel.version).where(
                    NoteSectionModel.org_id == section.org_id,
                    NoteSectionModel.project_id == section.project_id,
                    NoteSectionModel.section == section.section.value,
                )
            )
            raise StaleVersion(int(stored or 0))

    async def save(self, section: NoteSection, *, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        await write_versioned(
            self._require_session(),
            NoteSectionModel,
            {"org_id": section.org_id, "project_id": section.project_id, "section": section.section.value},
            {
                "text_id": required_text_id(section.text, "note_sections.text_id"),
                "version": section.version,
                "updated_at": section.updated_at,
                "title": section.title,
                **_writer_columns(section),
            },
            based_on=based_on,
        )


# -- initiatives --------------------------------------------------------------------------------------------------
def _initiative(row: InitiativeModel, texts: Mapping[uuid.UUID, TextField]) -> Initiative:
    def text(value: uuid.UUID | None) -> TextField | None:
        return texts.get(value) if value is not None else None

    return Initiative(
        id=row.id,
        org_id=row.org_id,
        slug=row.slug,
        name=row.name,
        created_at=row.created_at,
        status=InitiativeStatus(row.status),
        goal=text(row.goal_text_id),
        scope_in=text(row.scope_in_text_id),
        scope_out=text(row.scope_out_text_id),
        current_state=text(row.current_state_text_id),
        imported=row.imported,
        version=row.version,
    )


def _initiative_values(initiative: Initiative) -> dict[str, Any]:
    return {
        "org_id": initiative.org_id,
        "id": initiative.id,
        "slug": initiative.slug,
        "name": initiative.name,
        "status": initiative.status.value,
        "goal_text_id": text_id(initiative.goal, "initiatives.goal_text_id"),
        "scope_in_text_id": text_id(initiative.scope_in, "initiatives.scope_in_text_id"),
        "scope_out_text_id": text_id(initiative.scope_out, "initiatives.scope_out_text_id"),
        "current_state_text_id": text_id(initiative.current_state, "initiatives.current_state_text_id"),
        "imported": initiative.imported,
        "created_at": initiative.created_at,
    }


def _workstream_values(workstream: Workstream) -> dict[str, Any]:
    return {
        "org_id": workstream.org_id,
        "initiative_id": workstream.initiative_id,
        "project_id": workstream.project_id,
        "workstream_owner_member_id": workstream.owner_member_id,
        "workstream_state": workstream.state.value,
        "next_step_text_id": text_id(workstream.next_step, "initiative_projects.next_step_text_id"),
        "joined_at": workstream.joined_at,
        "left_at": workstream.left_at,
    }


def _contract_values(contract: InitiativeContract) -> dict[str, Any]:
    return {
        "org_id": contract.org_id,
        "id": contract.id,
        "initiative_id": contract.initiative_id,
        "kind": contract.kind.value,
        "name": contract.name,
        "version_label": contract.version_label,
        "owner_project_id": contract.owner_project_id,
        "description_text_id": text_id(contract.description, "initiative_contracts.description_text_id"),
        "created_at": contract.created_at,
    }


def _risk_values(risk: Risk) -> dict[str, Any]:
    return {
        "org_id": risk.org_id,
        "id": risk.id,
        "initiative_id": risk.initiative_id,
        "title": risk.title,
        "likelihood": risk.likelihood.value,
        "impact": risk.impact.value,
        "status": risk.status.value,
        "mitigation_text_id": text_id(risk.mitigation, "initiative_risks.mitigation_text_id"),
        "created_at": risk.created_at,
    }


@repository
class SqlInitiatives(Repository[InitiativeModel, tuple[uuid.UUID, uuid.UUID]], InitiativeRepository):
    """Initiatives with their workstreams (``initiative_projects``), contracts and risks."""

    async def _initiatives(self, org_id: uuid.UUID, rows: Sequence[InitiativeModel]) -> list[Initiative]:
        texts = await text_fields(
            self._require_session(),
            org_id,
            [
                value
                for row in rows
                for value in (row.goal_text_id, row.scope_in_text_id, row.scope_out_text_id, row.current_state_text_id)
            ],
        )
        return [_initiative(row, texts) for row in rows]

    async def get(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Initiative | None:
        """The initiative; as of ``moment``, as it stood then (None when it did not exist then)."""
        if moment is not None:
            row = await AsOfReader(self._require_session()).one(
                InitiativeModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == initiative_id)
            )
        else:
            row = await self._require_session().get(InitiativeModel, (org_id, initiative_id), populate_existing=True)
        found = await self._initiatives(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def get_by_slug(self, org_id: uuid.UUID, slug: str) -> Initiative | None:
        """The initiative of this slug (``initiatives_slug_uq``): the devkit importer's key."""
        row = await self._require_session().scalar(
            select(InitiativeModel)
            .where(InitiativeModel.org_id == org_id, InitiativeModel.slug == slug)
            .execution_options(populate_existing=True)
        )
        found = await self._initiatives(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def add(self, initiative: Initiative) -> None:
        """``DuplicateRecord("/slug")`` when the slug is taken."""
        try:
            await self._require_session().execute(
                insert(InitiativeModel).values(**_initiative_values(initiative), version=initiative.version)
            )
        except IntegrityError as error:
            if _unique(error, "initiatives_slug_uq"):
                raise DuplicateRecord("/slug") from error
            raise

    async def save(self, initiative: Initiative, *, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        await write_versioned(
            self._require_session(),
            InitiativeModel,
            {"org_id": initiative.org_id, "id": initiative.id},
            {**_changes(_initiative_values(initiative), "org_id", "id", "created_at"), "version": initiative.version},
            based_on=based_on,
        )

    async def list(
        self, org_id: uuid.UUID, query: InitiativeQuery, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[Initiative]:
        """Initiatives with a live member project among the visible ones, by ``(name, id)`` (``listInitiatives``); as
        of ``moment``, those with a member project then, as they stood."""
        if not query.visible:
            return Page([], None)
        order = sort("name", descending=False)
        after = position(page, InitiativeModel, org_id=org_id, sort_property="name")
        visible = list(query.visible)
        members_of = [query.project_id] if query.project_id is not None else visible
        if moment is not None:
            reader = AsOfReader(self._require_session())

            def then(t: Any) -> Any:
                member = reader.exists(
                    InitiativeProjectModel,
                    moment,
                    lambda m: and_(
                        m.c.org_id == t.c.org_id,
                        m.c.initiative_id == t.c.id,
                        m.c.left_at.is_(None),
                        m.c.project_id.in_(members_of),
                        m.c.project_id.in_(visible),
                    ),
                    alias="member",
                )
                found: list[Any] = [t.c.org_id == org_id, member]
                if query.status is not None:
                    found.append(t.c.status == query.status)
                return and_(*found)

            rows, cursor = await keyset_as_of(
                self._require_session(), InitiativeModel, moment, then, page, org_id=org_id, keys=[AsOfKey("name")]
            )
            return Page(await self._initiatives(org_id, rows), cursor)

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            member = exists().where(
                InitiativeProjectModel.org_id == root.org_id,
                InitiativeProjectModel.initiative_id == root.id,
                InitiativeProjectModel.left_at.is_(None),
                InitiativeProjectModel.project_id.in_([query.project_id] if query.project_id is not None else visible),
                InitiativeProjectModel.project_id.in_(visible),
            )
            criteria: list[Any] = [root.org_id == org_id, member]
            if query.status is not None:
                criteria.append(root.status == query.status)
            return statement.where(*criteria)

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        found = {initiative.id: initiative for initiative in await self._initiatives(org_id, window.items)}
        return page_of(window, lambda row: found[row.id], sort_property="name")

    async def _workstreams(self, org_id: uuid.UUID, rows: Sequence[InitiativeProjectModel]) -> list[Workstream]:
        texts = await text_fields(self._require_session(), org_id, [row.next_step_text_id for row in rows])
        return [
            Workstream(
                org_id=row.org_id,
                initiative_id=row.initiative_id,
                project_id=row.project_id,
                joined_at=row.joined_at,
                owner_member_id=row.workstream_owner_member_id,
                state=WorkstreamState(row.workstream_state),
                next_step=texts.get(row.next_step_text_id) if row.next_step_text_id is not None else None,
                left_at=row.left_at,
                version=row.version,
            )
            for row in rows
        ]

    async def workstreams(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[Workstream]:
        """Every workstream, members and those that left, ordered by ``joined_at``; as of ``moment``, as they stood."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                InitiativeProjectModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.initiative_id == initiative_id),
                order_by=lambda c: [c.joined_at, c.project_id],
            )
            return await self._workstreams(org_id, past)
        rows = list(
            await self._require_session().scalars(
                select(InitiativeProjectModel)
                .where(InitiativeProjectModel.org_id == org_id, InitiativeProjectModel.initiative_id == initiative_id)
                .order_by(InitiativeProjectModel.joined_at, InitiativeProjectModel.project_id)
            )
        )
        return await self._workstreams(org_id, rows)

    async def workstream(self, org_id: uuid.UUID, initiative_id: uuid.UUID, project_id: uuid.UUID) -> Workstream | None:
        row = await self._require_session().get(
            InitiativeProjectModel, (org_id, initiative_id, project_id), populate_existing=True
        )
        found = await self._workstreams(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def add_workstream(self, workstream: Workstream) -> None:
        await self._require_session().execute(
            insert(InitiativeProjectModel).values(**_workstream_values(workstream), version=workstream.version)
        )

    async def save_workstream(self, workstream: Workstream, *, based_on: int) -> None:
        await write_versioned(
            self._require_session(),
            InitiativeProjectModel,
            {
                "org_id": workstream.org_id,
                "initiative_id": workstream.initiative_id,
                "project_id": workstream.project_id,
            },
            {
                **_changes(_workstream_values(workstream), "org_id", "initiative_id", "project_id", "joined_at"),
                "version": workstream.version,
            },
            based_on=based_on,
        )

    async def memberships(self, org_id: uuid.UUID) -> Sequence[tuple[uuid.UUID, uuid.UUID]]:
        """Every live ``(initiative_id, project_id)`` membership."""
        rows = await self._require_session().execute(
            select(InitiativeProjectModel.initiative_id, InitiativeProjectModel.project_id)
            .where(InitiativeProjectModel.org_id == org_id, InitiativeProjectModel.left_at.is_(None))
            .order_by(InitiativeProjectModel.initiative_id, InitiativeProjectModel.project_id)
        )
        return [(row[0], row[1]) for row in rows]

    async def initiatives_of_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[uuid.UUID]:
        """Initiatives the project is a live member of."""
        rows = await self._require_session().scalars(
            select(InitiativeProjectModel.initiative_id)
            .where(
                InitiativeProjectModel.org_id == org_id,
                InitiativeProjectModel.project_id == project_id,
                InitiativeProjectModel.left_at.is_(None),
            )
            .order_by(InitiativeProjectModel.initiative_id)
        )
        return list(rows)

    async def _contracts(self, org_id: uuid.UUID, rows: Sequence[InitiativeContractModel]) -> list[InitiativeContract]:
        texts = await text_fields(self._require_session(), org_id, [row.description_text_id for row in rows])
        return [
            InitiativeContract(
                id=row.id,
                org_id=row.org_id,
                initiative_id=row.initiative_id,
                kind=ContractKind(row.kind),
                name=row.name,
                version_label=row.version_label,
                owner_project_id=row.owner_project_id,
                created_at=row.created_at,
                description=texts.get(row.description_text_id) if row.description_text_id is not None else None,
                version=row.version,
            )
            for row in rows
        ]

    async def contracts(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[InitiativeContract]:
        """By ``(created_at, id)``; as of ``moment``, the contracts then."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                InitiativeContractModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.initiative_id == initiative_id),
                order_by=lambda c: [c.created_at, c.id],
            )
            return await self._contracts(org_id, past)
        rows = list(
            await self._require_session().scalars(
                select(InitiativeContractModel)
                .where(InitiativeContractModel.org_id == org_id, InitiativeContractModel.initiative_id == initiative_id)
                .order_by(InitiativeContractModel.created_at, InitiativeContractModel.id)
            )
        )
        return await self._contracts(org_id, rows)

    async def contract(self, org_id: uuid.UUID, contract_id: uuid.UUID) -> InitiativeContract | None:
        row = await self._require_session().get(InitiativeContractModel, (org_id, contract_id), populate_existing=True)
        found = await self._contracts(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def add_contract(self, contract: InitiativeContract) -> None:
        await self._require_session().execute(
            insert(InitiativeContractModel).values(**_contract_values(contract), version=contract.version)
        )

    async def save_contract(self, contract: InitiativeContract, *, based_on: int) -> None:
        await write_versioned(
            self._require_session(),
            InitiativeContractModel,
            {"org_id": contract.org_id, "id": contract.id},
            {**_changes(_contract_values(contract), "org_id", "id", "created_at"), "version": contract.version},
            based_on=based_on,
        )

    async def _risks(self, org_id: uuid.UUID, rows: Sequence[InitiativeRiskModel]) -> list[Risk]:
        texts = await text_fields(self._require_session(), org_id, [row.mitigation_text_id for row in rows])
        return [
            Risk(
                id=row.id,
                org_id=row.org_id,
                initiative_id=row.initiative_id,
                title=row.title,
                likelihood=Level(row.likelihood),
                impact=Level(row.impact),
                created_at=row.created_at,
                status=RiskStatus(row.status),
                mitigation=texts.get(row.mitigation_text_id) if row.mitigation_text_id is not None else None,
                version=row.version,
            )
            for row in rows
        ]

    async def risks(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[Risk]:
        """By ``(created_at, id)``; as of ``moment``, the risks then."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                InitiativeRiskModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.initiative_id == initiative_id),
                order_by=lambda c: [c.created_at, c.id],
            )
            return await self._risks(org_id, past)
        rows = list(
            await self._require_session().scalars(
                select(InitiativeRiskModel)
                .where(InitiativeRiskModel.org_id == org_id, InitiativeRiskModel.initiative_id == initiative_id)
                .order_by(InitiativeRiskModel.created_at, InitiativeRiskModel.id)
            )
        )
        return await self._risks(org_id, rows)

    async def risk(self, org_id: uuid.UUID, risk_id: uuid.UUID) -> Risk | None:
        row = await self._require_session().get(InitiativeRiskModel, (org_id, risk_id), populate_existing=True)
        found = await self._risks(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def add_risk(self, risk: Risk) -> None:
        await self._require_session().execute(
            insert(InitiativeRiskModel).values(**_risk_values(risk), version=risk.version)
        )

    async def save_risk(self, risk: Risk, *, based_on: int) -> None:
        await write_versioned(
            self._require_session(),
            InitiativeRiskModel,
            {"org_id": risk.org_id, "id": risk.id},
            {**_changes(_risk_values(risk), "org_id", "id", "created_at"), "version": risk.version},
            based_on=based_on,
        )

    async def lock(self, org_id: uuid.UUID, initiative_id: uuid.UUID) -> None:
        """The initiative row ``FOR UPDATE`` until the unit ends: a count of its sections of kind other taken under
        it (at most 30) cannot pass the limit with a concurrent first write."""
        await self._require_session().execute(
            select(InitiativeModel.id)
            .where(InitiativeModel.org_id == org_id, InitiativeModel.id == initiative_id)
            .with_for_update()
        )

    async def sections(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[InitiativeSection]:
        """Decisions and gotchas, links, then the sections of kind other by their first write (``created_at``, then
        the key); as of ``moment``, the sections as they stood then."""
        session = self._require_session()
        if moment is not None:
            rows = await AsOfReader(session).models(
                InitiativeSectionModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.initiative_id == initiative_id),
            )
        else:
            rows = list(
                await session.scalars(
                    select(InitiativeSectionModel)
                    .where(
                        InitiativeSectionModel.org_id == org_id, InitiativeSectionModel.initiative_id == initiative_id
                    )
                    .execution_options(populate_existing=True)
                )
            )
        texts = await text_fields(session, org_id, [row.text_id for row in rows])
        order = {row.section: (row.created_at, row.section) for row in rows}
        found = [
            InitiativeSection(
                org_id=row.org_id,
                initiative_id=row.initiative_id,
                section=section_key(row.section),
                text=texts[row.text_id],
                version=row.version,
                updated_at=row.updated_at,
                updated_by=attribution_of(org_id, row, prefix=UPDATED_BY),
                title=row.title,
            )
            for row in rows
        ]

        def rank(section: InitiativeSection) -> tuple[int, Any]:
            named = section.section
            if isinstance(named, SectionName):
                return SECTION_ORDER.index(named), ()
            return len(SECTION_ORDER), order[named.value]

        return sorted(found, key=rank)

    async def add_section(self, section: InitiativeSection) -> None:
        """``StaleVersion`` with the stored version when the section was written meanwhile."""
        session = self._require_session()
        wrote = await insert_if_absent(
            session,
            _table(InitiativeSectionModel),
            {
                "org_id": section.org_id,
                "initiative_id": section.initiative_id,
                "section": section.section.value,
                "text_id": required_text_id(section.text, "initiative_sections.text_id"),
                "version": section.version,
                "updated_at": section.updated_at,
                "title": section.title,
                **_writer_columns(section),
            },
            key=("org_id", "initiative_id", "section"),
        )
        if not wrote:
            stored = await session.scalar(
                select(InitiativeSectionModel.version).where(
                    InitiativeSectionModel.org_id == section.org_id,
                    InitiativeSectionModel.initiative_id == section.initiative_id,
                    InitiativeSectionModel.section == section.section.value,
                )
            )
            raise StaleVersion(int(stored or 0))

    async def save_section(self, section: InitiativeSection, *, based_on: int) -> None:
        await write_versioned(
            self._require_session(),
            InitiativeSectionModel,
            {"org_id": section.org_id, "initiative_id": section.initiative_id, "section": section.section.value},
            {
                "text_id": required_text_id(section.text, "initiative_sections.text_id"),
                "version": section.version,
                "updated_at": section.updated_at,
                "title": section.title,
                **_writer_columns(section),
            },
            based_on=based_on,
        )


# -- policies -----------------------------------------------------------------------------------------------------
def _reason_id(reason: TextField | None) -> uuid.UUID:
    """A stored policy version always has its reason (``reason_text_id`` is required)."""
    if reason is None:
        raise ValueError("a stored policy version has its reason")
    return required_text_id(reason, "policies.reason_text_id")


def _scope_of(project_id: uuid.UUID | None, root: Any = PolicyModel) -> Any:
    """The policy rows of the organization defaults (``None``) or of a project, over a model's or a table's columns."""
    return root.project_id.is_(None) if project_id is None else root.project_id == project_id


@repository
class SqlPolicies(Repository[PolicyModel, tuple[uuid.UUID, uuid.UUID]], PolicyRepository):
    """Coordination policy versions; version 1 (the R8.1 defaults) is implicit, so stored rows start at 2."""

    async def _versions(self, org_id: uuid.UUID, rows: Sequence[PolicyModel]) -> list[PolicyVersion]:
        texts = await text_fields(self._require_session(), org_id, [row.reason_text_id for row in rows])
        return [
            PolicyVersion(
                org_id=row.org_id,
                project_id=row.project_id,
                version=row.version,
                document=row.document,
                created_at=row.created_at,
                id=row.id,
                reason=texts.get(row.reason_text_id),
                created_by=attribution_of(org_id, row, prefix=CREATED_BY),
                stored=True,
            )
            for row in rows
        ]

    async def current(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, *, moment: Moment | None = None
    ) -> PolicyVersion | None:
        """The highest stored version of the organization defaults (``None``) or of a project's overrides; as of
        ``moment``, the highest stored by then."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                PolicyModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, _scope_of(project_id, t.c)),
                order_by=lambda c: [c.version.desc()],
                limit=1,
            )
            found = await self._versions(org_id, past)
            return found[0] if found else None
        row = await self._require_session().scalar(
            select(PolicyModel)
            .where(PolicyModel.org_id == org_id, _scope_of(project_id))
            .order_by(PolicyModel.version.desc())
            .limit(1)
        )
        found = await self._versions(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def current_documents(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> tuple[PolicyDocument | None, PolicyDocument | None]:
        """The highest stored version of the organization defaults and of ``project_id``'s overrides in one statement
        (an effective policy needs both), without their reasons."""
        scope = PolicyModel.project_id.is_(None)
        if project_id is not None:
            scope = or_(scope, PolicyModel.project_id == project_id)
        rows = await self._require_session().execute(
            select(PolicyModel.project_id, PolicyModel.version, PolicyModel.document)
            .where(PolicyModel.org_id == org_id, scope)
            .order_by(PolicyModel.project_id, PolicyModel.version.desc())
            .ext(distinct_on(PolicyModel.project_id))
        )
        found = {row.project_id: PolicyDocument(row.version, row.document) for row in rows}
        return found.get(None), (found.get(project_id) if project_id is not None else None)

    async def add(self, version: PolicyVersion) -> None:
        """Insert a version; ``StaleVersion`` with the stored version when ``(project, version)`` was stored
        meanwhile. The insert runs in a savepoint, so the unit can still read what is stored after a refusal."""
        session = self._require_session()
        try:
            async with session.begin_nested():
                await session.execute(
                    insert(PolicyModel).values(
                        org_id=version.org_id,
                        id=version.id if version.id is not None else uuid.uuid4(),
                        project_id=version.project_id,
                        version=version.version,
                        document=dict(version.document),
                        reason_text_id=_reason_id(version.reason),
                        created_at=version.created_at,
                        **attribution_columns(version.created_by, prefix=CREATED_BY),
                    )
                )
        except IntegrityError as error:
            if _unique(error, "policies_version_uq"):
                current = await self.current(version.org_id, version.project_id)
                raise StaleVersion(current.version if current is not None else 1) from error
            raise

    async def versions(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[PolicyVersion]:
        """Stored versions, newest first (``listPolicyVersions``); as of ``moment``, those stored by then."""
        if moment is not None:
            rows, cursor = await keyset_as_of(
                self._require_session(),
                PolicyModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, _scope_of(project_id, t.c)),
                page,
                org_id=org_id,
                keys=[AsOfKey("version", descending=True)],
            )
            return Page(await self._versions(org_id, rows), cursor)
        order = sort("version")
        after = position(page, PolicyModel, org_id=org_id, sort_property="version")
        spec: Specification[PolicyModel] = Specification(
            lambda root, q: q.where(root.org_id == org_id, _scope_of(project_id))
        )
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        found = {row.id: row for row in window.items}
        versions = {item.id: item for item in await self._versions(org_id, list(found.values()))}
        return page_of(window, lambda row: versions[row.id], sort_property="version")


@repository
class SqlDeliveryPolicies(Repository[DeliveryPolicyModel, tuple[uuid.UUID, uuid.UUID]], DeliveryPolicyRepository):
    """Delivery policies of a project or an initiative; no implicit version (404 until the first write)."""

    async def current(
        self,
        org_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        moment: Moment | None = None,
    ) -> DeliveryPolicy | None:
        """The highest stored version of the project's or initiative's delivery policy; as of ``moment``, the highest
        stored by then."""

        def owner(root: Any) -> Any:
            return root.project_id == project_id if project_id is not None else root.initiative_id == initiative_id

        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                DeliveryPolicyModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, owner(t.c)),
                order_by=lambda c: [c.version.desc()],
                limit=1,
            )
            row = past[0] if past else None
        else:
            row = await self._require_session().scalar(
                select(DeliveryPolicyModel)
                .where(DeliveryPolicyModel.org_id == org_id, owner(DeliveryPolicyModel))
                .order_by(DeliveryPolicyModel.version.desc())
                .limit(1)
            )
        if row is None:
            return None
        texts = await text_fields(self._require_session(), org_id, [row.reason_text_id])
        return DeliveryPolicy(
            id=row.id,
            org_id=row.org_id,
            project_id=row.project_id,
            initiative_id=row.initiative_id,
            version=row.version,
            document=row.document,
            sha256=document_sha256(row.document),
            created_at=row.created_at,
            reason=texts.get(row.reason_text_id),
            imported=row.imported,
        )

    async def add(self, policy: DeliveryPolicy) -> None:
        """Insert a version; ``StaleVersion`` when it was stored meanwhile."""
        try:
            await self._require_session().execute(
                insert(DeliveryPolicyModel).values(
                    org_id=policy.org_id,
                    id=policy.id,
                    project_id=policy.project_id,
                    initiative_id=policy.initiative_id,
                    version=policy.version,
                    document=dict(policy.document),
                    reason_text_id=_reason_id(policy.reason),
                    imported=policy.imported,
                    created_at=policy.created_at,
                )
            )
        except IntegrityError as error:
            if _unique(error, "delivery_policies_version_uq"):
                raise StaleVersion(policy.version) from error
            raise
