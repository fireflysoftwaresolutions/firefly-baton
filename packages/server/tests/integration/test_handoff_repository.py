"""The handoffs context's repository against its port, in units of a started pyfly context, on the real schema:
a handoff with its whole sender, context and carried claims, items and runs; its versioned transitions and row
lock; its lists as sent or received; and the sweeper's and the briefing's reads.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext
from sqlalchemy import event
from sqlalchemy.engine import Engine

from baton_server.handoffs.adapters.persistence.handoffs import SqlHandoffs
from baton_server.handoffs.application.ports import HandoffHistory, HandoffQuery, HandoffRepository
from baton_server.handoffs.domain.handoffs import Evidence, Handoff, HandoffState, Receiver, ReceiverKind, SenderKind
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence import positions
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
handoffs = SqlHandoffs()


@pytest.fixture
async def handoff_context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlHandoffs, pool_size=3) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "handoffs")


async def run(org: Any, work: Any) -> Any:
    return await in_unit(settings(org), work)


async def second_member(baton: Any, org: Any) -> uuid.UUID:
    member = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Bea')",
            org.id,
            member,
        )
    return member


def handoff_of(org: Any, number: int, receiver: Receiver, **changes: Any) -> Handoff:
    values: dict[str, Any] = {
        "id": uuid.UUID(int=number, version=4),
        "org_id": org.id,
        "project_id": org.project_id,
        "sender_kind": SenderKind.MEMBER,
        "sender": Attribution(org.id, TrustLevel.DEVICE_CLI, member_id=org.member_id, agent_id=org.agent_id),
        "receiver": receiver,
        "expires_at": T0 + dt.timedelta(days=1, minutes=number),
        "created_at": T0 + dt.timedelta(minutes=number),
    }
    values.update(changes)
    return Handoff(**values)


async def add_all(org: Any, *made: Handoff) -> None:
    async def add() -> None:
        for handoff in made:
            await handoffs.add(handoff)

    await run(org, add)


def test_the_context_binds_the_handoff_port_to_its_repository(handoff_context: ApplicationContext) -> None:
    assert type(handoff_context.get_bean(HandoffRepository)) is SqlHandoffs
    assert type(handoff_context.get_bean(HandoffHistory)) is SqlHandoffs  # as_of reads are injected too


async def test_a_handoff_keeps_its_sender_context_evidence_and_carried_records_and_moves_by_version(
    baton: Any, handoff_context: Any, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    run_id, item_id = uuid.uuid4(), uuid.uuid4()
    made = handoff_of(
        organization,
        1,
        Receiver(ReceiverKind.MEMBER, member_id=bea),
        context={"next_steps": uuid.uuid4(), "current_state": uuid.uuid4()},
        evidence=(Evidence(kind="url", ref="https://x.test/pr/1"),),
        item_ids=(item_id,),
        run_ids=(run_id,),
    )
    await add_all(organization, made)
    found = await run(organization, lambda: handoffs.get(organization.id, made.id))
    assert (found.sender, found.receiver, found.context, found.evidence) == (
        made.sender,
        made.receiver,
        made.context,
        made.evidence,
    )
    assert (found.claim_ids, found.item_ids, found.run_ids) == ((), (item_id,), (run_id,))

    async def accept() -> Handoff:
        locked = await handoffs.lock(organization.id, made.id)
        assert locked is not None
        locked.state, locked.decided_at, locked.decided_by_member_id = HandoffState.ACCEPTED, T0, bea
        locked.version = 2
        await handoffs.save(locked, based_on=1)
        return locked

    accepted = await run(organization, accept)
    assert (await run(organization, lambda: handoffs.get(organization.id, made.id))).state is HandoffState.ACCEPTED
    with pytest.raises(StaleVersion):
        await run(organization, lambda: handoffs.save(accepted, based_on=1))


async def test_handoffs_list_newest_first_as_sent_or_received_within_visible_projects(
    baton: Any, handoff_context: Any, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    from_bea = Attribution(organization.id, TrustLevel.CONSOLE, member_id=bea)
    me = organization.member_id
    made = [
        handoff_of(organization, 1, Receiver(ReceiverKind.MEMBER, member_id=bea)),  # sent
        handoff_of(organization, 2, Receiver(ReceiverKind.MEMBER, member_id=me), sender=from_bea),  # received
        handoff_of(organization, 3, Receiver(ReceiverKind.TEAM, team_id=organization.team_id), sender=from_bea),
        handoff_of(organization, 4, Receiver(ReceiverKind.MEMBER, member_id=bea), sender=from_bea, project_id=None),
        handoff_of(
            organization,
            5,
            Receiver(ReceiverKind.MEMBER, member_id=me),
            sender=from_bea,
            state=HandoffState.WITHDRAWN,
            decided_at=T0,
        ),
    ]
    await add_all(organization, *made)

    async def listed(**filters: Any) -> list[int]:
        query = HandoffQuery(**filters)
        found, cursor = [], None
        while True:
            page = await run(
                organization, lambda cursor=cursor: handoffs.list(organization.id, query, PageRequest.of(2, cursor))
            )
            found += [handoff.id.int & 0xFF for handoff in page.items]
            if page.next_cursor is None:
                return found
            cursor = page.next_cursor

    assert await listed() == [5, 4, 3, 2, 1]
    assert await listed(sent_by_member=me) == [1]
    assert await listed(received_by_member=me) == [5, 2]
    assert await listed(received_by_member=me, received_team_ids=frozenset({organization.team_id})) == [5, 3, 2]
    assert await listed(sent_by_member=me, received_by_member=me) == [5, 2, 1]
    assert await listed(pending=True) == [4, 3, 2, 1]
    assert await listed(pending=False) == [5]
    assert await listed(visible_project_ids=frozenset()) == [4]  # one without a project always passes


async def test_the_sweeper_and_the_briefing_read_due_pending_and_accepted_handoffs(
    baton: Any, handoff_context: Any, organization: Any, other_organization: Any
) -> None:
    me = organization.member_id
    now = T0 + dt.timedelta(days=1, minutes=3)
    made = [
        handoff_of(  # a reminder long past, whatever the wall clock says
            organization, 1, Receiver(ReceiverKind.MEMBER, member_id=me), next_reminder_at=T0 - dt.timedelta(days=1)
        ),
        handoff_of(organization, 2, Receiver(ReceiverKind.TEAM, team_id=organization.team_id)),
        handoff_of(
            organization, 3, Receiver(ReceiverKind.MEMBER, member_id=me), next_reminder_at=now + dt.timedelta(hours=1)
        ),
        handoff_of(
            organization,
            4,
            Receiver(ReceiverKind.MEMBER, member_id=me),
            state=HandoffState.ACCEPTED,
            decided_at=T0 + dt.timedelta(hours=2),
            decided_by_member_id=me,
            expires_at=T0,  # its window has passed, but it is no longer pending
        ),
        handoff_of(
            organization,
            5,
            Receiver(ReceiverKind.MEMBER, member_id=me),
            state=HandoffState.ACCEPTED,
            decided_at=T0 + dt.timedelta(hours=3),
            decided_by_member_id=me,
            dismissed_at=T0 + dt.timedelta(hours=4),
        ),
        handoff_of(
            organization,
            6,
            Receiver(ReceiverKind.MEMBER, member_id=me),
            state=HandoffState.ACCEPTED,
            decided_at=T0 + dt.timedelta(hours=1),
            decided_by_member_id=me,
        ),
    ]
    await add_all(organization, *made)

    async def reads() -> tuple[Any, ...]:
        return (
            [h.int & 0xFF for h in await handoffs.due(organization.id, now, 10)],
            [h.int & 0xFF for h in await handoffs.due(organization.id, now, 1)],
            [h.int & 0xFF for h in await handoffs.reminders_due(organization.id, now, 10)],
            [
                h.id.int & 0xFF
                for h in await handoffs.pending_for(organization.id, me, [organization.team_id], None, 10)
            ],
            [h.id.int & 0xFF for h in await handoffs.pending_for(organization.id, me, [], organization.project_id, 10)],
            [
                h.id.int & 0xFF
                for h in await handoffs.accepted_for(organization.id, me, organization.project_id, T0, 10)
            ],
        )

    assert await run(organization, reads) == ([1, 2, 3], [1], [1], [3, 2, 1], [3, 1], [4, 6])  # newest decision first
    due = await in_unit(TransactionSettings.resolver("sweeper"), handoffs.due_organizations)
    assert organization.id in due
    assert other_organization.id not in due


async def position_now(baton: Any, org: Any) -> int:
    async with baton.connect() as connection:
        return int(
            await connection.fetchval("SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", org.id)
        )


async def as_of(org: Any, position: int, read: Any) -> Any:
    async def snapshot() -> Any:
        async with unit_session() as session:
            moment = await positions.resolve(session, org.id, position)
        return await read(moment)

    return await in_unit(settings(org), snapshot, snapshot=True)


async def test_a_handoff_and_its_lists_read_as_of_a_position_as_they_stood_then(
    baton: Any, handoff_context: Any, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    item_id = uuid.uuid4()
    first = handoff_of(organization, 11, Receiver(ReceiverKind.MEMBER, member_id=bea), item_ids=(item_id,))
    await add_all(organization, first)
    proposed = await position_now(baton, organization)

    async def accept() -> None:
        locked = await handoffs.lock(organization.id, first.id)
        assert locked is not None
        locked.state, locked.decided_at, locked.decided_by_member_id, locked.version = (
            HandoffState.ACCEPTED,
            T0,
            bea,
            2,
        )
        await handoffs.save(locked, based_on=1)

    await run(organization, accept)
    accepted = await position_now(baton, organization)
    second = handoff_of(organization, 12, Receiver(ReceiverKind.MEMBER, member_id=bea))
    await add_all(organization, second)
    received = HandoffQuery(received_by_member=bea)

    async def read(moment: Any) -> tuple[Any, ...]:
        found = await handoffs.get(organization.id, first.id, moment=moment)
        later = await handoffs.get(organization.id, second.id, moment=moment)
        page = await handoffs.list(organization.id, received, PageRequest(limit=1), moment=moment)
        return found, later, page

    then, missing, page_then = await as_of(organization, proposed, read)
    assert then is not None
    assert (then.state, then.item_ids, then.version) == (HandoffState.PROPOSED, (item_id,), 1)
    assert missing is None  # the second did not exist then
    assert [handoff.id for handoff in page_then.items] == [first.id]
    assert page_then.next_cursor is None
    _, _, page_accepted = await as_of(organization, accepted, read)
    assert [(handoff.id, handoff.state) for handoff in page_accepted.items] == [(first.id, HandoffState.ACCEPTED)]
    _, _, page_now = await as_of(organization, await position_now(baton, organization), read)
    assert [handoff.id for handoff in page_now.items] == [second.id]  # newest first, a page of one
    assert page_now.next_cursor is not None
    rest = await as_of(
        organization,
        await position_now(baton, organization),
        lambda moment: handoffs.list(organization.id, received, PageRequest.of(1, page_now.next_cursor), moment=moment),
    )
    assert [handoff.id for handoff in rest.items] == [first.id]


async def test_a_save_replaces_the_carried_claims_by_their_difference_and_keeps_the_rest(
    baton: Any, handoff_context: Any, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    kept, ended, item_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    made = handoff_of(
        organization, 21, Receiver(ReceiverKind.MEMBER, member_id=bea), claim_ids=(kept, ended), item_ids=(item_id,)
    )
    await add_all(organization, made)
    async with baton.connect() as connection:
        before = await connection.fetchval(
            "SELECT sys_from_txn FROM baton.handoff_items WHERE org_id = $1 AND handoff_id = $2 AND ref_id = $3",
            organization.id,
            made.id,
            kept,
        )
    carried = uuid.uuid4()

    async def accept() -> None:
        locked = await handoffs.lock(organization.id, made.id)
        assert locked is not None
        locked.state, locked.decided_at, locked.decided_by_member_id, locked.version = (
            HandoffState.ACCEPTED,
            T0,
            bea,
            2,
        )
        locked.claim_ids = tuple(sorted((kept, carried)))  # the handover carried these under the scope locks
        await handoffs.save(locked, based_on=1)

    await run(organization, accept)
    found = await run(organization, lambda: handoffs.get(organization.id, made.id))
    assert found is not None
    assert (set(found.claim_ids), found.item_ids, found.state) == ({kept, carried}, (item_id,), HandoffState.ACCEPTED)
    async with baton.connect() as connection:
        after = await connection.fetchval(
            "SELECT sys_from_txn FROM baton.handoff_items WHERE org_id = $1 AND handoff_id = $2 AND ref_id = $3",
            organization.id,
            made.id,
            kept,
        )
    assert after == before  # the claim it still carries kept its version


async def test_a_release_moves_a_carried_claim_to_a_released_claim_row_named_now_and_absent_before_it(
    baton: Any, handoff_context: Any, organization: Any
) -> None:
    """ADR 0052 (D323, D356): a revocation that releases one of the two claims a pending handoff carries leaves the
    other carried and stores the released one as a ``released_claim`` row, so the handoff still names it; read as of
    before the release, the handoff carried both and had released none."""
    bea = await second_member(baton, organization)
    kept, lost = sorted((uuid.uuid4(), uuid.uuid4()))
    made = handoff_of(organization, 31, Receiver(ReceiverKind.MEMBER, member_id=bea), claim_ids=(kept, lost))
    await add_all(organization, made)
    proposed = await position_now(baton, organization)

    async def release() -> None:
        locked = await handoffs.lock(organization.id, made.id)
        assert locked is not None
        assert locked.release_claims([lost], reason="device_lost") is not None
        await handoffs.save(locked, based_on=1)

    await run(organization, release)
    found = await run(organization, lambda: handoffs.get(organization.id, made.id))
    then = await as_of(organization, proposed, lambda moment: handoffs.get(organization.id, made.id, moment=moment))
    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT kind, ref_id FROM baton.handoff_items WHERE org_id = $1 AND handoff_id = $2 ORDER BY kind, ref_id",
            organization.id,
            made.id,
        )

    assert [(row["kind"], row["ref_id"]) for row in rows] == [("claim", kept), ("released_claim", lost)]
    assert (found.claim_ids, found.released_claim_ids, found.version) == ((kept,), (lost,), 2)
    assert (then.claim_ids, then.released_claim_ids) == ((kept, lost), ())


@contextlib.contextmanager
def statements() -> Iterator[list[str]]:
    """The statements sent while the block runs."""
    sent: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        sent.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield sent
    finally:
        event.remove(Engine, "before_cursor_execute", record)


async def test_many_handoffs_are_read_together_with_as_many_statements_as_one(
    baton: Any, handoff_context: ApplicationContext, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    made = [handoff_of(organization, n, Receiver(ReceiverKind.MEMBER, member_id=bea)) for n in (41, 42, 43)]
    await add_all(organization, *made)

    async def read(ids: list[uuid.UUID]) -> tuple[set[uuid.UUID], int]:
        with statements() as sent:
            found = await handoffs.get_many(organization.id, ids)
        return {handoff.id for handoff in found}, len(sent)

    one, one_sent = await run(organization, lambda: read([made[0].id]))
    every, every_sent = await run(organization, lambda: read([h.id for h in made] + [uuid.uuid4()]))
    assert (one, every) == ({made[0].id}, {h.id for h in made})
    assert one_sent == every_sent
