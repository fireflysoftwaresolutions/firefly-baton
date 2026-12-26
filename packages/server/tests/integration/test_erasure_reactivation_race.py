"""A reactivation and an erasure's approval racing on one member, on PostgreSQL 17 through the served application's
own services, each in its own unit and connection (D584, R9.10).

Ana is deactivated, and Ada has asked for her erasure. Ada reactivates her, and the reactivation is held open after
privacy found no approved erasure of Ana's, before Ana's row changes. Meanwhile Ada approves the erasure. Both cannot
succeed: Ana would be active with an approved erasure, which the job fails on every 30 s and a later deactivation
would carry out without a new approval. The member's row is where they queue: the reactivation locks it first, and
the approval locks it after its request and reads Ana's status under it, so it waits for the reactivation and reads
her active. (An erasure asked for while the reactivation is held waits for it too: the request's foreign key reads
Ana's row.)

The other order holds because the reactivation locks Ana's row before it asks privacy: an approval held open after
it saved the approved request keeps that row locked, so the reactivation waits there and then reads the committed
approval and is refused. A reactivation that read Ana's row without the lock would ask privacy at once, find no
approved erasure, and make Ana active once the approval commits.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

import httpx
import pytest

from baton_protocol.ids import encode
from baton_server.identity.adapters.persistence.identity import SqlMembers
from baton_server.identity.application.people import MemberService
from baton_server.privacy.adapters.persistence.requests import SqlDataRequests
from baton_server.privacy.application.services import DataRequestService
from baton_server.privacy.domain.requests import RequestKind
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.integration.test_data_requests_flow import (  # noqa: F401 - the served application's fixtures
    Acme,
    acme,
    application,
    client,
    ok,
)
from packages.server.tests.integration.test_erasure_active_member import statuses
from packages.server.tests.mcp.conftest import Running

pytestmark = pytest.mark.asyncio(loop_scope="module")

WAIT = 30.0
"""Seconds any step of the race may take before the test fails instead of hanging."""


def admin(org_id: uuid.UUID, member_id: uuid.UUID, now: dt.datetime) -> Principal:
    """Ada in the console, signed in just now."""
    return Principal(
        org_id=org_id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.ADMIN}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member_id,
        console_session_id=uuid.uuid4(),
        org_role=OrgRole.ADMIN,
        step_up_until=now + dt.timedelta(minutes=10),
    )


@contextmanager
def held_at_save(repository: Any, held: asyncio.Event, release: asyncio.Event, *, after: bool) -> Iterator[None]:
    """The repository's next save waits, once, until ``release``, before the save or ``after`` it; the unit keeps
    whatever it locked until then and has not committed."""
    save = repository.save

    async def waiting(*args: Any, **kwargs: Any) -> Any:
        repository.save = save
        saved = await save(*args, **kwargs) if after else None
        held.set()
        await asyncio.wait_for(release.wait(), WAIT)
        return saved if after else await save(*args, **kwargs)

    repository.save = waiting
    try:
        yield
    finally:
        repository.save = save


def held_before_the_rows_change(
    members: SqlMembers, held: asyncio.Event, release: asyncio.Event
) -> AbstractContextManager[None]:
    """The next member save waits, once, until ``release``: the reactivation has passed privacy's check and holds
    whatever it locked, and has neither changed Ana's row nor journaled yet."""
    return held_at_save(members, held, release, after=False)


async def outcome(work: Awaitable[object]) -> str:
    try:
        await work
    except Conflict as refused:
        return f"refused: {refused.slug}"
    return "succeeded"


async def blocked_or_done(baton: Any, task: asyncio.Task[Any]) -> None:
    """Until ``task`` ends or a unit waits on a lock the held reactivation keeps (the approval queued behind it: at
    the member's row, or, had it read the status unlocked, at its notice's foreign key to that row). The served
    application's jobs take their locks with ``pg_try_advisory_xact_lock``, so nothing else waits here."""
    deadline = asyncio.get_running_loop().time() + WAIT
    async with baton.connect() as superuser:
        while not task.done():
            waiting = await superuser.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND backend_type = 'client backend' AND wait_event_type = 'Lock'"
            )
            if waiting:
                return
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError("the approval neither ended nor waited on a lock")
            await asyncio.wait({task}, timeout=0.02)


async def test_a_reactivation_and_an_erasure_approval_of_one_member_cannot_both_succeed(
    baton: Any,
    application: Running,  # noqa: F811 - the served application's fixture
    acme: Acme,  # noqa: F811 - the served application's fixture
    client: httpx.AsyncClient,  # noqa: F811 - the served application's fixture
) -> None:
    ana, ada = acme.ana, acme.ada
    ok(
        await client.post(
            f"/v1/members/{encode('mbr', ana.member_id)}:deactivate",
            json={"successor": encode("mbr", ada.member_id), "reason": "Ana left Acme and asked to be erased."},
            headers=ada.headers(),
        ),
        200,
    )
    members, requests = application.bean(MemberService), application.bean(DataRequestService)
    now = await application.in_unit(acme.org_id, ada.member_id, application.bean(DatabaseClock).now)
    ada_now = admin(acme.org_id, ada.member_id, now)

    def in_unit(work: Callable[[], Awaitable[Any]]) -> Awaitable[Any]:
        return application.in_unit(acme.org_id, ada.member_id, work)

    asked = await in_unit(lambda: requests.ask(ada_now, RequestKind.ERASURE, ana.member_id, "Erase me"))

    held, release = asyncio.Event(), asyncio.Event()
    with held_before_the_rows_change(application.bean(SqlMembers), held, release):
        reactivation = asyncio.create_task(outcome(in_unit(lambda: members.reactivate(ada_now, ana.member_id))))
        approval: asyncio.Task[str] | None = None
        try:
            await asyncio.wait_for(held.wait(), WAIT)
            approval = asyncio.create_task(
                outcome(in_unit(lambda: requests.answer(ada_now, asked.id, approve=True, reason=None)))
            )
            await blocked_or_done(baton, approval)
        finally:
            release.set()
        reactivated = await asyncio.wait_for(reactivation, WAIT)
        approved = await asyncio.wait_for(approval, WAIT)

    assert (reactivated, approved) == ("succeeded", "refused: transition-not-allowed"), (
        "the approval waited for the reactivation and read Ana active"
    )
    read = ok(await client.get(f"/v1/data-requests/{encode('dsr', asked.id)}", headers=ada.headers()), 200)
    assert read["state"] == "requested"
    assert (await statuses(baton, acme))["ana"] == ("active", "member")


async def test_an_approval_that_saves_first_refuses_the_reactivation_that_waited_for_it(
    baton: Any,
    application: Running,  # noqa: F811 - the served application's fixture
    acme: Acme,  # noqa: F811 - the served application's fixture
    client: httpx.AsyncClient,  # noqa: F811 - the served application's fixture
) -> None:
    """The approval locks Ana's row, saves the approved request and is held before it commits; Ada's reactivation
    from the console, at the isolation the server runs its commands at, waits at Ana's row, then reads the committed
    approval and is refused, so Ana stays deactivated."""
    ana, ada = acme.ana, acme.ada
    ok(
        await client.post(
            f"/v1/members/{encode('mbr', ana.member_id)}:deactivate",
            json={"successor": encode("mbr", ada.member_id), "reason": "Ana left Acme and asked to be erased."},
            headers=ada.headers(),
        ),
        200,
    )
    requests = application.bean(DataRequestService)
    now = await application.in_unit(acme.org_id, ada.member_id, application.bean(DatabaseClock).now)
    ada_now = admin(acme.org_id, ada.member_id, now)

    def in_unit(work: Callable[[], Awaitable[Any]]) -> Awaitable[Any]:
        return application.in_unit(acme.org_id, ada.member_id, work)

    asked = await in_unit(lambda: requests.ask(ada_now, RequestKind.ERASURE, ana.member_id, "Erase me"))

    held, release = asyncio.Event(), asyncio.Event()
    with held_at_save(application.bean(SqlDataRequests), held, release, after=True):
        approval = asyncio.create_task(
            outcome(in_unit(lambda: requests.answer(ada_now, asked.id, approve=True, reason=None)))
        )
        reactivation: asyncio.Task[httpx.Response] | None = None
        try:
            await asyncio.wait_for(held.wait(), WAIT)
            reactivation = asyncio.create_task(
                client.post(f"/v1/members/{encode('mbr', ana.member_id)}:reactivate", headers=ada.headers())
            )
            await blocked_or_done(baton, reactivation)
        finally:
            release.set()
        approved = await asyncio.wait_for(approval, WAIT)
        reactivated = await asyncio.wait_for(reactivation, WAIT)

    assert approved == "succeeded"
    assert reactivated.status_code == 409, reactivated.text
    assert reactivated.json()["type"].endswith("/transition-not-allowed")
    read = ok(await client.get(f"/v1/data-requests/{encode('dsr', asked.id)}", headers=ada.headers()), 200)
    assert read["state"] == "approved"
    assert (await statuses(baton, acme))["ana"] == ("deactivated", "member")
