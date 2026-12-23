"""The registry's records as the contract writes them (``SchemaVersion``, ``SchemaValidationResult``, ``ItemType``,
``PlaybookSummary``, ``Playbook``), shared by REST and MCP.

Each answer reads the people it names in one batch (``References.book``); a withdrawal's reason comes as
``AuthoredText`` with the frame agents receive. Lists leave each document out; a single version carries it whole.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.registry.application.services import ItemTypeView, Validation
from baton_server.registry.domain.documents import SchemaDocument
from baton_server.registry.domain.playbooks import PlaybookOutline
from baton_server.registry.domain.templates import ItemField
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.kernel.text import frame

type Body = dict[str, Any]

TEXT_LIMIT = 500


def _authored(text: TextField | None, book: ReferenceBook) -> Body | None:
    if text is None:
        return None
    author = book.member(text.author_member_id)
    name = str(author["display_name"]) if author is not None else "unknown"
    return {"text": text.text, "author": author, "framed": frame(text.text, name, None, TEXT_LIMIT)}


def _field(field: ItemField) -> Body:
    body: Body = {"name": field.name, "label": field.label, "value_kind": field.value_kind, "required": field.required}
    if field.choices:
        body["choices"] = list(field.choices)
    if field.max_length is not None:
        body["max_length"] = field.max_length
    return body


def item_type_body(view: ItemTypeView) -> Body:
    item_type, template = view.item_type, view.template
    return {
        "key": item_type.key,
        "name": item_type.name,
        "prefix": item_type.prefix,
        "built_in": item_type.built_in,
        "hidden": item_type.hidden,
        "template": str(item_type.template_ref),
        "fields": [_field(field) for field in template.fields],
        "sections": [
            {"name": section.name, "label": section.label, "required": section.required}
            for section in template.sections
        ],
        "required_checks": [
            {"kind": check.kind, **({"on": check.on} if check.on is not None else {}), "min": check.min}
            for check in template.required_checks
        ],
        "required_approvals": [
            {"count": approval.count, "role": approval.role} for approval in template.required_approvals
        ],
        "result_kinds": list(template.result_kinds),
        "done_when": list(template.done_when),
        "procedure": str(template.procedure),
        "version": item_type.version,
    }


def validation_body(validation: Validation) -> Body:
    return {
        "valid": not validation.errors,
        "schema": str(validation.schema),
        "errors": [{"pointer": pointer, "message": message} for pointer, message in validation.errors],
    }


def playbook_summary(document: SchemaDocument) -> Body:
    outline = PlaybookOutline.of(document.document)
    return {
        "ref": str(document.ref),
        "namespace": document.ref.namespace.value,
        "name": document.ref.name,
        "version": document.ref.version,
        "title": outline.title or document.title,
        "description": outline.description,
        "item_type": outline.item_type,
        "project": encode("prj", document.project_id) if document.project_id is not None else None,
        "steps": outline.steps,
        "capabilities": list(outline.capabilities),
    }


def playbook_body(document: SchemaDocument) -> Body:
    return {"summary": playbook_summary(document), "digest": document.digest.hex(), "document": dict(document.document)}


@service
class RegistryBodies:
    def __init__(self, references: References) -> None:
        self._references = references

    async def _book(self, org_id: uuid.UUID, documents: Iterable[SchemaDocument]) -> ReferenceBook:
        people: set[uuid.UUID] = set()
        for document in documents:
            if document.published_by_member_id is not None:
                people.add(document.published_by_member_id)
            if document.withdraw_reason is not None and document.withdraw_reason.author_member_id is not None:
                people.add(document.withdraw_reason.author_member_id)
        return await self._references.book(org_id, members=sorted(people))

    @staticmethod
    def _version(document: SchemaDocument, book: ReferenceBook, *, with_document: bool) -> Body:
        body: Body = {
            "ref": str(document.ref),
            "namespace": document.ref.namespace.value,
            "kind": document.ref.kind.value,
            "name": document.ref.name,
            "version": document.ref.version,
            "project": encode("prj", document.project_id) if document.project_id is not None else None,
            "title": document.title,
            "digest": document.digest.hex(),
            "published_at": format_time(document.published_at),
            "published_by": book.member(document.published_by_member_id),
            "withdrawn_at": format_time(document.withdrawn_at) if document.withdrawn_at is not None else None,
            "withdrawn_by": str(document.withdrawn_by) if document.withdrawn_by is not None else None,
            "withdraw_reason": _authored(document.withdraw_reason, book),
        }
        if document.meta_ref is not None:
            body["meta"] = str(document.meta_ref)
        if with_document:
            body["document"] = dict(document.document)
        return body

    async def version(self, document: SchemaDocument) -> Body:
        return self._version(document, await self._book(document.org_id, [document]), with_document=True)

    async def page(self, org_id: uuid.UUID, page: Page[SchemaDocument]) -> Body:
        book = await self._book(org_id, page.items)
        return {
            "items": [self._version(document, book, with_document=False) for document in page.items],
            "next_cursor": page.next_cursor,
        }

    @staticmethod
    def playbooks(page: Page[SchemaDocument]) -> Body:
        return {"items": [playbook_summary(document) for document in page.items], "next_cursor": page.next_cursor}
