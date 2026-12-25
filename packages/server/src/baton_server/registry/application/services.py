"""Registry use cases (R41, R48, ADR 0033, ADR 0042): reading documents and versions, publishing an organization's
definitions, withdrawing a wrong version in favor of its fix, validating an instance against an exact version,
work item types with their templates, playbook documents, and loading the built-in documents into an organization.

Each method runs in the unit of work the caller opened, checks rights, changes the records and appends one journal
entry per change in the same transaction (R9.1).

Who may write (ADR 0042, decision 1): organization definitions and item types need an organization admin with the
admin scope, which exists only within 15 minutes of a console sign-in or on an admin token (step-up, ADR 0024); a
project playbook needs a maintainer of its project with the work scope. Project documents are read by members who
may see the project; every other document by every authenticated caller.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

from jsonschema import Draft202012Validator
from pyfly.container import component, service
from pyfly.context import post_construct

from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.identity.application.api import require_recent_sign_in, require_step_up
from baton_server.journal.application.api import AsOf, Journal
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.registry.application.contracts import (
    BuiltIns,
    check_dialect,
    load_built_ins,
    reference_problems,
)
from baton_server.registry.application.ports import (
    ItemTypeRepository,
    SchemaDocumentRepository,
    SchemaQuery,
    ValidatorCache,
)
from baton_server.registry.application.validation import compile_schema, pointer_of, registry_refs
from baton_server.registry.domain.documents import SchemaDocument
from baton_server.registry.domain.item_types import ItemType, require_key
from baton_server.registry.domain.procedures import Known, dropped_requirements
from baton_server.registry.domain.refs import (
    DEFINITION_KINDS,
    PAYLOAD_KINDS,
    Namespace,
    SchemaFamily,
    SchemaKind,
    SchemaRef,
    require_name,
    unknown_reference,
)
from baton_server.registry.domain.safety import schema_problems
from baton_server.registry.domain.templates import ItemTemplate
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, PreconditionRequired, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope

REASON_LIMIT: Final = 500
EMBEDDED: Final = {
    SchemaKind.RESULT_KIND: "details_schema",
    SchemaKind.CHECK_KIND: "evidence_schema",
    SchemaKind.EVIDENCE_KIND: "entry_schema",
}
_MAX_REFERENCED: Final = 20


@component
class BuiltInCatalog:
    """The built-in documents of this release, read once from ``baton.contracts.dir`` when the server starts; any
    problem refuses the start (D108)."""

    def __init__(self, properties: BatonProperties) -> None:
        self._folder = properties.contracts_dir
        self._built_ins: BuiltIns | None = None

    @post_construct
    def load(self) -> None:
        self._built_ins = load_built_ins(self._folder)

    @property
    def built_ins(self) -> BuiltIns:
        if self._built_ins is None:
            self.load()
        return cast("BuiltIns", self._built_ins)


@component
@dataclass(slots=True)
class RegistryDeps:
    documents: SchemaDocumentRepository
    item_types: ItemTypeRepository
    validators: ValidatorCache
    catalog: BuiltInCatalog
    portfolio: PortfolioApi
    journal: Journal
    clock: DatabaseClock


@dataclass(frozen=True, slots=True)
class ItemTypeView:
    item_type: ItemType
    template: ItemTemplate


@dataclass(frozen=True, slots=True)
class Validation:
    schema: SchemaRef
    errors: Sequence[tuple[str, str]]


def _invalid(detail: str, problems: Sequence[tuple[str, str]], at: str) -> ValidationFailed:
    return ValidationFailed(detail, errors=[(f"{at}{pointer}", message) for pointer, message in problems])


def _pointer_target(document: Mapping[str, Any], pointer: str) -> Any:
    node: Any = document
    for token in pointer.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        if isinstance(node, Mapping) and key in node:
            node = cast("Mapping[str, Any]", node)[key]
        elif isinstance(node, list) and key.isdigit() and int(key) < len(cast("list[Any]", node)):
            node = cast("list[Any]", node)[int(key)]
        else:
            return None
    return node


@service
class RegistryService:
    def __init__(self, deps: RegistryDeps) -> None:
        self._d = deps
        self._meta: dict[SchemaKind, Draft202012Validator] = {}

    # -- rights --------------------------------------------------------------------------------------------------

    async def _require_admin(self, principal: Principal) -> None:
        """An organization admin with the admin scope, within 15 minutes of a console sign-in or on an admin token."""
        require_step_up(principal, await self._d.clock.now())
        if not principal.has_scope(Scope.ADMIN):
            raise Forbidden("This needs the admin scope.", slug=ProblemType.RECENT_SIGN_IN_REQUIRED)

    async def _require_writer(self, principal: Principal, project_id: uuid.UUID | None) -> None:
        """An admin for an organization definition, a maintainer with the work scope for a project playbook; both
        with a fresh sign-in, so no token an agent holds ever publishes or withdraws one (ADR 0042 decision 1, D128)."""
        if project_id is None:
            await self._require_admin(principal)
            return
        await self._d.portfolio.require_project(
            principal, project_id, ProjectRole.MAINTAINER, scope=Scope.WORK, writable=True
        )
        require_recent_sign_in(principal, await self._d.clock.now())

    async def _visible(self, principal: Principal) -> frozenset[uuid.UUID]:
        return await self._d.portfolio.visible_projects(principal)

    async def _may_read(self, principal: Principal, document: SchemaDocument) -> bool:
        return document.project_id is None or document.project_id in await self._visible(principal)

    async def _readable(
        self,
        principal: Principal,
        document: SchemaDocument | None,
        *,
        moment: AsOf | None = None,
        present: SchemaDocument | None = None,
    ) -> SchemaDocument:
        """The document the caller may read; as of ``moment``, a version missing then but readable now answers 404
        ``did_not_exist_as_of`` (today's rights decide, so a hidden one answers the plain 404 of the present)."""
        if document is not None and await self._may_read(principal, document):
            return document
        if moment is not None and document is None and present is not None and await self._may_read(principal, present):
            raise NotFound.did_not_exist("schema version", moment.committed_at)
        raise NotFound("schema version")

    # -- reads ---------------------------------------------------------------------------------------------------

    async def list_documents(
        self,
        principal: Principal,
        page: PageRequest,
        *,
        kind: SchemaKind | None = None,
        namespace: Namespace | None = None,
        name: str | None = None,
        project_id: uuid.UUID | None = None,
        latest: bool = False,
        moment: AsOf | None = None,
    ) -> Page[SchemaDocument]:
        """``listSchemas``; as of ``moment``, the versions as they stood then."""
        visible = await self._visible(principal)
        if project_id is not None and project_id not in visible:
            raise NotFound("project")
        query = SchemaQuery(visible, kind=kind, namespace=namespace, name=name, project_id=project_id, latest=latest)
        return await self._d.documents.list(principal.org_id, query, page, moment=moment)

    async def list_versions(
        self, principal: Principal, family: SchemaFamily, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[SchemaDocument]:
        """``listSchemaVersions``; as of ``moment``, a name first published later answers 404
        ``did_not_exist_as_of``."""
        query = SchemaQuery(
            await self._visible(principal), kind=family.kind, namespace=family.namespace, name=family.name
        )
        found = await self._d.documents.list(principal.org_id, query, page, moment=moment)
        if not found.items and page.after is None:
            if (
                moment is not None
                and (await self._d.documents.list(principal.org_id, query, PageRequest.of(1, None))).items
            ):
                raise NotFound.did_not_exist("schema", moment.committed_at)
            raise NotFound("schema")
        return found

    async def get(self, principal: Principal, ref: SchemaRef, *, moment: AsOf | None = None) -> SchemaDocument:
        """``getSchemaVersion``; as of ``moment``, the version as it stood then (not yet withdrawn, or missing)."""
        found = await self._d.documents.get(principal.org_id, ref, moment=moment)
        present = await self._d.documents.get(principal.org_id, ref) if moment is not None and found is None else None
        return await self._readable(principal, found, moment=moment, present=present)

    async def list_playbooks(
        self,
        principal: Principal,
        page: PageRequest,
        *,
        item_type: str | None,
        project_id: uuid.UUID | None,
        moment: AsOf | None = None,
    ) -> Page[SchemaDocument]:
        """``listPlaybooks``: the newest version of each that is not withdrawn, as of ``moment`` when given."""
        projects: frozenset[uuid.UUID] = frozenset()
        if project_id is not None:
            if project_id not in await self._visible(principal):
                raise NotFound("project")
            projects = frozenset({project_id})
        query = SchemaQuery(projects, kind=SchemaKind.PLAYBOOK, item_type=item_type, latest=True)
        return await self._d.documents.list(principal.org_id, query, page, moment=moment)

    async def playbook(
        self, principal: Principal, family: SchemaFamily, version: int | None, *, moment: AsOf | None = None
    ) -> SchemaDocument:
        """A playbook version; without ``version`` the newest one that is not withdrawn (as of ``moment``, the
        newest then)."""
        if version is not None:
            return await self.get(principal, family.at(version), moment=moment)
        found = await self._d.documents.latest(principal.org_id, family, moment=moment)
        present = (
            await self._d.documents.latest(principal.org_id, family) if moment is not None and found is None else None
        )
        return await self._readable(principal, found, moment=moment, present=present)

    # -- validation ----------------------------------------------------------------------------------------------

    def _schema_of(self, document: SchemaDocument, pointer: str, at: str) -> Mapping[str, Any]:
        if pointer == "":
            if document.ref.kind is SchemaKind.ITEM_TYPE:
                return ItemTemplate.of(document.document).fields_schema()
            if document.ref.kind in PAYLOAD_KINDS or document.ref.kind is SchemaKind.META:
                return document.document
            held = EMBEDDED.get(document.ref.kind)
            hint = f"; its schema is at /{held}" if held else ""
            raise ValidationFailed(
                f"A {document.ref.kind.value} document is not itself a schema{hint}.",
                errors=[(at, "name the pointer of the schema the document holds")],
            )
        target = _pointer_target(document.document, pointer)
        if not isinstance(target, Mapping):
            raise ValidationFailed("The pointer does not name a schema in the document.", errors=[(at, "no schema")])
        return cast("Mapping[str, Any]", target)

    async def _referenced(self, org_id: uuid.UUID, schema: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
        """The registry documents a schema refers to, transitively, as schemas by their reference."""
        found: dict[str, Mapping[str, Any]] = {}
        todo = registry_refs(schema)
        while todo and len(found) < _MAX_REFERENCED:
            text = todo.pop(0)
            if text in found:
                continue
            document = await self._d.documents.get(org_id, SchemaRef.parse(text, pointer="/$ref"))
            if document is None:
                raise unknown_reference(text, "/$ref")
            found[text] = self._schema_of(document, "", "/$ref")
            todo += [ref for ref in registry_refs(found[text]) if ref not in found]
        return found

    async def errors_of(
        self, org_id: uuid.UUID, document: SchemaDocument, instance: Any, *, schema_pointer: str = ""
    ) -> list[tuple[str, str]]:
        """Every error of ``instance`` against the schema ``document`` holds at ``schema_pointer``."""
        namespace_key = org_id if document.ref.namespace is Namespace.ORG else None
        key = (namespace_key, str(document.ref), schema_pointer)
        compiled = self._d.validators.get(key)
        if compiled is None:
            schema = self._schema_of(document, schema_pointer, "/pointer")
            compiled = compile_schema(schema, await self._referenced(org_id, schema))
            self._d.validators.put(key, compiled)
        return list(compiled.errors(instance))

    async def document_of(self, org_id: uuid.UUID, ref: SchemaRef, pointer: str, *, current: bool) -> SchemaDocument:
        """The document a write names, 422 ``schema-version-unknown`` when there is none and, for a new write
        (``current``), ``schema-withdrawn`` with the fix once it is withdrawn."""
        document = await self._d.documents.get(org_id, ref)
        if document is None:
            raise unknown_reference(str(ref), pointer)
        if current:
            document.require_current(pointer)
        return document

    async def validate(self, principal: Principal, ref: SchemaRef, pointer: str, instance: Any) -> Validation:
        """``validateAgainstSchema``: no write, so a withdrawn version still validates its records."""
        document = await self._readable(principal, await self._d.documents.get(principal.org_id, ref))
        return Validation(ref, await self.errors_of(principal.org_id, document, instance, schema_pointer=pointer))

    # -- publishing ----------------------------------------------------------------------------------------------

    def _meta_validator(self, kind: SchemaKind) -> Draft202012Validator:
        validator = self._meta.get(kind)
        if validator is None:
            built_ins = self._d.catalog.built_ins
            meta = built_ins.document(SchemaRef(Namespace.BATON, SchemaKind.META, kind.value, 1)).document
            validator = Draft202012Validator(meta, registry=built_ins.meta_registry())
            self._meta[kind] = validator
        return validator

    async def _known(self, org_id: uuid.UUID, document: Mapping[str, Any]) -> Known:
        names = await self._d.documents.names(
            org_id, [SchemaKind.ITEM_TYPE, SchemaKind.RESULT_KIND, SchemaKind.CHECK_KIND, SchemaKind.CAPABILITY]
        )
        applies_to: dict[str, frozenset[str]] = {}
        for check_kind in names.get(SchemaKind.CHECK_KIND, frozenset()):
            for namespace in (Namespace.BATON, Namespace.ORG):
                found = await self._d.documents.latest(
                    org_id, SchemaFamily(namespace, SchemaKind.CHECK_KIND, check_kind), current=False
                )
                if found is not None:
                    listed = cast("list[Any]", found.document.get("applies_to") or [])
                    applies_to[check_kind] = applies_to.get(check_kind, frozenset()) | {str(x) for x in listed}
        playbooks: set[str] = set()
        procedure = document.get("procedure")
        if isinstance(procedure, str):
            try:
                if await self._d.documents.get(org_id, SchemaRef.parse(procedure)) is not None:
                    playbooks.add(procedure)
            except ValidationFailed:
                pass
        return Known(
            item_types=names.get(SchemaKind.ITEM_TYPE, frozenset()),
            result_kinds=names.get(SchemaKind.RESULT_KIND, frozenset()),
            check_kinds=names.get(SchemaKind.CHECK_KIND, frozenset()),
            capabilities=names.get(SchemaKind.CAPABILITY, frozenset()),
            playbooks=frozenset(playbooks),
            applies_to=applies_to,
        )

    async def _checked(self, org_id: uuid.UUID, ref: SchemaRef, document: Mapping[str, Any]) -> dict[str, Any]:
        """The document with its identity filled in, valid against its meta-schema, its embedded schema safe and
        its references resolved; 422 ``validation`` with ``/document`` pointers otherwise."""
        filled = dict(document)
        identity: dict[str, Any] = {
            "ref": str(ref),
            "kind": ref.kind.value,
            "name": ref.name,
            "version": ref.version,
            "meta": str(ref.kind.meta_ref),
        }
        for key, value in identity.items():
            if key in filled and filled[key] != value:
                raise ValidationFailed(
                    f"The document's {key} must be {value!r} for this publication.",
                    errors=[(f"/document/{key}", f"must be {value!r}")],
                )
            filled[key] = value
        errors = sorted(
            self._meta_validator(ref.kind).iter_errors(filled),
            key=lambda error: list(map(str, error.absolute_path)),
        )
        if errors:
            raise _invalid(
                f"The document does not follow {ref.kind.meta_ref}.",
                [(pointer_of(list(error.absolute_path)), error.message) for error in errors[:50]],
                "/document",
            )
        embedded = EMBEDDED.get(ref.kind)
        if embedded is not None and isinstance(filled.get(embedded), Mapping):
            inner = cast("Mapping[str, Any]", filled[embedded])
            problems = check_dialect(inner) + schema_problems(inner)
            if problems:
                raise _invalid("The embedded schema breaks the registry's rules.", problems, f"/document/{embedded}")
        problems = reference_problems(ref.kind, filled, await self._known(org_id, filled))
        if problems:
            raise _invalid("The document names definitions that do not exist.", problems, "/document")
        return filled

    async def _next(self, org_id: uuid.UUID, family: SchemaFamily, based_on: SchemaRef | None) -> SchemaRef:
        latest = await self._d.documents.latest(org_id, family, current=False)
        if based_on is not None and (latest is None or latest.ref != based_on):
            raise Conflict(
                ProblemType.STALE_VERSION,
                f"{based_on} is not the newest version of {family}; read the versions and publish again.",
                extensions={"current": {"ref": str(latest.ref)} if latest is not None else {}},
            )
        return family.at(latest.ref.version + 1 if latest is not None else 1)

    @staticmethod
    def _refuse_published(ref: SchemaRef, document: Mapping[str, Any]) -> None:
        """A document that names a version already published (its ``version``, or its ``ref`` in the family) asks to
        change it, and a published version never changes (R48.3): 409 ``stale-version`` naming the newest version,
        as a stale ``based_on`` does (D411). Any other identity that disagrees is left to ``_checked`` (422)."""
        if ref.version == 1:
            return
        named: int | None = None
        version = document.get("version")
        if isinstance(version, int) and not isinstance(version, bool):
            named = version
        elif isinstance(document.get("ref"), str):
            try:
                found = SchemaRef.parse(str(document["ref"]))
            except ValidationFailed:
                found = None
            if found is not None and found.family == ref.family:
                named = found.version
        if named is None or not 1 <= named < ref.version:
            return
        newest = ref.family.at(ref.version - 1)
        raise Conflict(
            ProblemType.STALE_VERSION,
            f"{ref.family.at(named)} is already published and never changes; the newest version of {ref.family} is "
            f"{newest}: publish the document without a version to add the next one.",
            extensions={"current": {"ref": str(newest)}},
        )

    async def _text(self, principal: Principal, field: str, text: str) -> TextField:
        return await self._d.journal.store_text(
            principal.org_id, field, text, author_member_id=principal.member_id, limit=REASON_LIMIT
        )

    async def _record(
        self, principal: Principal, events: Sequence[DomainEvent], project_id: uuid.UUID | None = None
    ) -> None:
        await self._d.journal.record(
            principal.org_id,
            ChainRef.organization(principal.org_id),
            events,
            principal.attribution(),
            project_id=project_id,
        )

    def _require_member(self, principal: Principal) -> uuid.UUID:
        if principal.member_id is None:
            raise Forbidden("A member publishes definitions.")
        return principal.member_id

    async def publish(
        self,
        principal: Principal,
        kind: SchemaKind,
        name: str,
        document: Mapping[str, Any],
        *,
        reason: str,
        project_id: uuid.UUID | None = None,
        based_on: SchemaRef | None = None,
    ) -> SchemaDocument:
        """``publishSchemaVersion``: the next version of an organization definition (item templates go through
        ``updateItemType``, which keeps the type's prefix)."""
        if kind not in DEFINITION_KINDS:
            raise ValidationFailed(
                "Organizations publish definitions only.", errors=[("/kind", f"only baton publishes {kind.value}")]
            )
        family = SchemaFamily(Namespace.ORG, kind, require_name(name))
        if based_on is not None and based_on.family != family:
            raise ValidationFailed(
                "based_on names another document.", errors=[("/based_on", f"not a version of {family}")]
            )
        if project_id is not None and kind is not SchemaKind.PLAYBOOK:
            raise ValidationFailed("A project document is a playbook.", errors=[("/project", "only a playbook")])
        await self._require_writer(principal, project_id)
        if kind is SchemaKind.ITEM_TYPE:
            item_type = await self._d.item_types.get(principal.org_id, name)
            if item_type is None:
                raise ValidationFailed(
                    "An item template belongs to a type; create the type with createItemType.",
                    errors=[("/name", "no such item type")],
                )
            document = self._as_template(document, item_type)
        if kind is SchemaKind.PLAYBOOK:
            await self._require_template_kept(principal.org_id, document)
        return await self._publish(principal, family, document, reason, project_id=project_id, based_on=based_on)

    async def _require_template_kept(self, org_id: uuid.UUID, playbook: Mapping[str, Any]) -> None:
        """A playbook of an item type keeps every check the type's current template requires on a result kind
        (R16.14, ADR 0034): 422 naming each one it drops."""
        name = playbook.get("item_type")
        item_type = await self._d.item_types.get(org_id, name) if isinstance(name, str) else None
        template = await self._d.documents.get(org_id, item_type.template_ref) if item_type is not None else None
        if item_type is None or template is None:
            return
        dropped = dropped_requirements(playbook, template.document, item_type.key)
        if dropped:
            raise ValidationFailed(
                "A playbook can add requirements, never remove them.",
                errors=[(f"/document{c.problem[0]}", c.problem[1], {"required_check": c.fields}) for c in dropped],
            )

    async def _publish(
        self,
        principal: Principal,
        family: SchemaFamily,
        document: Mapping[str, Any],
        reason: str,
        *,
        project_id: uuid.UUID | None = None,
        based_on: SchemaRef | None = None,
    ) -> SchemaDocument:
        member_id = self._require_member(principal)
        ref = await self._next(principal.org_id, family, based_on)
        self._refuse_published(ref, document)
        filled = await self._checked(principal.org_id, ref, document)
        published, events = SchemaDocument.publish(
            org_id=principal.org_id,
            ref=ref,
            title=str(filled.get("title", "")),
            document=filled,
            published_by_member_id=member_id,
            reason=await self._text(principal, "reason", reason),
            now=await self._d.clock.now(),
            project_id=project_id,
            based_on=based_on,
        )
        await self._d.documents.add(published)
        await self._record(principal, events, project_id)
        return published

    async def withdraw(
        self, principal: Principal, ref: SchemaRef, *, fixed_by: SchemaRef, reason: str
    ) -> SchemaDocument:
        """``withdrawSchemaVersion``: new writes naming ``ref`` answer ``schema-withdrawn`` with the fix; records
        written under it, and runs pinned to it, stay as they are (D82, D114)."""
        wrong = await self._readable(principal, await self._d.documents.get(principal.org_id, ref))
        await self._require_writer(principal, wrong.project_id)
        fix = await self._d.documents.get(principal.org_id, fixed_by)
        if fix is None:
            raise unknown_reference(str(fixed_by), "/fixed_by")
        events = wrong.withdraw(
            fixed_by=fix, reason=await self._text(principal, "reason", reason), now=await self._d.clock.now()
        )
        if not await self._d.documents.withdraw(wrong):
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, f"{ref} was withdrawn by another request.")
        await self._record(principal, events, wrong.project_id)
        return wrong

    # -- item types ----------------------------------------------------------------------------------------------

    def _as_template(self, document: Mapping[str, Any], item_type: ItemType) -> dict[str, Any]:
        template = dict(document)
        for key, value in (("key", item_type.key), ("prefix", item_type.prefix), ("built_in", False)):
            if key in template and template[key] != value:
                raise ValidationFailed(
                    f"A template of {item_type.key} keeps its {key}.",
                    errors=[(f"/document/{key}", f"must be {value!r}")],
                )
            template[key] = value
        return template

    async def _view(self, item_type: ItemType, *, moment: AsOf | None = None) -> ItemTypeView:
        document = await self._d.documents.get(item_type.org_id, item_type.template_ref, moment=moment)
        if document is None:
            raise NotFound("item type template")
        return ItemTypeView(item_type, ItemTemplate.of(document.document))

    async def list_item_types(
        self, principal: Principal, *, hidden: bool, moment: AsOf | None = None
    ) -> list[ItemTypeView]:
        """``listItemTypes``; as of ``moment``, the types as they stood then, each with the template it named."""
        found = await self._d.item_types.list(principal.org_id, hidden=hidden, moment=moment)
        return [await self._view(item_type, moment=moment) for item_type in found]

    async def item_type(self, principal: Principal, key: str, *, moment: AsOf | None = None) -> ItemTypeView:
        """``getItemType``; as of ``moment``, the type as it stood then (404 ``did_not_exist_as_of`` before it was
        created)."""
        found = await self._d.item_types.get(principal.org_id, key, moment=moment)
        if found is None:
            if moment is not None and await self._d.item_types.get(principal.org_id, key) is not None:
                raise NotFound.did_not_exist("item type", moment.committed_at)
            raise NotFound("item type")
        return await self._view(found, moment=moment)

    async def create_item_type(
        self, principal: Principal, *, key: str, name: str, prefix: str, template: Mapping[str, Any], reason: str
    ) -> ItemTypeView:
        """``createItemType``: the type with its template published as ``org:item-type/<key>@<next>``."""
        await self._require_admin(principal)
        require_key(key)
        candidate, created = ItemType.create(
            org_id=principal.org_id,
            key=key,
            name=name,
            prefix=prefix,
            template_ref=SchemaRef(Namespace.ORG, SchemaKind.ITEM_TYPE, key, 1),
            now=await self._d.clock.now(),
        )
        published = await self._publish(
            principal,
            SchemaFamily(Namespace.ORG, SchemaKind.ITEM_TYPE, key),
            self._as_template(template, candidate),
            reason,
        )
        item_type = dataclasses.replace(candidate, template_ref=published.ref)
        created = [
            dataclasses.replace(event, payload={**event.payload, "template": str(published.ref)}) for event in created
        ]
        await self._d.item_types.add(item_type)
        await self._record(principal, created)
        return ItemTypeView(item_type, ItemTemplate.of(published.document))

    async def update_item_type(
        self,
        principal: Principal,
        key: str,
        *,
        based_on: int | None,
        reason: str,
        name: str | None = None,
        hidden: bool | None = None,
        template: Mapping[str, Any] | None = None,
    ) -> ItemTypeView:
        """``updateItemType``: rename, hide or show the type, or publish its next template version; items keep the
        version they were created with until ``moveItemTemplate`` (R41.5)."""
        await self._require_admin(principal)
        if based_on is None:
            raise PreconditionRequired()
        item_type = await self._d.item_types.get(principal.org_id, key)
        if item_type is None:
            raise NotFound("item type")
        changes: dict[str, Any] = {}
        if name is not None:
            changes["name"] = name
        if hidden is not None:
            changes["hidden"] = hidden
        if template is not None:
            published = await self._publish(
                principal,
                SchemaFamily(Namespace.ORG, SchemaKind.ITEM_TYPE, key),
                self._as_template(template, item_type),
                reason,
            )
            changes["template_ref"] = published.ref
        events = item_type.change(based_on=based_on, **changes)
        if events:
            await self._d.item_types.save(item_type, based_on=based_on)
            await self._record(principal, events)
        return await self._view(item_type)

    # -- built-in documents --------------------------------------------------------------------------------------

    async def seed(self, org_id: uuid.UUID) -> tuple[int, int]:
        """Load this release's built-in documents and item types into the organization: an insert of each missing
        reference and type, never an update; each inserted one is journaled by the system. Answers how many
        documents and types were inserted."""
        built_ins = self._d.catalog.built_ins
        now = await self._d.clock.now()
        documents = [
            SchemaDocument.built_in(
                org_id=org_id,
                ref=built.ref,
                title=built.title,
                document=built.document,
                now=now,
                meta_ref=built.meta_ref,
            )
            for built in built_ins.documents
        ]
        inserted = set(await self._d.documents.add_missing(org_id, documents))
        events: list[DomainEvent] = [document.published_event() for document in documents if document.ref in inserted]
        created: dict[str, tuple[ItemType, list[DomainEvent]]] = {
            built.key: ItemType.create(
                org_id=org_id,
                key=built.key,
                name=built.name,
                prefix=built.prefix,
                template_ref=built.template_ref,
                now=now,
                built_in=True,
            )
            for built in built_ins.item_types
        }
        added = set(await self._d.item_types.add_missing(org_id, [item_type for item_type, _ in created.values()]))
        for key, (_, type_events) in created.items():
            if key in added:
                events += type_events
        if events:
            await self._d.journal.record(
                org_id, ChainRef.organization(org_id), events, Attribution(org_id=org_id, trust=TrustLevel.SYSTEM)
            )
        return len(inserted), len(added)

    async def item_types(self, org_id: uuid.UUID, keys: Collection[str] | None) -> dict[str, ItemType]:
        """The organization's types by key: those of ``keys`` that exist, or every one (hidden too)."""
        if keys is None:
            return {found.key: found for found in await self._d.item_types.list(org_id, hidden=True)}
        found: dict[str, ItemType] = {}
        for key in keys:
            item_type = await self._d.item_types.get(org_id, key)
            if item_type is not None:
                found[key] = item_type
        return found

    async def latest(self, org_id: uuid.UUID, family: SchemaFamily) -> SchemaDocument | None:
        """The newest version of a name that is not withdrawn."""
        return await self._d.documents.latest(org_id, family)

    async def organizations(self) -> Sequence[uuid.UUID]:
        return await self._d.documents.organizations()

    async def documents(
        self, org_id: uuid.UUID, refs: Collection[SchemaRef], *, moment: AsOf | None = None
    ) -> Mapping[SchemaRef, SchemaDocument]:
        """The versions of these references that exist; as of ``moment``, as they stood then."""
        return await self._d.documents.many(org_id, refs, moment=moment)
