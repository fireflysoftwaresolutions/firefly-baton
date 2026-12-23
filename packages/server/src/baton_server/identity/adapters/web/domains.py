"""An organization's verified domains over REST (contracts/openapi.yaml tag ``organization``, ADR 0049 decision 14).

Adding, changing and removing a domain are console-session writes signed in within 15 minutes; ``verifyDomain``
needs an admin from the console. Its DNS lookup runs between the query that reads the domain and the command that
records the outcome, outside any unit.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import (
    Body,
    Header,
    PathVar,
    QueryParam,
    Valid,
    get_mapping,
    patch_mapping,
    post_mapping,
    request_mapping,
)
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_server.identity.adapters.web.bodies import page_body, path_id
from baton_server.identity.adapters.web.sign_in import SignInChangeReasonBody, domain_body
from baton_server.identity.adapters.web.support import ADMIN, READ_BY_ADMIN, ask, versioned
from baton_server.identity.application.domains import DomainCheck
from baton_server.identity.application.outbound import TxtLookup
from baton_server.identity.application.sign_in_messages import (
    AddVerifiedDomain,
    ListVerifiedDomains,
    PrepareDomainCheck,
    RemoveVerifiedDomain,
    UpdateVerifiedDomain,
    VerifyDomain,
)
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.versions import parse_if_match
from baton_server.shared.web.as_of import StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal

Reason = Field(min_length=10, max_length=500)


class VerifiedDomainCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    domain: str = Field(min_length=3, max_length=253)
    join: bool = False
    reason: str = Reason


class VerifiedDomainUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    join: bool
    reason: str = Reason


@rest_controller
@request_mapping("/v1/organization")
class VerifiedDomainController:
    def __init__(self, commands: CommandGateway, queries: QueryBus, reads: StateReads, lookup: TxtLookup) -> None:
        self._commands = commands
        self._queries = queries
        self._reads = reads
        self._lookup = lookup

    @get_mapping("/domains")
    @pre_authorize(READ_BY_ADMIN)
    async def list_verified_domains(
        self,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> JSONResponse:
        principal = current_principal()
        page = PageRequest.of(limit, cursor)
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: ask(self._queries, ListVerifiedDomains(principal, page, moment)),
        )
        return JSONResponse(page_body(found, domain_body), headers=at.headers())

    @post_mapping("/domains")
    @pre_authorize(ADMIN)
    async def add_verified_domain(self, request: Request, body: Valid[Body[VerifiedDomainCreateBody]]) -> Response:
        command = AddVerifiedDomain(current_principal(), body.domain, body.join, body.reason)
        return await self._commands.send(
            request, command, lambda view: versioned(domain_body(view), view.domain.version, 201)
        )

    @patch_mapping("/domains/{domain_id:typeid}")
    @pre_authorize(ADMIN)
    async def update_verified_domain(
        self,
        request: Request,
        domain_id: PathVar[str],
        body: Valid[Body[VerifiedDomainUpdateBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        command = UpdateVerifiedDomain(
            current_principal(), path_id(domain_id, "dom", "domain"), parse_if_match(if_match), body.join, body.reason
        )
        return await self._commands.send(
            request, command, lambda view: versioned(domain_body(view), view.domain.version)
        )

    @post_mapping("/domains/{domain_id:typeid}:verify")
    @pre_authorize(READ_BY_ADMIN)
    async def verify_domain(self, request: Request, domain_id: PathVar[str]) -> Response:
        principal = current_principal()
        check: DomainCheck = await ask(
            self._queries, PrepareDomainCheck(principal, path_id(domain_id, "dom", "domain"))
        )
        records = await self._lookup.txt(check.name)
        return await self._commands.send(
            request,
            VerifyDomain(principal, check.domain_id, records),
            lambda view: versioned(domain_body(view), view.domain.version),
        )

    @post_mapping("/domains/{domain_id:typeid}:remove")
    @pre_authorize(ADMIN)
    async def remove_verified_domain(
        self, request: Request, domain_id: PathVar[str], body: Valid[Body[SignInChangeReasonBody]]
    ) -> Response:
        command = RemoveVerifiedDomain(current_principal(), path_id(domain_id, "dom", "domain"), body.reason)
        return await self._commands.send(request, command, lambda _: Answer(None, 204))
