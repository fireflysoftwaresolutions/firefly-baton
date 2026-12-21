"""The device authorization grant hosted by baton (RFC 8628, ADR 0009, C-BE-05).

``baton login`` asks for a code; the person signs in to the console, checks the request and approves it; the CLI
polls and receives a device token once. User codes are 8 letters from a 20-letter alphabet without vowels, so no
words form; they expire after 10 minutes; five failed approvals lock a code.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from pyfly.domain import AggregateRoot

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Forbidden, ValidationFailed

USER_CODE_ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
CODE_LIFETIME = dt.timedelta(minutes=10)
POLL_INTERVAL_SECONDS = 5
SLOW_DOWN_STEP_SECONDS = 5
MAX_FAILED_APPROVALS = 5
APPROVAL_SIGN_IN_MAX_AGE = dt.timedelta(minutes=5)
MAX_PENDING = 1000
_USER_CODE = re.compile(r"^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$")
# A host name that names a person ("Ana's MacBook Pro", "anas-mbp", "ana-macbook-air") is not proposed as is.
_PERSONAL_HOST = re.compile(
    r"(['\u2019]s\b)"
    r"|(^[a-z]{2,}s?[-_ .]+(macbook|mbp|mba|imac|mac|laptop|pc|desktop|thinkpad|xps|surface|workstation))",
    re.IGNORECASE,
)


def new_user_code() -> str:
    letters = "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(8))
    return f"{letters[:4]}-{letters[4:]}"


def normalize_user_code(entered: str) -> str | None:
    """Accept what a person types (lower case, spaces, no dash); None when it cannot be a user code."""
    letters = "".join(character for character in entered.upper() if character.isalpha())
    if len(letters) != 8:
        return None
    code = f"{letters[:4]}-{letters[4:]}"
    return code if _USER_CODE.match(code) else None


def new_device_code() -> tuple[str, bytes]:
    """The device code the CLI polls with, and the hash stored for it."""
    code = secrets.token_urlsafe(32)
    return code, hash_device_code(code)


def hash_device_code(code: str) -> bytes:
    return hashlib.sha256(code.encode("utf-8")).digest()


def proposed_device_name(requested: str, platform: str, ordinal: int) -> str:
    """The name shown for approval: the requested host name unless it looks like a person's name (C-BE-05)."""
    name = " ".join(requested.split())[:80]
    if not name or _PERSONAL_HOST.search(name):
        return f"{platform} device {ordinal}"
    return name


class DeviceLoginStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    CONSUMED = "consumed"


class PollAnswer(StrEnum):
    """RFC 8628 section 3.5 errors, plus ``issue`` when the token may be issued now."""

    AUTHORIZATION_PENDING = "authorization_pending"
    SLOW_DOWN = "slow_down"
    ACCESS_DENIED = "access_denied"
    EXPIRED_TOKEN = "expired_token"  # noqa: S105 (an RFC 8628 error code)
    INVALID_GRANT = "invalid_grant"
    ISSUE = "issue"


@dataclass(slots=True, eq=False)
class DeviceAuthorization(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored authorization has its id
    device_code_hash: bytes = field(repr=False)
    user_code: str
    requested_name: str
    platform: str
    install_id_hash: bytes
    created_at: dt.datetime
    expires_at: dt.datetime
    os_version: str | None = None
    ip_country: str | None = None
    ip_network: str | None = None
    organization_slug: str | None = None
    status: DeviceLoginStatus = DeviceLoginStatus.PENDING
    failed_approvals: int = 0
    poll_interval_s: int = POLL_INTERVAL_SECONDS
    last_polled_at: dt.datetime | None = None
    approved_org_id: uuid.UUID | None = None
    approved_member_id: uuid.UUID | None = None
    approved_name: str | None = None
    device_id: uuid.UUID | None = None
    purpose: str = "device"
    used_at: dt.datetime | None = None

    @classmethod
    def request(
        cls,
        *,
        authorization_id: uuid.UUID,
        device_code_hash: bytes,
        user_code: str,
        requested_name: str,
        platform: str,
        install_id_hash: bytes,
        now: dt.datetime,
        os_version: str | None = None,
        ip_country: str | None = None,
        ip_network: str | None = None,
        organization_slug: str | None = None,
    ) -> DeviceAuthorization:
        if platform not in ("macos", "windows", "linux"):
            raise ValidationFailed("platform is macos, windows or linux.", errors=[("/platform", "unknown")])
        if len(install_id_hash) != 32:
            raise ValidationFailed("install_id_hash is 64 hex characters.", errors=[("/install_id_hash", "length")])
        return cls(
            id=authorization_id,
            device_code_hash=device_code_hash,
            user_code=user_code,
            requested_name=requested_name,
            platform=platform,
            install_id_hash=install_id_hash,
            created_at=now,
            expires_at=now + CODE_LIFETIME,
            os_version=os_version,
            ip_country=ip_country,
            ip_network=ip_network,
            organization_slug=organization_slug,
        )

    def is_open(self, now: dt.datetime) -> bool:
        return self.status is DeviceLoginStatus.PENDING and now < self.expires_at

    def poll(self, now: dt.datetime) -> PollAnswer:
        """The answer to one token request; polling faster than the interval adds 5 seconds to it (RFC 8628)."""
        if self.status is DeviceLoginStatus.CONSUMED:
            return PollAnswer.INVALID_GRANT
        if self.status is DeviceLoginStatus.DENIED:
            return PollAnswer.ACCESS_DENIED
        if self.status is DeviceLoginStatus.EXPIRED or now >= self.expires_at:
            self.status = DeviceLoginStatus.EXPIRED
            return PollAnswer.EXPIRED_TOKEN
        too_soon = self.last_polled_at is not None and now - self.last_polled_at < dt.timedelta(
            seconds=self.poll_interval_s
        )
        self.last_polled_at = now
        if too_soon:
            self.poll_interval_s += SLOW_DOWN_STEP_SECONDS
            return PollAnswer.SLOW_DOWN
        if self.status is DeviceLoginStatus.APPROVED:
            return PollAnswer.ISSUE
        return PollAnswer.AUTHORIZATION_PENDING

    def approve(
        self, *, now: dt.datetime, org_id: uuid.UUID, member_id: uuid.UUID, device_name: str, signed_in_at: dt.datetime
    ) -> None:
        """Approve for the signed-in member; the sign-in must be under 5 minutes old (``max_age=300``)."""
        if not self.is_open(now):
            raise ValidationFailed("This login request is no longer open.", errors=[("/user_code", "not open")])
        if now - signed_in_at > APPROVAL_SIGN_IN_MAX_AGE:
            self.record_failed_approval()
            raise ApprovalNeedsFreshSignIn
        name = " ".join(device_name.split())
        if not 1 <= len(name) <= 80:
            raise ValidationFailed("A device name is 1 to 80 characters.", errors=[("/device_name", "length")])
        self.status = DeviceLoginStatus.APPROVED
        self.approved_org_id = org_id
        self.approved_member_id = member_id
        self.approved_name = name

    def deny(self, now: dt.datetime) -> None:
        if not self.is_open(now):
            raise ValidationFailed("This login request is no longer open.", errors=[("/user_code", "not open")])
        self.status = DeviceLoginStatus.DENIED

    def record_failed_approval(self) -> None:
        """Five failed approvals lock the code."""
        self.failed_approvals = min(self.failed_approvals + 1, MAX_FAILED_APPROVALS)
        if self.failed_approvals >= MAX_FAILED_APPROVALS and self.status is DeviceLoginStatus.PENDING:
            self.status = DeviceLoginStatus.DENIED

    def consume(self, device_id: uuid.UUID, now: dt.datetime) -> None:
        if self.status is not DeviceLoginStatus.APPROVED:
            raise ValueError("only an approved request is consumed")
        self.status = DeviceLoginStatus.CONSUMED
        self.device_id = device_id
        self.used_at = now

    @property
    def locked(self) -> bool:
        """The code was entered wrong too often: the flow must restart (the count stays on the server)."""
        return self.failed_approvals >= MAX_FAILED_APPROVALS

    def view_state(self, now: dt.datetime) -> str:
        """``DeviceApprovalView.state``: pending, approved, denied, expired or used (ADR 0046)."""
        if self.status is DeviceLoginStatus.CONSUMED:
            return "used"
        if self.status is DeviceLoginStatus.APPROVED:
            return "approved"
        if self.status is DeviceLoginStatus.DENIED:
            return "denied"
        if self.status is DeviceLoginStatus.EXPIRED or now >= self.expires_at:
            return "expired"
        return "pending"


class ApprovalNeedsFreshSignIn(Forbidden):
    """The approving person signed in more than 5 minutes ago (C-BE-05, AB-15): 403 ``recent-sign-in-required``, and
    the console signs in again with ``step_up=true``."""

    def __init__(self) -> None:
        super().__init__("Sign in again to approve a device login.", slug=ProblemType.RECENT_SIGN_IN_REQUIRED)
