"""Revision 0063 on a database at 0062 whose agents were found by their label: one agent per device (R46.9, D559).

1. An agent whose sessions ran on two devices becomes one agent per device: it keeps the device of its first session,
   a new agent with its label, capacity, surfaces and capabilities takes the other, and the sessions there follow it
   with what was recorded in them; what names no session (an assignment, a role) stays with the agent that keeps
   the id.
2. Two labels on one device give one agent: the newer merges into the oldest with everything that named it, its
   duplicate role and open take request included; so do agents on no device of the same person and host kind.
3. Rows keep their versions and no journal entry is written; the revision leaves no plan or procedure behind.
4. The label key and ``agents_device_uq`` are gone, the full key ``NULLS NOT DISTINCT`` is valid, and a later
   ``alembic upgrade`` builds no retired index again; a second device's agent no longer collides, a second agent on
   the same device (or on none) does, and the server's insert finds its conflict target.
5. Finding the agent of a person, host kind and device reads one entry of the full key; of no device, the
   organization's agents of that host kind on none (``coalesce`` stays a filter under row-level security).
6. A split that stopped part way resumes to a clean final check: the run that resumes gives a session the previous
   server began meanwhile on a device the plan never saw its agent there, and merges an agent the plan never saw into
   the keeper the plan named.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization, migrate
from packages.server.tests.integration.test_board_query_plans import walk

BEFORE = "0062"
STARTED = dt.datetime(2026, 9, 1, 9, 0, tzinfo=dt.UTC)

FULL_KEY = (
    "CREATE UNIQUE INDEX agents_owner_device_uq ON baton.agents USING btree "
    "(org_id, COALESCE(member_id, service_account_id), host_kind, device_id) NULLS NOT DISTINCT"
)

SESSION = (
    "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, "
    "liveness, trust, lease_end, started_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'heartbeat', 'device_hook', "
    "now() + interval '1 hour', $9)"
)

SERVER_INSERT = (
    "INSERT INTO baton.agents (org_id, id, member_id, service_account_id, host_kind, label, device_id, created_at, "
    "version, capacity, surfaces) VALUES ($1, $2, $3, NULL, $4, $5, $6, now(), 1, 3, '{}'::text[]) "
    "ON CONFLICT (org_id, coalesce(member_id, service_account_id), host_kind, device_id) WHERE device_id IS NOT NULL "
    "DO NOTHING RETURNING id"
)
"""The conflict target a server that finds agents by device names: ``agents_device_uq`` before the split, the full
key after it."""


@dataclasses.dataclass(frozen=True)
class Seeded:
    database: BatonDatabase
    org: Organization
    desktop: uuid.UUID
    research: uuid.UUID
    codex: uuid.UUID
    old_codex: uuid.UUID
    console: uuid.UUID
    sessions: dict[str, uuid.UUID]
    rows: dict[str, uuid.UUID]
    before: dict[str, Any]


async def text_in(connection: Any, org: Organization, body: str) -> uuid.UUID:
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'note', $3, $4, $5, $6)",
        org.id,
        text_id,
        org.member_id,
        body,
        b"s" * 16,
        hashlib.sha256(body.encode()).digest(),
    )
    return text_id


async def counts(database: BatonDatabase, org: Organization) -> dict[str, Any]:
    async with database.transaction("baton_readonly", org.id, journaled=False) as connection:
        return {
            "journal": await connection.fetchval(
                "SELECT count(*) FROM baton.journal_entries WHERE org_id = $1", org.id
            ),
            "sessions_history": await connection.fetchval(
                "SELECT count(*) FROM baton.sessions_history WHERE org_id = $1", org.id
            ),
            "results_history": await connection.fetchval(
                "SELECT count(*) FROM baton.results_history WHERE org_id = $1", org.id
            ),
            "versions": dict(
                await connection.fetch(
                    "SELECT id, sys_from_txn FROM baton.agents WHERE org_id = $1 "
                    "UNION ALL SELECT id, sys_from_txn FROM baton.sessions WHERE org_id = $1",
                    org.id,
                )
            ),
        }


async def write_before(database: BatonDatabase) -> Seeded:
    """What a database at 0062 holds after the server found agents by label: Ana's Claude Code agent worked on her
    laptop and her desktop; her "research" Claude Code agent worked on her laptop too; two Codex agents never ran; her
    console sessions ran under her direct agent."""
    org = await create_organization(database)
    desktop, research, codex, old_codex, console = (uuid.uuid4() for _ in range(5))
    sessions = {name: uuid.uuid4() for name in ("first", "desktop", "later", "research", "console")}
    rows = {name: uuid.uuid4() for name in ("item", "research_item", "codex_item", "desktop_result", "research_result")}
    rows.update({name: uuid.uuid4() for name in ("token", "interval", "take", "research_take")})
    agent = org.agent_id
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'ana-desktop', 'windows')",
            org.id,
            desktop,
            org.member_id,
        )
        # Ana's agents as the label found them: none names a device
        await connection.execute(
            "UPDATE baton.agents SET device_id = NULL, capacity = 2, surfaces = '{claude_code}', version = version + 1 "
            "WHERE org_id = $1 AND id = $2",
            org.id,
            agent,
        )
        for agent_id, host_kind, label, minutes in (
            (research, "claude-code", "research", 1),
            (codex, "codex", "", 2),
            (old_codex, "codex", "old", 3),
            (console, "direct", "", 4),
        ):
            await connection.execute(
                "INSERT INTO baton.agents (org_id, id, member_id, host_kind, label, created_at) "
                "VALUES ($1, $2, $3, $4, $5, now() + make_interval(mins => $6))",
                org.id,
                agent_id,
                org.member_id,
                host_kind,
                label,
                minutes,
            )
        for agent_id, capability in ((agent, "drafting"), (research, "research"), (research, "drafting")):
            await connection.execute(
                "INSERT INTO baton.agent_capabilities (org_id, agent_id, capability) VALUES ($1, $2, $3)",
                org.id,
                agent_id,
                capability,
            )
        for name, agent_id, device_id, host_kind, hours in (
            ("first", agent, org.device_id, "claude-code", 0),
            ("desktop", agent, desktop, "claude-code", 1),
            ("later", agent, org.device_id, "claude-code", 2),
            ("research", research, org.device_id, "claude-code", 3),
            ("console", console, None, "direct", 4),
        ):
            await connection.execute(
                SESSION,
                org.id,
                sessions[name],
                org.member_id,
                agent_id,
                device_id,
                org.project_id,
                org.source_id,
                host_kind,
                STARTED + dt.timedelta(hours=hours),
            )
        # what was recorded in a session names its agent beside it
        for result, session, agent_id in (
            (rows["desktop_result"], sessions["desktop"], agent),
            (rows["research_result"], sessions["research"], research),
        ):
            await connection.execute(
                "INSERT INTO baton.results (org_id, id, kind, natural_key, source, project_id, session_id, agent_id, "
                "details) VALUES ($1, $2, 'report', $2::uuid::text, 'reported', $3, $4, $5, '{}'::jsonb)",
                org.id,
                result,
                org.project_id,
                session,
                agent_id,
            )
        await connection.execute(
            "INSERT INTO baton.tokens (org_id, id, kind, token_hash, subject_member_id, actor_agent_id, device_id, "
            "session_id, scopes, family_id, expires_at) VALUES ($1, $2, 'session', sha256(uuid_send($2::uuid)), "
            "$3, $4, $5, $6, ARRAY['read'], $2, now() + interval '1 hour')",
            org.id,
            rows["token"],
            org.member_id,
            agent,
            desktop,
            sessions["desktop"],
        )
        await connection.execute(
            "INSERT INTO baton.active_intervals (org_id, id, session_id, agent_id, period, last_event_at) "
            "VALUES ($1, $2, $3, $4, tstzrange(now() - interval '1 minute', now()), now())",
            org.id,
            rows["interval"],
            sessions["desktop"],
            agent,
        )
        # what names no session: assignments and roles
        for number, (item, agent_id) in enumerate(
            ((rows["item"], agent), (rows["research_item"], research), (rows["codex_item"], old_codex)), start=1
        ):
            await connection.execute(
                "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, "
                "assignee_agent_id) VALUES ($1, $2, $3, 'task', $4, $5, 'ready', $6)",
                org.id,
                item,
                f"T-{number:012d}",
                org.project_id,
                f"Check the sources, part {number}",
                agent_id,
            )
        for item, agent_id, role in (
            (rows["item"], agent, "consulted"),
            (rows["item"], research, "consulted"),  # the same role on the same item: one after the merge
            (rows["research_item"], research, "informed"),
        ):
            await connection.execute(
                "INSERT INTO baton.work_item_roles (org_id, item_id, role, agent_id) VALUES ($1, $2, $3, $4)",
                org.id,
                item,
                role,
                agent_id,
            )
        text = await text_in(connection, org, "May I take it?")
        for request, agent_id, session, hours in (
            (rows["take"], agent, sessions["first"], 0),
            (rows["research_take"], research, sessions["research"], 3),
        ):
            await connection.execute(
                "INSERT INTO baton.requests (org_id, id, kind, project_id, subject_ref, from_member_id, from_agent_id, "
                "from_session_id, to_member_id, text_id, due_at, take_for, decider_basis, from_trust, created_at) "
                "VALUES ($1, $2, 'take', $3, 'item:T-000000000002', $4, $5, $6, $4, $7, now() + interval '2 days', "
                "'agent', 'accountable', 'device_hook', $8)",
                org.id,
                request,
                org.project_id,
                org.member_id,
                agent_id,
                session,
                text,
                STARTED + dt.timedelta(hours=hours),
            )
    return Seeded(
        database, org, desktop, research, codex, old_codex, console, sessions, rows, await counts(database, org)
    )


@pytest.fixture(scope="module")
def seeded(database_factory: Callable[..., BatonDatabase]) -> Seeded:
    database = database_factory("baton_revision_0063", BEFORE)
    seeded = database.run(write_before(database))
    migrate(database, "0063", arguments=("backfill_batch=1",))  # a session per transaction: the split crosses batches
    return seeded


async def agents_of(seeded: Seeded) -> dict[tuple[str, uuid.UUID | None], Any]:
    async with seeded.database.transaction("baton_readonly", seeded.org.id, journaled=False) as connection:
        found = await connection.fetch(
            "SELECT id, host_kind, label, device_id, capacity, surfaces, created_at, sys_from_txn, "
            "ARRAY(SELECT c.capability FROM baton.agent_capabilities c WHERE c.org_id = a.org_id AND c.agent_id = a.id "
            "      ORDER BY c.capability) AS capabilities "
            "FROM baton.agents a WHERE org_id = $1 AND member_id = $2",
            seeded.org.id,
            seeded.org.member_id,
        )
    agents = {(row["host_kind"], row["device_id"]): row for row in found}
    assert len(agents) == len(found), "two agents of one host kind on one device"
    return agents


async def column(seeded: Seeded, sql: str, *arguments: Any) -> Any:
    async with seeded.database.transaction("baton_readonly", seeded.org.id, journaled=False) as connection:
        return await connection.fetchval(sql, seeded.org.id, *arguments)


# -- one agent per device ---------------------------------------------------------------------------------------------
async def test_an_agent_seen_on_two_devices_keeps_its_first_device_and_a_new_agent_takes_the_other(
    seeded: Seeded,
) -> None:
    agents = await agents_of(seeded)
    kept, split = agents[("claude-code", seeded.org.device_id)], agents[("claude-code", seeded.desktop)]

    assert kept["id"] == seeded.org.agent_id
    assert split["id"] not in (seeded.org.agent_id, seeded.research)
    assert (split["label"], split["capacity"], split["surfaces"], split["capabilities"]) == (
        "",
        2,
        ["claude_code"],
        ["drafting"],
    )
    # the new agent holds what the agent's version held: its creation and its version, no new one
    assert (split["created_at"], split["sys_from_txn"]) == (kept["created_at"], kept["sys_from_txn"])


async def test_sessions_and_what_was_recorded_in_them_follow_the_agent_of_their_device(seeded: Seeded) -> None:
    agents = await agents_of(seeded)
    laptop, desktop = agents[("claude-code", seeded.org.device_id)]["id"], agents[("claude-code", seeded.desktop)]["id"]
    async with seeded.database.transaction("baton_readonly", seeded.org.id, journaled=False) as connection:
        sessions = dict(
            await connection.fetch("SELECT id, agent_id FROM baton.sessions WHERE org_id = $1", seeded.org.id)
        )
        results = dict(
            await connection.fetch("SELECT id, agent_id FROM baton.results WHERE org_id = $1", seeded.org.id)
        )
        token = await connection.fetchval(
            "SELECT actor_agent_id FROM baton.tokens WHERE org_id = $1 AND id = $2", seeded.org.id, seeded.rows["token"]
        )
        interval = await connection.fetchval(
            "SELECT agent_id FROM baton.active_intervals WHERE org_id = $1 AND id = $2",
            seeded.org.id,
            seeded.rows["interval"],
        )

    names = seeded.sessions
    assert {name: sessions[names[name]] for name in names} == {
        "first": laptop,
        "desktop": desktop,
        "later": laptop,
        "research": laptop,  # the research agent ran on the laptop: it merged into the agent there
        "console": seeded.console,  # no device: the direct agent keeps it
    }
    assert (results[seeded.rows["desktop_result"]], results[seeded.rows["research_result"]]) == (desktop, laptop)
    assert (token, interval) == (desktop, desktop)


async def test_what_names_no_session_stays_with_the_agent_that_keeps_the_id(seeded: Seeded) -> None:
    item = await column(
        seeded, "SELECT assignee_agent_id FROM baton.work_items WHERE org_id = $1 AND id = $2", seeded.rows["item"]
    )

    assert item == seeded.org.agent_id


# -- two labels on one device give one agent --------------------------------------------------------------------------
async def test_two_labels_on_one_device_give_one_agent_with_both_capabilities(seeded: Seeded) -> None:
    agents = await agents_of(seeded)

    assert set(agents) == {
        ("claude-code", seeded.org.device_id),
        ("claude-code", seeded.desktop),
        ("codex", None),
        ("direct", None),
    }
    assert agents[("claude-code", seeded.org.device_id)]["label"] == ""  # the oldest keeps its name
    assert agents[("claude-code", seeded.org.device_id)]["capabilities"] == ["drafting", "research"]
    # agents on no device of one person and host kind merge too; the console's agent keeps its own
    assert (agents[("codex", None)]["id"], agents[("direct", None)]["id"]) == (seeded.codex, seeded.console)


async def test_the_merged_agents_assignments_and_roles_go_to_the_agent_it_merged_into(seeded: Seeded) -> None:
    async with seeded.database.transaction("baton_readonly", seeded.org.id, journaled=False) as connection:
        assignees = dict(
            await connection.fetch(
                "SELECT id, assignee_agent_id FROM baton.work_items WHERE org_id = $1", seeded.org.id
            )
        )
        roles = await connection.fetch(
            "SELECT item_id, role, agent_id FROM baton.work_item_roles WHERE org_id = $1 AND agent_id IS NOT NULL "
            "ORDER BY item_id, role",
            seeded.org.id,
        )
        gone = await connection.fetchval(
            "SELECT count(*) FROM baton.agents WHERE org_id = $1 AND id = ANY($2::uuid[])",
            seeded.org.id,
            [seeded.research, seeded.old_codex],
        )
        ended = await connection.fetch(
            "SELECT id, label FROM baton.agents_history WHERE org_id = $1 AND id = ANY($2::uuid[]) ORDER BY label",
            seeded.org.id,
            [seeded.research, seeded.old_codex],
        )

    assert (assignees[seeded.rows["research_item"]], assignees[seeded.rows["codex_item"]]) == (
        seeded.org.agent_id,
        seeded.codex,
    )
    assert sorted((row["item_id"], row["role"], row["agent_id"]) for row in roles) == sorted(
        [
            (seeded.rows["item"], "consulted", seeded.org.agent_id),
            (seeded.rows["research_item"], "informed", seeded.org.agent_id),
        ]
    )
    assert gone == 0
    assert [(row["id"], row["label"]) for row in ended] == [(seeded.old_codex, "old"), (seeded.research, "research")]


async def test_a_duplicate_open_take_request_of_the_merged_agent_is_withdrawn(seeded: Seeded) -> None:
    async with seeded.database.transaction("baton_readonly", seeded.org.id, journaled=False) as connection:
        found = await connection.fetch(
            "SELECT id, state, from_agent_id FROM baton.requests WHERE org_id = $1 AND kind = 'take'", seeded.org.id
        )
    requests = {row["id"]: (row["state"], row["from_agent_id"]) for row in found}

    assert requests == {
        seeded.rows["take"]: ("open", seeded.org.agent_id),
        seeded.rows["research_take"]: ("withdrawn", seeded.org.agent_id),
    }


# -- versions and the journal -----------------------------------------------------------------------------------------
async def test_rows_keep_their_versions_and_nothing_is_journaled(seeded: Seeded) -> None:
    after = await counts(seeded.database, seeded.org)

    assert (after["journal"], after["sessions_history"], after["results_history"]) == (
        seeded.before["journal"],
        seeded.before["sessions_history"],
        seeded.before["results_history"],
    )
    kept = {key: value for key, value in seeded.before["versions"].items() if key in after["versions"]}
    assert kept == {key: after["versions"][key] for key in kept}
    assert len(kept) == len(seeded.before["versions"]) - 2  # the two merged agents


async def test_the_revision_leaves_no_plan_or_procedure_behind(seeded: Seeded) -> None:
    async with seeded.database.connect() as connection:
        left = await connection.fetch(
            "SELECT c.relname AS name FROM pg_class c WHERE c.relnamespace = 'baton'::regnamespace "
            "AND c.relname LIKE 'agent%split%' "
            "UNION ALL SELECT p.proname FROM pg_proc p WHERE p.pronamespace = 'baton'::regnamespace "
            "AND p.proname LIKE '%split%agent%'"
        )

    assert [row["name"] for row in left] == []


# -- a split that stopped resumes -------------------------------------------------------------------------------------
STOP = r"""
CREATE FUNCTION public.stop_the_split() RETURNS trigger LANGUAGE plpgsql AS $stop$
BEGIN
  RAISE EXCEPTION 'the split stopped on a deadlock' USING ERRCODE = 'deadlock_detected';
END $stop$;
CREATE TRIGGER stop_the_split BEFORE UPDATE OF agent_id ON baton.sessions FOR EACH ROW
  EXECUTE FUNCTION public.stop_the_split();
"""
"""A deadlock with the live server's session updates at the first batch that moves a session: the plan, the new
agents and the withdrawn take requests are committed, and no session has moved."""

GO_ON = "DROP TRIGGER stop_the_split ON baton.sessions; DROP FUNCTION public.stop_the_split();"


@dataclasses.dataclass(frozen=True)
class Resumed:
    seeded: Seeded
    tablet: uuid.UUID
    tablet_session: uuid.UUID
    reviewer: uuid.UUID
    reviewer_item: uuid.UUID
    stopped: str | None = None
    """What the first run printed when it failed; None when it upgraded."""
    failed: str | None = None
    """What the run that resumes printed when it failed; None when it upgraded."""

    def assert_it_resumed(self) -> None:
        assert "the split stopped on a deadlock" in (self.stopped or "upgraded"), self.stopped
        assert self.failed is None, self.failed


async def as_superuser(database: BatonDatabase, sql: str) -> None:
    async with database.connect() as connection:
        await connection.execute(sql)


def split(database: BatonDatabase) -> str | None:
    """Revision 0063 a session per transaction: None when it upgraded, else what it printed."""
    try:
        migrate(database, "0063", arguments=("backfill_batch=1",))
    except AssertionError as failed:
        return str(failed)
    return None


async def while_the_split_stood_still(seeded: Seeded) -> Resumed:
    """The previous server went on: Ana's laptop agent began a session on her tablet, a device the plan never saw.
    An agent the plan never saw either, her Codex agent "reviewer" on no device, was restored outside the server with
    its creation (before her other Codex agents'; the previous server adds none once the label key is gone) and
    assigned an item."""
    org = seeded.org
    tablet, tablet_session, reviewer, reviewer_item = (uuid.uuid4() for _ in range(4))
    async with seeded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'ana-tablet', 'linux')",
            org.id,
            tablet,
            org.member_id,
        )
        await connection.execute(
            SESSION,
            org.id,
            tablet_session,
            org.member_id,
            org.agent_id,
            tablet,
            org.project_id,
            org.source_id,
            "claude-code",
            STARTED + dt.timedelta(hours=5),
        )
        await connection.execute(
            "INSERT INTO baton.agents (org_id, id, member_id, host_kind, label, created_at) "
            "VALUES ($1, $2, $3, 'codex', 'reviewer', $4)",
            org.id,
            reviewer,
            org.member_id,
            STARTED,
        )
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, assignee_agent_id) "
            "VALUES ($1, $2, 'T-000000000004', 'task', $3, 'Review the draft', 'ready', $4)",
            org.id,
            reviewer_item,
            org.project_id,
            reviewer,
        )
    return Resumed(seeded, tablet, tablet_session, reviewer, reviewer_item)


@pytest.fixture(scope="module")
def resumed(database_factory: Callable[..., BatonDatabase]) -> Resumed:
    """A split that stopped at its first session batch, the previous server's work while it stood still, and the run
    that resumes it (its final check fails the revision when a session is left on another device than its agent's)."""
    database = database_factory("baton_revision_0063_resumed", BEFORE)
    seeded = database.run(write_before(database))
    database.run(as_superuser(database, STOP))
    stopped = split(database)
    database.run(as_superuser(database, GO_ON))
    resumed = database.run(while_the_split_stood_still(seeded))
    return dataclasses.replace(resumed, stopped=stopped, failed=split(database))


async def test_a_resumed_split_gives_a_session_on_a_device_the_plan_never_saw_the_agent_there(
    resumed: Resumed,
) -> None:
    resumed.assert_it_resumed()
    seeded = resumed.seeded
    agents = await agents_of(seeded)
    laptop, desktop = agents[("claude-code", seeded.org.device_id)]["id"], agents[("claude-code", seeded.desktop)]["id"]
    tablet = agents[("claude-code", resumed.tablet)]
    async with seeded.database.transaction("baton_readonly", seeded.org.id, journaled=False) as connection:
        sessions = dict(
            await connection.fetch("SELECT id, agent_id FROM baton.sessions WHERE org_id = $1", seeded.org.id)
        )

    assert tablet["id"] not in (laptop, desktop)
    # a copy of the agent that ran there, as the first run makes one
    assert (tablet["label"], tablet["capacity"], tablet["surfaces"], tablet["capabilities"]) == (
        "",
        2,
        ["claude_code"],
        ["drafting"],
    )
    assert sessions[resumed.tablet_session] == tablet["id"]
    # what the stopped run left undone is done
    assert {name: sessions[session] for name, session in seeded.sessions.items()} == {
        "first": laptop,
        "desktop": desktop,
        "later": laptop,
        "research": laptop,
        "console": seeded.console,
    }


async def test_a_resumed_split_merges_an_agent_the_plan_never_saw_into_the_keeper_the_plan_named(
    resumed: Resumed,
) -> None:
    resumed.assert_it_resumed()
    seeded = resumed.seeded
    agents = await agents_of(seeded)
    assignee = await column(
        seeded, "SELECT assignee_agent_id FROM baton.work_items WHERE org_id = $1 AND id = $2", resumed.reviewer_item
    )
    left = await column(seeded, "SELECT count(*) FROM baton.agents WHERE org_id = $1 AND id = $2", resumed.reviewer)

    assert set(agents) == {
        ("claude-code", seeded.org.device_id),
        ("claude-code", seeded.desktop),
        ("claude-code", resumed.tablet),
        ("codex", None),
        ("direct", None),
    }
    # the keeper the plan named stays, though the restored agent's creation sorts first: work may have moved to it
    assert (agents[("codex", None)]["id"], assignee, left) == (seeded.codex, seeded.codex, 0)


STOP_AT_THE_MERGE = r"""
CREATE FUNCTION public.stop_the_split() RETURNS trigger LANGUAGE plpgsql AS $stop$
BEGIN
  RAISE EXCEPTION 'the split stopped on a deadlock' USING ERRCODE = 'deadlock_detected';
END $stop$;
CREATE TRIGGER stop_the_split BEFORE DELETE ON baton.agents FOR EACH ROW EXECUTE FUNCTION public.stop_the_split();
"""
"""A deadlock in the merge, after every session batch committed: the merged agents and their sessions' moves are
committed up to the merge, which rolls back whole."""
GO_ON_AFTER_THE_MERGE = "DROP TRIGGER stop_the_split ON baton.agents; DROP FUNCTION public.stop_the_split();"


def stop_at_the_second_organization(second: uuid.UUID) -> str:
    """A deadlock at the second organization's first session batch: the first organization's split, its merge
    included, is committed."""
    return STOP.replace("FOR EACH ROW", f"FOR EACH ROW WHEN (NEW.org_id = '{second}')")


async def assert_the_split_is_done(seeded: Seeded) -> None:
    """Every session runs under the agent of its device, and the research agent merged into the laptop's."""
    agents = await agents_of(seeded)
    laptop, desktop = agents[("claude-code", seeded.org.device_id)]["id"], agents[("claude-code", seeded.desktop)]["id"]
    async with seeded.database.transaction("baton_readonly", seeded.org.id, journaled=False) as connection:
        sessions = dict(
            await connection.fetch("SELECT id, agent_id FROM baton.sessions WHERE org_id = $1", seeded.org.id)
        )
    assert {name: sessions[session] for name, session in seeded.sessions.items()} == {
        "first": laptop,
        "desktop": desktop,
        "later": laptop,
        "research": laptop,
        "console": seeded.console,
    }
    left = await column(seeded, "SELECT count(*) FROM baton.agents WHERE org_id = $1 AND id = $2", seeded.research)
    assert left == 0


def test_a_split_stopped_in_the_merge_after_every_batch_resumes_to_a_clean_final_check(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0063_stopped_merge", BEFORE)
    seeded = database.run(write_before(database))
    database.run(as_superuser(database, STOP_AT_THE_MERGE))
    stopped = split(database)
    database.run(as_superuser(database, GO_ON_AFTER_THE_MERGE))
    moved_before_the_merge = database.run(
        column(seeded, "SELECT agent_id FROM baton.sessions WHERE org_id = $1 AND id = $2", seeded.sessions["desktop"])
    )

    failed = split(database)

    assert "the split stopped on a deadlock" in (stopped or "upgraded"), stopped
    assert moved_before_the_merge != seeded.org.agent_id, "the session batches committed before the merge stopped"
    assert failed is None, failed  # the run that resumes ends with the final check, which fails on what is left
    database.run(assert_the_split_is_done(seeded))


def test_a_split_stopped_after_one_organizations_merge_committed_resumes_to_a_clean_final_check(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0063_stopped_second", BEFORE)
    one, two = database.run(write_before(database)), database.run(write_before(database))
    first, second = sorted((one, two), key=lambda seeded: seeded.org.id)  # the split takes organizations by id
    database.run(as_superuser(database, stop_at_the_second_organization(second.org.id)))
    stopped = split(database)
    database.run(as_superuser(database, GO_ON))
    first_merged = database.run(
        column(first, "SELECT count(*) FROM baton.agents WHERE org_id = $1 AND id = $2", first.research)
    )

    failed = split(database)

    assert "the split stopped on a deadlock" in (stopped or "upgraded"), stopped
    assert first_merged == 0, "the first organization's merge committed before the split stopped"
    assert failed is None, failed
    database.run(assert_the_split_is_done(first))
    database.run(assert_the_split_is_done(second))


# -- the keys ----------------------------------------------------------------------------------------------------------
async def test_the_full_key_replaces_the_label_and_device_keys_and_history_keeps_the_column(seeded: Seeded) -> None:
    async with seeded.database.connect() as connection:
        indexes = await connection.fetch(
            "SELECT c.relname, x.indisvalid, pg_get_indexdef(x.indexrelid) AS definition FROM pg_index x "
            "JOIN pg_class c ON c.oid = x.indexrelid WHERE x.indrelid = 'baton.agents'::regclass AND x.indisunique "
            "ORDER BY c.relname"
        )
        history = await connection.fetchval(
            "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
            "WHERE attrelid = 'baton.agents_history'::regclass AND attname = 'device_id' AND NOT attisdropped"
        )

    assert [(row["relname"], row["indisvalid"]) for row in indexes] == [
        ("agents_owner_device_uq", True),
        ("agents_pkey", True),
    ]
    assert indexes[0]["definition"] == FULL_KEY
    assert history == "uuid"


INDEX_BUILDS = r"""
CREATE TABLE public.index_builds (identity text NOT NULL);
CREATE FUNCTION public.log_index_builds() RETURNS event_trigger LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog AS $log$
BEGIN
  INSERT INTO public.index_builds SELECT c.object_identity FROM pg_event_trigger_ddl_commands() c;
END $log$;
CREATE EVENT TRIGGER log_index_builds ON ddl_command_end WHEN TAG IN ('CREATE INDEX')
  EXECUTE FUNCTION public.log_index_builds();
"""
"""Every index built from here on, concurrently or not, by its qualified name."""

NO_INDEX_BUILDS = (
    "DROP EVENT TRIGGER log_index_builds; DROP FUNCTION public.log_index_builds(); DROP TABLE public.index_builds;"
)


def test_a_later_upgrade_builds_no_retired_index_again(seeded: Seeded) -> None:
    async def run(sql: str) -> list[str]:
        async with seeded.database.connect() as connection:
            if sql.lstrip().upper().startswith("SELECT"):
                return [row[0] for row in await connection.fetch(sql)]
            await connection.execute(sql)
            return []

    seeded.database.run(run(INDEX_BUILDS))
    try:
        migrate(seeded.database)  # the next deployment's upgrade: every declared index is checked again
        built = seeded.database.run(run("SELECT identity FROM public.index_builds ORDER BY identity"))
    finally:
        seeded.database.run(run(NO_INDEX_BUILDS))
    unique = seeded.database.run(
        run(
            "SELECT c.relname FROM pg_index x JOIN pg_class c ON c.oid = x.indexrelid "
            "WHERE x.indrelid = 'baton.agents'::regclass AND x.indisunique ORDER BY c.relname"
        )
    )

    assert "baton.agents_device_uq" not in built, built
    assert unique == ["agents_owner_device_uq", "agents_pkey"]


async def test_a_second_devices_agent_no_longer_collides_with_the_label(seeded: Seeded, make_organization: Any) -> None:
    org = await make_organization(seeded.database)
    tablet = uuid.uuid4()
    async with seeded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'ana-tablet', 'linux')",
            org.id,
            tablet,
            org.member_id,
        )
        added = await connection.fetchval(
            SERVER_INSERT, org.id, uuid.uuid4(), org.member_id, "claude-code", "", tablet
        )  # the same label as her laptop's agent

    assert added is not None


@pytest.mark.parametrize("device", ["laptop", "none"])
async def test_a_second_agent_of_a_person_and_host_kind_on_one_device_or_none_is_refused(
    seeded: Seeded, make_organization: Any, device: str
) -> None:
    org = await make_organization(seeded.database)
    device_id = org.device_id if device == "laptop" else None
    if device_id is None:
        async with seeded.database.transaction("baton_app", org.id) as connection:
            await connection.execute(
                "INSERT INTO baton.agents (org_id, id, member_id, host_kind) VALUES ($1, $2, $3, 'codex')",
                org.id,
                uuid.uuid4(),
                org.member_id,
            )
    host_kind = "claude-code" if device_id else "codex"
    async with seeded.database.transaction("baton_app", org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.UniqueViolationError, match="agents_owner_device_uq"):
            await connection.execute(
                "INSERT INTO baton.agents (org_id, id, member_id, host_kind, label, device_id) "
                "VALUES ($1, $2, $3, $4, 'another name', $5)",
                org.id,
                uuid.uuid4(),
                org.member_id,
                host_kind,
                device_id,
            )


async def test_the_servers_insert_infers_the_full_key_and_a_concurrent_first_session_does_nothing(
    seeded: Seeded, make_organization: Any
) -> None:
    org = await make_organization(seeded.database)
    async with seeded.database.transaction("baton_app", org.id) as connection:
        plan = await connection.fetchval(
            f"EXPLAIN (FORMAT JSON) {SERVER_INSERT}", org.id, uuid.uuid4(), org.member_id, "codex", "", org.device_id
        )
        first = await connection.fetchval(
            SERVER_INSERT, org.id, uuid.uuid4(), org.member_id, "codex", "", org.device_id
        )
        again = await connection.fetchval(
            SERVER_INSERT, org.id, uuid.uuid4(), org.member_id, "codex", "renamed", org.device_id
        )

    assert json.loads(str(plan))[0]["Plan"]["Conflict Arbiter Indexes"] == ["agents_owner_device_uq"]
    assert (first is not None, again) == (True, None)


# -- the lookup by device ----------------------------------------------------------------------------------------------
PLAN_DATA = r"""
DO $data$
BEGIN
  -- 50 organizations of 200 members, each with a Claude Code agent on a device of their own and a direct agent on none
  INSERT INTO baton.agents (org_id, id, member_id, host_kind, label, device_id, sys_from_txn, sys_from_at)
  SELECT md5('plan-org' || o)::uuid, md5('plan-agent' || o || ':' || n)::uuid,
         md5('plan-member' || o || ':' || (n % 200))::uuid,
         CASE WHEN n < 200 THEN 'claude-code' ELSE 'direct' END, '',
         CASE WHEN n < 200 THEN md5('plan-device' || o || ':' || n)::uuid END,
         gen_random_uuid(), now()
    FROM generate_series(1, 50) o, generate_series(0, 399) n;
END
$data$;
"""

FIND = (
    "SELECT id FROM baton.agents WHERE org_id = $1 AND coalesce(member_id, service_account_id) = $2 "
    "AND host_kind = $3 AND {device} ORDER BY created_at, id LIMIT 1"
)
"""``SqlAgents.find``: the device as an equality, or ``IS NULL`` for the agent on none."""


@pytest.fixture(scope="module")
def planned(seeded: Seeded) -> Seeded:
    """The upgraded database with 20,000 agents of 50 organizations, analyzed."""

    async def load() -> None:
        async with seeded.database.connect() as connection:
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")  # keys and history aside
                await connection.execute(PLAN_DATA)
            await connection.execute("ANALYZE baton.agents")

    seeded.database.run(load())
    return seeded


@pytest.mark.parametrize(
    ("host_kind", "device", "argument", "entries"),
    [
        ("claude-code", "device_id = $4", "md5('plan-device7:5')::uuid", 1),
        # under row-level security coalesce(...) = $2 stays a filter: the organization's direct agents on no device
        ("direct", "device_id IS NULL", "NULL::uuid", 200),
    ],
)
async def test_finding_the_agent_of_a_person_host_kind_and_device_reads_the_full_key(
    planned: Seeded, host_kind: str, device: str, argument: str, entries: int
) -> None:
    async with planned.database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL plan_cache_mode = force_generic_plan")
        await connection.execute("SELECT set_config('baton.org_id', md5('plan-org7')::uuid::text, true)")
        await connection.execute(f"PREPARE find_agent (uuid, uuid, text, uuid) AS {FIND.format(device=device)}")
        document = json.loads(
            str(
                await connection.fetchval(
                    "EXPLAIN (ANALYZE, FORMAT JSON) EXECUTE find_agent (md5('plan-org7')::uuid, "
                    f"md5('plan-member7:5')::uuid, '{host_kind}', {argument})"
                )
            )
        )
        await connection.execute("DEALLOCATE find_agent")
    nodes = walk(document[0]["Plan"])

    assert [node["Node Type"] for node in nodes if node["Node Type"] == "Seq Scan"] == []
    assert [node.get("Index Name") for node in nodes if "Index Name" in node] == ["agents_owner_device_uq"]
    assert sum(int(node.get("Actual Rows", 0)) for node in nodes if "Index Name" in node) == entries
    assert int(document[0]["Plan"]["Actual Rows"]) == 1
