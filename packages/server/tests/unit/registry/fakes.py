"""In-memory registry ports with the database's rules: insert-only versions, one withdrawal, unique type keys and
prefixes, version checks, listSchemas' order (kind, namespace, name ascending, version descending)."""

from __future__ import annotations

import copy
import datetime as dt
import functools
import uuid
from collections.abc import Collection, Mapping, Sequence

from baton_server.configuration import BatonProperties
from baton_server.journal.application.api import AsOf, Journal
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.registry.application.api import RegistryApi
from baton_server.registry.application.ports import ItemTypeTaken, SchemaQuery, VersionTaken
from baton_server.registry.application.services import BuiltInCatalog, RegistryDeps, RegistryService
from baton_server.registry.application.validation import ReplicaValidatorCache
from baton_server.registry.domain.documents import SchemaDocument
from baton_server.registry.domain.item_types import ItemType
from baton_server.registry.domain.refs import SchemaFamily, SchemaKind, SchemaRef
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of


def _present(moment: AsOf | None) -> None:
    """These fakes keep no versions: a past read runs on PostgreSQL (the integration suite)."""
    if moment is not None:
        raise RuntimeError("the in-memory registry keeps no versions; read the past on PostgreSQL")


def _order(document: SchemaDocument) -> tuple[str, str, str, int]:
    return (document.ref.kind.value, document.ref.namespace.value, document.ref.name, -document.ref.version)


def _cursor(document: SchemaDocument) -> Cursor:
    kind, namespace, name, version = _order(document)
    return Cursor((kind, namespace, name, version), None)


class MemorySchemaDocuments:
    def __init__(self, organizations: Sequence[uuid.UUID] = ()) -> None:
        self.rows: dict[tuple[uuid.UUID, str], SchemaDocument] = {}
        self.orgs = list(organizations)
        self.writes = 0

    async def get(self, org_id: uuid.UUID, ref: SchemaRef, *, moment: AsOf | None = None) -> SchemaDocument | None:
        _present(moment)
        found = self.rows.get((org_id, str(ref)))
        return copy.deepcopy(found) if found is not None else None

    async def many(
        self, org_id: uuid.UUID, refs: Collection[SchemaRef], *, moment: AsOf | None = None
    ) -> Mapping[SchemaRef, SchemaDocument]:
        _present(moment)
        return {ref: copy.deepcopy(self.rows[(org_id, str(ref))]) for ref in refs if (org_id, str(ref)) in self.rows}

    async def latest(
        self, org_id: uuid.UUID, family: SchemaFamily, *, current: bool = True, moment: AsOf | None = None
    ) -> SchemaDocument | None:
        _present(moment)
        versions = [
            row
            for (org, _), row in self.rows.items()
            if org == org_id and row.ref.family == family and not (current and row.withdrawn)
        ]
        return copy.deepcopy(max(versions, key=lambda row: row.ref.version)) if versions else None

    async def list(
        self, org_id: uuid.UUID, query: SchemaQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[SchemaDocument]:
        _present(moment)
        rows = [row for (org, _), row in self.rows.items() if org == org_id]
        rows = [row for row in rows if row.project_id is None or row.project_id in query.projects]
        if query.project_id is not None:
            rows = [row for row in rows if row.project_id == query.project_id]
        if query.kind is not None:
            rows = [row for row in rows if row.ref.kind is query.kind]
        if query.namespace is not None:
            rows = [row for row in rows if row.ref.namespace is query.namespace]
        if query.name is not None:
            rows = [row for row in rows if row.ref.name == query.name]
        if query.item_type is not None:
            rows = [row for row in rows if row.document.get("item_type") == query.item_type]
        if query.latest:
            newest: dict[SchemaFamily, SchemaDocument] = {}
            for row in rows:
                if not row.withdrawn and (
                    row.ref.family not in newest or row.ref.version > newest[row.ref.family].ref.version
                ):
                    newest[row.ref.family] = row
            rows = list(newest.values())
        rows.sort(key=_order)
        if page.after is not None:
            after = page.after.keys
            rows = [row for row in rows if _order(row) > tuple(after)]
        return page_of([copy.deepcopy(row) for row in rows[: page.limit + 1]], page, _cursor)

    async def names(self, org_id: uuid.UUID, kinds: Collection[SchemaKind]) -> Mapping[SchemaKind, frozenset[str]]:
        found: dict[SchemaKind, set[str]] = {kind: set() for kind in kinds}
        for (org, _), row in self.rows.items():
            if org == org_id and row.ref.kind in found:
                found[row.ref.kind].add(row.ref.name)
        return {kind: frozenset(names) for kind, names in found.items()}

    async def add(self, document: SchemaDocument) -> None:
        key = (document.org_id, str(document.ref))
        if key in self.rows:
            raise VersionTaken(document.ref)
        self.rows[key] = copy.deepcopy(document)
        self.writes += 1

    async def add_missing(self, org_id: uuid.UUID, documents: Sequence[SchemaDocument]) -> Sequence[SchemaRef]:
        inserted: list[SchemaRef] = []
        for document in documents:
            key = (org_id, str(document.ref))
            if key not in self.rows:
                self.rows[key] = copy.deepcopy(document)
                inserted.append(document.ref)
        self.writes += len(inserted)
        return inserted

    async def withdraw(self, document: SchemaDocument) -> bool:
        stored = self.rows[(document.org_id, str(document.ref))]
        if stored.withdrawn:
            return False
        stored.withdrawn_at = document.withdrawn_at
        stored.withdrawn_by = document.withdrawn_by
        stored.withdraw_reason = document.withdraw_reason
        self.writes += 1
        return True

    async def organizations(self) -> Sequence[uuid.UUID]:
        return list(self.orgs)


class MemoryItemTypes:
    def __init__(self) -> None:
        self.rows: dict[tuple[uuid.UUID, str], ItemType] = {}

    async def get(self, org_id: uuid.UUID, key: str, *, moment: AsOf | None = None) -> ItemType | None:
        _present(moment)
        found = self.rows.get((org_id, key))
        return copy.deepcopy(found) if found is not None else None

    async def list(self, org_id: uuid.UUID, *, hidden: bool, moment: AsOf | None = None) -> Sequence[ItemType]:
        _present(moment)
        rows = sorted((row for (org, _), row in self.rows.items() if org == org_id), key=lambda row: row.key)
        return [copy.deepcopy(row) for row in rows if hidden or not row.hidden]

    def _taken(self, item_type: ItemType) -> None:
        if (item_type.org_id, item_type.key) in self.rows:
            raise ItemTypeTaken("key")
        if any(org == item_type.org_id and row.prefix == item_type.prefix for (org, _), row in self.rows.items()):
            raise ItemTypeTaken("prefix")

    async def add(self, item_type: ItemType) -> None:
        self._taken(item_type)
        self.rows[(item_type.org_id, item_type.key)] = copy.deepcopy(item_type)

    async def add_missing(self, org_id: uuid.UUID, item_types: Sequence[ItemType]) -> Sequence[str]:
        added: list[str] = []
        for item_type in item_types:
            if (org_id, item_type.key) not in self.rows:
                self._taken(item_type)
                self.rows[(org_id, item_type.key)] = copy.deepcopy(item_type)
                added.append(item_type.key)
        return added

    async def save(self, item_type: ItemType, *, based_on: int) -> None:
        stored = self.rows[(item_type.org_id, item_type.key)]
        if stored.version != based_on:
            raise StaleVersion(stored.version)
        self.rows[(item_type.org_id, item_type.key)] = copy.deepcopy(item_type)


@functools.cache
def built_ins() -> BuiltInCatalog:
    """This release's built-in documents, read once per test session."""
    catalog = BuiltInCatalog(BatonProperties(profile="test", public_url="http://127.0.0.1:8080"))
    catalog.load()
    return catalog


def seeded_registry(org_id: uuid.UUID, portfolio: PortfolioApi, journal: Journal, clock: DatabaseClock) -> RegistryApi:
    """A ``RegistryApi`` over in-memory repositories that already hold the organization's built-in documents and
    item types, as the start leaves them (without their journal entries, which the registry's own tests check)."""
    documents, item_types = MemorySchemaDocuments([org_id]), MemoryItemTypes()
    now = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
    for built in built_ins().built_ins.documents:
        documents.rows[(org_id, str(built.ref))] = SchemaDocument.built_in(
            org_id=org_id, ref=built.ref, title=built.title, document=built.document, now=now, meta_ref=built.meta_ref
        )
    for built in built_ins().built_ins.item_types:
        item_type, _ = ItemType.create(
            org_id=org_id, key=built.key, name=built.name, prefix=built.prefix, template_ref=built.template_ref,
            now=now, built_in=True,
        )  # fmt: skip
        item_types.rows[(org_id, built.key)] = item_type
    deps = RegistryDeps(documents, item_types, ReplicaValidatorCache(), built_ins(), portfolio, journal, clock)
    return RegistryApi(RegistryService(deps))
