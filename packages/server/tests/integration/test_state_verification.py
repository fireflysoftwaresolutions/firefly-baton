"""State verification on PostgreSQL 17 (R50.8, ADR 0035 decision 8): the real services write claims, a handoff, a run
and its step with their journal entries; ``verifyState``'s handler then folds the entries' ``after`` objects, reads
the state as of the position through ``AsOfReader`` and compares them.

A clean database agrees and records ``journal.state_verified``; a state row an operator changed behind the
journal's back is reported with its family, subject, field, both values and the position of the subject's latest
entry; a past position is checked against the history tables, so it agrees there while the head disagrees, and a
history row changed by hand is found at that past position only."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.ids import decode, encode
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.api import HeldToken
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.work import RunMode, Step
from baton_server.handoffs.application.ports import SessionFacts
from baton_server.handoffs.application.services import HandoffSpec, ReceiverSpec
from baton_server.handoffs.domain.handoffs import ReceiverKind
from baton_server.journal.adapters.persistence import JournalRepository, SqlPositions, SqlStateFold, SqlVerifiedState
from baton_server.journal.application.api import Journal
from baton_server.journal.application.commands import VerifyState
from baton_server.journal.application.handlers import VerifyStateHandler
from baton_server.journal.application.ports import Readers
from baton_server.journal.application.state_verification import StateVerifier
from baton_server.journal.domain.state import Family
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration import test_execution_services as execution
from packages.server.tests.integration import test_handoff_flow as handoffs
from packages.server.tests.integration import test_work_repositories as work
from packages.server.tests.integration.conftest import FIXTURE_CHAIN
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = tuple(
    dict.fromkeys(
        (
            *handoffs.REPOSITORIES,
            *execution.REPOSITORIES,
            *work.REPOSITORIES,
            SqlStateFold,
            SqlVerifiedState,
            SqlPositions,
        )
    )
)


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=6) as started:
        yield started


def auditor(org: Any, role: OrgRole = OrgRole.AUDITOR) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.JOURNAL_READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        org_role=role,
    )


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "state-verification")


class Projects(Readers):
    """Portfolio's answer to an auditor: every project of the organization, here the fixture's one."""

    def __init__(self, *projects: uuid.UUID) -> None:
        self.projects = frozenset(projects)

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        return self.projects

    async def item_id(self, org_id: uuid.UUID, human_id: str) -> uuid.UUID | None:
        return None

    async def case_sensitive(self, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        return False


def verifier(org: Any, readers: Readers | None = None) -> StateVerifier:
    journal = Journal(JournalRepository(), PostgresDatabaseClock())
    return StateVerifier(
        SqlStateFold(), SqlVerifiedState(), SqlPositions(), journal, readers=readers or Projects(org.project_id)
    )


async def verify(
    org: Any,
    *,
    up_to: int | None = None,
    principal: Principal | None = None,
    readers: Readers | None = None,
    **filters: Any,
) -> Any:
    command = VerifyState(principal or auditor(org), up_to_position=up_to, **filters)
    handler = VerifyStateHandler(verifier(org, readers))
    return await in_unit(settings(org), lambda: handler.do_handle(command), journal=False)


async def head(baton: Any, org: Any) -> int:
    async with baton.connect() as connection:
        return int(
            await connection.fetchval("SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", org.id)
        )


async def latest_position(baton: Any, org: Any, subject_type: str, subject: uuid.UUID) -> int:
    async with baton.connect() as connection:
        return int(
            await connection.fetchval(
                "SELECT max(t.position) FROM baton.journal_entries e JOIN baton.journal_transactions t "
                "ON t.org_id = e.org_id AND t.txn_id = e.txn_id "
                "WHERE e.org_id = $1 AND e.subject_type = $2 AND e.subject_id = $3 AND e.payload ? 'after'",
                org.id,
                subject_type,
                str(subject),
            )
        )


async def by_hand(baton: Any, sql: str, *args: Any) -> None:
    """An operator's change behind the journal's back: no trigger, so no history row, no entry, no position."""
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        changed = await connection.execute(sql, *args)
        assert changed.endswith(" 1"), changed


async def planted_entry(
    baton: Any, org: Any, subject_type: str, subject: uuid.UUID, kind: str, payload: dict[str, Any], **at: Any
) -> None:
    """An entry about the subject written by hand on the organization's chain, in a unit of its own that commits its
    position as a command's does; ``project_id`` names its project (an entry's project is recorded apart from its
    chain), the organization's project by default."""
    project_id = at.get("project_id", org.project_id)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(FIXTURE_CHAIN, org.id, uuid.uuid4())
        chain_id = await connection.fetchval(
            "SELECT id FROM baton.journal_chains WHERE org_id = $1 AND kind = 'organization'", org.id
        )
        head = await connection.fetchrow("SELECT seq, hash FROM baton.baton_journal_lock_head($1)", chain_id)
        assert head is not None, "the organization's chain has a head"
        seq = int(head["seq"]) + 1
        await connection.execute(
            "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, "
            "subject_id, project_id, trust, payload, prev_hash, hash) VALUES ($1, $2, $3, now(), $4, $5, $6, $7, $8, "
            "'system', $9::jsonb, $10, $11)",
            org.id,
            chain_id,
            seq,
            uuid.uuid4(),
            kind,
            subject_type,
            str(subject),
            project_id,
            json.dumps(payload, default=str),
            head["hash"],
            hashlib.sha256(f"planted:{org.id}:{seq}".encode()).digest(),
        )


async def worked(baton: Any, org: Any) -> dict[str, Any]:
    """Ana claims a part of the work, hands it to Ben, who accepts and adopts it; she runs a one-step run whose
    step starts, blocks the run, unblocks it and closes. Answers the ids and the position right after her claim was
    granted."""
    ben = await handoffs.second_member(baton, org)
    flow = handoffs.flow_for(org, ben)
    start = SessionStartRequest(host_kind="claude-code", host_session_id="ana-1", remote=f"github.com/{org.slug}/repo")
    started = await flow.unit(
        org.member_id, lambda: flow.sessions.start(handoffs.caller(org, org.member_id, org.device_id), start)
    )
    ana = handoffs.caller(org, org.member_id, org.device_id, started.session.id)
    flow.executions.sessions[started.session.id] = SessionFacts(started.session.id, org.member_id, org.project_id)
    spec = ClaimSpec(kind=ResourceKind.PATH, source_id=org.source_id, patterns=("reports/q4/**",), reason="Q4 study")
    held = (await flow.unit(org.member_id, lambda: flow.claims.request(ana, spec))).claim
    granted_at = await head(baton, org)
    proposal = HandoffSpec(
        receiver=ReceiverSpec(ReceiverKind.MEMBER, member_id=ben.member_id),
        context={"next_steps": "finish the market sizing table"},
        claims=(HeldToken(held.id, held.fencing_token or 0),),
    )
    proposed = await flow.unit(org.member_id, lambda: flow.handoffs.propose(ana, proposal))
    await flow.unit(
        ben.member_id, lambda: flow.handoffs.accept(handoffs.caller(org, ben.member_id, None), proposed.id, None)
    )
    bens = SessionStartRequest(host_kind="claude-code", host_session_id="ben-1", remote=f"github.com/{org.slug}/repo")
    await flow.unit(
        ben.member_id, lambda: flow.sessions.start(handoffs.caller(org, ben.member_id, ben.device_id), bens)
    )

    services = execution.services_for(org)
    session_id = await execution.started(services)
    principal = execution.device_principal(org, session_id)

    async def run() -> Any:
        return await services.runs.start_run(
            principal,
            goal="size the heat pump market",
            mode=RunMode.AUTO,
            kind_of_work="research",
            estimate_minutes=30,
            project_id=None,
            session_id=None,
            steps=[Step(uuid.uuid4(), 0, "desk research", estimate_minutes=20)],
        )

    started_run = await services.unit(run)
    step_id = started_run.steps[0].id
    # each moves the step; the block and the unblock move the run too, and the close, the last, only the step
    for event in ("start", "block", "unblock", "close"):

        async def transition(event: str = event) -> Any:
            glyph, text = ("✓", "four market reports read") if event == "close" else (None, None)
            return await services.runs.transition_step(
                principal, started_run.id, step_id, event, glyph=glyph, text=text
            )

        await services.unit(transition)
    return {"claim": held.id, "handoff": proposed.id, "run": started_run.id, "granted_at": granted_at}


async def test_a_clean_database_agrees_and_the_outcome_is_journaled(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    await worked(baton, organization)

    answer = await verify(organization)

    assert answer["agree"] is True, answer
    assert answer["difference"] is None
    assert answer["position"] == await head(baton, organization) - 1  # verified up to the head before its own entry
    checked = answer["checked"]
    assert checked["claims"] >= 3  # Ana's claim, Ben's parked one, and his adopted one
    assert (checked["handoffs"], checked["runs"]) == (1, 2)  # one handoff; one run and its step
    assert checked["work_items"] == 0
    async with baton.connect() as connection:
        entry = await connection.fetchrow(
            "SELECT type, subject_type, payload FROM baton.journal_entries WHERE org_id = $1 AND id = $2",
            organization.id,
            decode(answer["entry"], "jre"),
        )
    assert (entry["type"], entry["subject_type"]) == ("journal.state_verified", "org")
    assert '"agree": true' in entry["payload"]
    assert '"difference": null' in entry["payload"]


async def test_a_state_row_changed_by_hand_is_reported_with_its_field_values_and_position(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    ids = await worked(baton, organization)
    await by_hand(
        baton,
        "UPDATE baton.claims SET ended_reason = 'broken' WHERE org_id = $1 AND id = $2",
        organization.id,
        ids["claim"],
    )

    answer = await verify(organization)

    assert answer["agree"] is False
    assert answer["difference"] == {
        "family": "claims",
        "subject": encode("clm", ids["claim"]),
        "field": "ended_reason",
        "journal_value": "transferred",
        "state_value": "broken",
        "missing_in": None,
        "journal_position": await latest_position(baton, organization, "claim", ids["claim"]),
    }


async def test_the_walk_stops_at_the_family_of_the_first_difference(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    ids = await worked(baton, organization)
    await by_hand(
        baton,
        "UPDATE baton.handoffs SET version = version + 5 WHERE org_id = $1 AND id = $2",
        organization.id,
        ids["handoff"],
    )

    answer = await verify(organization, families=("handoffs", "runs"))

    assert (answer["difference"]["family"], answer["difference"]["field"]) == ("handoffs", "version")
    assert set(answer["checked"]) == {"handoffs"}  # the walk stops at the first difference


async def test_a_past_position_is_checked_against_the_history_tables(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    ids = await worked(baton, organization)
    then = ids["granted_at"]
    await by_hand(
        baton, "UPDATE baton.claims SET mode = 'shared' WHERE org_id = $1 AND id = $2", organization.id, ids["claim"]
    )

    past = await verify(organization, up_to=then, families=("claims",))
    now = await verify(organization, families=("claims",))

    assert (past["agree"], past["position"]) == (True, then)  # the claim as granted, read from claims_history
    assert (now["difference"]["field"], now["difference"]["state_value"]) == ("mode", "shared")

    await by_hand(
        baton,
        "UPDATE baton.claims_history SET fencing_token = fencing_token + 100 WHERE org_id = $1 AND id = $2 "
        "AND version = (SELECT min(version) FROM baton.claims_history WHERE org_id = $1 AND id = $2)",
        organization.id,
        ids["claim"],
    )
    changed = await verify(organization, up_to=then, families=("claims",))

    assert changed["agree"] is False
    assert (changed["difference"]["subject"], changed["difference"]["field"]) == (
        encode("clm", ids["claim"]),
        "fencing_token",
    )
    assert changed["difference"]["journal_position"] <= then


async def test_only_admins_and_auditors_verify_and_one_at_a_time(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    with pytest.raises(Forbidden):
        await verify(organization, principal=auditor(organization, OrgRole.MEMBER))

    async with baton.connect("baton_app") as connection, connection.transaction():
        key = f"baton:state-verification:{organization.id}"
        assert await connection.fetchval("SELECT pg_try_advisory_xact_lock(hashtextextended($1, 0))", key)
        with pytest.raises(Conflict) as running:
            await verify(organization)
    assert running.value.slug is ProblemType.VERIFICATION_RUNNING


async def test_a_family_filter_and_a_project_filter_verify_only_what_they_name(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    await worked(baton, organization)

    runs = await verify(organization, families=("runs",))
    project = await verify(organization, families=("claims", "handoffs"), project_id=organization.project_id)

    assert (runs["agree"], set(runs["checked"])) == (True, {"runs"})
    assert project["agree"] is True
    assert project["checked"]["claims"] >= 3
    assert project["checked"]["handoffs"] == 1
    assert [Family(name) for name in runs["checked"]] == [Family.RUNS]


async def test_an_unknown_project_answers_not_found_and_records_nothing(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    await worked(baton, organization)
    before = await head(baton, organization)

    with pytest.raises(NotFound):
        await verify(organization, families=("claims",), project_id=uuid.uuid4())

    assert await head(baton, organization) == before  # no journal.state_verified entry


async def test_a_rerank_written_before_d498_whose_after_names_an_item_is_a_difference(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """Since D498 every item entry's ``after`` is the item's verified state, ``item.reranked``'s too; an entry written
    before it named there the item the card follows. Such an ``after`` is no state: the journal holds none for the
    item at that position, so it counts as a difference, never as a skipped entry."""
    first, second = work.item_of(organization, 1), work.item_of(organization, 2)
    await work.add_items(organization, first, second)
    for item in (first, second):
        await planted_entry(
            baton, organization, "item", item.id, "item.created", {"after": item.verified(lock_claim=None)}
        )
    await planted_entry(
        baton, organization, "item", second.id, "item.reranked", {"after": str(first.id), "before": None}
    )

    answer = await verify(organization, families=("work_items",))

    assert answer["agree"] is False, answer
    difference = answer["difference"]
    assert (difference["subject"], difference["field"], difference["missing_in"]) == (
        encode("itm", second.id),
        None,
        "journal",
    ), difference
    assert difference["journal_value"] == str(first.id)


async def second_project(baton: Any, org: Any) -> uuid.UUID:
    """Another project of the organization, in its team."""
    project = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Survey', $4)",
            org.id,
            project,
            f"{org.slug}/survey",
            org.team_id,
        )
    return project


async def test_an_item_moved_to_another_project_is_verified_in_its_latest_project_only(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """Its entries are in both projects; the latest decides (``SqlStateFold.folded``), so a walk narrowed to the
    first project leaves it out as the state of that project does, and the walk of the second compares it."""
    survey = await second_project(baton, organization)
    item = work.item_of(organization, 1)
    await work.add_items(organization, item)
    await planted_entry(baton, organization, "item", item.id, "item.created", {"after": item.verified(lock_claim=None)})
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.work_items SET project_id = $3 WHERE org_id = $1 AND id = $2",
            organization.id,
            item.id,
            survey,
        )
    await planted_entry(
        baton, organization, "item", item.id, "item.moved", {"after": item.verified(lock_claim=None)}, project_id=survey
    )
    readers = Projects(organization.project_id, survey)

    first = await verify(organization, families=("work_items",), project_id=organization.project_id, readers=readers)
    latest = await verify(organization, families=("work_items",), project_id=survey, readers=readers)

    assert (first["agree"], first["checked"]["work_items"]) == (True, 0), first
    assert (latest["agree"], latest["checked"]["work_items"]) == (True, 1), latest


class WriteDuringWalk(SqlStateFold):
    """The fold, whose first page first waits for a write committed in a unit of its own, outside the walk's: the
    walk has taken its snapshot and resolved its position by then."""

    def __init__(self, write: Callable[[], Coroutine[Any, Any, int]]) -> None:
        super().__init__()
        self.write: Callable[[], Coroutine[Any, Any, int]] | None = write
        self.committed_at: int | None = None

    async def folded(self, *args: Any, **kwargs: Any) -> Any:
        if self.write is not None:
            write, self.write = self.write, None
            alone = asyncio.get_running_loop().create_task(write(), context=contextvars.Context())  # no open unit
            self.committed_at = await asyncio.wait_for(alone, timeout=10)  # a walk never holds a writer back
        return await super().folded(*args, **kwargs)


async def test_a_write_committed_during_a_walk_is_not_seen_by_it_and_the_next_walk_agrees_with_it(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    ben = await handoffs.second_member(baton, organization)
    flow = handoffs.flow_for(organization, ben)
    start = SessionStartRequest(
        host_kind="claude-code", host_session_id="ana-1", remote=f"github.com/{organization.slug}/repo"
    )
    started = await flow.unit(
        organization.member_id,
        lambda: flow.sessions.start(
            handoffs.caller(organization, organization.member_id, organization.device_id), start
        ),
    )
    ana = handoffs.caller(organization, organization.member_id, organization.device_id, started.session.id)
    flow.executions.sessions[started.session.id] = SessionFacts(
        started.session.id, organization.member_id, organization.project_id
    )

    async def claim(pattern: str) -> Any:
        spec = ClaimSpec(
            kind=ResourceKind.PATH, source_id=organization.source_id, patterns=(pattern,), reason="Q4 study"
        )
        return await flow.unit(organization.member_id, lambda: flow.claims.request(ana, spec))

    await claim("reports/q4/**")
    before = await head(baton, organization)

    async def second_claim() -> int:
        await claim("reports/q1/**")
        return await head(baton, organization)

    fold = WriteDuringWalk(second_claim)
    journal = Journal(JournalRepository(), PostgresDatabaseClock())
    walking = StateVerifier(
        fold, SqlVerifiedState(), SqlPositions(), journal, readers=Projects(organization.project_id)
    )
    command = VerifyState(auditor(organization), families=("claims",))
    during = await in_unit(
        settings(organization), lambda: VerifyStateHandler(walking).do_handle(command), journal=False
    )
    after = await verify(organization, families=("claims",))

    assert fold.committed_at is not None
    assert fold.committed_at > before  # the write committed while the walk ran
    assert (during["agree"], during["position"], during["checked"]["claims"]) == (True, before, 1)
    assert (after["agree"], after["checked"]["claims"]) == (True, 2)
    assert after["position"] >= fold.committed_at
