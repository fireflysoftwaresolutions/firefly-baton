"""The registry's commands and queries on pyfly's buses, shared by REST and MCP (R11.3).

Each carries the caller first, ids and references already parsed; each answers the contract's body
(``bodies.py``): ``SchemaVersion`` and its page, ``SchemaValidationResult``, ``ItemType`` and its list,
``Playbook`` and ``PlaybookPage``. ``validateAgainstSchema`` writes nothing, so it is a query.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pyfly.cqrs import Command, Query

from baton_server.journal.application.api import AsOf
from baton_server.registry.domain.refs import Namespace, SchemaFamily, SchemaKind, SchemaRef
from baton_server.shared.kernel.principal import Principal

type Body = dict[str, Any]


@dataclass(frozen=True)
class ListSchemas(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    kind: SchemaKind | None = None
    namespace: Namespace | None = None
    name: str | None = None
    project_id: uuid.UUID | None = None
    latest: bool = False
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class ListSchemaVersions(Query[Body]):
    principal: Principal
    family: SchemaFamily
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class GetSchemaVersion(Query[Body]):
    principal: Principal
    ref: SchemaRef
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class ValidateAgainstSchema(Query[Body]):
    principal: Principal
    ref: SchemaRef
    pointer: str
    instance: Any


@dataclass(frozen=True)
class PublishSchemaVersion(Command[Body]):
    principal: Principal
    kind: SchemaKind
    name: str
    document: Mapping[str, Any]
    reason: str
    project_id: uuid.UUID | None = None
    based_on: SchemaRef | None = None


@dataclass(frozen=True)
class WithdrawSchemaVersion(Command[Body]):
    principal: Principal
    ref: SchemaRef
    fixed_by: SchemaRef
    reason: str


@dataclass(frozen=True)
class ListItemTypes(Query[list[Body]]):
    principal: Principal
    hidden: bool = False
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class GetItemType(Query[Body]):
    principal: Principal
    key: str
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class CreateItemType(Command[Body]):
    principal: Principal
    key: str
    name: str
    prefix: str
    template: Mapping[str, Any]
    reason: str


@dataclass(frozen=True)
class UpdateItemType(Command[Body]):
    principal: Principal
    key: str
    based_on: int | None
    reason: str
    name: str | None = None
    hidden: bool | None = None
    template: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class ListPlaybooks(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    item_type: str | None = None
    project_id: uuid.UUID | None = None
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class GetPlaybook(Query[Body]):
    principal: Principal
    family: SchemaFamily
    version: int | None = None
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""
