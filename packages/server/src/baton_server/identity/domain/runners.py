"""Cloud runner identity: the checks on a platform workload token before it becomes a runner token (C-BE-10).

The signature is verified by the adapter against the environment's JWKS; these rules decide on the verified header
and claims, so they can be tested without keys.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

from baton_server.shared.kernel.errors import ValidationFailed

ALLOWED_ALGORITHMS = frozenset({"RS256", "ES256"})
MAX_WORKLOAD_LIFETIME = dt.timedelta(hours=1)
LEEWAY = dt.timedelta(seconds=30)


@dataclass(frozen=True, slots=True)
class RunnerEnvironment:
    org_id: uuid.UUID
    id: uuid.UUID
    platform: str
    name: str
    issuer: str
    audience: str
    jwks_uri: str
    environment_claim: str
    environment_value: str
    member_claim: str
    enabled: bool = True
    version: int = 1


@dataclass(frozen=True, slots=True)
class WorkloadIdentity:
    """What a verified workload token says: the token id, its expiry and the member value it names."""

    jti: str
    expires_at: dt.datetime
    member_value: str


def _refuse(pointer: str, message: str) -> ValidationFailed:
    return ValidationFailed("The workload token was not accepted.", errors=[(pointer, message)])


def _time(claims: Mapping[str, Any], name: str) -> dt.datetime:
    value = claims.get(name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise _refuse(f"/{name}", "missing")
    return dt.datetime.fromtimestamp(value, dt.UTC)


def check_workload_claims(
    environment: RunnerEnvironment, header: Mapping[str, Any], claims: Mapping[str, Any], *, now: dt.datetime
) -> WorkloadIdentity:
    """``iss``, ``aud`` and the environment claim equal the mapping; RS256 or ES256; ``exp - iat`` at most 1 hour;
    a ``jti`` (single use is checked by the caller); ``email`` only when ``email_verified`` is true."""
    if not environment.enabled:
        raise _refuse("/iss", "environment disabled")
    if header.get("alg") not in ALLOWED_ALGORITHMS:
        raise _refuse("/alg", "algorithm not allowed")
    if claims.get("iss") != environment.issuer:
        raise _refuse("/iss", "unexpected issuer")
    audience: object = claims.get("aud")
    audiences: list[object] = []
    if isinstance(audience, str):
        audiences = [audience]
    elif isinstance(audience, list):
        audiences = list(cast("list[object]", audience))
    if environment.audience not in audiences:
        raise _refuse("/aud", "unexpected audience")
    if claims.get(environment.environment_claim) != environment.environment_value:
        raise _refuse("/environment", "unmapped environment")
    issued_at = _time(claims, "iat")
    expires_at = _time(claims, "exp")
    if expires_at - issued_at > MAX_WORKLOAD_LIFETIME:
        raise _refuse("/exp", "lifetime over one hour")
    if expires_at + LEEWAY <= now or issued_at - LEEWAY > now:
        raise _refuse("/exp", "not valid now")
    jti = claims.get("jti")
    if not isinstance(jti, str) or not 1 <= len(jti) <= 200:
        raise _refuse("/jti", "missing")
    if environment.member_claim == "email":
        if claims.get("email_verified") is not True:
            raise _refuse("/email_verified", "email not verified")
        member_value = claims.get("email")
    else:
        member_value = claims.get("sub")
    if not isinstance(member_value, str) or not member_value:
        raise _refuse(f"/{environment.member_claim}", "missing")
    return WorkloadIdentity(jti=jti, expires_at=expires_at, member_value=member_value)
