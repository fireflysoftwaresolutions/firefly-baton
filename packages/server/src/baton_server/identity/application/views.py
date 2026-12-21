"""What identity's queries and sign-in commands answer beyond the aggregates themselves."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from baton_server.identity.domain.console import ConsoleSession
from baton_server.identity.domain.device_login import DeviceAuthorization
from baton_server.identity.domain.devices import Agent, Device
from baton_server.identity.domain.organization import Member, Organization
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True, slots=True)
class MeView:
    """``getMe``: the member, the organization and the principal; for the console its session times and CSRF."""

    principal: Principal
    member: Member | None
    organization: Organization
    device: Device | None = None
    agent: Agent | None = None
    console: ConsoleSession | None = None
    csrf_token: str | None = field(default=None, repr=False)
    admin_until: dt.datetime | None = None


@dataclass(frozen=True, slots=True)
class ApprovalView:
    """``getDeviceApproval``: what the person checks before approving (C-BE-05)."""

    authorization: DeviceAuthorization
    proposed_name: str
    reuses_device: Device | None
    state: str = "pending"
    """pending, approved, denied, expired or used, at the database's time of the read (ADR 0046)."""


@dataclass(frozen=True, slots=True)
class SignedInView:
    """A completed console sign-in: the cookies to set (shown once) and where to go."""

    cookie: str = field(repr=False)
    csrf: str = field(repr=False)
    return_to: str
    expires_at: dt.datetime
