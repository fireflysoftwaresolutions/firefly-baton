"""Delivery policy documents (R30.1 reduced): a versioned JSON document per project or initiative.

baton checks only that the body is a JSON object of at most 64 KiB; every revision keeps the previous one readable
and needs a reason. The hash is SHA-256 of the document with sorted keys and compact separators.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from baton_server.portfolio.domain.values import require_reason
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.versions import require_version

MAX_DOCUMENT_BYTES: Final = 65_536


def _serialize(document: Mapping[str, Any]) -> bytes:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def document_sha256(document: Mapping[str, Any]) -> str:
    return hashlib.sha256(_serialize(document)).hexdigest()


@dataclass(frozen=True, slots=True)
class DeliveryPolicy:
    id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID | None
    initiative_id: uuid.UUID | None
    version: int
    document: Mapping[str, Any]
    sha256: str
    created_at: dt.datetime
    reason: TextField | None = None
    imported: bool = False

    @property
    def subject(self) -> tuple[str, uuid.UUID]:
        if self.project_id is not None:
            return "project", self.project_id
        if self.initiative_id is not None:
            return "initiative", self.initiative_id
        raise ValueError("a delivery policy belongs to a project or an initiative")

    @classmethod
    def revise(
        cls,
        current: DeliveryPolicy | None,
        *,
        org_id: uuid.UUID,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        document: Mapping[str, Any],
        based_on: int | None,
        reason: TextField,
        now: dt.datetime,
        version_id: uuid.UUID,
        imported: bool = False,
        source_version: int | None = None,
    ) -> tuple[DeliveryPolicy, list[DomainEvent]]:
        """The first version needs no base version; every later one names the version it revises. An imported
        version keeps devkit's number (``source_version``, R32.1) when it is above the current one; otherwise it is
        the next version, so versions never go back."""
        if (project_id is None) == (initiative_id is None):
            raise ValueError("a delivery policy belongs to exactly one project or initiative")
        require_reason(reason)
        if len(_serialize(document)) > MAX_DOCUMENT_BYTES:
            raise ValidationFailed(
                "A delivery policy document is at most 64 KiB.", errors=[("/document", "larger than 64 KiB")]
            )
        version = (
            1 if current is None and based_on is None else require_version(current.version if current else 0, based_on)
        )
        if source_version is not None and source_version > (current.version if current is not None else 0):
            version = source_version
        policy = cls(
            version_id,
            org_id,
            project_id,
            initiative_id,
            version,
            dict(document),
            document_sha256(document),
            now,
            reason,
            imported,
        )
        subject_type, subject_id = policy.subject
        event = DomainEvent(
            "delivery_policy.revised",
            subject_type,
            subject_id,
            {"version": version, "sha256": policy.sha256},
            texts=(reason,),
        )
        return policy, [event]
