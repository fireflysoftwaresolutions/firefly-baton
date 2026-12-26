"""What identity's queries and sign-in commands answer beyond the aggregates themselves."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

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
    session: Mapping[str, Any] | None = None
    """The caller's own work session as ``SessionRef``: the one the console's sign-in opened (R17.8, D615), or the
    one a session token acts in; None for every other caller."""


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


@dataclass(frozen=True, slots=True)
class TestedView:
    """A provider test's callback (D346): it signed nobody in; the console shows the test, or the problem when the
    test it named was no longer waiting."""

    __test__ = False  # not a pytest class

    test_id: uuid.UUID | None
    problem: str | None = None


@dataclass(frozen=True, slots=True)
class PendingSignInView:
    """A sign-in that waits for its organization (D160): the pending cookie and its CSRF token (shown once), where the
    chooser returns to, and when it runs out."""

    cookie: str = field(repr=False)
    csrf: str = field(repr=False)
    return_to: str
    expires_at: dt.datetime


@dataclass(frozen=True, slots=True)
class SignInOrganization:
    slug: str
    name: str


@dataclass(frozen=True, slots=True)
class SignInChoicesView:
    """``listSignInOrganizations``: the organizations by name, then slug, and the email of who signed in (D181)."""

    organizations: tuple[SignInOrganization, ...]
    email: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class ChosenView:
    """``chooseSignInOrganization``: the console session opened in the chosen organization."""

    signed: SignedInView
    organization: SignInOrganization
