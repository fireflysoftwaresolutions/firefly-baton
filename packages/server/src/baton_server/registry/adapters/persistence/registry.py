"""The schema registry and item types on PostgreSQL (data-model.md, "Schema registry and item types"), as pyfly
``@repository`` classes implementing the registry's ports.

A published version is a row that never changes: :meth:`SqlSchemaDocuments.add` only inserts, ``add_missing``
inserts what is missing (``ON CONFLICT DO NOTHING``), and :meth:`SqlSchemaDocuments.withdraw` writes the withdrawal
once (``WHERE withdrawn_at IS NULL``); the trigger ``schema_documents_immutable`` refuses anything else, whatever code
writes. Lists page by keyset on their declared order, ``kind``, ``namespace`` and ``name`` ascending, then
``version`` descending: that tuple is unique in an organization, so it is the whole cursor.

Every read takes a past ``moment`` (ADR 0036): it reads ``schema_documents`` and ``item_types`` with their history
through ``AsOfReader``, with the same filters, order and cursor as the present, so a version published later is
missing, a later withdrawal is not written yet, and a type answers the name and template it had then.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import ColumnElement, Select, and_, or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from baton_server.registry.adapters.persistence.models import ItemTypeModel, SchemaDocumentModel
from baton_server.registry.application.ports import (
    ItemTypeRepository,
    ItemTypeTaken,
    SchemaDocumentRepository,
    SchemaQuery,
    VersionTaken,
)
from baton_server.registry.domain.documents import SchemaDocument
from baton_server.registry.domain.item_types import ItemType
from baton_server.registry.domain.refs import SchemaFamily, SchemaKind, SchemaRef
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from baton_server.shared.persistence.positions import AsOfReader, Moment
from baton_server.shared.persistence.records import text_fields, text_id, write_versioned
from baton_server.shared.persistence.retryable import sqlstate

_ORGANIZATIONS = text("SELECT baton.baton_organizations()")


def _violates(error: IntegrityError, constraint: str) -> bool:
    """Whether ``error`` is a unique violation (23505) of ``constraint``."""
    cause = getattr(error.orig, "__cause__", None)
    return sqlstate(error) == "23505" and constraint in (
        getattr(cause, "constraint_name", None),
        getattr(error.orig, "constraint_name", None),
    )


def _document(row: SchemaDocumentModel, texts: Mapping[uuid.UUID, TextField]) -> SchemaDocument:
    ref = SchemaRef.parse(row.ref)
    return SchemaDocument(
        id=row.ref,
        org_id=row.org_id,
        ref=ref,
        title=row.title,
        document=row.document,
        digest=bytes(row.digest),
        published_at=row.published_at,
        meta_ref=SchemaRef.maybe(row.meta_ref, pointer="/meta_ref"),
        project_id=row.project_id,
        published_by_member_id=row.published_by_member_id,
        reason=texts.get(row.reason_text_id) if row.reason_text_id is not None else None,
        withdrawn_at=row.withdrawn_at,
        withdrawn_by=SchemaRef.maybe(row.withdrawn_by_ref, pointer="/withdrawn_by"),
        withdraw_reason=(texts.get(row.withdraw_reason_text_id) if row.withdraw_reason_text_id is not None else None),
    )


def _document_values(document: SchemaDocument) -> dict[str, Any]:
    ref = document.ref
    return {
        "org_id": document.org_id,
        "ref": str(ref),
        "namespace": ref.namespace.value,
        "kind": ref.kind.value,
        "name": ref.name,
        "version": ref.version,
        "project_id": document.project_id,
        "title": document.title,
        "meta_ref": str(document.meta_ref) if document.meta_ref is not None else None,
        "document": dict(document.document),
        "digest": document.digest,
        "published_at": document.published_at,
        "published_by_member_id": document.published_by_member_id,
        "reason_text_id": text_id(document.reason, "schema_documents.reason_text_id"),
    }


def _cursor(document: SchemaDocument) -> Cursor:
    ref = document.ref
    return Cursor((ref.kind.value, ref.namespace.value, ref.name, ref.version), None)


def _after(page: PageRequest) -> tuple[str, str, str, int] | None:
    if page.after is None:
        return None
    keys = page.after.keys
    if (
        page.after.id is not None
        or len(keys) != 4
        or not all(isinstance(key, str) for key in keys[:3])
        or not isinstance(keys[3], int)
        or isinstance(keys[3], bool)
    ):
        raise ValidationFailed("The cursor is not one this API returned.", errors=[("/cursor", "invalid cursor")])
    kind, namespace, name, version = keys
    assert isinstance(version, int)  # noqa: S101 - checked above
    return str(kind), str(namespace), str(name), version


def _filters(c: Any, org_id: uuid.UUID, query: SchemaQuery) -> list[ColumnElement[bool]]:
    """``query``'s filters over the columns ``c`` of ``schema_documents`` (the model or a table of its versions)."""
    criteria: list[ColumnElement[bool]] = [
        c.org_id == org_id,
        or_(c.project_id.is_(None), c.project_id.in_(list(query.projects))),
    ]
    if query.project_id is not None:
        criteria.append(c.project_id == query.project_id)
    if query.kind is not None:
        criteria.append(c.kind == query.kind.value)
    if query.namespace is not None:
        criteria.append(c.namespace == query.namespace.value)
    if query.name is not None:
        criteria.append(c.name == query.name)
    if query.item_type is not None:
        criteria.append(c.document["item_type"].astext == query.item_type)
    if query.latest:
        criteria.append(c.withdrawn_at.is_(None))
    return criteria


def _beyond(c: Any, after: tuple[str, str, str, int]) -> ColumnElement[bool]:
    """The rows after the cursor's in ``kind``, ``namespace``, ``name`` ascending, ``version`` descending."""
    kind, namespace, name, version = after
    return or_(
        tuple_(c.kind, c.namespace, c.name) > tuple_(kind, namespace, name),
        and_(tuple_(c.kind, c.namespace, c.name) == tuple_(kind, namespace, name), c.version < version),
    )


def _ordered(c: Any) -> list[Any]:
    return [c.kind, c.namespace, c.name, c.version.desc()]


@repository
class SqlSchemaDocuments(Repository[SchemaDocumentModel, tuple[uuid.UUID, str]], SchemaDocumentRepository):
    """``SchemaDocumentRepository``: insert-only versions, withdrawn once."""

    async def _documents(self, org_id: uuid.UUID, rows: Sequence[SchemaDocumentModel]) -> list[SchemaDocument]:
        texts = await text_fields(
            self._require_session(),
            org_id,
            [value for row in rows for value in (row.reason_text_id, row.withdraw_reason_text_id)],
        )
        return [_document(row, texts) for row in rows]

    async def _rows(self, statement: Select[Any]) -> list[SchemaDocumentModel]:
        return list(await self._require_session().scalars(statement.execution_options(populate_existing=True)))

    async def _past(self, statement: Select[Any]) -> list[SchemaDocumentModel]:
        """The rows of an as_of statement over ``schema_documents``' columns, as transient models."""
        return [SchemaDocumentModel(**row._mapping) for row in await self._require_session().execute(statement)]

    async def get(self, org_id: uuid.UUID, ref: SchemaRef, *, moment: Moment | None = None) -> SchemaDocument | None:
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                SchemaDocumentModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.ref == str(ref))
            )
            found = await self._documents(org_id, [past] if past is not None else [])
            return found[0] if found else None
        documents = await self.many(org_id, [ref])
        return documents.get(ref)

    async def many(
        self, org_id: uuid.UUID, refs: Collection[SchemaRef], *, moment: Moment | None = None
    ) -> Mapping[SchemaRef, SchemaDocument]:
        """The documents of these references that exist, in one query on the primary key; as of ``moment``, as they
        stood then, from the rows and their history."""
        wanted = sorted({str(ref) for ref in refs})
        if not wanted:
            return {}
        if moment is not None:
            rows = await self._past(
                AsOfReader(self._require_session()).union(
                    SchemaDocumentModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.ref.in_(wanted))
                )
            )
        else:
            rows = await self._rows(
                select(SchemaDocumentModel).where(
                    SchemaDocumentModel.org_id == org_id, SchemaDocumentModel.ref.in_(wanted)
                )
            )
        return {document.ref: document for document in await self._documents(org_id, rows)}

    async def latest(
        self, org_id: uuid.UUID, family: SchemaFamily, *, current: bool = True, moment: Moment | None = None
    ) -> SchemaDocument | None:
        """The highest version of the name; with ``current``, the highest that is not withdrawn
        (``schema_documents_latest_ix``); as of ``moment``, the highest then."""

        def criteria(c: Any) -> list[ColumnElement[bool]]:
            found: list[ColumnElement[bool]] = [
                c.org_id == org_id,
                c.kind == family.kind.value,
                c.namespace == family.namespace.value,
                c.name == family.name,
            ]
            if current:
                found.append(c.withdrawn_at.is_(None))
            return found

        if moment is not None:
            rows = await AsOfReader(self._require_session()).models(
                SchemaDocumentModel,
                moment,
                lambda t: and_(*criteria(t.c)),
                order_by=lambda c: [c.version.desc()],
                limit=1,
            )
        else:
            rows = await self._rows(
                select(SchemaDocumentModel)
                .where(*criteria(SchemaDocumentModel))
                .order_by(SchemaDocumentModel.version.desc())
                .limit(1)
            )
        found = await self._documents(org_id, rows)
        return found[0] if found else None

    async def list(
        self, org_id: uuid.UUID, query: SchemaQuery, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[SchemaDocument]:
        """``listSchemas`` and ``listPlaybooks``: ordered by ``kind``, ``namespace``, ``name`` ascending, then
        ``version`` descending; a project's documents only when the project is in ``query.projects``. As of
        ``moment``, the versions valid then, the newest of each name chosen among them."""
        after = _after(page)
        if moment is not None:
            past = (
                AsOfReader(self._require_session())
                .union(SchemaDocumentModel, moment, lambda t: and_(*_filters(t.c, org_id, query)))
                .subquery("as_of")
            )
            if query.latest:
                past = (
                    select(past)
                    .ext(distinct_on(past.c.kind, past.c.namespace, past.c.name))
                    .order_by(*_ordered(past.c))
                    .subquery("newest")
                )
            bounds = [_beyond(past.c, after)] if after is not None else []
            rows = await self._past(select(past).where(*bounds).order_by(*_ordered(past.c)).limit(page.limit + 1))
            return page_of(await self._documents(org_id, rows), page, _cursor)
        model = SchemaDocumentModel
        criteria: list[Any] = _filters(model, org_id, query)
        if query.latest:
            newest = (
                select(model.ref)
                .where(*criteria)
                .ext(distinct_on(model.kind, model.namespace, model.name))
                .order_by(*_ordered(model))
            )
            criteria = [model.org_id == org_id, model.ref.in_(newest)]
        if after is not None:
            criteria.append(_beyond(model, after))
        rows = await self._rows(select(model).where(*criteria).order_by(*_ordered(model)).limit(page.limit + 1))
        return page_of(await self._documents(org_id, rows), page, _cursor)

    async def names(self, org_id: uuid.UUID, kinds: Collection[SchemaKind]) -> Mapping[SchemaKind, frozenset[str]]:
        """The names of every document of these kinds, either namespace, withdrawn or not."""
        found: dict[SchemaKind, set[str]] = {kind: set() for kind in kinds}
        if not found:
            return {}
        rows = await self._require_session().execute(
            select(SchemaDocumentModel.kind, SchemaDocumentModel.name)
            .where(
                SchemaDocumentModel.org_id == org_id,
                SchemaDocumentModel.kind.in_([kind.value for kind in found]),
            )
            .distinct()
        )
        for kind, name in rows:
            found[SchemaKind(kind)].add(name)
        return {kind: frozenset(names) for kind, names in found.items()}

    async def add(self, document: SchemaDocument) -> None:
        """Insert the version; ``VersionTaken`` when its reference (or its family and version) exists."""
        try:
            async with self._require_session().begin_nested():
                await self._require_session().execute(pg_insert(SchemaDocumentModel).values(_document_values(document)))
        except IntegrityError as error:
            if _violates(error, "schema_documents_pkey") or _violates(
                error, "schema_documents_org_id_namespace_kind_name_version_key"
            ):
                raise VersionTaken(document.ref) from error
            raise

    async def add_missing(self, org_id: uuid.UUID, documents: Sequence[SchemaDocument]) -> Sequence[SchemaRef]:
        """Insert each document whose reference is missing and answer the references inserted; an existing one is
        never updated."""
        if not documents:
            return []
        inserted = await self._require_session().scalars(
            pg_insert(SchemaDocumentModel)
            .values([_document_values(document) for document in documents if document.org_id == org_id])
            .on_conflict_do_nothing(index_elements=["org_id", "ref"])
            .returning(SchemaDocumentModel.ref)
        )
        return [SchemaRef.parse(ref) for ref in inserted]

    async def withdraw(self, document: SchemaDocument) -> bool:
        """Write the withdrawal of a version not withdrawn yet; False when another request withdrew it first."""
        if document.withdrawn_at is None or document.withdrawn_by is None:
            raise ValueError("withdraw needs the withdrawal's time and the fixed version")
        result = await self._require_session().execute(
            update(SchemaDocumentModel)
            .where(
                SchemaDocumentModel.org_id == document.org_id,
                SchemaDocumentModel.ref == str(document.ref),
                SchemaDocumentModel.withdrawn_at.is_(None),
            )
            .values(
                withdrawn_at=document.withdrawn_at,
                withdrawn_by_ref=str(document.withdrawn_by),
                withdraw_reason_text_id=text_id(document.withdraw_reason, "schema_documents.withdraw_reason_text_id"),
            )
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1  # type: ignore[attr-defined]

    async def organizations(self) -> Sequence[uuid.UUID]:
        """Every organization of the deployment (``baton_organizations()``)."""
        return [row[0] for row in await self._require_session().execute(_ORGANIZATIONS)]


def _item_type(row: ItemTypeModel) -> ItemType:
    return ItemType(
        id=row.key,
        org_id=row.org_id,
        key=row.key,
        name=row.name,
        prefix=row.prefix,
        built_in=row.built_in,
        template_ref=SchemaRef.parse(row.template_ref, pointer="/template_ref"),
        created_at=row.created_at,
        hidden=row.hidden,
        version=row.version,
    )


def _item_type_values(item_type: ItemType) -> dict[str, Any]:
    return {
        "org_id": item_type.org_id,
        "key": item_type.key,
        "name": item_type.name,
        "prefix": item_type.prefix,
        "built_in": item_type.built_in,
        "hidden": item_type.hidden,
        "template_ref": str(item_type.template_ref),
        "created_at": item_type.created_at,
        "version": item_type.version,
    }


@repository
class SqlItemTypes(Repository[ItemTypeModel, tuple[uuid.UUID, str]], ItemTypeRepository):
    """``ItemTypeRepository``: unique keys and prefixes per organization, saves checked by version."""

    async def get(self, org_id: uuid.UUID, key: str, *, moment: Moment | None = None) -> ItemType | None:
        """The type; as of ``moment``, the version valid then (None when it did not exist then)."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                ItemTypeModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.key == key)
            )
            return _item_type(past) if past is not None else None
        row = await self._require_session().get(ItemTypeModel, (org_id, key), populate_existing=True)
        return _item_type(row) if row is not None else None

    async def list(self, org_id: uuid.UUID, *, hidden: bool, moment: Moment | None = None) -> Sequence[ItemType]:
        """Every type by key; hidden ones only with ``hidden``; as of ``moment``, the types as they stood then."""

        def criteria(c: Any) -> list[ColumnElement[bool]]:
            return [c.org_id == org_id] if hidden else [c.org_id == org_id, c.hidden.is_(False)]

        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                ItemTypeModel, moment, lambda t: and_(*criteria(t.c)), order_by=lambda c: [c.key]
            )
            return [_item_type(row) for row in past]
        rows = await self._require_session().scalars(
            select(ItemTypeModel).where(*criteria(ItemTypeModel)).order_by(ItemTypeModel.key)
        )
        return [_item_type(row) for row in rows]

    @staticmethod
    def _taken(error: IntegrityError) -> ItemTypeTaken | None:
        if _violates(error, "item_types_pkey"):
            return ItemTypeTaken("key")
        if _violates(error, "item_types_prefix_uq"):
            return ItemTypeTaken("prefix")
        return None

    async def add(self, item_type: ItemType) -> None:
        """Insert the type; ``ItemTypeTaken("key")`` or ``ItemTypeTaken("prefix")`` on a collision."""
        try:
            async with self._require_session().begin_nested():
                await self._require_session().execute(pg_insert(ItemTypeModel).values(_item_type_values(item_type)))
        except IntegrityError as error:
            taken = self._taken(error)
            if taken is not None:
                raise taken from error
            raise

    async def add_missing(self, org_id: uuid.UUID, item_types: Sequence[ItemType]) -> Sequence[str]:
        """Insert each type whose key is missing; the keys inserted. A missing type whose prefix another type took
        raises ``ItemTypeTaken("prefix")``."""
        wanted = [item_type for item_type in item_types if item_type.org_id == org_id]
        if not wanted:
            return []
        try:
            async with self._require_session().begin_nested():
                inserted = await self._require_session().scalars(
                    pg_insert(ItemTypeModel)
                    .values([_item_type_values(item_type) for item_type in wanted])
                    .on_conflict_do_nothing(index_elements=["org_id", "key"])
                    .returning(ItemTypeModel.key)
                )
                return list(inserted)
        except IntegrityError as error:
            taken = self._taken(error)
            if taken is not None:
                raise taken from error
            raise

    async def save(self, item_type: ItemType, *, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """Update name, hidden, template_ref and version ``WHERE version = based_on``; ``StaleVersion`` otherwise."""
        await write_versioned(
            self._require_session(),
            ItemTypeModel,
            {"org_id": item_type.org_id, "key": item_type.key},
            {
                "name": item_type.name,
                "hidden": item_type.hidden,
                "template_ref": str(item_type.template_ref),
                "version": item_type.version,
            },
            based_on=based_on,
        )
