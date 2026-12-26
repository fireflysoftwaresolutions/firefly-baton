"""Each token kind has its lifetime (R17.2): a session token ends 12 hours after its issue, a device token's end moves
with its daily rotation to 90 days after its last use, and a service account token lives at most 365 days, a longer
one refused at its field before any token is made."""

import datetime as dt
import uuid

import pytest
from pydantic import ValidationError

from baton_server.identity.adapters.web.bodies import ServiceTokenCreateBody
from baton_server.identity.domain.tokens import TokenKind, TokenState, generate_token, hash_token, new_token
from baton_server.shared.kernel.principal import Scope

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
DEVICE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000dede0")
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000005e550")


def moment(month: int, day: int, hour: int = 0, minute: int = 0, year: int = 2026) -> dt.datetime:
    return dt.datetime(year, month, day, hour, minute, tzinfo=dt.UTC)


def test_a_session_token_is_refused_past_twelve_hours_after_its_issue() -> None:
    """AC-488: Each token kind has its lifetime."""
    token = new_token(
        org_id=ORG,
        token_id=uuid.uuid4(),
        secret=generate_token(TokenKind.SESSION),
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        now=moment(12, 24, 9),
        subject_member_id=ANA,
        device_id=DEVICE,
        session_id=SESSION,
    )
    assert token.usable_at(moment(12, 24, 20, 59)) is TokenState.ACTIVE
    assert token.usable_at(moment(12, 24, 21, 1)) is TokenState.EXPIRED


def test_a_device_tokens_end_moves_to_ninety_days_after_the_use_that_rotates_it() -> None:
    """AC-488: Each token kind has its lifetime."""
    issued = new_token(
        org_id=ORG,
        token_id=uuid.uuid4(),
        secret=generate_token(TokenKind.DEVICE),
        scopes=frozenset({Scope.READ}),
        now=moment(12, 1),
        subject_member_id=ANA,
        device_id=DEVICE,
    )
    rotated, _ = issued.rotate(moment(12, 3, 9), uuid.uuid4(), hash_token("dec-3"))
    assert rotated.expires_at.date() == dt.date(2027, 3, 3)
    assert rotated.family == issued.id


def test_a_service_account_token_of_365_days_ends_365_days_after_its_issue() -> None:
    """AC-488: Each token kind has its lifetime."""
    issued = moment(12, 24, 9)
    token = new_token(
        org_id=ORG,
        token_id=uuid.uuid4(),
        secret=generate_token(TokenKind.SERVICE),
        scopes=frozenset({Scope.READ}),
        now=issued,
        lifetime=dt.timedelta(days=365),
        subject_service_account_id=uuid.uuid4(),
    )
    assert token.expires_at == issued + dt.timedelta(days=365)


def test_a_service_account_token_of_400_days_is_refused_at_its_field() -> None:
    """AC-488: Each token kind has its lifetime."""
    with pytest.raises(ValidationError) as refused:
        ServiceTokenCreateBody.model_validate({"scopes": ["read"], "expires_in_days": 400})
    assert [error["loc"] for error in refused.value.errors()] == [("expires_in_days",)]
    assert ServiceTokenCreateBody.model_validate({"scopes": ["read"], "expires_in_days": 365}).expires_in_days == 365
