"""Research corpora and document aliases (R42.4, ADR 0031, ADR 0042 decision 8), in the unit the caller opened.

A source belongs to the projects it is bound to: a member who may see one of them reads its corpus entries and
aliases; a contributor of one of them adds and removes entries and reports aliases, and the entry goes on that
project's chain. Each write appends its journal entry in the same transaction.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass
from typing import Final

from pyfly.container import component, service

from baton_server.journal.application.api import AsOf, Journal
from baton_server.portfolio.application.access import ProjectAccess, require_scope
from baton_server.portfolio.application.ports import (
    BindingRepository,
    CorpusRepository,
    DocumentAliasRepository,
    SourceRepository,
)
from baton_server.portfolio.domain.corpus import AliasConflict, CorpusEntry, DocumentAlias
from baton_server.portfolio.domain.sources import Source, SourceKind, alias_key, refuse_credentials
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope

PROVIDER_ID: Final = re.compile(r"^(sharepoint|onedrive|gdrive|confluence|notion):\S{1,300}$")


@component
@dataclass(slots=True)
class SourceDeps:
    sources: SourceRepository
    bindings: BindingRepository
    corpus: CorpusRepository
    aliases: DocumentAliasRepository
    access: ProjectAccess
    journal: Journal
    clock: DatabaseClock


@dataclass(frozen=True, slots=True)
class DocumentIdentity:
    """Where a document lives among a project's registered libraries (ADR 0031 decisions 2 and 5): the documents
    source that holds it, how that library compares paths (``sensitive`` or ``insensitive``), the document's key in
    the library (its URI normalized, its path casefolded in a case-insensitive library), and the provider id the
    library's alias pairs with that key, when one was learned."""

    source_id: uuid.UUID
    path_case: str
    uri_key: str
    provider_id: str | None


@dataclass(frozen=True, slots=True)
class CorpusListing:
    version: int
    page: Page[CorpusEntry]


@service
class SourceService:
    def __init__(self, deps: SourceDeps) -> None:
        self._d = deps

    async def _bound(
        self, principal: Principal, source_id: uuid.UUID, needed: ProjectRole, scope: Scope, *, write: bool = False
    ) -> tuple[Source, uuid.UUID]:
        """The source and the first project it is bound to where the caller holds ``needed``; 404 when the caller
        sees none of its projects, 403 below ``needed``."""
        source = await self._d.sources.get(principal.org_id, source_id)
        bindings = await self._d.bindings.live_for_source(principal.org_id, source_id) if source else []
        roles = await self._d.access.roles(principal)
        visible = [b for b in sorted(bindings, key=lambda b: (b.created_at, b.id)) if b.project_id in roles]
        if source is None or not visible:
            raise NotFound("source")
        require_scope(principal, scope)
        allowed = [b.project_id for b in visible if roles[b.project_id].at_least(needed)]
        if not allowed:
            raise Forbidden(f"This needs the {needed.value} role on a project the source is bound to.")
        if write:
            project, _ = await self._d.access.require(principal, allowed[0], needed, scope=scope)
            project.ensure_writable()
        return source, allowed[0]

    async def _corpus(
        self, principal: Principal, source_id: uuid.UUID, needed: ProjectRole, scope: Scope, *, write: bool = False
    ) -> tuple[Source, uuid.UUID]:
        source, project_id = await self._bound(principal, source_id, needed, scope, write=write)
        if source.kind is not SourceKind.CORPUS or source.corpus_version is None:
            raise NotFound("corpus")
        return source, project_id

    async def _record(self, principal: Principal, project_id: uuid.UUID, events: list[DomainEvent]) -> None:
        await self._d.journal.record(
            principal.org_id, ChainRef.project(project_id), events, principal.attribution(), project_id=project_id
        )

    # -- corpus entries ------------------------------------------------------------------------------------------

    async def entries(
        self,
        principal: Principal,
        source_id: uuid.UUID,
        *,
        version: int | None,
        page: PageRequest,
        moment: AsOf | None = None,
    ) -> CorpusListing:
        """``listCorpusEntries``: the list of the corpus at ``version``, its current one by default; as of ``moment``,
        at most the version the corpus had then, its version then by default (a corpus version is a past moment of
        its own)."""
        source, _ = await self._corpus(principal, source_id, ProjectRole.VIEWER, Scope.READ)
        if moment is not None:
            past = await self._d.sources.get(principal.org_id, source_id, moment=moment)
            if past is None or past.corpus_version is None:
                raise NotFound.did_not_exist("corpus", moment.committed_at)
            source = past
        current = source.corpus_version or 1
        chosen = current if version is None else version
        if not 1 <= chosen <= current:
            raise ValidationFailed(
                f"The corpus is at version {current}.",
                errors=[("/corpus_version", f"the corpus is at version {current}")],
            )
        return CorpusListing(chosen, await self._d.corpus.entries(principal.org_id, source_id, chosen, page))

    async def add_entry(
        self,
        principal: Principal,
        source_id: uuid.UUID,
        *,
        uri: str | None,
        result_id: uuid.UUID | None,
        title: str,
        retrieved_at: dt.datetime,
    ) -> CorpusEntry:
        """``addCorpusEntry``: the corpus moves to its next version, which the entry is added in."""
        _, project_id = await self._corpus(principal, source_id, ProjectRole.CONTRIBUTOR, Scope.WORK, write=True)
        if uri is not None:
            refuse_credentials(SourceKind.URI, uri, "/uri")
        if (uri is None) == (result_id is None):
            raise ValidationFailed(
                "A corpus entry is a URI or a document version.", errors=[("/uri", "exactly one of uri and result")]
            )
        version = await self._d.corpus.advance_version(principal.org_id, source_id)
        entry, events = CorpusEntry.add(
            id=uuid7(),
            org_id=principal.org_id,
            source_id=source_id,
            version=version,
            uri=uri,
            result_id=result_id,
            title=title,
            retrieved_at=retrieved_at,
            by=principal.attribution(),
            now=await self._d.clock.now(),
        )
        await self._d.corpus.add(entry)
        await self._record(principal, project_id, events)
        return entry

    async def remove_entry(self, principal: Principal, source_id: uuid.UUID, entry_id: uuid.UUID) -> None:
        """``removeCorpusEntry``: the corpus moves to its next version, which the entry is no longer in; it stays in
        every version before."""
        _, project_id = await self._corpus(principal, source_id, ProjectRole.CONTRIBUTOR, Scope.WORK, write=True)
        entry = await self._d.corpus.get(principal.org_id, entry_id)
        if entry is None or entry.source_id != source_id:
            raise NotFound("corpus entry")
        if not entry.live:
            raise TransitionNotAllowed("corpus entry", "removed", "remove", [])
        events = entry.remove(version=await self._d.corpus.advance_version(principal.org_id, source_id))
        await self._d.corpus.save(entry)
        await self._record(principal, project_id, events)

    # -- document aliases ----------------------------------------------------------------------------------------

    async def report_alias(
        self, principal: Principal, source_id: uuid.UUID, *, uri: str, provider_id: str
    ) -> DocumentAlias:
        """``reportDocumentAlias``: the pairing is learned once; a URI that already names another provider id
        answers 409 ``alias-conflict``."""
        source, project_id = await self._bound(principal, source_id, ProjectRole.CONTRIBUTOR, Scope.WORK, write=True)
        if source.kind is not SourceKind.DOCUMENTS:
            raise ValidationFailed(
                "Aliases are learned for document libraries.", errors=[("/uri", "not a documents source")]
            )
        if not PROVIDER_ID.match(provider_id):
            raise ValidationFailed(
                "A provider id is <provider>:<id> of SharePoint, OneDrive, Google Drive, Confluence or Notion.",
                errors=[("/provider_id", "not a provider id")],
            )
        refuse_credentials(SourceKind.DOCUMENTS, uri, "/uri")
        key = alias_key(source, uri)
        known = await self._d.aliases.by_uri(principal.org_id, source_id, key)
        if known is not None:
            if known.provider_id != provider_id:
                raise AliasConflict
            return known
        alias = DocumentAlias(
            id=uuid7(),
            org_id=principal.org_id,
            source_id=source_id,
            uri_key=key,
            provider_id=provider_id,
            reported_by=principal.attribution(),
            created_at=await self._d.clock.now(),
        )
        await self._d.aliases.add(alias)
        await self._record(principal, project_id, [alias.learned()])
        return alias

    async def document_identity(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, uri: str | None = None, provider_id: str | None = None
    ) -> DocumentIdentity | None:
        """The project's documents library that holds the document a URI or a provider id names, in the order the
        libraries were bound (the first that holds it); None when none does or the provider id is unknown."""
        if (uri is None) == (provider_id is None):
            raise ValidationFailed("Name the document by its URI or its provider id.", errors=[("/uri", "one of")])
        libraries = [
            bound.source
            for bound in await self._d.bindings.live_for_project(org_id, project_id)
            if bound.source.kind is SourceKind.DOCUMENTS
        ]
        if provider_id is not None:
            alias = await self._d.aliases.by_provider_id(org_id, [source.id for source in libraries], provider_id)
            if alias is None:
                return None
            source = next(source for source in libraries if source.id == alias.source_id)
            return DocumentIdentity(source.id, source.path_case.value, alias.uri_key, alias.provider_id)
        for source in libraries:
            try:
                key = alias_key(source, uri or "")
            except ValidationFailed:
                continue
            alias = await self._d.aliases.by_uri(org_id, source.id, key)
            return DocumentIdentity(source.id, source.path_case.value, key, alias.provider_id if alias else None)
        return None

    async def aliases_of(
        self, principal: Principal, source_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[DocumentAlias]:
        """``listDocumentAliases``; as of ``moment``, the aliases reported by then."""
        await self._bound(principal, source_id, ProjectRole.VIEWER, Scope.READ)
        if moment is not None and await self._d.sources.get(principal.org_id, source_id, moment=moment) is None:
            raise NotFound.did_not_exist("source", moment.committed_at)
        return await self._d.aliases.list(principal.org_id, source_id, page, moment=moment)
