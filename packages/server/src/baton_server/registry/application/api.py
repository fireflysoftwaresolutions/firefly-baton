"""The registry's published interface (layout.md rule 3), in the caller's unit of work.

Every write elsewhere that names a registry reference is validated here against exactly that version (ADR 0033,
decision 5): work items name their template and carry typed fields, results name their kind and carry details,
checks name their kind and carry evidence, and a playbook run names the playbook it is pinned to. An unknown
reference answers 422 ``schema-version-unknown``, a withdrawn one ``schema-withdrawn`` with its fix for a new
write (records written under it stay valid, D82), and an invalid value ``validation`` with a pointer per error.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from pyfly.container import service

from baton_server.journal.application.api import AsOf
from baton_server.registry.application.services import RegistryService
from baton_server.registry.domain.documents import SchemaDocument
from baton_server.registry.domain.refs import Namespace, SchemaFamily, SchemaKind, SchemaRef
from baton_server.registry.domain.templates import ItemField, ItemTemplate, RequiredApproval, RequiredCheck
from baton_server.shared.kernel.errors import NotFound, ValidationFailed

__all__ = [
    "ItemField",
    "ItemTemplate",
    "KindVersion",
    "PinnedPlaybook",
    "RegistryApi",
    "RequiredApproval",
    "RequiredCheck",
    "TypeTemplate",
]


@dataclass(frozen=True, slots=True)
class TypeTemplate:
    """A work item type with the template version an item follows."""

    type_key: str
    prefix: str
    template_ref: str
    template: ItemTemplate


@dataclass(frozen=True, slots=True)
class KindVersion:
    """The exact result or check kind version a record follows, with what its document decides for the record:
    a result kind's natural key template (``None``: the result's id is its key) and whether it is a document version;
    a check kind's independence (only a runner other than the producer counts, D10) and the result kinds it checks."""

    name: str
    ref: str
    natural_key: str | None = None
    document_like: bool = False
    independent: bool = False
    applies_to: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PinnedPlaybook:
    """The playbook version a run is pinned to, with its digest and document (ADR 0034, decision 3)."""

    ref: str
    digest: str
    document: Mapping[str, Any]
    item_type: str | None


def _validation(problems: list[tuple[str, str]], at: str, what: str) -> ValidationFailed:
    return ValidationFailed(
        f"The {what} do not follow the version they name.",
        errors=[(f"{at}{pointer}", message) for pointer, message in problems],
    )


@service
class RegistryApi:
    def __init__(self, service: RegistryService) -> None:
        self.service = service

    # -- work items ----------------------------------------------------------------------------------------------

    async def template_for(
        self, org_id: uuid.UUID, type_key: str, template: str | None, *, pointer: str = "/template"
    ) -> TypeTemplate:
        """The template a new item of ``type_key`` follows: the one it names (an ``item-type`` version of that
        type, not withdrawn), else the type's current version. An unknown or hidden type answers 422 at ``/type``."""
        item_type = await self.service.item_types(org_id, [type_key])
        found = item_type.get(type_key)
        if found is None or found.hidden:
            raise ValidationFailed(
                "The organization has no such work item type, or it is hidden.",
                errors=[("/type", "not an item type of the organization")],
            )
        ref = found.template_ref if template is None else SchemaRef.parse(template, pointer=pointer)
        if ref.kind is not SchemaKind.ITEM_TYPE or ref.name != type_key:
            raise ValidationFailed(
                f"A {type_key} follows a template of its own type.", errors=[(pointer, f"a template of {type_key}")]
            )
        document = await self.service.document_of(org_id, ref, pointer, current=True)
        return TypeTemplate(type_key, found.prefix, str(ref), ItemTemplate.of(document.document))

    async def template_of(self, org_id: uuid.UUID, template_ref: str) -> ItemTemplate:
        """The template an existing item follows, withdrawn or not (its records stay valid under it)."""
        document = await self.service.document_of(org_id, SchemaRef.parse(template_ref), "/template", current=False)
        return ItemTemplate.of(document.document)

    async def validate_fields(
        self,
        org_id: uuid.UUID,
        template_ref: str,
        values: Mapping[str, Any],
        *,
        pointer: str = "/fields",
        current: bool = True,
    ) -> None:
        """422 ``validation`` with a pointer under ``pointer`` for every error of an item's ``fields`` against
        its template version (``current``: a new write, so a withdrawn version is refused)."""
        ref = SchemaRef.parse(template_ref, pointer="/template")
        document = await self.service.document_of(org_id, ref, "/template", current=current)
        problems = await self.service.errors_of(org_id, document, dict(values))
        if problems:
            raise _validation(problems, pointer, "fields")

    async def prefixes(self, org_id: uuid.UUID) -> Mapping[str, str]:
        """Every type key of the organization with its id prefix."""
        return {key: found.prefix for key, found in (await self.service.item_types(org_id, None)).items()}

    # -- results and checks --------------------------------------------------------------------------------------

    async def _kind(
        self, org_id: uuid.UUID, kind: SchemaKind, name: str | None, ref_text: str | None
    ) -> SchemaDocument:
        pointer = "/kind_ref"
        if ref_text is not None:
            ref = SchemaRef.parse(ref_text, pointer=pointer)
            if ref.kind is not kind or (name is not None and ref.name != name):
                raise ValidationFailed(
                    f"The reference names another {kind.value}.", errors=[(pointer, f"not a {kind.value} of {name}")]
                )
            return await self.service.document_of(org_id, ref, pointer, current=True)
        if name is None:
            raise ValidationFailed(f"Name the {kind.value}.", errors=[(pointer, "required")])
        for namespace in (Namespace.ORG, Namespace.BATON):
            found = await self.service.latest(org_id, SchemaFamily(namespace, kind, name))
            if found is not None:
                return found
        raise ValidationFailed(
            f"The organization has no {kind.value} {name}.", errors=[("/kind", f"no such {kind.value}")]
        )

    async def result_kind(
        self, org_id: uuid.UUID, *, kind: str | None, kind_ref: str | None, details: Mapping[str, Any]
    ) -> KindVersion:
        """The result kind a new result follows (``kind_ref`` exactly, else the newest version of ``kind``), with
        its ``details`` validated against the kind's ``details_schema``."""
        document = await self._kind(org_id, SchemaKind.RESULT_KIND, kind, kind_ref)
        problems = await self.service.errors_of(org_id, document, dict(details), schema_pointer="/details_schema")
        if problems:
            raise _validation(problems, "/details", "details")
        template = document.document.get("natural_key")
        return KindVersion(
            document.ref.name,
            str(document.ref),
            natural_key=template if isinstance(template, str) else None,
            document_like=document.document.get("document_like") is True,
        )

    async def check_kind(
        self, org_id: uuid.UUID, *, kind: str | None, kind_ref: str | None, evidence: Mapping[str, Any] | None
    ) -> KindVersion:
        """The check kind a new check follows, with its ``evidence`` validated against the kind's
        ``evidence_schema`` when it gives one."""
        document = await self._kind(org_id, SchemaKind.CHECK_KIND, kind, kind_ref)
        if isinstance(document.document.get("evidence_schema"), Mapping):
            problems = await self.service.errors_of(
                org_id, document, dict(evidence or {}), schema_pointer="/evidence_schema"
            )
            if problems:
                raise _validation(problems, "/evidence", "evidence")
        applies_to = document.document.get("applies_to")
        return KindVersion(
            document.ref.name,
            str(document.ref),
            independent=document.document.get("independent") is True,
            applies_to=tuple(str(kind) for kind in applies_to) if isinstance(applies_to, list) else (),
        )

    # -- playbooks -----------------------------------------------------------------------------------------------

    async def playbook_to_start(
        self, org_id: uuid.UUID, *, namespace: str, name: str, version: int | None
    ) -> PinnedPlaybook:
        """The version a new run starts on (D114): the one named, refused with ``schema-withdrawn`` and its fix
        once withdrawn; without a version, the newest that is not withdrawn. Running runs never call this."""
        family = SchemaFamily(Namespace(namespace), SchemaKind.PLAYBOOK, name)
        if version is not None:
            document = await self.service.document_of(org_id, family.at(version), "/version", current=True)
        else:
            found = await self.service.latest(org_id, family)
            if found is None:
                raise NotFound("playbook")
            document = found
        item_type = document.document.get("item_type")
        return PinnedPlaybook(
            str(document.ref), document.digest.hex(), document.document, str(item_type) if item_type else None
        )

    async def pinned_playbook(self, org_id: uuid.UUID, ref: str) -> PinnedPlaybook:
        """The version a running run is pinned to, withdrawn or not: its steps start, close and are approved as
        pinned (D114)."""
        document = await self.service.document_of(org_id, SchemaRef.parse(ref), "/playbook", current=False)
        item_type = document.document.get("item_type")
        return PinnedPlaybook(
            str(document.ref), document.digest.hex(), document.document, str(item_type) if item_type else None
        )

    async def withdrawn_by(
        self, org_id: uuid.UUID, refs: Collection[str], *, moment: AsOf | None = None
    ) -> dict[str, str]:
        """Of these pinned versions, each one withdrawn, with the version that fixes it (``SchemaVersion.withdrawn_by``,
        D82); as of ``moment``, only those withdrawn by then. One read for all of them."""
        documents = await self.service.documents(org_id, {SchemaRef.parse(ref) for ref in refs}, moment=moment)
        return {
            str(ref): str(document.withdrawn_by)
            for ref, document in documents.items()
            if document.withdrawn_by is not None
        }

    # -- organizations -------------------------------------------------------------------------------------------

    async def load_built_ins(self, org_id: uuid.UUID) -> tuple[int, int]:
        """This release's built-in documents and item types into the organization (missing ones only): the start
        runs it for every organization, and a new organization's bootstrap in its own unit."""
        return await self.service.seed(org_id)
