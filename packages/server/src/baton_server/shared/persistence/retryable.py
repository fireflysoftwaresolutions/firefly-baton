"""The SQL states a command is run again on, as exception classes pyfly's ``@retry`` can name.

A command that fails with ``40001`` (serialization failure, also raised by the journal's chain guard when another
append moved the head), ``40P01`` (deadlock detected) or ``55P03`` (lock not available: ``lock_timeout``) is run
again from the start in a new transaction, up to three times, after 10, 40 and 160 ms with jitter (data-model.md,
"Transactions per command"). pyfly leaves those states untranslated and its ``@retry`` matches exception classes,
so this module registers a persistence exception translator: repository methods and commits raise
:class:`SerializationFailure`, :class:`DeadlockDetected` or :class:`LockNotAvailable` from the driver's error.
Every statement runs inside a repository method, so every such failure reaches the retry translated.

Once the retries run out, the last failure reaches the web layer as a ``ServiceUnavailableException`` with code
``unavailable`` and ``context["retry_after"] == 1``: 503 with ``Retry-After: 1``. A commit whose outcome is unknown
is never translated, so it is never run twice.

Use :data:`retry_transient` outside ``@transactional``::

    @retry_transient
    @transactional
    async def do_handle(self, command: ...) -> ...: ...
"""

from __future__ import annotations

from typing import ClassVar

from pyfly.data.exception_translation import register_exception_translator
from pyfly.data.transaction import CommitOutcomeUnknownError
from pyfly.kernel import PyFlyException, ServiceUnavailableException
from pyfly.resilience import retry

RETRY_ATTEMPTS = 4
"""The first attempt and three retries."""

RETRY_DELAYS = (0.010, 0.040, 0.160)
"""The waits before each retry, before jitter: ``0.010 * 4 ** attempt``."""


class TransientDatabaseFailure(ServiceUnavailableException):
    """A command lost a race against concurrent work; running it again from the start may succeed."""

    sqlstate: ClassVar[str] = ""

    def __init__(self) -> None:
        super().__init__(
            "The database is busy with conflicting work; retry shortly.",
            code="unavailable",
            context={"retry_after": 1},
        )


class SerializationFailure(TransientDatabaseFailure):
    sqlstate = "40001"


class DeadlockDetected(TransientDatabaseFailure):
    sqlstate = "40P01"


class LockNotAvailable(TransientDatabaseFailure):
    sqlstate = "55P03"


RETRYABLE: tuple[type[TransientDatabaseFailure], ...] = (SerializationFailure, DeadlockDetected, LockNotAvailable)

_BY_STATE = {failure.sqlstate: failure for failure in RETRYABLE}

retry_transient = retry(RETRY_ATTEMPTS, delay=RETRY_DELAYS[0], backoff=4.0, jitter=0.5, exceptions=RETRYABLE)
"""pyfly's ``@retry`` with baton's policy; put it outside ``@transactional``."""


def sqlstate(error: BaseException) -> str | None:
    """The PostgreSQL SQLSTATE behind ``error``: on the error, its ``orig`` (SQLAlchemy) or its causes."""
    seen: set[int] = set()
    pending: list[BaseException | None] = [error]
    while pending:
        current = pending.pop(0)
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        for attribute in ("sqlstate", "pgcode"):
            value = getattr(current, attribute, None)
            if isinstance(value, str) and len(value) == 5:
                return value
        orig = getattr(current, "orig", None)
        pending.extend([orig if isinstance(orig, BaseException) else None, current.__cause__, current.__context__])
    return None


class TransientStateTranslator:
    """pyfly persistence exception translator for the three retryable SQL states."""

    def translate_exception_if_possible(self, error: BaseException) -> PyFlyException | None:
        if isinstance(error, CommitOutcomeUnknownError | PyFlyException):
            return None
        failure = _BY_STATE.get(sqlstate(error) or "")
        return failure() if failure is not None else None


TRANSLATOR = TransientStateTranslator()
register_exception_translator(TRANSLATOR)
