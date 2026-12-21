"""A record's whole ``Attribution`` in its own columns (data-model.md, Conventions, "Attribution columns").

Every record whose answer embeds an attribution stores the principal column for column: the member, agent, device,
device label, session, lane, service account, on-behalf member and trust, each named ``<prefix><field>`` (the
prefix tells several attributions of one row apart, as ``from_`` and ``answered_by_`` on requests). A table may name
a column its own way (``comments.author_member_id``): ``names`` maps the field to it. Rows written before a table
carried its trust read back as None.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel

FIELDS = (
    "member_id",
    "agent_id",
    "device_id",
    "device_label",
    "session_id",
    "lane_id",
    "service_account_id",
    "on_behalf_member_id",
    "trust",
)


def _column(field: str, prefix: str, names: Mapping[str, str] | None) -> str:
    return names[field] if names is not None and field in names else prefix + field


def attribution_columns(
    by: Attribution | None, *, prefix: str = "", names: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """The column values of ``by`` (every one None when ``by`` is None)."""
    values: dict[str, Any] = {
        "member_id": by.member_id if by is not None else None,
        "agent_id": by.agent_id if by is not None else None,
        "device_id": by.device_id if by is not None else None,
        "device_label": by.device_label.value if by is not None and by.device_label is not None else None,
        "session_id": by.session_id if by is not None else None,
        "lane_id": by.lane_id if by is not None else None,
        "service_account_id": by.service_account_id if by is not None else None,
        "on_behalf_member_id": by.on_behalf_of if by is not None else None,
        "trust": by.trust.value if by is not None else None,
    }
    return {_column(field, prefix, names): value for field, value in values.items()}


def attribution_of(
    org_id: uuid.UUID, row: Any, *, prefix: str = "", names: Mapping[str, str] | None = None
) -> Attribution | None:
    """The attribution stored in ``row`` (a model or a result row), or None when the row has no trust."""

    def value(field: str) -> Any:
        return getattr(row, _column(field, prefix, names))

    trust = value("trust")
    if trust is None:
        return None
    label = value("device_label")
    return Attribution(
        org_id=org_id,
        trust=TrustLevel(trust),
        member_id=value("member_id"),
        agent_id=value("agent_id"),
        device_id=value("device_id"),
        device_label=DeviceLabel(label) if label is not None else None,
        session_id=value("session_id"),
        lane_id=value("lane_id"),
        service_account_id=value("service_account_id"),
        on_behalf_of=value("on_behalf_member_id"),
    )
