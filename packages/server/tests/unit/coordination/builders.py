"""Claims built for coordination tests."""

import datetime as dt
import itertools
import uuid

from baton_protocol.paths import parse_pattern
from baton_server.coordination.domain.claims import (
    Claim,
    ClaimPattern,
    ClaimState,
    Holder,
    LeaseClass,
    Mode,
    ResourceKind,
)

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
SOURCE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000500e")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
START = dt.datetime(2026, 12, 21, 10, 0, 0, tzinfo=dt.UTC)
_ids = itertools.count(1)


def session(name: str, member: str | None = None) -> Holder:
    return Holder(
        uuid.uuid5(uuid.NAMESPACE_URL, f"session:{name}"), uuid.uuid5(uuid.NAMESPACE_URL, f"member:{member or name}")
    )


def path_claim(
    holder: Holder,
    *patterns: str,
    mode: Mode = Mode.EXCLUSIVE,
    state: ClaimState = ClaimState.GRANTED,
    branch: str = "**",
    at: dt.datetime = START,
    lease: dt.timedelta = dt.timedelta(minutes=10),
    exempt_exact: bool = False,
) -> Claim:
    granted = state is ClaimState.GRANTED
    return Claim(
        org_id=ORG,
        id=uuid.UUID(int=next(_ids)),
        kind=ResourceKind.PATH,
        scope=f"path:{SOURCE}",
        lease_class=LeaseClass.SESSION,
        holder=holder,
        mode=mode,
        state=state,
        requested_at=at,
        project_id=PROJECT,
        source_id=SOURCE,
        branch_scope=parse_pattern(branch, branch=True),
        patterns=tuple(ClaimPattern(parse_pattern(p), exempt_exact=exempt_exact) for p in patterns),
        fencing_token=next(_ids) if granted else None,
        granted_at=at if granted else None,
        hold_until=at + dt.timedelta(hours=8) if granted else None,
        queued_at=at if state is ClaimState.WAITING else None,
        wait_until=at + dt.timedelta(minutes=30) if state is ClaimState.WAITING else None,
        session_lease_end=at + lease,
    )


def request(
    holder: Holder, *patterns: str, mode: Mode = Mode.EXCLUSIVE, at: dt.datetime = START, auto: bool = False
) -> Claim:
    claim = path_claim(holder, *patterns, mode=mode, state=ClaimState.WAITING, at=at)
    claim.queued_at = None
    claim.wait_until = None
    claim.auto = auto
    return claim
