"""The journal's query handlers on pyfly's buses.

Each is one unit of work, but the export and the state verification. The list and read queries are read-only;
``verifyJournal`` reads one ``REPEATABLE READ`` snapshot, so the walk, the head and the checkpoints agree;
``exportJournal`` writes its export checkpoint in a ``READ COMMITTED`` unit under the chain's checkpoint lock, then
reads every line in a snapshot taken after that commit (the stream is written after both units commit);
``verifyState`` walks in a snapshot of its own and records its entry in the command's unit after it.

``as_of`` on the journal's reads is refused with 422 ``validation`` until the journal's positions answer it (ADR
0036): a current answer to a past question would mislead.
"""

from __future__ import annotations

import uuid

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional
from pyfly.data.transaction import Propagation, TransactionTemplate

from baton_protocol.paths import InvalidPathError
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
    VerifyState,
)
from baton_server.journal.application.ports import EntryQuery
from baton_server.journal.application.services import JournalService
from baton_server.journal.application.state_verification import StateVerifier
from baton_server.journal.application.state_verification import verification_body as state_body
from baton_server.journal.domain.paths import filter_path
from baton_server.journal.domain.state import Family
from baton_server.journal.domain.verification import Checkpoint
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


def _filter_path(path: str) -> str:
    """The path filter's path (journal.domain.paths), or 422 ``invalid-path`` with the rule it breaks."""
    try:
        return filter_path(path)
    except InvalidPathError as error:
        raise ValidationFailed(
            error.detail, errors=[("/query/path", error.reason)], slug=ProblemType.INVALID_PATH
        ) from None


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
        keys = None
        if query.path is not None:
            keys = await self._journal.path_keys(principal.org_id, query.project_id, _filter_path(query.path))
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
            path_key=keys.key if keys is not None else None,
            exact_path_key=keys.exact if keys is not None else None,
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
    """``exportJournal`` in two units: the export's checkpoint in a ``READ COMMITTED`` unit (the chain's checkpoint
    lock, released at its commit), then the lines in a ``REPEATABLE READ READ ONLY`` snapshot taken after it, so the
    snapshot holds every entry the checkpoint covers."""

    def __init__(self, journal: JournalService) -> None:
        super().__init__()
        self._journal = journal

    async def do_handle(self, query: ExportJournal) -> Lines:
        if query.from_seq is not None and query.to_seq is not None and query.from_seq > query.to_seq:
            raise ValidationFailed("from_seq is at most to_seq.", errors=[("/query/from_seq", "after to_seq")])
        write = TransactionTemplate(propagation=Propagation.REQUIRES_NEW, isolation=Isolation.READ_COMMITTED)
        checkpoint = await write.execute(self._journal.export_checkpoint, query.principal, query.chain_id)
        snapshot = TransactionTemplate(
            propagation=Propagation.REQUIRES_NEW, isolation=Isolation.REPEATABLE_READ, read_only=True
        )
        return await snapshot.execute(self._lines, query, checkpoint)

    async def _lines(self, query: ExportJournal, checkpoint: Checkpoint) -> Lines:
        lines = await self._journal.export_lines(
            query.principal, checkpoint, query.from_seq, query.to_seq, since=query.since, until=query.until
        )
        return [line async for line in lines]


@command_handler
@service
class VerifyStateHandler(CommandHandler[VerifyState, Body]):
    """``verifyState``: the lock and the walk in a ``REPEATABLE READ READ ONLY`` unit of their own, so the walk reads
    one snapshot (ADR 0035 decision 8), then the ``journal.state_verified`` entry in the command's unit, which waits
    for the walk with its idle timeout lifted (``StateVerifier.verify``). Refusals come in order and before the walk:
    the role (403), the project (404), another verification running (409), a repeat inside the rate limit (429)."""

    def __init__(self, verifier: StateVerifier) -> None:
        super().__init__()
        self._verifier = verifier

    async def do_handle(self, command: VerifyState) -> Body:
        principal = command.principal
        families = [Family(name) for name in command.families]
        StateVerifier.authorize(principal)
        outcome, entry_id = await self._verifier.verify(
            principal.org_id,
            families,
            principal.attribution(),
            project_id=command.project_id,
            up_to_position=command.up_to_position,
            caller=principal,
        )
        return state_body(outcome, entry_id)
