"""Work item types as organization data (R41.1, ADR 0033 decision 7).

A type has a key, a name, an id prefix of 1 to 3 capital letters unique in the organization and never one of the
reserved prefixes, and its current template version (a registry document of kind ``item-type``). The eleven
built-in types are seeded with the organization; an admin may rename or hide a built-in type, never change its
prefix. A new template version moves the type's current version; items keep the version they were created with
until an explicit move (R41.5).
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass
from typing import Final

from pyfly.domain import AggregateRoot

from baton_protocol.problems import ProblemType
from baton_server.registry.domain.refs import SchemaKind, SchemaRef
from baton_server.shared.kernel.errors import Conflict, StaleVersion, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent

SUBJECT: Final = "item_type"
KEY: Final = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
PREFIX: Final = re.compile(r"^[A-Z]{1,3}$")
NAME_LIMIT: Final = 80
# Plans and lessons; devkit's decisions, escalations and messages; requirement anchors in plans (OQ-52).
RESERVED_PREFIXES: Final = frozenset({"P", "L", "D", "E", "M", "R", "AC", "EC", "UC", "OQ", "NFR", "PO"})


class _Keep:
    """A field ``change`` leaves as it is."""


KEEP: Final = _Keep()


def require_key(key: str, pointer: str = "/key") -> str:
    if not KEY.match(key):
        raise ValidationFailed(
            "A type key is 1 to 40 lowercase letters, digits and hyphens, starting with a letter.",
            errors=[(pointer, "not a type key")],
        )
    return key


def require_prefix(prefix: str, pointer: str = "/prefix") -> str:
    if not PREFIX.match(prefix):
        raise ValidationFailed("A prefix is 1 to 3 capital letters.", errors=[(pointer, "not a prefix")])
    if prefix in RESERVED_PREFIXES:
        raise Conflict(
            ProblemType.ITEM_TYPE_TAKEN,
            f"The prefix {prefix} is reserved for plans, lessons, devkit records or requirement anchors.",
        )
    return prefix


def _name(name: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= NAME_LIMIT:
        raise ValidationFailed(f"A type's name is 1 to {NAME_LIMIT} characters.", errors=[("/name", "length")])
    return name


@dataclass(slots=True, eq=False)
class ItemType(AggregateRoot[str]):
    id: str  # pyright: ignore[reportIncompatibleVariableOverride] - the key is the type's identity
    org_id: uuid.UUID
    key: str
    name: str
    prefix: str
    built_in: bool
    template_ref: SchemaRef
    created_at: dt.datetime
    hidden: bool = False
    version: int = 1

    @classmethod
    def create(
        cls,
        *,
        org_id: uuid.UUID,
        key: str,
        name: str,
        prefix: str,
        template_ref: SchemaRef,
        now: dt.datetime,
        built_in: bool = False,
    ) -> tuple[ItemType, list[DomainEvent]]:
        require_key(key)
        require_prefix(prefix)
        item_type = cls(
            id=key,
            org_id=org_id,
            key=key,
            name=_name(name),
            prefix=prefix,
            built_in=built_in,
            template_ref=template_ref,
            created_at=now,
        )
        item_type._own_template(template_ref)
        return item_type, [item_type._event("item_type.created", None)]

    def _own_template(self, template_ref: SchemaRef) -> None:
        if template_ref.kind is not SchemaKind.ITEM_TYPE or template_ref.name != self.key:
            raise ValidationFailed(
                "A type's template is an item-type document of its own name.",
                errors=[("/template", f"a template of {self.key}")],
            )

    def change(
        self,
        *,
        based_on: int,
        name: str | _Keep = KEEP,
        hidden: bool | _Keep = KEEP,
        template_ref: SchemaRef | _Keep = KEEP,
    ) -> list[DomainEvent]:
        """Rename, hide or show the type, or move it to a newer template version; the prefix never changes."""
        if based_on != self.version:
            raise StaleVersion(self.version)
        changed: list[str] = []
        if not isinstance(name, _Keep) and _name(name) != self.name:
            self.name = _name(name)
            changed.append("name")
        if not isinstance(hidden, _Keep) and hidden != self.hidden:
            self.hidden = hidden
            changed.append("hidden")
        if not isinstance(template_ref, _Keep) and template_ref != self.template_ref:
            self._own_template(template_ref)
            self.template_ref = template_ref
            changed.append("template")
        if not changed:
            return []
        self.version += 1
        return [self._event("item_type.changed", sorted(changed))]

    def _event(self, type_: str, changed: list[str] | None) -> DomainEvent:
        return DomainEvent(
            type_,
            SUBJECT,
            self.key,
            {
                "key": self.key,
                "prefix": self.prefix,
                "template": str(self.template_ref),
                "changed": changed,
                "hidden": self.hidden if changed is not None and "hidden" in changed else None,
            },
        )
