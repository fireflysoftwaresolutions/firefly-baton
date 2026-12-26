"""Domain errors are pyfly.kernel exceptions whose code is the contract's problem slug (ADR 0028)."""

import pytest
from pyfly.kernel import (
    ConflictException,
    ForbiddenException,
    PreconditionFailedException,
    PyFlyException,
    RateLimitException,
    ResourceNotFoundException,
    ServiceUnavailableException,
    UnauthorizedException,
    ValidationException,
)

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import (
    Conflict,
    DomainError,
    Forbidden,
    NotFound,
    PreconditionRequired,
    RateLimited,
    StaleVersion,
    TransitionNotAllowed,
    Unauthorized,
    Unavailable,
    ValidationFailed,
    with_aftermath,
)


@pytest.mark.parametrize(
    ("error", "pyfly_class", "slug", "status"),
    [
        (Conflict(ProblemType.CLAIM_CONFLICT, "held"), ConflictException, "claim-conflict", 409),
        (
            TransitionNotAllowed("Claim", "released", "renew", ["grant"]),
            ConflictException,
            "transition-not-allowed",
            409,
        ),
        (NotFound("claim"), ResourceNotFoundException, "not-found", 404),
        (Forbidden(), ForbiddenException, "forbidden", 403),
        (Unauthorized(), UnauthorizedException, "unauthorized", 401),
        (ValidationFailed("bad", errors=[("/paths/0", "absolute")]), ValidationException, "validation", 422),
        (StaleVersion(4), PreconditionFailedException, "stale-version", 412),
        (PreconditionRequired(), PreconditionFailedException, "precondition-required", 428),
        (RateLimited(30), RateLimitException, "rate-limited", 429),
        (Unavailable(), ServiceUnavailableException, "unavailable", 503),
    ],
)
def test_each_domain_error_is_the_pyfly_exception_of_its_kind_with_the_slug_as_code(
    error: DomainError, pyfly_class: type[PyFlyException], slug: str, status: int
) -> None:
    assert isinstance(error, pyfly_class)
    assert error.code == slug
    assert error.slug == slug
    assert error.status == status


def test_the_extension_members_are_the_exception_context() -> None:
    error = TransitionNotAllowed("Claim", "released", "renew", ["queue", "grant"])
    assert error.context == {"allowed_transitions": ["grant", "queue"]}
    assert error.extensions is error.context
    stale = StaleVersion(7, {"version": 7})
    assert stale.context == {"current": {"version": 7}}


def test_a_slug_given_to_a_general_error_replaces_its_code() -> None:
    error = Forbidden("Sign in again.", slug=ProblemType.RECENT_SIGN_IN_REQUIRED)
    assert error.code == "recent-sign-in-required"
    assert error.slug == "recent-sign-in-required"
    reused = ValidationFailed("reused", slug=ProblemType.IDEMPOTENCY_KEY_REUSE)
    assert reused.code == "idempotency-key-reuse"


async def test_an_aftermath_attaches_to_any_pyfly_exception() -> None:
    recorded: list[str] = []

    async def record() -> None:
        recorded.append("claim.break_refused")

    refusal = with_aftermath(ForbiddenException("no", code="forbidden"), record)
    assert isinstance(refusal, ForbiddenException)
    from baton_server.shared.kernel.errors import aftermath_of

    work = aftermath_of(refusal)
    assert work is not None
    await work()
    assert recorded == ["claim.break_refused"]
    assert aftermath_of(ConflictException("x", code="claim-conflict")) is None
