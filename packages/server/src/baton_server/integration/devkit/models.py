"""Request bodies of the ``imports`` operations, as contracts/openapi.yaml defines them (unknown fields refused):
``ImportCreate``, ``ImportUpdate`` and ``ImportBatch``. A record's payload is the importer's (``baton_import``); the
service checks it by kind."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

SHA = r"^[0-9a-f]{40}([0-9a-f]{24})?$"
Commit = Annotated[str, StringConstraints(pattern=SHA)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    def wire(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_unset=True)


# An audit file of one machine's month: the month file, a day file or a held day (D220); exactly
# ``ImportCreate.chain_breaks[].file``'s pattern in contracts/openapi.yaml, which a test compares.
AUDIT_FILE = (
    r"^audit/[^/]{1,200}/([0-9]{4}-[0-9]{2}\.jsonl|[0-9]{4}-[0-9]{2}/[0-9]{4}-[0-9]{2}-[0-9]{2}(\.jsonl|\.held\.json))$"
)


class ChainBreakBody(Strict):
    file: Annotated[str, StringConstraints(pattern=AUDIT_FILE)]
    first_bad_line: Annotated[int, Field(ge=0)]
    kind: Literal["edited", "unlinked", "unreadable"]


class ImportCreateBody(Strict):
    source_system: Literal["devkit"]
    source_ref: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    source_commit: Commit | None = None
    dry_run: bool
    identity_map: dict[str, dict[str, str]] = Field(default_factory=dict[str, dict[str, str]])
    chain_breaks: Annotated[list[ChainBreakBody], Field(max_length=2000)] = Field(default_factory=list[ChainBreakBody])
    refuse_unverified: bool = False


class IdentityTargetBody(Strict):
    """An ``ImportIdentityMap`` entry: the member an identity maps to, and its device's name."""

    member: Annotated[str, StringConstraints(pattern=r"^mbr_[0-9a-hjkmnp-tv-z]{26}$")]
    device_name: Annotated[str, StringConstraints(max_length=200)] = ""  # absent unless sent: wire() leaves it out


class ImportUpdateBody(Strict):
    identity_map: Annotated[dict[str, IdentityTargetBody], Field(max_length=2000)]
    base_version: Annotated[int, Field(ge=1)] | None = None


class ChangelogLineBody(Strict):
    version: int | None = None
    at: str
    actor: str
    change: str
    why: str | None = None


class ImportRecordBody(Strict):
    kind: Literal[
        "project",
        "note",
        "initiative",
        "item",
        "plan",
        "session_line",
        "lesson",
        "delivery_policy",
        "audit_record",
        "operation",
    ]
    source_id: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    source_version: Annotated[int, Field(ge=0)]
    source_file: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    source_commit: Commit | None = None
    payload: dict[str, Any]
    changelog: Annotated[list[ChangelogLineBody], Field(max_length=2000)] = Field(
        default_factory=list[ChangelogLineBody]
    )


class ImportBatchBody(Strict):
    records: Annotated[list[ImportRecordBody], Field(min_length=1, max_length=500)]
