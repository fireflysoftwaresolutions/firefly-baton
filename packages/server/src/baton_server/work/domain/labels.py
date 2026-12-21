"""Labels (R25.4): organization-wide, 1 to 50 characters, unique without regard to case."""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Final

from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import DomainEvent
from baton_server.work.domain.values import bounded_text

COLOR: Final = re.compile(r"^#[0-9a-f]{6}$")


def label_key(name: str) -> str:
    """The form two names are compared in (the unique index is on ``lower(name)``)."""
    return unicodedata.normalize("NFC", name).strip().casefold()


@dataclass(frozen=True, slots=True)
class Label:
    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    color: str | None
    created_at: dt.datetime

    @classmethod
    def create(
        cls, *, id: uuid.UUID, org_id: uuid.UUID, name: str, color: str | None, now: dt.datetime
    ) -> tuple[Label, list[DomainEvent]]:
        clean = bounded_text(name.strip(), pointer="/name", minimum=1, maximum=50)
        if color is not None and not COLOR.match(color):
            raise ValidationFailed("A label color is #rrggbb in lowercase hex.", errors=[("/color", "not a color")])
        label = cls(id, org_id, clean, color, now)
        return label, [DomainEvent("label.created", "label", id, {"name": clean})]
