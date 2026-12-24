"""The inbox context's repositories against its ports, in units of a started pyfly context, on the real schema:
requests with their whole sender and answerer, listed newest first as sent or received and swept when due; inbox
items listed, grouped and counted; and the mentions of a source, replaced as of its latest text.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.inbox.adapters.persistence.inbox import SqlInbox, SqlMentions, SqlRequests
from baton_server.inbox.application.ports import (
    Direction,
    DuplicateTakeRequest,
    InboxQuery,
    InboxRepository,
    MentionRepository,
    MentionTarget,
    RequestHistory,
    RequestQuery,
    RequestRepository,
)
from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.inbox.domain.requests import (
    Addressee,
    DeciderBasis,
    PassedOver,
    PassReason,
    Request,
    RequestKind,
    RequestState,
    TakeFor,
)
from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence import positions
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = (SqlRequests, SqlInbox, SqlMentions)
T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)

requests = SqlRequests()
inbox = SqlInbox()
mentions = SqlMentions()
texts = TextRepository()


@pytest.fixture
async def inbox_context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, TextRepository, pool_size=4) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "inbox")


async def run(org: Any, work: Any) -> Any:
    return await in_unit(settings(org), work)


async def stored(org: Any, field: str, body: str) -> TextField:
    text = StoredText.commit(uuid.uuid4(), TextField(field, body, org.member_id))
    await texts.add(org.id, text)
    return TextField(field, body, org.member_id, text_id=text.id, commitment=text.commitment)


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


def request_of(org: Any, number: int, sender: Attribution, to: Addressee, text: TextField, **changes: Any) -> Request:
    values: dict[str, Any] = {
        "id": uuid.UUID(int=number, version=4),
        "org_id": org.id,
        "kind": RequestKind.QUESTION,
        "project_id": org.project_id,
        "subject_ref": None,
        "sender": sender,
        "to": to,
        "text": text,
        "due_at": T0 + dt.timedelta(hours=number),
        "created_at": T0 + dt.timedelta(minutes=number),
    }
    values.update(changes)
    return Request(**values)


def test_the_context_binds_every_inbox_port_to_its_repository(inbox_context: ApplicationContext) -> None:
    ports = {
        RequestRepository: SqlRequests,
        RequestHistory: SqlRequests,
        InboxRepository: SqlInbox,
        MentionRepository: SqlMentions,
    }
    assert {port: type(inbox_context.get_bean(port)) for port in ports} == ports


async def test_a_request_keeps_its_sender_and_answerer_whole_and_lists_as_sent_or_received(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    ana = Attribution(
        organization.id, TrustLevel.DEVICE_HOOK, member_id=organization.member_id, agent_id=organization.agent_id
    )
    from_bea = Attribution(organization.id, TrustLevel.CONSOLE, member_id=bea)

    async def send() -> list[Request]:
        question = await stored(organization, "request", "Can you review?")
        made = [
            request_of(organization, 1, ana, Addressee(member_id=bea), question),
            request_of(organization, 2, from_bea, Addressee(member_id=organization.member_id), question),
            request_of(organization, 3, from_bea, Addressee(team_id=organization.team_id), question),
            request_of(organization, 4, from_bea, Addressee(agent_id=organization.agent_id), question),
            request_of(organization, 5, from_bea, Addressee(member_id=bea), question),  # Bea to herself
        ]
        for request in made:
            await requests.add(request)
        return made

    made = await run(organization, send)

    async def answer() -> None:
        found = await requests.get(organization.id, made[0].id)
        assert found is not None
        found.state, found.answered_by, found.version = RequestState.ANSWERED, from_bea, 2
        found.answer_text = await stored(organization, "answer", "Done")
        found.answered_at = T0 + dt.timedelta(hours=2)
        await requests.save(found, based_on=1)

    await run(organization, answer)
    reread = await run(organization, lambda: requests.get(organization.id, made[0].id))
    assert (reread.sender, reread.answered_by, reread.answer_text.text, reread.to) == (
        ana,
        from_bea,
        "Done",
        Addressee(member_id=bea),
    )
    with pytest.raises(StaleVersion):
        await run(organization, lambda: requests.save(reread, based_on=1))

    async def listed(**filters: Any) -> list[int]:
        query = RequestQuery(
            member_id=organization.member_id,
            team_ids=frozenset({organization.team_id}),
            agent_ids=frozenset({organization.agent_id}),
        )
        query = dataclasses.replace(query, **filters)
        found, cursor = [], None
        while True:
            page = await run(
                organization, lambda cursor=cursor: requests.list(organization.id, query, PageRequest.of(2, cursor))
            )
            found += [request.id.int & 0xFF for request in page.items]
            if page.next_cursor is None:
                return found
            cursor = page.next_cursor

    assert await listed() == [4, 3, 2, 1]  # never Bea's note to herself
    assert await listed(direction=Direction.SENT) == [1]
    assert await listed(direction=Direction.RECEIVED) == [4, 3, 2]
    assert await listed(state=RequestState.ANSWERED) == [1]


def minutes(n: int) -> dt.datetime:
    return T0 + dt.timedelta(minutes=n)


async def other_project(baton: Any, org: Any) -> uuid.UUID:
    project = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Other', $4)",
            org.id,
            project,
            f"{org.slug}/other",
            org.team_id,
        )
    return project


async def test_open_requests_are_found_by_their_subject_and_a_projects_open_step_approvals_oldest_first(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    elsewhere = await other_project(baton, organization)
    ana = Attribution(organization.id, TrustLevel.CONSOLE, member_id=organization.member_id)
    to_bea = Addressee(member_id=bea)
    step, other_step = "step:stp_01jfxyz0000000000000000000", "step:stp_01jfxyz0000000000000000001"

    async def send() -> list[Request]:
        text = await stored(organization, "request", "Approve the step?")
        approval = RequestKind.APPROVAL
        made = [  # created in the opposite order of their numbers: the reads are oldest first, not by id
            request_of(organization, 1, ana, to_bea, text, kind=approval, subject_ref=step, created_at=minutes(9)),
            request_of(organization, 2, ana, to_bea, text, kind=approval, subject_ref=step, created_at=minutes(8)),
            request_of(organization, 3, ana, to_bea, text, kind=RequestKind.QUESTION, subject_ref=step),
            request_of(organization, 4, ana, to_bea, text, kind=approval, subject_ref=other_step),
            request_of(
                organization, 5, ana, to_bea, text, kind=approval, subject_ref=step, state=RequestState.WITHDRAWN
            ),
            request_of(organization, 6, ana, to_bea, text, kind=approval, subject_ref="item:T-0000000000001"),
            request_of(organization, 7, ana, to_bea, text, kind=approval, subject_ref=step, project_id=elsewhere),
        ]
        for request in made:
            await requests.add(request)
        return made

    await run(organization, send)

    def numbers(found: Any) -> list[int]:
        return [request.id.int & 0xFF for request in found]

    about = await run(organization, lambda: requests.open_about(organization.id, step))
    approvals = await run(organization, lambda: requests.open_step_approvals(organization.id, organization.project_id))
    assert numbers(about) == [3, 7, 2, 1]  # any project's, by creation time
    assert numbers(approvals) == [4, 2, 1]


async def test_take_requests_keep_who_they_are_for_their_decider_and_who_was_passed_over_and_list_by_requester(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    elsewhere = await other_project(baton, organization)
    ana = Attribution(organization.id, TrustLevel.CONSOLE, member_id=organization.member_id)
    by_agent = Attribution(
        organization.id, TrustLevel.MCP_DEVICE, member_id=organization.member_id, agent_id=organization.agent_id
    )
    skipped = (PassedOver(bea, PassReason.AWAY, dt.date(2027, 1, 5)), PassedOver(uuid.uuid4(), PassReason.NO_ROLE))

    def take(number: int, sender: Attribution, unit: str, **changes: Any) -> Request:
        return request_of(
            organization,
            number,
            sender,
            Addressee(member_id=bea),
            text,
            kind=RequestKind.TAKE,
            subject_ref=unit,
            take_for=TakeFor.AGENT if sender.agent_id else TakeFor.PERSON,
            decider_basis=DeciderBasis.ACCOUNTABLE,
            **changes,
        )

    async def send() -> list[Request]:
        nonlocal text
        text = await stored(organization, "request", "May I take it?")
        made = [
            take(1, ana, "item:T-000000000001", passed_over=skipped),
            take(2, by_agent, "item:T-000000000002"),
            take(3, ana, "item:T-000000000003", project_id=elsewhere),
            take(4, ana, "item:T-000000000004", state=RequestState.DECLINED),
        ]
        for request in made:
            await requests.add(request)
        return made

    text: Any = None
    made = await run(organization, send)
    found = await run(organization, lambda: requests.get(organization.id, made[0].id))
    declined = await run(organization, lambda: requests.get(organization.id, made[3].id))
    assert found is not None
    assert declined is not None
    assert (found.take_for, found.decider_basis, found.passed_over, found.accepted) == (
        TakeFor.PERSON,
        DeciderBasis.ACCOUNTABLE,
        skipped,
        None,
    )
    assert declined.accepted is False

    def numbers(listed: Any) -> list[int]:
        return [request.id.int & 0xFF for request in listed]

    project = organization.project_id
    mine = await run(
        organization, lambda: requests.open_takes_of(organization.id, project, organization.member_id, None)
    )
    agents = await run(
        organization,
        lambda: requests.open_takes_of(organization.id, project, organization.member_id, organization.agent_id),
    )
    every = await run(organization, lambda: requests.open_takes_in_project(organization.id, project))
    assert (numbers(mine), numbers(agents), numbers(every)) == ([1], [2], [1, 2])
    member = organization.member_id
    in_project = await run(organization, lambda: requests.open_takes_by(organization.id, member, [project]))
    anywhere = await run(organization, lambda: requests.open_takes_by(organization.id, member, None))
    nowhere = await run(organization, lambda: requests.open_takes_by(organization.id, member, []))
    of_bea = await run(organization, lambda: requests.open_takes_by(organization.id, bea, None))
    assert numbers(in_project) == [1, 2]  # the person's own and their agent's, the declined one left out
    assert numbers(anywhere) == [1, 2, 3]
    assert (nowhere, of_bea) == ([], [])


async def test_two_concurrent_take_requests_of_one_requester_and_unit_store_one_and_refuse_the_other(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    ana = Attribution(organization.id, TrustLevel.CONSOLE, member_id=organization.member_id)
    text = await run(organization, lambda: stored(organization, "request", "May I take the survey?"))

    def take(number: int) -> Request:
        return request_of(
            organization,
            number,
            ana,
            Addressee(member_id=bea),
            text,
            kind=RequestKind.TAKE,
            subject_ref="item:T-000000000031",
            take_for=TakeFor.PERSON,
            decider_basis=DeciderBasis.ACCOUNTABLE,
        )

    async def send(number: int) -> str:
        try:
            await requests.add(take(number))
        except DuplicateTakeRequest:
            # the savepoint keeps the unit usable: it still stores another request and commits
            await requests.add(request_of(organization, number + 100, ana, Addressee(member_id=bea), text))
            return "refused"
        return "stored"

    outcomes = await asyncio.gather(run(organization, lambda: send(31)), run(organization, lambda: send(32)))
    assert sorted(outcomes) == ["refused", "stored"]
    every = await run(organization, lambda: requests.open_takes_in_project(organization.id, organization.project_id))
    assert [request.subject_ref for request in every] == ["item:T-000000000031"]
    refused = 32 if outcomes[0] == "stored" else 31
    assert await run(organization, lambda: requests.get(organization.id, uuid.UUID(int=refused + 100, version=4)))


async def test_due_requests_are_swept_once_by_concurrent_sweepers(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    ana = Attribution(organization.id, TrustLevel.DEVICE_CLI, member_id=organization.member_id)

    async def send() -> None:
        text = await stored(organization, "request", "Ping")
        for number in range(1, 7):
            state = RequestState.WITHDRAWN if number == 6 else RequestState.OPEN
            await requests.add(
                request_of(organization, number, ana, Addressee(agent_id=organization.agent_id), text, state=state)
            )

    await run(organization, send)
    now = T0 + dt.timedelta(hours=6)  # requests 1 to 6 are due; 6 is withdrawn
    gate = asyncio.Event()
    held = [asyncio.Event(), asyncio.Event()]

    async def sweep(index: int) -> list[int]:
        async def take() -> list[int]:
            found = await requests.due(organization.id, now, 3)
            held[index].set()
            await gate.wait()  # both sweepers hold their rows before either commits
            return [request.id.int & 0xFF for request in found]

        return await in_unit(settings(organization), take, retried=False)

    first = asyncio.ensure_future(sweep(0))
    await held[0].wait()  # the first holds three rows; the second skips them
    second = asyncio.ensure_future(sweep(1))
    try:  # a sweeper that waited for the first one's rows would never get here: bounded, not hung
        await asyncio.wait_for(held[1].wait(), timeout=10)
    finally:
        gate.set()
    taken = await asyncio.gather(first, second)
    assert taken == [[1, 2, 3], [4, 5]]  # earliest due first; a withdrawn request is never swept


async def test_inbox_items_list_newest_first_group_and_count_what_is_open(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    """AC-135 (in part: decision options and answer): One inbox across projects."""
    hidden = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, 'org/hidden', 'Hidden', $3)",
            organization.id,
            hidden,
            organization.team_id,
        )
    me = organization.member_id

    def item(number: int, **changes: Any) -> InboxItem:
        values: dict[str, Any] = {
            "id": uuid.UUID(int=number, version=4),
            "org_id": organization.id,
            "member_id": me,
            "kind": InboxKind.REQUEST,
            "ref_type": "request",
            "ref_id": f"req_{number}",
            "project_id": organization.project_id,
            "summary": f"item {number}",
            "created_at": T0 + dt.timedelta(minutes=number),
        }
        values.update(changes)
        return InboxItem(**values)

    made = [
        item(1, done_at=T0),
        item(2, kind=InboxKind.TEAM_ASSIGNMENT, group_key="team:x", ref_id="req_team"),
        item(3, project_id=None, kind=InboxKind.MENTION),
        item(4, project_id=hidden),
        item(5),
    ]

    async def add() -> None:
        for each in made:
            await inbox.add(each)

    await run(organization, add)

    async def listed(**filters: Any) -> list[int]:
        query = dataclasses.replace(InboxQuery(member_id=me), **filters)
        found, cursor = [], None
        while True:
            page = await run(
                organization, lambda cursor=cursor: inbox.list(organization.id, query, PageRequest.of(2, cursor))
            )
            found += [each.id.int & 0xFF for each in page.items]
            if page.next_cursor is None:
                return found
            cursor = page.next_cursor

    assert await listed() == [5, 4, 3, 2, 1]
    assert await listed(done=False) == [5, 4, 3, 2]
    assert await listed(done=True) == [1]
    assert await listed(kind=InboxKind.MENTION) == [3]
    assert await listed(visible_projects=frozenset({organization.project_id})) == [5, 3, 2, 1]  # no project stays
    assert await listed(visible_projects=frozenset()) == [3]
    taken = made[1]
    taken.taken_by_member_id = me
    await run(organization, lambda: inbox.save(taken))

    async def reads() -> tuple[Any, ...]:
        return (
            [each.taken_by_member_id for each in await inbox.group(organization.id, "team:x")],
            [each.id for each in await inbox.open_for_ref(organization.id, "request", "req_team")],
            await inbox.has_open(organization.id, me, InboxKind.REQUEST, "request", "req_5"),
            await inbox.has_open(organization.id, me, InboxKind.REQUEST, "request", "req_1"),  # done already
            await inbox.open_count(organization.id, me),
        )

    assert await run(organization, reads) == ([me], [taken.id], True, False, 4)
    done = made[4]
    done.mark_done(T0 + dt.timedelta(hours=1))
    await run(organization, lambda: inbox.save(done))
    assert await run(organization, lambda: inbox.open_count(organization.id, me)) == 3


async def test_a_sources_mentions_are_replaced_as_of_its_latest_text(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    source, other = uuid.uuid4(), uuid.uuid4()
    me, team = MentionTarget(member_id=organization.member_id), MentionTarget(team_id=organization.team_id)

    async def write(targets: list[MentionTarget]) -> None:
        await mentions.replace(organization.id, "comment", source, targets)

    await run(organization, lambda: write([team, me, me]))  # a name twice is one mention
    await run(organization, lambda: mentions.replace(organization.id, "comment", other, [MentionTarget(member_id=bea)]))
    first = await run(
        organization, lambda: mentions.for_sources(organization.id, "comment", [source, other, uuid.uuid4()])
    )
    assert first == {source: [team, me], other: [MentionTarget(member_id=bea)]}
    await run(organization, lambda: write([MentionTarget(member_id=bea)]))
    after = await run(organization, lambda: mentions.for_sources(organization.id, "comment", [source]))
    assert after == {source: [MentionTarget(member_id=bea)]}
    assert await run(organization, lambda: mentions.for_sources(organization.id, "item", [source])) == {}


async def position_now(baton: Any, org: Any) -> int:
    async with baton.connect() as connection:
        return int(
            await connection.fetchval("SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", org.id)
        )


async def as_of(org: Any, position: int, read: Any) -> Any:
    """``read`` in one ``REPEATABLE READ READ ONLY`` unit at ``position``, as an ``as_of`` request runs it."""

    async def snapshot() -> Any:
        async with unit_session() as session:
            moment = await positions.resolve(session, org.id, position)
        return await read(moment)

    return await in_unit(settings(org), snapshot, snapshot=True)


async def test_requests_read_as_of_a_position_as_they_stood_then_in_the_lists_order(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    ana = Attribution(organization.id, TrustLevel.CONSOLE, member_id=organization.member_id)
    step = "step:stp_01jfxyz0000000000000000002"

    async def send() -> list[Request]:
        text = await stored(organization, "request", "Can you check the survey's sample?")
        made = [
            request_of(organization, number, ana, Addressee(member_id=bea), text, subject_ref=step)
            for number in (1, 2, 3)
        ]
        for request in made:
            await requests.add(request)
        return made

    made = await run(organization, send)
    then = await position_now(baton, organization)

    async def answer() -> None:
        answered = await requests.get(organization.id, made[1].id)
        assert answered is not None
        answered.state, answered.answered_at, answered.version = RequestState.WITHDRAWN, T0, 2
        await requests.save(answered, based_on=1)
        await requests.add(request_of(organization, 4, ana, Addressee(member_id=bea), made[0].text, subject_ref=step))

    await run(organization, answer)
    sent_open = RequestQuery(organization.member_id, Direction.SENT, state=RequestState.OPEN)

    def numbers(found: Any) -> list[int]:
        return [request.id.int & 0xFF for request in found]

    async def read(moment: Any) -> tuple[Any, ...]:
        return (
            await requests.get(organization.id, made[1].id, moment=moment),
            await requests.get(organization.id, uuid.UUID(int=4, version=4), moment=moment),
            await requests.list(organization.id, sent_open, PageRequest(limit=2), moment=moment),
            await requests.open_about(organization.id, step, moment=moment),
        )

    second, fourth, page, about = await as_of(organization, then, read)
    assert second is not None
    assert (second.state, second.version) == (RequestState.OPEN, 1)
    assert fourth is None  # sent after the moment
    assert numbers(page.items) == [3, 2]  # newest first, as the current list
    assert numbers(about) == [1, 2, 3]  # oldest first
    rest = await as_of(
        organization,
        then,
        lambda moment: requests.list(organization.id, sent_open, PageRequest.of(2, page.next_cursor), moment=moment),
    )
    assert (numbers(rest.items), rest.next_cursor) == ([1], None)
    _, _, now, about_now = await as_of(organization, await position_now(baton, organization), read)
    assert numbers(now.items) == [4, 3]
    assert numbers(about_now) == [1, 3, 4]
