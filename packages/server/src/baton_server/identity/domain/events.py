"""Identity facts other contexts react to, dispatched in process inside the transaction that raised them."""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SessionTokensRevoked:
    """Tokens bound to these sessions were revoked: execution ends the sessions (R17.4, AB-14)."""

    org_id: uuid.UUID
    session_ids: tuple[uuid.UUID, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class DeviceRevoked:
    """A device was marked lost or revoked: execution ends its sessions and coordination releases their claims."""

    org_id: uuid.UUID
    device_id: uuid.UUID
    lost: bool


@dataclass(frozen=True, slots=True)
class DeviceCompromised:
    """A rotated device token was reused: its family is revoked and the device's sessions end (C-BE-11, AB-13)."""

    org_id: uuid.UUID
    device_id: uuid.UUID
    member_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class MemberDeactivated:
    """A member left: their work goes to the successor as one accepted handoff (UC-22, EC-37)."""

    org_id: uuid.UUID
    member_id: uuid.UUID
    successor_id: uuid.UUID
    handoff_id: uuid.UUID


IdentityFact = SessionTokensRevoked | DeviceRevoked | DeviceCompromised | MemberDeactivated
