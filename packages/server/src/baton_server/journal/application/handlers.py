"""The journal's query handlers on pyfly's buses.

Each is one unit of work. The list and read queries are read-only; ``verifyJournal`` reads one ``REPEATABLE READ``
snapshot, so the walk, the head and the checkpoints agree; ``exportJournal`` reads the same kind of snapshot and
writes its export checkpoint in it, then answers every line (the stream is written after the unit commits).

``as_of`` on the journal's reads is refused with 422 ``validation`` until the journal's positions answer it (ADR
0036): a current answer to a past question would mislead.
"""

from __future__ import annotations

import uuid

from pyfly.container import service
from pyfly.cqrs import QueryHandler, query_handler
from pyfly.data import Isolation, transactional

from baton_protocol.paths import InvalidPathError, path_key, validate_wire_path
from baton_protocol.problems import ProblemType
from baton_server.journal.application.bodies import JournalBodies, chain_body, checkpoint_body, verification_body
from baton_server.journal.application.commands import (
    Body,
    ExportJournal,
    GetJournalEntry,
    Lines,
    ListChains,
    ListCheckpoints,
    ListJournalEntries,
    VerifyJournal,
)
from baton_server.journal.application.ports import EntryQuery
from baton_server.journal.application.services import JournalService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest

NO_ITEM = uuid.UUID(int=0)
"""An item filter that names no item matches nothing: no record id is the nil UUID."""


def refuse_as_of(as_of: str | None) -> None:
    if as_of is not None:
        raise ValidationFailed(
            "as_of is not answered for the journal yet; read the current journal or export a chain by sequence.",
            errors=[("/query/as_of", "not supported")],
            slug=ProblemType.VALIDATION,
        )


def _trust(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return TrustLevel(value).value
    except ValueError:
        raise ValidationFailed(
            "trust is one of the contract's trust levels.", errors=[("/query/trust", "enum")]
        ) from None


def _path_key(path: str | None) -> str | None:
    if path is None:
        return None
    try:
        validate_wire_path(path)
    except InvalidPathError as error:
        raise ValidationFailed(
            error.detail, errors=[("/query/path", error.reason)], slug=ProblemType.INVALID_PATH
        ) from None
    return "/".join(path_key(path))


@query_handler
@service
class ListJournalEntriesHandler(QueryHandler[ListJournalEntries, Body]):
    def __init__(self, journal: JournalService, bodies: JournalBodies) -> None:
        super().__init__()
        self._journal = journal
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: ListJournalEntries) -> Body:
        refuse_as_of(query.as_of)
        page = PageRequest.of(query.limit, query.cursor)
        principal = query.principal
        item_id = None
        if query.item is not None:
            item_id = await self._journal.item_id(principal.org_id, query.item) or NO_ITEM
        entry_query = EntryQuery(
            chain_id=query.chain_id,
            project_id=query.project_id,
            subject_type="result" if query.result_id is not None else None,
            subject_id=str(query.result_id) if query.result_id is not None else None,
            member_id=query.member_id,
            agent_id=query.agent_id,
            device_id=query.device_id,
            session_id=query.session_id,
            item_id=item_id,
            type_prefixes=(query.type,) if query.type else (),
            path_key=_path_key(query.path),
            source_id=query.source_id,
            since=query.since,
            until=query.until,
            trust=_trust(query.trust),
        )
        found = await self._journal.list_entries(
            principal, entry_query, page, filters=query.filters, reason_header=query.access_reason
        )
        return await self._bodies.entry_page(principal.org_id, found)


@query_handler
@service
class GetJournalEntryHandler(QueryHandler[GetJournalEntry, Body]):
    def __init__(self, journal: JournalService, bodies: JournalBodies) -> None:
        super().__init__()
        self._journal = journal
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: GetJournalEntry) -> Body:
        refuse_as_of(query.as_of)
        entry = await self._journal.get_entry(query.principal, query.entry_id)
        return await self._bodies.entry(query.principal.org_id, entry)


@query_handler
@service
class ListChainsHandler(QueryHandler[ListChains, Body]):
    def __init__(self, journal: JournalService) -> None:
        super().__init__()
        self._journal = journal

    @transactional(read_only=True)
    async def do_handle(self, query: ListChains) -> Body:
        refuse_as_of(query.as_of)
        principal = query.principal
        found = await self._journal.list_chains(principal, PageRequest.of(query.limit, query.cursor))
        latest = await self._journal.latest_checkpoints(principal.org_id, [chain.id for chain in found.items])
        return {
            "items": [chain_body(chain, latest.get(chain.id)) for chain in found.items],
            "next_cursor": found.next_cursor,
        }


@query_handler
@service
class ListCheckpointsHandler(QueryHandler[ListCheckpoints, Body]):
    def __init__(self, journal: JournalService) -> None:
        super().__init__()
        self._journal = journal

    @transactional(read_only=True)
    async def do_handle(self, query: ListCheckpoints) -> Body:
        refuse_as_of(query.as_of)
        found = await self._journal.list_checkpoints(
            query.principal, query.chain_id, PageRequest.of(query.limit, query.cursor)
        )
        return {"items": [checkpoint_body(item) for item in found.items], "next_cursor": found.next_cursor}


@query_handler
@service
class VerifyJournalHandler(QueryHandler[VerifyJournal, Body]):
    def __init__(self, journal: JournalService) -> None:
        super().__init__()
        self._journal = journal

    @transactional(isolation=Isolation.REPEATABLE_READ, read_only=True)
    async def do_handle(self, query: VerifyJournal) -> Body:
        principal = query.principal
        if query.from_seq is not None and query.to_seq is not None and query.from_seq > query.to_seq:
            raise ValidationFailed("from_seq is at most to_seq.", errors=[("/from_seq", "after to_seq")])
        if query.chain_id is not None and query.project_id is None:
            chain_id = query.chain_id
        elif query.project_id is not None and query.chain_id is None:
            chain_id = (await self._journal.project_chain(principal, query.project_id)).id
        else:
            raise ValidationFailed(
                "Name the chain or the project to verify, not both.",
                errors=[("/chain", "exactly one of chain and project")],
            )
        result = await self._journal.verify(principal, chain_id, to_seq=query.to_seq)
        return verification_body(chain_id, result, await self._journal.now())


@query_handler
@service
class ExportJournalHandler(QueryHandler[ExportJournal, Lines]):
    def __init__(self, journal: JournalService) -> None:
        super().__init__()
        self._journal = journal

    @transactional(isolation=Isolation.REPEATABLE_READ)
    async def do_handle(self, query: ExportJournal) -> Lines:
        if query.from_seq is not None and query.to_seq is not None and query.from_seq > query.to_seq:
            raise ValidationFailed("from_seq is at most to_seq.", errors=[("/query/from_seq", "after to_seq")])
        lines = await self._journal.export(
            query.principal, query.chain_id, query.from_seq, query.to_seq, since=query.since, until=query.until
        )
        return [line async for line in lines]
