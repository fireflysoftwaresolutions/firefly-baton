"""Request bodies of the registry's operations, as contracts/openapi.yaml defines them (unknown fields refused)."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

SchemaRefText = Annotated[
    str, StringConstraints(pattern=r"^(baton|org):[a-z-]+/[a-z][a-z0-9_-]{0,62}@[1-9][0-9]{0,8}$")
]
ProjectId = Annotated[str, StringConstraints(pattern=r"^prj_[0-9a-hjkmnp-tv-z]{26}$")]
Reason = Annotated[str, StringConstraints(min_length=10, max_length=500)]
TypeKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,39}$")]
Prefix = Annotated[str, StringConstraints(pattern=r"^[A-Z]{1,3}$")]
TypeName = Annotated[str, StringConstraints(min_length=1, max_length=80)]


class SchemaPublish(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document: dict[str, Any]
    reason: Reason
    project: ProjectId | None = None
    based_on: SchemaRefText | None = None


class SchemaWithdraw(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fixed_by: SchemaRefText
    reason: Reason


class SchemaValidation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_: SchemaRefText = Field(alias="schema")
    instance: Any
    pointer: Annotated[str, StringConstraints(max_length=200)] = ""


class ItemTypeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: TypeKey
    name: TypeName
    prefix: Prefix
    template: dict[str, Any]
    reason: Reason


class ItemTypeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Reason
    name: TypeName | None = None
    hidden: bool | None = None
    template: dict[str, Any] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
