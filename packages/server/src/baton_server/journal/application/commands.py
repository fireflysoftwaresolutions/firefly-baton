"""The journal's queries on pyfly's buses, shared by REST and MCP (R11.3).

Each carries the caller first and ids already decoded from their TypeIDs; each answers the contract's body
(``bodies.py``). ``verifyJournal`` is a POST that changes nothing, so it is a query too; ``exportJournal`` answers
its NDJSON lines, read in one snapshot.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pyfly.cqrs import Command, Query

from baton_server.journal.application.ports import AsOf
from baton_server.shared.kernel.principal import Principal

type Body = dict[str, Any]
type Lines = list[Mapping[str, Any]]


@dataclass(frozen=True)
class ListJournalEntries(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    project_id: uuid.UUID | None = None
    chain_id: uuid.UUID | None = None
    item: str | None = None
    member_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    path: str | None = None
    source_id: uuid.UUID | None = None
    result_id: uuid.UUID | None = None
    type: str | None = None
    trust: str | None = None
    since: dt.datetime | None = None
    until: dt.datetime | None = None
    access_reason: str | None = None
    """``X-Baton-Access-Reason``: why an admin or auditor reads another member's history (D51)."""
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""
    filters: tuple[str, ...] = field(default_factory=tuple[str, ...])
    """The names of the filters the request set, as ``access.member_history_read`` records them."""


@dataclass(frozen=True)
class GetJournalEntry(Query[Body]):
    principal: Principal
    entry_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class ListChains(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None


@dataclass(frozen=True)
class ListCheckpoints(Query[Body]):
    principal: Principal
    chain_id: uuid.UUID
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None


@dataclass(frozen=True)
class VerifyJournal(Query[Body]):
    principal: Principal
    chain_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    from_seq: int | None = None
    to_seq: int | None = None


@dataclass(frozen=True)
class VerifyState(Command[Body]):
    """``verifyState``: the requested families (the contract's names), a project, and the position to verify up to
    (the head when None)."""

    principal: Principal
    families: tuple[str, ...] = ("claims", "work_items", "handoffs", "runs")
    project_id: uuid.UUID | None = None
    up_to_position: int | None = None


@dataclass(frozen=True)
class ExportJournal(Query[Lines]):
    principal: Principal
    chain_id: uuid.UUID
    from_seq: int | None = None
    to_seq: int | None = None
    since: dt.datetime | None = None
    until: dt.datetime | None = None
