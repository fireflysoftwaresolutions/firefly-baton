# ruff: noqa: N818 - the names are the problem types of the contract (TransitionNotAllowed, StaleVersion).
"""Domain errors as ``pyfly.kernel`` exceptions (ADR 0028): ``code`` is the contract's problem slug and
``context`` holds the problem's extension members, so pyfly's exception handling and baton's problem advice see one
hierarchy.

Each class here is the pyfly exception of its kind (``Conflict`` is a ``ConflictException``, ``NotFound`` a
``ResourceNotFoundException``) with the contract's slug, title and status, for refusals that carry structured
members (``TransitionNotAllowed``, ``StaleVersion``, ``RateLimited``). Code may equally raise a ``pyfly.kernel``
exception directly with ``code=ProblemType.X.value``; the problem advice renders both the same way.

Messages hold no secrets, personal data, free text or ids of other organizations (C-BE-24): the detail is written
for the caller, and the context carries the structured facts.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Coroutine, Mapping, Sequence
from typing import Any, ClassVar, cast

from pyfly.kernel import (
    ConflictException,
    ForbiddenException,
    InvalidRequestException,
    PreconditionFailedException,
    PyFlyException,
    RateLimitException,
    ResourceNotFoundException,
    ServiceUnavailableException,
    UnauthorizedException,
    ValidationException,
)

from baton_protocol.problems import ProblemType

type Aftermath = Callable[[], Coroutine[Any, Any, None]]

_AFTERMATH = "__baton_aftermath__"
_SLUGS = frozenset(item.value for item in ProblemType)


def with_aftermath[E: PyFlyException](error: E, aftermath: Aftermath) -> E:
    """Attach work that must commit although this refusal rolls the transaction back (a refused break, a rejected
    fencing token): the command gateway runs it in a separate unit after the rollback, then re-raises."""
    setattr(error, _AFTERMATH, aftermath)
    return error


def aftermath_of(error: BaseException) -> Aftermath | None:
    work = getattr(error, _AFTERMATH, None)
    return cast("Aftermath", work) if callable(work) else None


class DomainError(PyFlyException):
    """Base of the refusals below: the slug is the exception's ``code``, the members its ``context``."""

    default_slug: ClassVar[ProblemType] = ProblemType.BAD_REQUEST
    status: ClassVar[int] = 400
    title: ClassVar[str] = "Bad request"

    def __init__(
        self, detail: str, *, extensions: Mapping[str, Any] | None = None, slug: ProblemType | None = None
    ) -> None:
        super().__init__(detail, code=str(slug or self.default_slug), context=dict(extensions or {}))
        self.detail = detail

    @property
    def slug(self) -> ProblemType:
        return ProblemType(self.code) if self.code in _SLUGS else self.default_slug

    @property
    def extensions(self) -> dict[str, Any]:
        return self.context

    @property
    def aftermath(self) -> Aftermath | None:
        return aftermath_of(self)

    def recording(self, aftermath: Aftermath) -> DomainError:
        return with_aftermath(self, aftermath)


class BadRequest(DomainError, InvalidRequestException):
    pass


class ValidationFailed(DomainError, ValidationException):
    default_slug = ProblemType.VALIDATION
    status = 422
    title = "Validation failed"

    def __init__(self, detail: str, *, errors: Sequence[ErrorEntry] = (), slug: ProblemType | None = None) -> None:
        super().__init__(detail, extensions={"errors": [_error_body(error) for error in errors]}, slug=slug)


type ErrorEntry = tuple[str, str] | tuple[str, str, Mapping[str, Any]]
"""One error of a ``ValidationFailed``: its JSON pointer, its message, and the fields the contract gives that kind of
error (``Problem.errors``), which a client reads instead of the message."""


def _error_body(error: ErrorEntry) -> dict[str, Any]:
    pointer, message, *fields = error
    return {"pointer": pointer, "message": message, **(fields[0] if fields else {})}


class Unauthorized(DomainError, UnauthorizedException):
    default_slug = ProblemType.UNAUTHORIZED
    status = 401
    title = "Authentication required"

    def __init__(
        self, detail: str = "A valid baton token or console session is required.", *, slug: ProblemType | None = None
    ) -> None:
        super().__init__(detail, slug=slug)


class Forbidden(DomainError, ForbiddenException):
    default_slug = ProblemType.FORBIDDEN
    status = 403
    title = "Forbidden"

    def __init__(
        self,
        detail: str = "The operation is not allowed for this caller.",
        *,
        slug: ProblemType | None = None,
        extensions: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(detail, extensions=extensions, slug=slug)


class NotFound(DomainError, ResourceNotFoundException):
    """Unknown, invisible and other organizations' resources answer the same way (R1.5)."""

    default_slug = ProblemType.NOT_FOUND
    status = 404
    title = "Not found"

    def __init__(self, kind: str, *, extensions: Mapping[str, Any] | None = None) -> None:
        super().__init__(f"No such {kind}.", extensions=extensions)
        self.kind = kind

    @classmethod
    def did_not_exist(cls, kind: str, at: dt.datetime) -> NotFound:
        """404 of an ``as_of`` read: the record did not exist at the moment asked for (``did_not_exist_as_of``, the
        moment's commit time, RFC 3339 in UTC)."""
        moment = at.astimezone(dt.UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
        return cls(kind, extensions={"did_not_exist_as_of": moment})


class Conflict(DomainError, ConflictException):
    status = 409
    title = "Conflict"

    def __init__(self, slug: ProblemType, detail: str, *, extensions: Mapping[str, Any] | None = None) -> None:
        super().__init__(detail, extensions=extensions, slug=slug)


class TransitionNotAllowed(DomainError, ConflictException):
    """A state machine refused an event; the answer lists the events it allows from the current state (R2.6)."""

    default_slug = ProblemType.TRANSITION_NOT_ALLOWED
    status = 409
    title = "Transition not allowed"

    def __init__(
        self, machine: str, state: str, event: str, allowed: Sequence[str], *, detail: str | None = None
    ) -> None:
        """``detail`` says why in the machine's own words when the generic sentence would not (a doc that has no
        approval at all)."""
        super().__init__(
            detail or f"{machine} in state {state} cannot {event}.", extensions={"allowed_transitions": sorted(allowed)}
        )
        self.machine = machine
        self.state = state
        self.event = event
        self.allowed = tuple(sorted(allowed))


class StaleVersion(DomainError, PreconditionFailedException):
    default_slug = ProblemType.STALE_VERSION
    status = 412
    title = "Stale version"

    def __init__(self, current_version: int, current: Mapping[str, Any] | None = None) -> None:
        super().__init__(
            f"The record is at version {current_version}; reload it and apply the change again.",
            extensions={"current": dict(current)} if current is not None else None,
        )
        self.current_version = current_version


class PreconditionRequired(DomainError, PreconditionFailedException):
    """428: pyfly has no class of its own for it, so the problem advice takes the status from the slug."""

    default_slug = ProblemType.PRECONDITION_REQUIRED
    status = 428
    title = "Precondition required"

    def __init__(self) -> None:
        super().__init__("Send If-Match with the version you read, or base_version in the body.")


class RateLimited(DomainError, RateLimitException):
    default_slug = ProblemType.RATE_LIMITED
    status = 429
    title = "Too many requests"

    def __init__(
        self,
        retry_after_seconds: int | None = None,
        *,
        open_requests: Sequence[uuid.UUID] | None = None,
        detail: str = "Too many requests; retry later.",
    ) -> None:
        """A rate over its limit answers ``retry_after``; a requester at their limit of open requests (R56.7) waits
        for no time, so it answers the open requests instead, which the requester withdraws or waits on."""
        extensions: dict[str, Any] = {"retry_after": retry_after_seconds}
        if open_requests is not None:
            extensions["open_requests"] = list(open_requests)
        super().__init__(detail, extensions=extensions)
        self.retry_after_seconds = retry_after_seconds


class PersonRequired(DomainError, ForbiddenException):
    """A caller acting through a token an agent holds asked for a change only its person may make (R46.7, D151).
    ``how`` names the console page and the CLI command the person uses outside an agent session."""

    default_slug = ProblemType.PERSON_REQUIRED
    status = 403
    title = "Person required"

    def __init__(self, detail: str, *, console_path: str, command: str | None = None) -> None:
        how: dict[str, str] = {"console_path": console_path}
        if command is not None:
            how["command"] = command
        super().__init__(detail, extensions={"how": how})


class WorkInProgress(DomainError, ConflictException):
    """Work in progress changes hands only by handing it over (R54.7): an item under another member's lock names the
    holder (``HolderSummary``), a step a live session runs names the session (``SessionRef``)."""

    default_slug = ProblemType.WORK_IN_PROGRESS
    status = 409
    title = "Work in progress"

    def __init__(
        self, detail: str, *, holder: Mapping[str, Any] | None = None, session: Mapping[str, Any] | None = None
    ) -> None:
        super().__init__(detail, extensions={"holder": holder, "session": session})


class WorkInFlight(DomainError, ConflictException):
    """A project or a team that still has work in flight is not archived (R58.4, R59.1): ``blocking`` lists the held
    claims, item locks, running or blocked runs, or the projects a team owns."""

    default_slug = ProblemType.WORK_IN_FLIGHT
    status = 409
    title = "Work in flight"

    def __init__(
        self,
        detail: str,
        *,
        claims: Sequence[str] = (),
        locks: Sequence[str] = (),
        runs: Sequence[str] = (),
        projects: Sequence[str] = (),
    ) -> None:
        listed = {"claims": claims, "locks": locks, "runs": runs, "projects": projects}
        super().__init__(
            detail, extensions={"blocking": {key: sorted(value) for key, value in listed.items() if value}}
        )


class LastLead(DomainError, ConflictException):
    """A team keeps at least one lead (R59.1, D143): "Research needs at least one lead."."""

    default_slug = ProblemType.LAST_LEAD
    status = 409
    title = "Last lead"

    def __init__(self, team_name: str) -> None:
        super().__init__(f"{team_name} needs at least one lead.")


class Unavailable(DomainError, ServiceUnavailableException):
    default_slug = ProblemType.UNAVAILABLE
    status = 503
    title = "Unavailable"

    def __init__(self, detail: str = "The service is busy; retry shortly.", *, retry_after_seconds: int = 1) -> None:
        super().__init__(detail, extensions={"retry_after": retry_after_seconds})
        self.retry_after_seconds = retry_after_seconds
