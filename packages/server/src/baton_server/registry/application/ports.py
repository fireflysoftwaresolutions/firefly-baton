"""Ports of the registry context (layout.md, "Ports per aggregate").

The Database engineer implements ``SchemaDocumentRepository`` and ``ItemTypeRepository`` in
``registry/adapters/persistence`` over ``schema_documents`` and ``item_types`` (data-model.md, "Schema registry and
item types"). The conventions of the other contexts hold: the caller's unit of work, the organization passed
explicitly, texts as ``TextField`` values written by ``*_text_id`` and read back with their body, ``Page`` results.
``ValidatorCache`` is the replica's cache of compiled validators (``validation.ReplicaValidatorCache``).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import AsOf
from baton_server.registry.domain.documents import SchemaDocument
from baton_server.registry.domain.item_types import ItemType
from baton_server.registry.domain.refs import Namespace, SchemaFamily, SchemaKind, SchemaRef
from baton_server.shared.kernel.errors import Conflict
from baton_server.shared.kernel.pagination import Page, PageRequest


class VersionTaken(Conflict):
    """Another publication took this version first (``schema_documents`` primary key): publish again."""

    def __init__(self, ref: SchemaRef) -> None:
        super().__init__(
            ProblemType.STALE_VERSION,
            f"{ref} was just published by another request; read the versions and publish again.",
        )


class ItemTypeTaken(Conflict):
    """A type key or prefix the organization already uses (``item_types`` primary key, ``item_types_prefix_uq``)."""

    def __init__(self, what: str) -> None:
        super().__init__(ProblemType.ITEM_TYPE_TAKEN, f"The {what} is already used by another type.")


@dataclass(frozen=True, slots=True)
class SchemaQuery:
    """Filters of ``listSchemas`` and ``listPlaybooks``. Documents of no project are listed to everyone; a project's
    documents (playbooks) only when the project is in ``projects``."""

    projects: frozenset[uuid.UUID]
    kind: SchemaKind | None = None
    namespace: Namespace | None = None
    name: str | None = None
    project_id: uuid.UUID | None = None
    """Only the documents of this project."""
    item_type: str | None = None
    """Only playbooks whose document serves this item type (``document->>'item_type'``)."""
    latest: bool = False
    """Only the newest version of each name that is not withdrawn."""


class SchemaDocumentRepository(Protocol):
    """With ``moment``, a read answers the versions as they stood at that past moment (ADR 0036): a version
    published later is missing and a later withdrawal is not written yet."""

    async def get(self, org_id: uuid.UUID, ref: SchemaRef, *, moment: AsOf | None = None) -> SchemaDocument | None: ...
    async def many(
        self, org_id: uuid.UUID, refs: Collection[SchemaRef], *, moment: AsOf | None = None
    ) -> Mapping[SchemaRef, SchemaDocument]:
        """The documents of these references that exist, in one query."""
        ...

    async def latest(
        self, org_id: uuid.UUID, family: SchemaFamily, *, current: bool = True, moment: AsOf | None = None
    ) -> SchemaDocument | None:
        """The highest version of the name; with ``current``, the highest that is not withdrawn
        (``schema_documents_latest_ix``)."""
        ...

    async def list(
        self, org_id: uuid.UUID, query: SchemaQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[SchemaDocument]:
        """Ordered by ``kind``, ``namespace``, ``name`` ascending, then ``version`` descending (listSchemas'
        ``x-baton-sort``); the cursor is that key tuple."""
        ...

    async def names(self, org_id: uuid.UUID, kinds: Collection[SchemaKind]) -> Mapping[SchemaKind, frozenset[str]]:
        """The names of every document of these kinds, either namespace, withdrawn or not: the definitions a new
        document may refer to."""
        ...

    async def add(self, document: SchemaDocument) -> None:
        """Insert the version; raises ``VersionTaken`` when its reference exists (never an update)."""
        ...

    async def add_missing(self, org_id: uuid.UUID, documents: Sequence[SchemaDocument]) -> Sequence[SchemaRef]:
        """Insert each document whose reference is missing (``ON CONFLICT DO NOTHING``) and answer the references
        inserted; an existing reference is never updated, so a release that changes a built-in ships a new version."""
        ...

    async def withdraw(self, document: SchemaDocument) -> bool:
        """Write ``withdrawn_at``, ``withdrawn_by_ref`` and ``withdraw_reason_text_id`` of a version not withdrawn
        yet (``WHERE withdrawn_at IS NULL``); False when another request withdrew it first."""
        ...

    async def organizations(self) -> Sequence[uuid.UUID]:
        """Every organization of the deployment (``baton_organizations()``, read before any is bound): the start
        loads the built-in documents into each."""
        ...


class ItemTypeRepository(Protocol):
    """With ``moment``, a read answers the types as they stood at that past moment (ADR 0036)."""

    async def get(self, org_id: uuid.UUID, key: str, *, moment: AsOf | None = None) -> ItemType | None: ...
    async def list(self, org_id: uuid.UUID, *, hidden: bool, moment: AsOf | None = None) -> Sequence[ItemType]:
        """Every type ordered by ``key`` (listItemTypes' ``x-baton-sort``); hidden ones only with ``hidden``."""
        ...

    async def add(self, item_type: ItemType) -> None:
        """Insert the type; raises ``ItemTypeTaken("key")`` or ``ItemTypeTaken("prefix")`` on a collision."""
        ...

    async def add_missing(self, org_id: uuid.UUID, item_types: Sequence[ItemType]) -> Sequence[str]:
        """Insert each built-in type whose key is missing (``ON CONFLICT DO NOTHING``); the keys inserted."""
        ...

    async def save(self, item_type: ItemType, *, based_on: int) -> None:
        """Update name, hidden, template_ref and version ``WHERE version = based_on``; ``StaleVersion`` otherwise."""
        ...


class CompiledSchema(Protocol):
    def errors(self, instance: Any) -> Sequence[tuple[str, str]]: ...


class ValidatorCache(Protocol):
    """Compiled validators per organization, reference and pointer on this replica; a published version never
    changes, so entries are never invalidated (ADR 0033, ADR 0038)."""

    def get(self, key: tuple[uuid.UUID | None, str, str]) -> CompiledSchema | None: ...
    def put(self, key: tuple[uuid.UUID | None, str, str], compiled: CompiledSchema) -> None: ...
