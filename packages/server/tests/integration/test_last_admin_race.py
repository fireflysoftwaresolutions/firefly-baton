"""Two admins demoting each other at the same moment, on PostgreSQL 17 through the served application's own services,
each in its own unit and connection: one of them stays an admin (R32, the last active admin is never demoted).

Ada and Ana are Acme's two admins. Ada demotes Ana, and her change is held open after it counted the admins, before
Ana's row changes. Meanwhile Ana demotes Ada. Each change alone leaves one admin; both together leave none. The count
locks the active admins' rows, so Ana's change waits for Ada's, counts again without Ana's own changed row, and is
refused.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest

from baton_server.identity.adapters.persistence.identity import SqlMembers
from baton_server.identity.application.people import MemberService
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.integration.test_data_requests_flow import (  # noqa: F401 - the served application's fixtures
    Acme,
    acme,
    application,
    client,
)
from packages.server.tests.integration.test_erasure_active_member import statuses
from packages.server.tests.integration.test_erasure_reactivation_race import (
    WAIT,
    admin,
    blocked_or_done,
    held_before_the_rows_change,
)
from packages.server.tests.mcp.conftest import Running

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def outcome(work: Awaitable[object]) -> str:
    try:
        await work
    except Forbidden as refused:
        return f"refused: {refused.detail}"
    return "succeeded"


async def test_two_admins_demoting_each_other_at_once_leave_one_admin(
    baton: Any,
    application: Running,  # noqa: F811 - the served application's fixture
    acme: Acme,  # noqa: F811 - the served application's fixture
    client: httpx.AsyncClient,  # noqa: F811 - the served application's fixture
) -> None:
    ana, ada = acme.ana, acme.ada
    members = application.bean(MemberService)
    now = await application.in_unit(acme.org_id, ada.member_id, application.bean(DatabaseClock).now)
    ada_now, ana_now = admin(acme.org_id, ada.member_id, now), admin(acme.org_id, ana.member_id, now)

    def in_unit(who: Any, work: Callable[[], Awaitable[Any]]) -> Awaitable[Any]:
        return application.in_unit(acme.org_id, who.member_id, work)

    async def version(of: Any) -> int:
        return (await in_unit(ada, lambda: members.get(ada_now, of.member_id))).version

    promoted = await version(ana)
    await in_unit(ada, lambda: members.update(ada_now, ana.member_id, based_on=promoted, org_role=OrgRole.ADMIN))
    assert await statuses(baton, acme) == {"ada": ("active", "admin"), "ana": ("active", "admin")}
    versions = {ada.member_id: await version(ada), ana.member_id: await version(ana)}

    def demote(by: Any, principal: Any, target: Any) -> Awaitable[Any]:
        based_on = versions[target.member_id]
        return in_unit(
            by, lambda: members.update(principal, target.member_id, based_on=based_on, org_role=OrgRole.MEMBER)
        )

    held, release = asyncio.Event(), asyncio.Event()
    with held_before_the_rows_change(application.bean(SqlMembers), held, release):
        first = asyncio.create_task(outcome(demote(ada, ada_now, ana)))
        second: asyncio.Task[str] | None = None
        try:
            await asyncio.wait_for(held.wait(), WAIT)
            second = asyncio.create_task(outcome(demote(ana, ana_now, ada)))
            await blocked_or_done(baton, second)
        finally:
            release.set()
        ada_demoted_ana = await asyncio.wait_for(first, WAIT)
        ana_demoted_ada = await asyncio.wait_for(second, WAIT)

    assert (ada_demoted_ana, ana_demoted_ada) == ("succeeded", "refused: The last active admin cannot be demoted."), (
        "Ana's change waited for Ada's and counted Ada as the only admin left"
    )
    assert await statuses(baton, acme) == {"ada": ("active", "admin"), "ana": ("active", "member")}
