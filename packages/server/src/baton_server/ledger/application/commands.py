"""The ledger's commands and queries on pyfly's buses, shared by REST, MCP and the hook endpoints (R11.3).

Each carries the caller first; the controller (or the MCP tool) builds it from the request, with ids already
decoded from their TypeIDs and devkit human ids left as written.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pyfly.cqrs import Command, Query

from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.bodies import Body
from baton_server.ledger.domain.findings import NewCitation
from baton_server.ledger.domain.results import HeldClaim, ResultDetails
from baton_server.shared.kernel.events import PathMention
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True)
class RecordResult(Command[Body]):
    principal: Principal
    kind: str
    details: ResultDetails
    project_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    step_id: uuid.UUID | None = None
    item: str | None = None
    """A work item's human id (``T-…``)."""
    session_id: uuid.UUID | None = None
    claim: HeldClaim | None = None
    supersedes: uuid.UUID | None = None
    kind_ref: str | None = None
    """The result kind's registry version; None: the newest version of ``kind``."""
    paths: tuple[PathMention, ...] = ()
    """A commit's files (role ``committed``), as the git hook saw them; indexed with ``result.recorded`` so a
    journal query by path finds the commit. Only a commit names them."""


@dataclass(frozen=True)
class RecordCheck(Command[Body]):
    principal: Principal
    result_id: uuid.UUID
    command: str | None
    outcome: str | None
    """None only for a fact check, whose outcome follows from the citations it re-checked."""
    output_sha256: str | None = None
    summary: str | None = None
    session_id: uuid.UUID | None = None
    kind: str = "tests"
    kind_ref: str | None = None
    evidence: Mapping[str, Any] | None = None
    """The kind's evidence as the contract sends it (a fact check's citations by ``cit_`` TypeID)."""


@dataclass(frozen=True)
class RecordFinding(Command[Body]):
    principal: Principal
    statement: str
    citations: tuple[NewCitation, ...]
    citation_wire: tuple[Mapping[str, Any], ...]
    """Each citation as the contract sent it, which the finding kind's schema validates."""
    confidence: str | None = None
    topic: str | None = None
    kind_ref: str | None = None
    project_id: uuid.UUID | None = None
    item: str | None = None
    step_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class GetFinding(Query[Body]):
    principal: Principal
    result_id: uuid.UUID
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class ListFindings(Query[Body]):
    principal: Principal
    page: PageRequest
    project_id: uuid.UUID | None = None
    item: str | None = None
    step_id: uuid.UUID | None = None
    topic: str | None = None
    cites: str | None = None
    """A source URI, a DOI or a result's ``res_`` TypeID."""
    mark: str | None = None
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class ApproveResult(Command[Body]):
    principal: Principal
    result_id: uuid.UUID
    evidence: tuple[uuid.UUID, ...] = ()
    reason: str | None = None
    covers_version: int | None = None
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class RejectResult(Command[Body]):
    principal: Principal
    result_id: uuid.UUID
    reason: str | None = None
    evidence: tuple[uuid.UUID, ...] = ()
    covers_version: int | None = None
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class CreateTraceLink(Command[Body]):
    principal: Principal
    from_ref: str
    relation: str
    to_ref: str
    reason: str | None = None


@dataclass(frozen=True)
class GetResult(Query[Body]):
    principal: Principal
    result_id: uuid.UUID
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class ListResults(Query[Body]):
    principal: Principal
    page: PageRequest
    project_id: uuid.UUID | None = None
    item: str | None = None
    activity_id: uuid.UUID | None = None
    kind: str | None = None
    state: str | None = None
    unattributed: bool | None = None
    sha: str | None = None
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class WalkTrace(Query[Body]):
    principal: Principal
    node: str
    page: PageRequest
    direction: str = "both"
    hops: int = 1
    relations: tuple[str, ...] = field(default_factory=tuple[str, ...])
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class AccountingTime(Query[Body]):
    principal: Principal
    scope: str
    scope_id: str
    """The scope's TypeID, a work item's human id, or ``me`` for the caller (member scope)."""
    group_by: str | None = None
    start: dt.datetime | None = None
    end: dt.datetime | None = None
    tz: str | None = None


@dataclass(frozen=True)
class AccountingEstimates(Query[Body]):
    principal: Principal
    project_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    kind_of_work: str | None = None
    start: dt.datetime | None = None
    end: dt.datetime | None = None


@dataclass(frozen=True)
class AccountingExport(Query[Body]):
    principal: Principal
    scope: str
    scope_id: str
    start: dt.datetime | None = None
    end: dt.datetime | None = None
