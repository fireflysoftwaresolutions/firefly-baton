"""Published registry documents (ADR 0033, decision 4; D82, D114).

A published version never changes and is never deleted; its digest is the SHA-256 of its RFC 8785 form. A wrong
version is withdrawn once, by a fixed later version of the same name: new writes naming the withdrawn version
answer 422 ``schema-withdrawn`` with ``fixed_by``, while records written under it stay valid and readable under it,
and runs pinned to a withdrawn playbook version keep running on it (D114). Built-in documents (namespace
``baton``) change only through a release, which ships a new version.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pyfly.domain import AggregateRoot

from baton_protocol.problems import ProblemType
from baton_server.registry.domain.canonical import digest
from baton_server.registry.domain.refs import Namespace, SchemaKind, SchemaRef
from baton_server.shared.kernel.errors import Forbidden, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField

SUBJECT = "schema"
TITLE_LIMIT = 200


def withdrawn_error(ref: SchemaRef, fixed_by: SchemaRef, pointer: str) -> ValidationFailed:
    error = ValidationFailed(
        f"{ref} is withdrawn; use {fixed_by}.",
        errors=[(pointer, f"{ref} is withdrawn")],
        slug=ProblemType.SCHEMA_WITHDRAWN,
    )
    error.extensions["fixed_by"] = str(fixed_by)
    return error


@dataclass(slots=True, eq=False)
class SchemaDocument(AggregateRoot[str]):
    id: str  # pyright: ignore[reportIncompatibleVariableOverride] - the reference is the document's identity
    org_id: uuid.UUID
    ref: SchemaRef
    title: str
    document: Mapping[str, Any]
    digest: bytes
    published_at: dt.datetime
    meta_ref: SchemaRef | None = None
    project_id: uuid.UUID | None = None
    published_by_member_id: uuid.UUID | None = None
    reason: TextField | None = None
    withdrawn_at: dt.datetime | None = None
    withdrawn_by: SchemaRef | None = None
    withdraw_reason: TextField | None = None

    @classmethod
    def publish(
        cls,
        *,
        org_id: uuid.UUID,
        ref: SchemaRef,
        title: str,
        document: Mapping[str, Any],
        published_by_member_id: uuid.UUID,
        reason: TextField,
        now: dt.datetime,
        project_id: uuid.UUID | None = None,
        based_on: SchemaRef | None = None,
    ) -> tuple[SchemaDocument, list[DomainEvent]]:
        """An organization's definition, published by a member with a reason."""
        if ref.namespace is not Namespace.ORG or not ref.kind.definition:
            raise ValidationFailed(
                "Organizations publish definitions only: item types, playbooks, result, check and evidence kinds, "
                "capabilities.",
                errors=[("/kind", f"only baton publishes {ref.kind.value} documents")],
            )
        if project_id is not None and ref.kind is not SchemaKind.PLAYBOOK:
            raise ValidationFailed(
                "A project document is a playbook.", errors=[("/project", "only a playbook belongs to a project")]
            )
        published = cls._of(org_id, ref, title, document, now, ref.kind.meta_ref)
        published.project_id = project_id
        published.published_by_member_id = published_by_member_id
        published.reason = reason
        return published, [published._published(based_on)]

    @classmethod
    def built_in(
        cls,
        *,
        org_id: uuid.UUID,
        ref: SchemaRef,
        title: str,
        document: Mapping[str, Any],
        now: dt.datetime,
        meta_ref: SchemaRef | None = None,
    ) -> SchemaDocument:
        """A document of namespace ``baton`` shipped with the release, loaded into the organization at start."""
        if ref.namespace is not Namespace.BATON:
            raise ValueError("a built-in document is in namespace baton")
        return cls._of(org_id, ref, title, document, now, meta_ref)

    @classmethod
    def _of(
        cls,
        org_id: uuid.UUID,
        ref: SchemaRef,
        title: str,
        document: Mapping[str, Any],
        now: dt.datetime,
        meta_ref: SchemaRef | None,
    ) -> SchemaDocument:
        title = title.strip()
        if not 1 <= len(title) <= TITLE_LIMIT:
            raise ValidationFailed(
                f"A document's title is 1 to {TITLE_LIMIT} characters.", errors=[("/document/title", "length")]
            )
        return cls(
            id=str(ref),
            org_id=org_id,
            ref=ref,
            title=title,
            document=document,
            digest=digest(document),
            published_at=now,
            meta_ref=meta_ref,
        )

    def published_event(self) -> DomainEvent:
        """The ``schema.published`` entry of this version (a built-in one is journaled by the system)."""
        return self._published(None)

    def _published(self, based_on: SchemaRef | None) -> DomainEvent:
        return DomainEvent(
            "schema.published",
            SUBJECT,
            str(self.ref),
            {
                "ref": str(self.ref),
                "kind": self.ref.kind.value,
                "digest": self.digest.hex(),
                "project": str(self.project_id) if self.project_id is not None else None,
                "based_on": str(based_on) if based_on is not None else None,
            },
            (self.reason,) if self.reason is not None else (),
        )

    # -- withdrawal ----------------------------------------------------------------------------------------------

    @property
    def withdrawn(self) -> bool:
        return self.withdrawn_at is not None

    def withdraw(self, *, fixed_by: SchemaDocument, reason: TextField, now: dt.datetime) -> list[DomainEvent]:
        if self.ref.namespace is Namespace.BATON:
            raise Forbidden("A built-in document changes only through a release, which ships a new version.")
        if self.withdrawn_by is not None:
            raise TransitionNotAllowed("schema version", "withdrawn", "withdraw", [])
        if fixed_by.ref.family != self.ref.family or fixed_by.ref.version <= self.ref.version:
            raise ValidationFailed(
                "A version is withdrawn in favor of a fixed later version of the same name.",
                errors=[("/fixed_by", "the fix is a later version of the same name")],
            )
        fixed_by.require_current("/fixed_by")
        self.withdrawn_at = now
        self.withdrawn_by = fixed_by.ref
        self.withdraw_reason = reason
        return [
            DomainEvent(
                "schema.withdrawn",
                SUBJECT,
                str(self.ref),
                {"ref": str(self.ref), "fixed_by": str(fixed_by.ref)},
                (reason,),
            )
        ]

    def require_current(self, pointer: str) -> None:
        """A new write may name this version: 422 ``schema-withdrawn`` with ``fixed_by`` once it is withdrawn.

        Reads, and records written under the version, never call this (D82, D114)."""
        if self.withdrawn_by is not None:
            raise withdrawn_error(self.ref, self.withdrawn_by, pointer)
