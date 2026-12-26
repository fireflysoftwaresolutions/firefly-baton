"""The coordination reads outside a scope lock, on the real schema: a scope's claims for a read-only check, the
claims to warn before their hold ends, the organizations the sweeper and the warnings job visit, and the sessions
a claim request or a pull request check names.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.adapters.persistence.claims_map import SqlTouchedPaths
from baton_server.coordination.application.ports import (
    ClaimCounts,
    ClaimFilter,
    ClaimHistory,
    SessionHolder,
    TouchedPaths,
)
from baton_server.coordination.domain.claims import ClaimState
from baton_server.execution.adapters.persistence.execution import SqlSessions
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence import positions
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.test_parked_claims_and_review_schema import (
    accepted_handoff,
    insert_parked_claim,
)
from packages.server.tests.integration.units import in_unit, slice_of

claims = ClaimRepository()
sessions = SqlSessions()
touched = SqlTouchedPaths()


@pytest.fixture
async def coordination(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, ClaimRepository, SqlSessions, SqlTouchedPaths, pool_size=3) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "coordination")


async def session_in(baton: Any, org: Any, *, branch: str | None = None, ended: bool = False) -> uuid.UUID:
    session_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id, "
            "source_id, branch, state, ended_at) VALUES ($1, $2, $3, 'claude-code', 'heartbeat', 'device_hook', "
            "now() + interval '10 minutes', $4, $5, $6, $7, $8)",
            org.id,
            session_id,
            org.agent_id,
            org.member_id,
            org.source_id,
            branch,
            "ended" if ended else "active",
            dt.datetime.now(dt.UTC) if ended else None,
        )
    return session_id


async def named_claim(
    baton: Any,
    org: Any,
    session_id: uuid.UUID,
    name: str,
    *,
    state: str = "granted",
    hold: dt.timedelta = dt.timedelta(hours=8),
    claim_id: uuid.UUID | None = None,
) -> uuid.UUID:
    claim_id = claim_id or uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO claims (org_id, id, kind, scope, scope_key, lease_class, holder_session_id, "
            "holder_member_id, mode, state, named_key, created_via, fencing_token, granted_at, hold_until, queued_at, "
            "wait_until, ended_at) VALUES ($1, $2, 'named', $3, "
            "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $3, 0), 'session', $4, $5, "
            "'exclusive', $6, $7, 'cli', nextval('baton.fencing_token_seq'), now(), now() + $8::interval, now(), "
            "now() + interval '1 hour', CASE WHEN $6 IN ('waiting', 'granted') THEN NULL ELSE now() END)",
            org.id,
            claim_id,
            f"named:{name}",
            session_id,
            org.member_id,
            state,
            f"lock:{name}",
            hold,
        )
    return claim_id


async def connector_claim(baton: Any, org: Any, session_id: uuid.UUID, name: str, *, lease: dt.timedelta) -> uuid.UUID:
    """A granted claim of a chat session through the connector, with its own lease ending after ``lease``."""
    claim_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO claims (org_id, id, kind, scope, scope_key, lease_class, enforcement, holder_session_id, "
            "holder_member_id, mode, state, named_key, created_via, fencing_token, granted_at, lease_end) "
            "VALUES ($1, $2, 'named', $3, hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $3, 0), "
            "'connector', 'advisory', $4, $5, 'exclusive', 'granted', $6, 'mcp', nextval('baton.fencing_token_seq'), "
            "now(), now() + $7::interval)",
            org.id,
            claim_id,
            f"named:{name}",
            session_id,
            org.member_id,
            f"lock:{name}",
            lease,
        )
    return claim_id


def test_the_context_binds_the_maps_and_the_team_views_ports_to_their_repositories(
    coordination: ApplicationContext,
) -> None:
    bound = {port: type(coordination.get_bean(port)) for port in (ClaimHistory, ClaimCounts, TouchedPaths)}
    assert bound == {ClaimHistory: ClaimRepository, ClaimCounts: ClaimRepository, TouchedPaths: SqlTouchedPaths}


async def test_a_scopes_claims_are_read_without_its_lock_and_only_for_that_scope(
    baton: Any, coordination: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    granted = await named_claim(baton, organization, session_id, "deploy")
    waiting = await named_claim(baton, organization, session_id, "deploy", state="waiting")
    await named_claim(baton, organization, session_id, "deploy", state="released")
    await named_claim(baton, organization, session_id, "migrate")
    found = await in_unit(settings(organization), lambda: claims.scope_claims(organization.id, "named:deploy"))
    assert sorted(claim.id for claim in found) == sorted([granted, waiting])
    async with baton.connect() as observer:  # no advisory lock was taken for the read, in this database
        held = await observer.fetchval(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
            "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
        )
    assert held == 0


async def test_the_granted_claims_of_a_scope_page_by_grant_time_then_id(
    baton: Any, coordination: Any, organization: Any
) -> None:
    """Claims granted in one transaction share their grant time, so the id orders them and a page goes on after
    the last one's time and id."""
    session_id = await session_in(baton, organization)
    made = sorted(uuid.uuid4() for _ in range(3))
    async with baton.transaction("baton_app", organization.id) as connection:
        for n, claim_id in enumerate(made):
            await connection.execute(
                "INSERT INTO claims (org_id, id, kind, scope, scope_key, lease_class, holder_session_id, "
                "holder_member_id, mode, state, named_key, created_via, fencing_token, granted_at, hold_until) "
                "VALUES ($1, $2, 'named', 'named:pages', "
                "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':named:pages', 0), 'session', $3, $4, "
                "'shared', 'granted', $5, 'cli', nextval('baton.fencing_token_seq'), now(), now() + interval '1 hour')",
                organization.id,
                claim_id,
                session_id,
                organization.member_id,
                f"lock:pages-{n}",
            )

    async def page(after: Any) -> list[Any]:
        return await claims.granted_in_scope(organization.id, "named:pages", limit=2, after=after)

    first = await in_unit(settings(organization), lambda: page(None))
    rest = await in_unit(settings(organization), lambda: page((first[-1].granted_at, first[-1].id)))
    assert [claim.id for claim in first] == made[:2]
    assert [claim.id for claim in rest] == made[2:]


async def test_claims_ending_in_a_window_are_the_granted_holds_in_it_earliest_first(
    baton: Any, coordination: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    # ids in the opposite order of the holds: the list is by hold, not by id
    later = await named_claim(
        baton, organization, session_id, "a", hold=dt.timedelta(minutes=9), claim_id=uuid.UUID(int=1, version=4)
    )
    sooner = await named_claim(
        baton, organization, session_id, "b", hold=dt.timedelta(minutes=5), claim_id=uuid.UUID(int=2, version=4)
    )
    await named_claim(baton, organization, session_id, "c", hold=dt.timedelta(minutes=20))  # past the window
    await named_claim(baton, organization, session_id, "d", hold=dt.timedelta(minutes=6), state="released")
    leased = await connector_claim(baton, organization, session_id, "e", lease=dt.timedelta(minutes=7))
    await connector_claim(baton, organization, session_id, "f", lease=dt.timedelta(minutes=30))  # past the window
    now = dt.datetime.now(dt.UTC)
    found = await in_unit(
        settings(organization),
        lambda: claims.ending_between(organization.id, now, now + dt.timedelta(minutes=10)),
    )
    assert [claim.id for claim in found] == [sooner, leased, later]  # a connector claim by its own lease


async def test_a_parked_claim_ending_in_the_window_is_warned_by_its_lease(
    baton: Any, coordination: Any, organization: Any
) -> None:
    """R35.15, AC-194: a parked claim has no session and ends at its lease, the maximum hold set at the acceptance;
    the warnings query finds it 10 minutes ahead beside a session-bound hold, earliest end first."""
    session_id = await session_in(baton, organization)
    hold = await named_claim(baton, organization, session_id, "a", hold=dt.timedelta(minutes=8))
    async with baton.transaction("baton_app", organization.id) as connection:
        handoff = await accepted_handoff(connection, organization)
        parked = await insert_parked_claim(connection, organization, handoff, lease_end="now() + interval '4 minutes'")
        await insert_parked_claim(connection, organization, handoff, lease_end="now() + interval '2 hours'")
    now = dt.datetime.now(dt.UTC)
    found = await in_unit(
        settings(organization),
        lambda: claims.ending_between(organization.id, now, now + dt.timedelta(minutes=10)),
    )
    assert [claim.id for claim in found] == [parked, hold], "the parked claim by its own lease, the later one not yet"


async def test_the_sweeper_visits_organizations_with_something_due_and_the_warnings_job_every_one(
    baton: Any, coordination: Any, organization: Any, other_organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    await named_claim(baton, organization, session_id, "deploy", hold=dt.timedelta(minutes=-1))  # its hold has passed
    resolver = TransactionSettings.resolver("sweeper")  # no organization bound yet
    due = await in_unit(resolver, claims.due_organizations)
    every = await in_unit(resolver, claims.organizations)
    assert organization.id in due
    assert other_organization.id not in due
    assert {organization.id, other_organization.id} <= set(every)
    assert every == sorted(every)


async def test_a_sessions_member_and_the_sessions_on_a_branch_leave_out_ended_ones(
    baton: Any, coordination: Any, organization: Any
) -> None:
    on_branch = await session_in(baton, organization, branch="feat/x")
    await session_in(baton, organization, branch="feat/y")
    ended = await session_in(baton, organization, branch="feat/x", ended=True)

    async def reads() -> tuple[Any, ...]:
        return (
            await sessions.holder_of(organization.id, on_branch),
            await sessions.holder_of(organization.id, ended),
            await sessions.holder_of(organization.id, uuid.uuid4()),
            await sessions.on_branch(organization.id, organization.source_id, "feat/x"),
        )

    assert await in_unit(settings(organization), reads) == (
        SessionHolder(member_id=organization.member_id, service_account_id=None, agent_id=organization.agent_id),
        None,
        None,
        ({on_branch}, {organization.member_id}),
    )


async def item_lock(
    baton: Any, org: Any, *, lease: dt.timedelta, state: str = "granted", claim_id: uuid.UUID | None = None
) -> uuid.UUID:
    """A member-bound lock of a new work item (claims.md P4), its lease ending ``lease`` from now."""
    item_id, claim_id = uuid.uuid4(), claim_id or uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO work_items (org_id, id, human_id, type, project_id, title, state) "
            "VALUES ($1, $2, $3, 'task', $4, 'Item', 'in_progress')",
            org.id,
            item_id,
            f"T-{item_id.hex[:12]}",
            org.project_id,
        )
        await connection.execute(
            "INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_member_id, mode, "
            "state, item_id, created_via, fencing_token, granted_at, lease_end, ended_at, ended_reason) "
            "VALUES ($1, $2, 'item', 'item:' || $3::uuid::text, "
            "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':item:' || $3::uuid::text, 0), $4, 'member', "
            "$5, 'exclusive', $6, $3, 'cli', nextval('baton.fencing_token_seq'), now(), now() + $7::interval, "
            "CASE WHEN $6 = 'granted' THEN NULL ELSE now() END, "
            "CASE WHEN $6 = 'granted' THEN NULL ELSE 'released' END)",
            org.id,
            claim_id,
            item_id,
            org.project_id,
            org.member_id,
            state,
            lease,
        )
    return claim_id


async def test_item_locks_ending_in_a_window_are_the_granted_member_locks_in_it_earliest_first(
    baton: Any, coordination: Any, organization: Any
) -> None:
    # ids in the opposite order of the leases: the list is by lease end, not by id
    later = await item_lock(baton, organization, lease=dt.timedelta(minutes=50), claim_id=uuid.UUID(int=1, version=4))
    sooner = await item_lock(baton, organization, lease=dt.timedelta(minutes=40), claim_id=uuid.UUID(int=2, version=4))
    await item_lock(baton, organization, lease=dt.timedelta(hours=3))  # past the window
    await item_lock(baton, organization, lease=dt.timedelta(minutes=45), state="released")
    session_id = await session_in(baton, organization)
    await named_claim(baton, organization, session_id, "deploy", hold=dt.timedelta(minutes=45))  # a session's hold
    now = dt.datetime.now(dt.UTC)
    found = await in_unit(
        settings(organization),
        lambda: claims.locks_ending_between(
            organization.id, now + dt.timedelta(minutes=30), now + dt.timedelta(hours=1)
        ),
    )
    assert [claim.id for claim in found] == [sooner, later]


async def test_ended_claims_are_deleted_oldest_first_in_batches_with_their_patterns(
    baton: Any, coordination: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    ended = [
        await named_claim(baton, organization, session_id, f"old-{n}", state=state)
        for n, state in enumerate(("released", "expired", "denied"))
    ]
    live = await named_claim(baton, organization, session_id, "live")
    waiting = await named_claim(baton, organization, session_id, "live", state="waiting")
    recent = await named_claim(baton, organization, session_id, "recent", state="released")
    async with baton.transaction("baton_app", organization.id) as connection:
        for days, claim_id in zip((40, 35, 31), ended, strict=True):  # ended 40, 35 and 31 days ago
            await connection.execute(
                "UPDATE claims SET ended_at = now() - make_interval(days => $3) WHERE org_id = $1 AND id = $2",
                organization.id,
                claim_id,
                days,
            )
        await connection.execute(
            "INSERT INTO claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, "
            "is_literal) VALUES ($1, $2, 0, $3, 'docs/**', 'docs/**', 'docs', false)",
            organization.id,
            ended[0],
            organization.source_id,
        )
    cutoff = dt.datetime.now(dt.UTC) - dt.timedelta(days=30)
    first = await in_unit(settings(organization), lambda: claims.delete_ended(organization.id, cutoff=cutoff, limit=2))
    second = await in_unit(settings(organization), lambda: claims.delete_ended(organization.id, cutoff=cutoff, limit=2))
    async with baton.connect() as connection:
        kept = await connection.fetch("SELECT id FROM baton.claims WHERE org_id = $1 ORDER BY id", organization.id)
        patterns = await connection.fetchval(
            "SELECT count(*) FROM baton.claim_patterns WHERE org_id = $1 AND claim_id = $2", organization.id, ended[0]
        )
        history = await connection.fetchval(
            "SELECT count(*) FROM baton.claims_history WHERE org_id = $1 AND id = ANY($2::uuid[])",
            organization.id,
            ended,
        )
    assert (first, second) == (2, 1)
    assert {row["id"] for row in kept} == {live, waiting, recent}
    assert patterns == 0
    assert history >= 3  # each deleted claim's last version stays readable as of the past (ADR 0036)


# -- claims as they stood, claims held per person, the claims map's journaled paths ---------------------------------
async def last_position(baton: Any, org: Any) -> int:
    async with baton.connect() as connection:
        return int(
            await connection.fetchval("SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", org.id)
        )


async def as_of(org: Any, position: int, read: Any) -> Any:
    """``read(moment)`` as of ``position``, in one REPEATABLE READ READ ONLY unit (ADR 0036)."""

    async def snapshot() -> Any:
        async with unit_session() as session:
            moment = await positions.resolve(session, org.id, position)
        return await read(moment)

    return await in_unit(settings(org), snapshot, snapshot=True)


async def end_claim(baton: Any, org: Any, claim_id: uuid.UUID) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE claims SET state = 'released', ended_at = now(), ended_reason = 'released', version = version + 1 "
            "WHERE org_id = $1 AND id = $2",
            org.id,
            claim_id,
        )


async def grant_claim(baton: Any, org: Any, claim_id: uuid.UUID) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE claims SET state = 'granted', granted_at = now(), hold_until = now() + interval '8 hours', "
            "queued_at = NULL, wait_until = NULL, version = version + 1 WHERE org_id = $1 AND id = $2",
            org.id,
            claim_id,
        )


async def test_claims_read_as_of_a_position_answer_their_state_queue_and_waiters_then(
    baton: Any, coordination: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    held = await named_claim(baton, organization, session_id, "survey-draft")
    waiting = await named_claim(baton, organization, session_id, "survey-draft", state="waiting")
    then = await last_position(baton, organization)
    await end_claim(baton, organization, held)
    await grant_claim(baton, organization, waiting)
    later = await named_claim(baton, organization, session_id, "survey-draft", state="waiting")
    live = ClaimFilter(states=(ClaimState.GRANTED, ClaimState.WAITING))

    async def read(moment: Any) -> tuple[Any, ...]:
        claim = await claims.get(organization.id, held, moment=moment)
        assert claim is not None
        queue = await claims.queue(organization.id, claim, moment=moment)
        waiters = await claims.waiting_in_scopes(organization.id, ["named:survey-draft"], moment=moment)
        listed = await claims.list(organization.id, live, PageRequest(limit=1), moment=moment)
        rest = await claims.list(organization.id, live, PageRequest.of(1, listed.next_cursor), moment=moment)
        missing = await claims.get(organization.id, later, moment=moment)
        return claim.state, claim.session_live, [c.id for c in queue], [c.id for c in waiters], listed, rest, missing

    state, session_live, queue, waiters, first, second, missing = await as_of(organization, then, read)
    assert (state, session_live) == (ClaimState.GRANTED, True)
    assert queue == waiters == [waiting]
    assert [c.id for c in first.items] + [c.id for c in second.items] == [waiting, held]  # newest first
    assert second.next_cursor is None
    assert missing is None  # it did not exist then
    now = await in_unit(settings(organization), lambda: claims.get(organization.id, held))
    assert now is not None
    assert now.state is ClaimState.RELEASED
    present = await in_unit(
        settings(organization), lambda: claims.waiting_in_scopes(organization.id, ["named:survey-draft"])
    )
    assert [c.id for c in present] == [later]


async def test_many_claims_read_as_of_a_position_in_one_read_as_get_reads_each(
    baton: Any, coordination: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    held = await named_claim(baton, organization, session_id, "field-notes")
    waiting = await named_claim(baton, organization, session_id, "field-notes", state="waiting")
    then = await last_position(baton, organization)
    await end_claim(baton, organization, held)
    later = await named_claim(baton, organization, session_id, "field-notes", state="waiting")

    async def read(moment: Any) -> tuple[Any, ...]:
        found = await claims.many(organization.id, [held, waiting, later, uuid.uuid4()], moment=moment)
        one = [await claims.get(organization.id, claim_id, moment=moment) for claim_id in (held, waiting)]
        return found, one

    found, one = await as_of(organization, then, read)
    assert set(found) == {held, waiting}  # the later one did not exist then, the unknown one never did
    assert [found[held], found[waiting]] == one
    assert found[held].state is ClaimState.GRANTED  # released afterwards
    assert await as_of(organization, then, lambda moment: claims.many(organization.id, [], moment=moment)) == {}


async def test_claims_held_per_person_count_their_granted_claims_only(
    baton: Any, coordination: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    for name in ("report", "dataset"):
        await named_claim(baton, organization, session_id, name)
    await named_claim(baton, organization, session_id, "report", state="waiting")
    await named_claim(baton, organization, session_id, "slides", state="released")
    colleague = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Bea')",
            organization.id,
            colleague,
        )
    counts = await in_unit(
        settings(organization), lambda: claims.held_by_members(organization.id, [organization.member_id, colleague])
    )
    assert counts == {organization.member_id: 2}  # Bea holds none, so she is absent
    assert await in_unit(settings(organization), lambda: claims.held_by_members(organization.id, [])) == {}


ENTRY = (
    "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, "
    "project_id, trust, member_id, payload, prev_hash, hash) VALUES ($1, $2, $3, now(), $4, 'edit.done', 'source', "
    "$5, $6, 'device_hook', $7, '{}', $8, sha256(convert_to($5, 'UTF8')))"
)


async def project_with_chain(baton: Any, org: Any, project_id: uuid.UUID | None = None) -> tuple[uuid.UUID, uuid.UUID]:
    """A project (the organization's own, or a new one on the same source) and its journal chain."""
    chain = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        if project_id is None:
            project_id = uuid.uuid4()
            await connection.execute(
                "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Field notes', $4)",
                org.id,
                project_id,
                f"{org.slug}/notes-{project_id.hex[:6]}",
                org.team_id,
            )
        await connection.execute(
            "INSERT INTO journal_chains (org_id, id, kind, project_id) VALUES ($1, $2, 'project', $3)",
            org.id,
            chain,
            project_id,
        )
    return project_id, chain


async def touch(
    baton: Any, org: Any, chain: uuid.UUID, project_id: uuid.UUID, member_id: uuid.UUID, *paths: tuple[str, str]
) -> None:
    """One command: an entry of ``project_id`` naming ``paths`` (path, role) in the organization's source."""
    async with baton.transaction("baton_app", org.id) as connection:
        head = await connection.fetchrow("SELECT seq, hash FROM baton.baton_journal_lock_head($1)", chain)
        seq = int(head["seq"]) + 1
        await connection.execute(
            ENTRY, org.id, chain, seq, uuid.uuid4(), f"{chain}:{seq}", project_id, member_id, head["hash"]
        )
        for path, role in paths:
            await connection.execute(
                "INSERT INTO baton.journal_paths (org_id, recorded_at, chain_id, seq, source_id, path, path_key, role) "
                "VALUES ($1, now(), $2, $3, $4, $5, lower($5), $6)",
                org.id,
                chain,
                seq,
                org.source_id,
                path,
                role,
            )


async def test_the_maps_journaled_paths_group_below_the_root_and_never_name_another_projects(
    baton: Any, coordination: Any, organization: Any
) -> None:
    project, chain = await project_with_chain(baton, organization, organization.project_id)
    other, other_chain = await project_with_chain(baton, organization)  # another project on the same source
    ana = organization.member_id
    start = dt.datetime.now(dt.UTC) - dt.timedelta(days=30)
    await touch(baton, organization, chain, project, ana, ("Docs/Guide.md", "edited"), ("src/api/users.py", "edited"))
    await touch(baton, organization, chain, project, ana, ("src/api/v2/routes.py", "committed"))
    await touch(baton, organization, chain, project, ana, ("src-old/notes.md", "moved_to"), ("src/lib/x.py", "claimed"))
    await touch(baton, organization, other_chain, other, ana, ("src/secret/plan.md", "edited"), ("hr/x.md", "edited"))

    async def read(under: str, levels: int, **window: Any) -> list[Any]:
        return await in_unit(
            settings(organization),
            lambda: touched.touched(
                organization.id,
                project,
                organization.source_id,
                under_key=under,
                levels=levels,
                since=window.get("since", start),
                until=window.get("until"),
                recent_since=window.get("recent_since", start),
                limit=window.get("limit", 5000),
                after_key=window.get("after_key"),
            ),
            read_only=True,
        )

    root = await read("", 2)
    assert [(row.key, row.path, row.deeper) for row in root] == [
        ("docs/guide.md", "Docs/Guide.md", False),
        ("src/api", "src/api", True),
        ("src-old/notes.md", "src-old/notes.md", False),
    ]  # path order: src's groups before src-old; the claimed path and the other project's paths are left out
    assert all(row.recent_by is not None and row.recent_by.member_id == ana for row in root)
    api = next(row for row in root if row.key == "src/api")
    under_src = await read("src", 1)
    assert [(row.key, row.deeper) for row in under_src] == [("src/api", True)]  # not src-old, not src/secret
    below_api = await read("src/api", 1)
    assert [(row.key, row.deeper) for row in below_api] == [("src/api/users.py", False), ("src/api/v2", True)]
    assert max(row.last_at for row in below_api) == api.last_at  # a group's last touch is its latest one
    assert [row.key for row in await read("", 2, limit=1)] == ["docs/guide.md"]
    assert [row.key for row in await read("", 2, limit=1, after_key="docs/guide.md")] == ["src/api"]
    assert [row.key for row in await read("", 2, after_key="src/api")] == ["src-old/notes.md"]
    nobody_recent = await read("", 2, recent_since=dt.datetime.now(dt.UTC) + dt.timedelta(minutes=1))
    assert all(row.recent_at is None and row.recent_by is None for row in nobody_recent)
    assert await read("", 2, since=dt.datetime.now(dt.UTC) + dt.timedelta(minutes=1)) == []
    assert await read("", 2, until=start) == []


async def test_the_maps_journaled_paths_page_past_5000_folders_in_path_order(
    baton: Any, coordination: Any, organization: Any
) -> None:
    project, chain = await project_with_chain(baton, organization, organization.project_id)
    await touch(baton, organization, chain, project, organization.member_id, ("archive/a.md", "edited"))
    async with baton.transaction("baton_app", organization.id) as connection:  # one entry naming 5,100 folders
        head = await connection.fetchrow("SELECT seq, hash FROM baton.baton_journal_lock_head($1)", chain)
        seq = int(head["seq"]) + 1
        await connection.execute(
            ENTRY,
            organization.id,
            chain,
            seq,
            uuid.uuid4(),
            f"{chain}:{seq}",
            project,
            organization.member_id,
            head["hash"],
        )
        await connection.execute(
            "INSERT INTO baton.journal_paths (org_id, recorded_at, chain_id, seq, source_id, path, path_key, role) "
            "SELECT $1, now(), $2, $3, $4, p, p, 'edited' "
            "FROM (SELECT 'interviews/' || lpad(g::text, 5, '0') || '/notes.md' AS p "
            "FROM generate_series(1, 5100) g) x",
            organization.id,
            chain,
            seq,
            organization.source_id,
        )
    start = dt.datetime.now(dt.UTC) - dt.timedelta(days=30)

    async def page(after: str | None) -> list[Any]:
        return await in_unit(
            settings(organization),
            lambda: touched.touched(
                organization.id,
                project,
                organization.source_id,
                under_key="",
                levels=2,
                since=start,
                until=None,
                recent_since=start,
                limit=5000,
                after_key=after,
            ),
            read_only=True,
        )

    first = await page(None)
    second = await page(first[-1].key)
    keys = [row.key for row in first + second]
    assert (len(first), len(second)) == (5000, 101)
    assert keys[0] == "archive/a.md"
    assert keys[1:] == [f"interviews/{number:05d}" for number in range(1, 5101)]


async def test_many_claims_are_read_in_one_query_with_what_get_reads_in_any_state(
    baton: Any, coordination: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    granted = await named_claim(baton, organization, session_id, "chapter-2")
    released = await named_claim(baton, organization, session_id, "chapter-3", state="released")
    found = await in_unit(
        settings(organization), lambda: claims.many(organization.id, [granted, released, uuid.uuid4(), granted])
    )
    one = await in_unit(settings(organization), lambda: claims.get(organization.id, granted))
    assert set(found) == {granted, released}
    assert found[granted] == one
    assert found[released].state is ClaimState.RELEASED
    assert await in_unit(settings(organization), lambda: claims.many(organization.id, [])) == {}
