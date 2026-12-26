"""``baton_status`` and ``baton_who`` keep their structured content within 64 KiB as it is sent (ADR 0038): every reason
in its frame. A frame starts each line after the first with a quote mark, so a reason of many lines is longer sent
than written, and it drops the code points no reader sees, so a reason copied from a typeset page with a soft hyphen
in every word is shorter. A fit of the reasons as written sends more than it measured; a read of who's claims that
stops where the reasons as written pass the ceiling stops before the sessions the answer lists.

The buses are the boundary: each query a tool sends is answered by a fake, and ``baton_who``'s report by the knowledge
context's own query handler, report service and sources over fake sessions and claims.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from types import SimpleNamespace
from typing import Any, cast

from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry

from baton_protocol.ids import encode
from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.bodies import claim_body
from baton_server.coordination.application.commands import CountSessionClaims, ListClaims, WaitingBehind
from baton_server.coordination.application.views import ClaimView
from baton_server.execution.application.api import ExecutionApi
from baton_server.handoffs.application.api import HandoffsApi
from baton_server.handoffs.application.commands import ListHandoffs
from baton_server.identity.application.messages import GetMe
from baton_server.inbox.application.commands import ListInbox
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.tools.status import (
    NOTICES_ROOM,
    PER_SESSION,
    STRUCTURED_LIMIT,
    StatusTools,
    sent_size,
    structured_size,
)
from baton_server.knowledge.application.bindings import ContextTeamViewSources
from baton_server.knowledge.application.commands import ReportWho
from baton_server.knowledge.application.handlers import ReportWhoHandler
from baton_server.knowledge.application.reports import ReportService
from baton_server.ledger.application.api import LedgerApi
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.shared.kernel.text import frame
from packages.server.tests.mcp.support import caller
from packages.server.tests.mcp.test_status_notices import CONTRACTS, Heads, RunSteps, Titles
from packages.server.tests.unit.coordination.builders import START, path_claim, session
from packages.server.tests.unit.knowledge.test_knowledge_bindings import provided
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager

ANA = {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4", "display_name": "Ana Ruiz"}
CHECKS = ("Checks before Friday's review of the German market figures:\n" + "- recounted\n" * 40)[:500]
"""A reason of many short lines, within ``Claim.reason``'s 500 characters: its frame adds a quote mark to each."""
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
SOFT = "\u00ad"
HYPHENATED = " ".join(SOFT.join(("mar", "ket", "re", "search", "fig", "ures")) for _ in range(20))[:300]
"""A reason copied from a typeset page, a soft hyphen in every word: its frame drops them, so it is shorter sent."""


def sent(answer: ToolAnswer) -> int:
    """The bytes of the structured content the answer sends."""
    return structured_size(answer.result().structured_content)


def call(tool: str, *scopes: Scope) -> ToolCall:
    spec = Catalog.load(CONTRACTS).tool(tool)
    assert spec is not None
    return ToolCall(spec, caller(*scopes), {})


def held(number: int) -> ClaimView:
    claim = dataclasses.replace(
        path_claim(session("ana"), f"study/market/part-{number}/**"), reason=TextField("reason", CHECKS)
    )
    return ClaimView(claim, {"member": ANA}, ANA, 0, None, None, START, False)


def tools(kit: object) -> StatusTools:
    console = SimpleNamespace(public_url="https://baton.acme.example")
    return StatusTools(kit, Heads(), console, Titles(), RunSteps())  # type: ignore[arg-type]


class Claims:
    """The status's reads for a caller with no live session who holds ``views``."""

    def __init__(self, views: list[ClaimView]) -> None:
        self.views = views

    async def optional_session(self, call: ToolCall, *, project_id: uuid.UUID | None = None) -> uuid.UUID | None:
        return None

    async def ask(self, query: Any) -> Any:
        if isinstance(query, ListClaims):
            return Page(items=self.views, next_cursor=None)
        if isinstance(query, GetMe):
            return SimpleNamespace(member=SimpleNamespace(time_zone="Europe/Berlin"))
        if isinstance(query, WaitingBehind):
            return {}
        if isinstance(query, ListHandoffs | ListInbox):
            return {"items": []}
        raise AssertionError(f"unexpected query {type(query).__name__}")


async def test_the_status_fits_its_claims_as_they_are_sent_and_keeps_the_room_of_the_notices() -> None:
    views = [held(number) for number in range(80)]

    answer = await tools(Claims(views)).status(call("baton_status", Scope.CLAIMS, Scope.INBOX))

    kept = cast("list[dict[str, Any]]", answer.body["claims"])
    assert sent(answer) <= STRUCTURED_LIMIT - NOTICES_ROOM, "the notices taken last keep their 16 KiB"
    assert 0 < len(kept) < len(views)
    assert kept == [claim_body(view) for view in views[: len(kept)]], "the first claims, in order"
    one_more = dataclasses.replace(answer, body={**answer.body, "claims": [*kept, claim_body(views[len(kept)])]})
    assert sent(one_more) > STRUCTURED_LIMIT - NOTICES_ROOM, "as many as fit"
    assert f"{len(views) - len(kept)} more of your claims are not listed" in answer.text


class Typeset:
    """Execution's live sessions and coordination's claims: ``count`` sessions of ``PER_SESSION`` claims, each with a
    reason copied from a typeset page; records the sessions whose claims are read."""

    def __init__(self, count: int) -> None:
        self.ids = [uuid.UUID(int=index + 1) for index in range(count)]
        self.read: list[uuid.UUID] = []

    def entry(self, session: uuid.UUID) -> dict[str, Any]:
        """A session's entry in the answer as the report lists it, with its claims."""
        return {"session": {"id": encode("ses", session), "branch": "main"}, "claims": self.claims(session)}

    def claims(self, session: uuid.UUID, limit: int = PER_SESSION) -> list[dict[str, Any]]:
        reason = {"text": HYPHENATED, "author": ANA, "framed": frame(HYPHENATED, "Ana Ruiz", None, 500)}
        return [{"id": f"clm_{session.hex}_{number}", "reason": reason} for number in range(limit)]

    async def live_session_rows(self, principal: Principal, project_ids: Any, member_ids: Any, *, moment: Any) -> Any:
        return [({"id": encode("ses", session), "branch": "main"}, None, None, session) for session in self.ids]

    async def claims_of_sessions(
        self, principal: Principal, session_ids: Any, *, limit: int | None = None, moment: Any = None
    ) -> Any:
        self.read.extend(session_ids)
        return {session: self.claims(session, limit or PER_SESSION) for session in session_ids}


class Visible:
    async def visible_projects(self, principal: Principal) -> set[uuid.UUID]:
        return {PROJECT}


class Clock:
    async def now(self) -> dt.datetime:
        return START


class Who:
    """``baton_who``'s reads: the report from the knowledge context's query handler and report service over
    ``Typeset`` sessions, every session's claims read at once when ``read_all``, and the count of each session's
    claims."""

    def __init__(self, typeset: Typeset, *, read_all: bool = False) -> None:
        self.typeset = typeset
        self.read_all = read_all

    async def ask(self, query: Any) -> Any:
        if isinstance(query, ReportWho):
            sources = ContextTeamViewSources(
                provided(cast("ExecutionApi", self.typeset)),
                provided(cast("CoordinationApi", self.typeset)),
                provided(cast("LedgerApi", object())),
                provided(cast("HandoffsApi", object())),
            )
            reports = ReportService(
                portfolio=cast("Any", Visible()),
                work=cast("Any", None),
                sources=sources,
                journal=cast("Any", None),
                directory=cast("Any", None),
                clock=cast("Any", Clock()),
                now=cast("Any", None),
            )
            asked = dataclasses.replace(query, listed_bytes=None, measure=None) if self.read_all else query
            registry = TransactionManagerRegistry()
            registry.register(MemoryTransactionManager(), default=True)
            with bind_registry(registry):
                return await ReportWhoHandler(reports, cast("Any", None), cast("Any", None)).do_handle(asked)
        if isinstance(query, CountSessionClaims):
            return dict.fromkeys(self.typeset.ids, PER_SESSION)
        raise AssertionError(f"unexpected query {type(query).__name__}")


async def test_who_reads_claims_as_far_as_its_answer_as_sent_lists_them() -> None:
    """The typeset reasons are shorter sent than written: the first two reads of 8 sessions pass the ceiling as
    written, not as sent, so the answer lists more sessions than those 16. Every session it lists comes with its
    claims, as when every session's claims are read."""
    typeset = Typeset(300)
    first_reads = [typeset.entry(session) for session in typeset.ids[:16]]
    assert sent_size(first_reads) < STRUCTURED_LIMIT < structured_size(first_reads)

    answer = await tools(Who(typeset)).who(call("baton_who", Scope.READ))
    every = await tools(Who(Typeset(300), read_all=True)).who(call("baton_who", Scope.READ))

    rows = cast("list[dict[str, Any]]", answer.body["sessions"])
    assert sent(answer) <= STRUCTURED_LIMIT
    assert all(len(row["claims"]) == PER_SESSION for row in rows), "no listed session comes without its claims"
    assert answer.body == every.body
    assert len(typeset.read) < len(typeset.ids), "the claims of sessions past the ceiling are never read"
