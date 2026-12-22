"""Identity facts other contexts react to, dispatched in process inside the transaction that raised them."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class OrganizationFounded:
    """A new organization exists (``baton-server bootstrap``): the registry loads this release's built-in documents
    and item types in the same unit, so its first member finds the work item types."""

    org_id: uuid.UUID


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


@dataclass(frozen=True, slots=True)
class TeamMemberRemoved:
    """A member left a team (R59.4, D146): their open work in ``project_ids`` where they hold no other role moves to
    ``work_to`` as the one handoff ``handoff_id``, and their open take requests there are withdrawn. The reason is
    the journal entry's text (``team.member_removed``)."""

    org_id: uuid.UUID
    team_id: uuid.UUID
    member_id: uuid.UUID
    work_to: uuid.UUID
    handoff_id: uuid.UUID
    project_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class TeamMemberLowered:
    """A lead or member of a team became its viewer (D200, ADR 0048): their open work in ``project_ids`` where they
    keep no right to work moves to ``work_to`` as the one handoff ``handoff_id`` that ``team.role_changed`` names, and
    their open take requests there are withdrawn. ``reason_given`` says whether the change said why: moving any work
    needs a reason (422 ``reason-required``), which the reason's text in the journal entry carries."""

    org_id: uuid.UUID
    team_id: uuid.UUID
    member_id: uuid.UUID
    work_to: uuid.UUID
    handoff_id: uuid.UUID
    project_ids: tuple[uuid.UUID, ...]
    reason_given: bool


@dataclass(frozen=True, slots=True)
class DeviceRegistered:
    """A member's new device: a local device after a device login approval (C-BE-05) or an OAuth connector at its
    first call (C-BE-06). The inbox gives the member a notice with a link to revoke it.

    ``kind`` is the device kind (``local`` or ``connector``); ``host`` the connector's host (``claude-ai``,
    ``chatgpt``, …) or the local device's platform; ``network`` the requester's /24 or /48 when known.
    """

    org_id: uuid.UUID
    member_id: uuid.UUID
    device_id: uuid.UUID
    kind: str
    host: str | None
    network: str | None


@dataclass(frozen=True, slots=True)
class ConnectorTokenExpiring:
    """A connector header token ends within 7 days (D62): the inbox tells its member to issue a new one."""

    org_id: uuid.UUID
    member_id: uuid.UUID
    device_id: uuid.UUID
    token_id: uuid.UUID
    expires_at: dt.datetime


IdentityFact = (
    OrganizationFounded
    | SessionTokensRevoked
    | DeviceRevoked
    | DeviceCompromised
    | MemberDeactivated
    | TeamMemberRemoved
    | DeviceRegistered
    | ConnectorTokenExpiring
)
