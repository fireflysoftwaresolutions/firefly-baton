# ruff: noqa: N818 - the names are the problem types of the contract (TransitionNotAllowed, StaleVersion).
"""Domain errors. Each carries the problem type slug and HTTP status the web layer answers with (RFC 9457).

Messages hold no secrets, personal data, free text or ids of other organizations (C-BE-24): the detail is written
for the caller, and extension members carry the structured facts.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from baton_protocol.problems import ProblemType


class DomainError(Exception):
    """Base of every error a use case raises on purpose."""

    slug: ProblemType = ProblemType.BAD_REQUEST
    status: int = 400
    title: str = "Bad request"

    def __init__(self, detail: str, *, extensions: Mapping[str, Any] | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.extensions: dict[str, Any] = dict(extensions or {})
        self.aftermath: Callable[[], Awaitable[None]] | None = None

    def recording(self, aftermath: Callable[[], Awaitable[None]]) -> DomainError:
        """Attach work that must commit although this refusal rolls the transaction back (a refused break, a
        rejected fencing token): the web layer runs it in a separate unit of work after the rollback."""
        self.aftermath = aftermath
        return self


class ValidationFailed(DomainError):
    slug = ProblemType.VALIDATION
    status = 422
    title = "Validation failed"

    def __init__(self, detail: str, *, errors: Sequence[tuple[str, str]] = (), slug: ProblemType | None = None) -> None:
        super().__init__(
            detail, extensions={"errors": [{"pointer": pointer, "message": message} for pointer, message in errors]}
        )
        if slug is not None:
            self.slug = slug


class Unauthorized(DomainError):
    slug = ProblemType.UNAUTHORIZED
    status = 401
    title = "Authentication required"

    def __init__(
        self, detail: str = "A valid baton token or console session is required.", *, slug: ProblemType | None = None
    ) -> None:
        super().__init__(detail)
        if slug is not None:
            self.slug = slug


class Forbidden(DomainError):
    slug = ProblemType.FORBIDDEN
    status = 403
    title = "Forbidden"

    def __init__(
        self,
        detail: str = "The operation is not allowed for this caller.",
        *,
        slug: ProblemType | None = None,
        extensions: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(detail, extensions=extensions)
        if slug is not None:
            self.slug = slug


class NotFound(DomainError):
    """Unknown, invisible and other organizations' resources answer the same way (R1.5)."""

    slug = ProblemType.NOT_FOUND
    status = 404
    title = "Not found"

    def __init__(self, kind: str) -> None:
        super().__init__(f"No such {kind}.")
        self.kind = kind


class Conflict(DomainError):
    status = 409
    title = "Conflict"

    def __init__(self, slug: ProblemType, detail: str, *, extensions: Mapping[str, Any] | None = None) -> None:
        super().__init__(detail, extensions=extensions)
        self.slug = slug


class TransitionNotAllowed(DomainError):
    """A state machine refused an event; the answer lists the events it allows from the current state (R2.6)."""

    slug = ProblemType.TRANSITION_NOT_ALLOWED
    status = 409
    title = "Transition not allowed"

    def __init__(self, machine: str, state: str, event: str, allowed: Sequence[str]) -> None:
        super().__init__(
            f"{machine} in state {state} cannot {event}.", extensions={"allowed_transitions": sorted(allowed)}
        )
        self.machine = machine
        self.state = state
        self.event = event
        self.allowed = tuple(sorted(allowed))


class StaleVersion(DomainError):
    slug = ProblemType.STALE_VERSION
    status = 412
    title = "Stale version"

    def __init__(self, current_version: int, current: Mapping[str, Any] | None = None) -> None:
        super().__init__(
            f"The record is at version {current_version}; reload it and apply the change again.",
            extensions={"current": dict(current)} if current is not None else None,
        )
        self.current_version = current_version


class PreconditionRequired(DomainError):
    slug = ProblemType.PRECONDITION_REQUIRED
    status = 428
    title = "Precondition required"

    def __init__(self) -> None:
        super().__init__("Send If-Match with the version you read, or base_version in the body.")


class RateLimited(DomainError):
    slug = ProblemType.RATE_LIMITED
    status = 429
    title = "Too many requests"

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Too many requests; retry later.", extensions={"retry_after": retry_after_seconds})
        self.retry_after_seconds = retry_after_seconds


class Unavailable(DomainError):
    slug = ProblemType.UNAVAILABLE
    status = 503
    title = "Unavailable"

    def __init__(self, detail: str = "The service is busy; retry shortly.", *, retry_after_seconds: int = 1) -> None:
        super().__init__(detail, extensions={"retry_after": retry_after_seconds})
        self.retry_after_seconds = retry_after_seconds
