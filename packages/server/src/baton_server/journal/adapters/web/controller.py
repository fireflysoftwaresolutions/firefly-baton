"""``/v1/journal`` (R9): each operation sends its query on pyfly's query bus. Authorization follows each operation's
``x-baton-authorization`` (``journal:read``; ``journal:export`` for the export); what the caller may see, and the
D51 gate on another member's history, are the service's to check.

``X-Baton-Access-Reason`` is passed through as received (percent-encoded); identity decodes and checks it.
"""

from __future__ import annotations

import dataclasses
import json

from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import Body, Header, PathVar, QueryParam, Valid, get_mapping, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_server.journal.adapters.web.models import StateVerificationRequest, VerificationRequest
from baton_server.journal.application.commands import (
    ExportJournal,
    GetJournalEntry,
    ListChains,
    ListCheckpoints,
    ListJournalEntries,
    VerifyJournal,
    VerifyState,
)
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.web.as_of import StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import body_id, json_answer, path_id, query_id, query_time

READ = "hasPermission('scope:journal:read')"
EXPORT = "hasPermission('scope:journal:export')"

ENTRY_FILTERS = (
    "project",
    "chain",
    "item",
    "member",
    "agent",
    "device",
    "session",
    "path",
    "source",
    "result",
    "type",
    "trust",
    "from",
    "to",
)
NDJSON = "application/x-ndjson"


def _sequence(value: int | None, name: str) -> int | None:
    if value is not None and value < 1:
        raise ValidationFailed(f"{name} is at least 1.", errors=[(f"/query/{name}", "minimum 1")])
    return value


@rest_controller
@request_mapping("/v1/journal")
class JournalController:
    def __init__(self, queries: QueryBus, gateway: CommandGateway, reads: StateReads) -> None:
        self._queries = queries
        self._gateway = gateway
        self._reads = reads

    @get_mapping("/entries")
    @pre_authorize(READ)
    async def list_journal_entries(
        self,
        request: Request,
        project: QueryParam[str | None] = None,
        chain: QueryParam[str | None] = None,
        item: QueryParam[str | None] = None,
        member: QueryParam[str | None] = None,
        agent: QueryParam[str | None] = None,
        device: QueryParam[str | None] = None,
        session: QueryParam[str | None] = None,
        path: QueryParam[str | None] = None,
        source: QueryParam[str | None] = None,
        result: QueryParam[str | None] = None,
        type: QueryParam[str | None] = None,
        trust: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
        x_baton_access_reason: Header[str | None] = None,
    ) -> Response:
        params = request.query_params
        principal = current_principal()
        query = ListJournalEntries(
            principal,
            limit=limit,
            cursor=cursor,
            project_id=query_id(project, "prj", "project"),
            chain_id=query_id(chain, "chn", "chain"),
            item=item,
            member_id=query_id(member, "mbr", "member"),
            agent_id=query_id(agent, "agt", "agent"),
            device_id=query_id(device, "dev", "device"),
            session_id=query_id(session, "ses", "session"),
            path=path,
            source_id=query_id(source, "src", "source"),
            result_id=query_id(result, "res", "result"),
            type=type,
            trust=trust,
            since=query_time(params.get("from"), "from"),
            until=query_time(params.get("to"), "to"),
            access_reason=x_baton_access_reason,
            filters=tuple(name for name in ENTRY_FILTERS if name in params),
        )
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(dataclasses.replace(query, moment=moment)),
        )
        return JSONResponse(found, headers=at.headers())

    @get_mapping("/entries/{entry_id}")
    @pre_authorize(READ)
    async def get_journal_entry(self, entry_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, wanted = current_principal(), path_id(entry_id, "jre", "journal entry")
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(GetJournalEntry(principal, wanted, moment)),
        )
        return JSONResponse(found, headers=at.headers())

    @get_mapping("/chains")
    @pre_authorize(READ)
    async def list_chains(
        self,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(ListChains(principal, limit=limit, cursor=cursor, moment=moment)),
        )
        return JSONResponse(found, headers=at.headers())

    @get_mapping("/chains/{chain_id}/checkpoints")
    @pre_authorize(READ)
    async def list_checkpoints(
        self,
        chain_id: PathVar[str],
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal, chain = current_principal(), path_id(chain_id, "chn", "chain")
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: self._queries.query(
                ListCheckpoints(principal, chain, limit=limit, cursor=cursor, moment=moment)
            ),
        )
        return JSONResponse(found, headers=at.headers())

    @post_mapping("/verifications")
    @pre_authorize(READ)
    async def verify_journal(self, body: Valid[Body[VerificationRequest]]) -> Response:
        query = VerifyJournal(
            current_principal(),
            chain_id=body_id(body.chain, "chn", "/chain"),
            project_id=body_id(body.project, "prj", "/project"),
            from_seq=body.from_seq,
            to_seq=body.to_seq,
        )
        return json_answer(await self._queries.query(query))

    @post_mapping("/state-verifications")
    @pre_authorize(READ)
    async def verify_state(self, request: Request, body: Valid[Body[StateVerificationRequest]]) -> Response:
        """Admins and auditors (the service checks the role); the walk and its entry run once per idempotency key."""
        if len(set(body.families)) != len(body.families):
            raise ValidationFailed("families are unique.", errors=[("/families", "uniqueItems")])
        command = VerifyState(
            current_principal(),
            families=tuple(body.families),
            project_id=body_id(body.project, "prj", "/project"),
            up_to_position=body.up_to_position,
        )
        return await self._gateway.send(request, command, Answer)

    @get_mapping("/export")
    @pre_authorize(EXPORT)
    async def export_journal(
        self,
        request: Request,
        chain: QueryParam[str | None] = None,
        from_seq: QueryParam[int | None] = None,
        to_seq: QueryParam[int | None] = None,
    ) -> Response:
        chain_id = query_id(chain, "chn", "chain")
        if chain_id is None:
            raise ValidationFailed("chain is required.", errors=[("/query/chain", "required")])
        params = request.query_params
        query = ExportJournal(
            current_principal(),
            chain_id,
            from_seq=_sequence(from_seq, "from_seq"),
            to_seq=_sequence(to_seq, "to_seq"),
            since=query_time(params.get("from"), "from"),
            until=query_time(params.get("to"), "to"),
        )
        lines = await self._queries.query(query)
        body = "".join(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n" for line in lines)
        return Response(body.encode("utf-8"), media_type=NDJSON)
