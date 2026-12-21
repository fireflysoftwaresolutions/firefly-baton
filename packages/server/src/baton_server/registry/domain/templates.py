"""Item templates: what an ``item-type`` document declares (R41.2 to R41.4).

A template has typed fields (text, long text, number, date, choice, member, URI, boolean; at most 25), description
sections, done-when criteria, required checks by check kind, required approvals by count and project role, the
result kinds it expects and its procedure. An item's ``fields`` are validated against the JSON Schema its template
version builds: required fields present, each value of its kind, nothing undeclared, an optional field cleared with
``null``. Dates are written ``YYYY-MM-DD`` and checked by pattern, since ``format`` only annotates.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

from baton_server.registry.domain.refs import SchemaRef

TEXT_LIMIT: Final = 200
LONG_TEXT_LIMIT: Final = 10_000
URI_LIMIT: Final = 2_048
MEMBER_ID: Final = "^mbr_[0-9a-hjkmnp-tv-z]{26}$"
DATE: Final = "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
URI: Final = "^[a-z][a-z0-9+.-]*:[^\\s]+$"


@dataclass(frozen=True, slots=True)
class ItemField:
    name: str
    label: str
    value_kind: str
    required: bool
    choices: tuple[str, ...] = ()
    max_length: int | None = None

    def schema(self) -> dict[str, Any]:
        if self.value_kind == "choice":
            return {"enum": [*self.choices] if self.required else [*self.choices, None]}
        shape: dict[str, Any]
        match self.value_kind:
            case "text":
                shape = {"type": "string", "minLength": 1, "maxLength": self.max_length or TEXT_LIMIT}
            case "long_text":
                shape = {"type": "string", "minLength": 1, "maxLength": self.max_length or LONG_TEXT_LIMIT}
            case "number":
                shape = {"type": "number"}
            case "date":
                shape = {"type": "string", "pattern": DATE}
            case "member":
                shape = {"type": "string", "pattern": MEMBER_ID}
            case "uri":
                shape = {"type": "string", "minLength": 3, "maxLength": self.max_length or URI_LIMIT, "pattern": URI}
            case "boolean":
                shape = {"type": "boolean"}
            case _:
                raise ValueError(f"unknown value kind {self.value_kind!r}")
        if not self.required:
            shape["type"] = [shape["type"], "null"]
        return shape


@dataclass(frozen=True, slots=True)
class Section:
    name: str
    label: str
    required: bool


@dataclass(frozen=True, slots=True)
class RequiredCheck:
    kind: str
    on: str | None = None
    min: int = 1


@dataclass(frozen=True, slots=True)
class RequiredApproval:
    count: int
    role: str


def _records(document: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    value = document.get(key)
    return [cast("Mapping[str, Any]", item) for item in cast("list[Any]", value or []) if isinstance(item, Mapping)]


@dataclass(frozen=True, slots=True)
class ItemTemplate:
    fields: tuple[ItemField, ...]
    sections: tuple[Section, ...]
    done_when: tuple[str, ...]
    required_checks: tuple[RequiredCheck, ...]
    required_approvals: tuple[RequiredApproval, ...]
    result_kinds: tuple[str, ...]
    procedure: SchemaRef

    @classmethod
    def of(cls, document: Mapping[str, Any]) -> ItemTemplate:
        """The template of an ``item-type`` document already valid against ``baton:meta/item-type@1``."""
        return cls(
            fields=tuple(
                ItemField(
                    name=str(field["name"]),
                    label=str(field["label"]),
                    value_kind=str(field["value_kind"]),
                    required=bool(field["required"]),
                    choices=tuple(str(choice) for choice in cast("list[Any]", field.get("choices") or [])),
                    max_length=int(field["max_length"]) if field.get("max_length") is not None else None,
                )
                for field in _records(document, "fields")
            ),
            sections=tuple(
                Section(str(section["name"]), str(section["label"]), bool(section["required"]))
                for section in _records(document, "sections")
            ),
            done_when=tuple(str(text) for text in cast("list[Any]", document.get("done_when") or [])),
            required_checks=tuple(
                RequiredCheck(str(check["kind"]), str(check["on"]) if "on" in check else None, int(check.get("min", 1)))
                for check in _records(document, "required_checks")
            ),
            required_approvals=tuple(
                RequiredApproval(int(approval["count"]), str(approval["role"]))
                for approval in _records(document, "required_approvals")
            ),
            result_kinds=tuple(str(kind) for kind in cast("list[Any]", document.get("result_kinds") or [])),
            procedure=SchemaRef.parse(str(document["procedure"]), pointer="/template/procedure"),
        )

    @property
    def required_sections(self) -> tuple[str, ...]:
        return tuple(section.name for section in self.sections if section.required)

    def fields_schema(self) -> dict[str, Any]:
        """The JSON Schema an item's ``fields`` follow under this template version."""
        return {
            "type": "object",
            "properties": {field.name: field.schema() for field in self.fields},
            "required": [field.name for field in self.fields if field.required],
            "additionalProperties": False,
        }

    def missing_required(self, values: Mapping[str, Any]) -> list[str]:
        """The required fields ``values`` lacks (absent or null), in the template's order."""
        return [field.name for field in self.fields if field.required and values.get(field.name) is None]

    def field_names(self) -> Sequence[str]:
        return [field.name for field in self.fields]
