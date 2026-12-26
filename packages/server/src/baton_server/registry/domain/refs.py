"""Registry references (ADR 0033, decision 1): ``<namespace>:<kind>/<name>@<version>``.

Namespace ``baton`` holds the documents shipped with the release; namespace ``org`` the organization's and its
projects'. Names are 1 to 63 lowercase letters, digits, underscores and hyphens; versions are integers from 1,
assigned at publication. Two families of kinds: definitions, which an organization may publish, and payload
schemas and meta-schemas, which only baton publishes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from pyfly.domain import ValueObject

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import ValidationFailed

NAME: Final = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
REF: Final = re.compile(
    r"^(?P<namespace>baton|org):(?P<kind>[a-z-]+)/(?P<name>[a-z][a-z0-9_-]{0,62})@(?P<version>[1-9][0-9]{0,8})$"
)
MAX_VERSION: Final = 999_999_999


class Namespace(StrEnum):
    BATON = "baton"
    ORG = "org"


class SchemaKind(StrEnum):
    META = "meta"
    ITEM_TYPE = "item-type"
    PLAYBOOK = "playbook"
    RESULT_KIND = "result-kind"
    CHECK_KIND = "check-kind"
    EVIDENCE_KIND = "evidence-kind"
    CAPABILITY = "capability"
    HANDOFF_PACKAGE = "handoff-package"
    BRIEFING = "briefing"
    JOURNAL_PAYLOAD = "journal-payload"
    LIVE_EVENT = "live-event"
    WEBHOOK = "webhook"
    MCP_TOOL = "mcp-tool"
    HOOK_EVENT = "hook-event"

    @property
    def definition(self) -> bool:
        """A kind an organization may publish, validated against its meta-schema ``baton:meta/<kind>@1``."""
        return self in DEFINITION_KINDS

    @property
    def meta_ref(self) -> SchemaRef | None:
        return SchemaRef(Namespace.BATON, SchemaKind.META, self.value, 1) if self.definition else None


DEFINITION_KINDS: Final = frozenset(
    {
        SchemaKind.ITEM_TYPE,
        SchemaKind.PLAYBOOK,
        SchemaKind.RESULT_KIND,
        SchemaKind.CHECK_KIND,
        SchemaKind.EVIDENCE_KIND,
        SchemaKind.CAPABILITY,
    }
)
PAYLOAD_KINDS: Final = frozenset(
    {
        SchemaKind.HANDOFF_PACKAGE,
        SchemaKind.BRIEFING,
        SchemaKind.JOURNAL_PAYLOAD,
        SchemaKind.LIVE_EVENT,
        SchemaKind.WEBHOOK,
        SchemaKind.MCP_TOOL,
        SchemaKind.HOOK_EVENT,
    }
)


def unknown_reference(text: str, pointer: str) -> ValidationFailed:
    return ValidationFailed(
        "The registry has no such version; name an exact published version.",
        errors=[(pointer, f"{text} is not a published registry version")],
        slug=ProblemType.SCHEMA_VERSION_UNKNOWN,
    )


@dataclass(frozen=True, slots=True)
class SchemaFamily(ValueObject):
    """Every version of one name: ``org:playbook/vendor-due-diligence``."""

    namespace: Namespace
    kind: SchemaKind
    name: str

    def at(self, version: int) -> SchemaRef:
        return SchemaRef(self.namespace, self.kind, self.name, version)

    def __str__(self) -> str:
        return f"{self.namespace.value}:{self.kind.value}/{self.name}"


@dataclass(frozen=True, slots=True)
class SchemaRef(ValueObject):
    namespace: Namespace
    kind: SchemaKind
    name: str
    version: int

    def __post_init__(self) -> None:
        if not NAME.match(self.name) or not 1 <= self.version <= MAX_VERSION:
            raise ValueError(f"not a registry reference: {self.namespace}:{self.kind}/{self.name}@{self.version}")

    @classmethod
    def parse(cls, text: str, *, pointer: str = "/ref") -> SchemaRef:
        """The reference ``text`` names; 422 ``validation`` when it is not one, ``schema-version-unknown`` when it
        names a kind the registry does not have."""
        match = REF.match(text)
        if match is None:
            raise ValidationFailed(
                "Not a registry reference; write <namespace>:<kind>/<name>@<version>.",
                errors=[(pointer, "not a registry reference")],
            )
        try:
            kind = SchemaKind(match["kind"])
        except ValueError:
            raise unknown_reference(text, pointer) from None
        return cls(Namespace(match["namespace"]), kind, match["name"], int(match["version"]))

    @classmethod
    def maybe(cls, text: str | None, *, pointer: str) -> SchemaRef | None:
        return cls.parse(text, pointer=pointer) if text is not None else None

    @property
    def family(self) -> SchemaFamily:
        return SchemaFamily(self.namespace, self.kind, self.name)

    def __str__(self) -> str:
        return f"{self.namespace.value}:{self.kind.value}/{self.name}@{self.version}"


def require_name(name: str, pointer: str = "/name") -> str:
    if not NAME.match(name):
        raise ValidationFailed(
            "A registry name is 1 to 63 lowercase letters, digits, underscores or hyphens, starting with a letter.",
            errors=[(pointer, "not a registry name")],
        )
    return name
