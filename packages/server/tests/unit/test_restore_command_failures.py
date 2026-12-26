"""The restore commands (``baton-server revocations reapply``, ``erasures reapply``, ``data-requests reapply`` and
``admins add``) say that the server's context failed by the error's class and SQLSTATE only, as their logs do
(D816): an exception's message can quote column values, personal data among them."""

import argparse
import contextlib
import datetime as dt
import io
import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from pyfly.container.exceptions import BeanCreationException

from baton_server.identity.adapters import admin_command, revocations_command
from baton_server.privacy.adapters import data_requests_command, restore_command
from baton_server.registry.application.contracts import ContractDocumentsError

HEAD = json.dumps({"kind": "head", "seq": 1, "recorded_at": "2026-12-22T09:00:00.000000Z"})


class UniqueViolationError(Exception):
    sqlstate = "23505"


class IntegrityError(Exception):
    pass


@contextlib.asynccontextmanager
async def failing() -> AsyncIterator[Any]:
    raise UniqueViolationError('Key (email)=(ana@acme.test) already exists in "members"')
    yield  # pragma: no cover - the context never starts


def revocations(err: io.StringIO) -> int:
    arguments = argparse.Namespace(file="-", all_tokens=False)
    return revocations_command.command(arguments, start=failing, out=io.StringIO(), err=err, stdin=io.StringIO(""))


def erasures(err: io.StringIO) -> int:
    arguments = argparse.Namespace(file="-")
    return restore_command.command(arguments, start=failing, out=io.StringIO(), err=err, stdin=io.StringIO(""))


def data_requests(err: io.StringIO) -> int:
    arguments = argparse.Namespace(file="-", since=dt.datetime(2026, 12, 22, 9, tzinfo=dt.UTC))
    stdin = io.StringIO(f"{HEAD}\n")
    return data_requests_command.command(arguments, start=failing, out=io.StringIO(), err=err, stdin=stdin)


def admins(err: io.StringIO) -> int:
    arguments = argparse.Namespace(organization=str(uuid.uuid4()), member=str(uuid.uuid4()), ticket="INC-4711")
    return admin_command.command(arguments, start=failing, out=io.StringIO(), err=err)


@pytest.mark.parametrize(
    ("run", "prog"),
    [
        (revocations, "baton-server revocations reapply"),
        (erasures, "baton-server erasures reapply"),
        (data_requests, "baton-server data-requests reapply"),
        (admins, "baton-server admins add"),
    ],
    ids=["revocations", "erasures", "data-requests", "admins"],
)
def test_a_context_that_fails_is_named_by_its_error_class_and_sqlstate_only(
    run: Callable[[io.StringIO], int], prog: str
) -> None:
    err = io.StringIO()

    code = run(err)

    assert code == 1
    assert err.getvalue() == f"{prog}: the server's context failed: UniqueViolationError (SQLSTATE 23505)\n"


def started_by(error: BaseException) -> Callable[[], contextlib.AbstractAsyncContextManager[Any]]:
    @contextlib.asynccontextmanager
    async def start() -> AsyncIterator[Any]:
        raise error
        yield  # pragma: no cover - the context never starts

    return start


def chained(outer: BaseException, inner: BaseException, *, implicit: bool = False) -> BaseException:
    """``outer`` raised from ``inner`` (``raise ... from``), or while handling it when ``implicit``."""
    try:
        try:
            raise inner
        except BaseException as caught:
            if implicit:
                raise outer  # noqa: B904 - the implicit context is what this builds
            raise outer from caught
    except BaseException as raised:
        return raised


@pytest.mark.parametrize(
    ("error", "named"),
    [
        (
            chained(
                BeanCreationException("startup", "ContractRegistry", "contracts/openapi.yaml holds ana@acme.test"),
                ContractDocumentsError(["contracts/openapi.yaml: line 4711 holds ana@acme.test"]),
            ),
            "BeanCreationException caused by ContractDocumentsError",
        ),
        (
            chained(
                BeanCreationException("startup", "Seeder", "Key (email)=(ana@acme.test) already exists"),
                chained(IntegrityError("Key (email)=(ana@acme.test)"), UniqueViolationError("ana@acme.test")),
            ),
            "BeanCreationException caused by IntegrityError caused by UniqueViolationError (SQLSTATE 23505)",
        ),
        (
            chained(IntegrityError("ana@acme.test"), UniqueViolationError("ana@acme.test"), implicit=True),
            "IntegrityError while handling UniqueViolationError (SQLSTATE 23505)",
        ),
    ],
    ids=["contract-documents", "sqlstate-at-the-end", "implicit-context"],
)
def test_a_context_that_fails_names_every_class_of_its_cause_chain_and_no_message(
    error: BaseException, named: str
) -> None:
    err = io.StringIO()
    arguments = argparse.Namespace(file="-", all_tokens=False)

    code = revocations_command.command(
        arguments, start=started_by(error), out=io.StringIO(), err=err, stdin=io.StringIO("")
    )

    assert code == 1
    assert err.getvalue() == f"baton-server revocations reapply: the server's context failed: {named}\n"
    assert "ana@acme.test" not in err.getvalue()
