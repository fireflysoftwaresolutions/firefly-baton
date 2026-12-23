"""A work item's journal and its lock agree in ``verifyState`` (R50.8), and a lock that ends while nothing else
journals the item is journaled with it (ADR 0051 decision 5, D329), on the whole server and PostgreSQL 17, through
its own services and the facts its composition root wires.

An item created, started, released, started again and handed back through ``WorkService`` agrees, lock included,
and a priority changed behind the journal's back is found.

Ben starts a survey item, which takes its lock, and blocks it, which keeps the lock. The lock then runs out through
the sweeper's scope sweep, is broken by Ana (an admin), or is released by Ben. In each case the claim's transaction
journals ``item.lock_changed`` with the item's ``after``, the item's version does not move, and ``verifyState``'s
``work_items`` family agrees, as it did before. An item that journals itself in that transaction (an in-progress
item whose lock runs out returns to ready; a release through ``transitionItem``) gets no ``item.lock_changed``.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.coordination.application.claims import ClaimService
from baton_server.journal.adapters.persistence import SqlPositions, SqlStateFold, SqlVerifiedState
from baton_server.journal.application.api import Journal
from baton_server.journal.application.commands import VerifyState
from baton_server.journal.application.handlers import VerifyStateHandler
from baton_server.journal.application.state_verification import StateVerifier
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from baton_server.work.application.services import ItemUpdate, NewItem, TransitionInput, WorkService
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_state_verification import by_hand
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member

pytestmark = pytest.mark.asyncio(loop_scope="module")

# The MCP suite's running server and its fixtures: the whole server on this suite's PostgreSQL 17.
port, application, organization = served.port, served.application, served.organization


def person(org: Organization, member_id: uuid.UUID, role: OrgRole) -> Principal:
    """A person signed in to the console: the member themselves, never an agent."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member_id,
        org_role=role,
        console_session_id=uuid.uuid4(),
    )


@dataclass
class Survey:
    """One organization's survey work: Ben does it, Ana is the admin."""

    application: Running
    org: Organization
    database: Any
    ana: Principal
    ben: Principal

    @property
    def work(self) -> WorkService:
        return self.application.bean(WorkService)

    @property
    def claims(self) -> ClaimService:
        return self.application.bean(ClaimService)

    async def unit(self, by: Principal | None, work: Callable[[], Awaitable[Any]]) -> Any:
        return await self.application.in_unit(self.org.id, by.member_id if by is not None else None, work)

    async def started(self, title: str) -> tuple[str, uuid.UUID, uuid.UUID]:
        """A survey item of Ben's, started: its human id, its id and its lock claim."""
        new = NewItem(type="task", title=title, project_id=self.org.project_id, assignee_member_id=self.ben.member_id)
        created = await self.unit(self.ben, lambda: self.work.create_item(self.ben, new))
        human_id = created.item.human_id
        begun = await self.unit(
            self.ben, lambda: self.work.transition_item(self.ben, human_id, TransitionInput("start"))
        )
        assert begun.lock is not None
        return human_id, created.item.id, begun.lock.claim_id

    async def blocked(self, title: str) -> tuple[str, uuid.UUID, uuid.UUID]:
        """Started, then blocked: the item keeps its lock."""
        human_id, item_id, claim_id = await self.started(title)
        block = TransitionInput("block", reason="Waiting for the panel's answers")
        held = await self.unit(self.ben, lambda: self.work.transition_item(self.ben, human_id, block))
        assert held.lock is not None
        assert held.lock.claim_id == claim_id
        return human_id, item_id, claim_id

    async def expire(self, item_id: uuid.UUID, claim_id: uuid.UUID) -> None:
        """The lock's lease and hold end in the past; the sweeper's scope sweep then expires it."""
        async with self.database.transaction("baton_app", self.org.id) as connection:
            await connection.execute(
                "UPDATE claims SET lease_end = now() - interval '1 hour', hold_until = now() - interval '1 hour' "
                "WHERE org_id = $1 AND id = $2",
                self.org.id,
                claim_id,
            )
        system = Attribution.system(self.org.id)
        swept = await self.unit(None, lambda: self.claims.sweep_scope(self.org.id, f"item:{item_id}", system))
        assert swept > 0

    async def verify(self) -> dict[str, Any]:
        """``verifyState`` of the work items, on the server's own adapters, with a verifier of its own each time:
        the server's verifier refuses a repeat within a minute, and each test verifies before and after."""
        auditor = person(self.org, self.ana.member_id or uuid.uuid4(), OrgRole.AUDITOR)
        verifier = StateVerifier(SqlStateFold(), SqlVerifiedState(), SqlPositions(), self.application.bean(Journal))
        handler = VerifyStateHandler(verifier)
        command = VerifyState(auditor, families=("work_items",))
        return dict(await self.unit(self.ana, lambda: handler.do_handle(command)))

    async def version(self, item_id: uuid.UUID) -> int:
        async with self.database.transaction("baton_app", self.org.id) as connection:
            return int(
                await connection.fetchval(
                    "SELECT version FROM work_items WHERE org_id = $1 AND id = $2", self.org.id, item_id
                )
            )

    async def entries(self, item_id: uuid.UUID, entry_type: str) -> list[dict[str, Any]]:
        async with self.database.transaction("baton_app", self.org.id) as connection:
            rows = await connection.fetch(
                "SELECT payload, trust, member_id FROM journal_entries "
                "WHERE org_id = $1 AND subject_type = 'item' AND subject_id = $2 AND type = $3 ORDER BY recorded_at",
                self.org.id,
                str(item_id),
                entry_type,
            )
        return [
            {"payload": json.loads(row["payload"]), "trust": row["trust"], "member_id": row["member_id"]}
            for row in rows
        ]


@pytest.fixture
async def survey(application: Running, organization: Organization, baton: Any) -> Survey:
    ben = await add_member(baton, organization, "Ben")
    return Survey(
        application,
        organization,
        baton,
        ana=person(organization, organization.member_id, OrgRole.ADMIN),
        ben=person(organization, ben.member_id, OrgRole.MEMBER),
    )


async def _expired(survey: Survey, item_id: uuid.UUID, claim_id: uuid.UUID) -> None:
    await survey.expire(item_id, claim_id)


async def _broken(survey: Survey, item_id: uuid.UUID, claim_id: uuid.UUID) -> None:
    reason = "Ben is away until Monday; the panel cannot wait"
    await survey.unit(
        survey.ana, lambda: survey.claims.break_claim(survey.ana, claim_id, reason=reason, confirm_active=True)
    )


async def _released(survey: Survey, item_id: uuid.UUID, claim_id: uuid.UUID) -> None:
    async with survey.database.transaction("baton_app", survey.org.id) as connection:
        token = await connection.fetchval(
            "SELECT fencing_token FROM claims WHERE org_id = $1 AND id = $2", survey.org.id, claim_id
        )
    await survey.unit(survey.ben, lambda: survey.claims.release(survey.ben, claim_id, int(token)))


async def test_work_items_driven_through_their_service_agree_and_a_priority_changed_by_hand_is_found(
    survey: Survey,
) -> None:
    human_id, item_id, _ = await survey.started("Tabulate the survey answers")
    work, ben = survey.work, survey.ben
    await survey.unit(ben, lambda: work.transition_item(ben, human_id, TransitionInput("release")))
    again = await survey.unit(ben, lambda: work.transition_item(ben, human_id, TransitionInput("start")))
    handed, seen = ItemUpdate(assignee_member_id=None), again.item.version
    why = "Ben moves to the pricing study this week"
    back = await survey.unit(ben, lambda: work.update_item(ben, human_id, handed, based_on=seen, reason=why))

    agreed = await survey.verify()
    await by_hand(
        survey.database,
        "UPDATE baton.work_items SET priority = 'high' WHERE org_id = $1 AND id = $2",
        survey.org.id,
        item_id,
    )
    changed = await survey.verify()

    assert (back.item.assignee_member_id, back.lock) == (None, None)  # handed back, and the lock went with it
    assert (agreed["agree"], agreed["checked"]) == (True, {"work_items": 1}), agreed["difference"]
    assert changed["difference"]["subject"] == encode("itm", item_id)
    assert (changed["difference"]["field"], changed["difference"]["state_value"]) == ("priority", "high")


@pytest.mark.parametrize(
    ("cause", "end", "by"),
    [("expired", _expired, None), ("broken", _broken, "ana"), ("released", _released, "ben")],
)
async def test_a_blocked_items_lock_that_ends_is_journaled_with_the_item_and_verification_agrees(
    survey: Survey, cause: str, end: Callable[[Survey, uuid.UUID, uuid.UUID], Awaitable[None]], by: str | None
) -> None:
    _, item_id, claim_id = await survey.blocked(f"Survey the heat pump installers ({cause})")
    before = await survey.verify()
    version = await survey.version(item_id)

    await end(survey, item_id, claim_id)
    after = await survey.verify()

    assert before["agree"] is True, before["difference"]
    assert after["agree"] is True, after["difference"]
    (entry,) = await survey.entries(item_id, "item.lock_changed")
    payload = entry["payload"]
    assert (payload["cause"], payload["claim"], payload["lock_holder"]) == (
        cause,
        str(claim_id),
        str(survey.ben.member_id),
    )
    assert "successor" not in payload or payload["successor"] is None
    assert (payload["after"]["state"], payload["after"]["lock_claim"]) == ("blocked", None)
    assert payload["after"]["version"] == version == await survey.version(item_id)  # the version does not move
    expected = {None: None, "ana": survey.ana.member_id, "ben": survey.ben.member_id}[by]
    assert (entry["trust"] == TrustLevel.SYSTEM.value) is (by is None)
    assert entry["member_id"] == expected


async def test_only_an_item_nothing_else_journals_gets_a_lock_change_entry(survey: Survey) -> None:
    _, running, running_lock = await survey.started("Code the survey answers")
    _, waiting, waiting_lock = await survey.blocked("Book the survey panel")
    released, released_id, _ = await survey.started("Draft the survey's questions")

    await survey.expire(running, running_lock)
    await survey.expire(waiting, waiting_lock)
    release = TransitionInput("release")
    await survey.unit(survey.ben, lambda: survey.work.transition_item(survey.ben, released, release))
    verified = await survey.verify()

    assert verified["agree"] is True, verified["difference"]
    returned = await survey.entries(running, "item.transitioned")
    assert (returned[-1]["payload"]["event"], returned[-1]["payload"]["after"]["lock_claim"]) == ("lock_expired", None)
    assert await survey.entries(running, "item.lock_changed") == []  # its return to ready carries the lock's end
    assert await survey.entries(released_id, "item.lock_changed") == []  # so does the release
    assert [e["payload"]["cause"] for e in await survey.entries(waiting, "item.lock_changed")] == ["expired"]
