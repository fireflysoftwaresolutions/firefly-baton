"""The data request commands and queries on pyfly's buses. Each carries the caller first, ids already decoded from
their TypeIDs; each answers the contract's body (``bodies.py``), the download its artifact's bytes."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from pyfly.cqrs import Command, Query

from baton_server.privacy.domain.requests import RequestKind
from baton_server.shared.kernel.principal import Principal

type Body = dict[str, Any]


@dataclass(frozen=True)
class CreateDataRequest(Command[Body]):
    principal: Principal
    kind: RequestKind
    member_id: uuid.UUID | None = None
    reason: str | None = None


@dataclass(frozen=True)
class ApproveDataRequest(Command[Body]):
    principal: Principal
    request_id: uuid.UUID
    approve: bool
    reason: str | None = None


@dataclass(frozen=True)
class CreateDataRequestLink(Command[Body]):
    principal: Principal
    request_id: uuid.UUID


@dataclass(frozen=True)
class DownloadDataRequestArtifact(Command[bytes]):
    principal: Principal
    request_id: uuid.UUID
    reference: str | None


@dataclass(frozen=True)
class GetDataRequest(Query[Body]):
    principal: Principal
    request_id: uuid.UUID


@dataclass(frozen=True)
class ListDataRequests(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
