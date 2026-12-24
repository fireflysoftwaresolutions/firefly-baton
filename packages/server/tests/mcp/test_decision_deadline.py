"""A decision's deadline is shown and never enforced (R28.15, D867), against the whole served server on PostgreSQL 17.

A guided decision is opened through the server's own run service with its database clock fixed three days back, so
its deadline lies two days behind the database's time. Every scheduled job of the server then runs once, as
``baton-server job run`` runs it, and the decision is read: it stays open, nothing took, withdrew or escalated it,
nobody was notified, and nothing marks it overdue. A guided decision's inbox item ends at its deadline and sorts by
it, before the decisions asked without one (R37.14, D879).
"""

from __future__ import annotations

import datetime as dt
import io
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.execution.application.runs import RunService
from baton_server.execution.domain.work import RunMode
from baton_server.identity.application.authentication import Authenticator
from baton_server.shared.jobs_command import EXIT_DONE, run, scanned_jobs
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

ASKED_BEFORE_NOW = dt.timedelta(days=3)
DUE_AFTER_ASKED = dt.timedelta(days=1)
OPTIONS = (("A", "One percent"), ("B", "Flat fee"))
NIGHTLY = {
    "MaintenanceJobs.remove_expired_rows",
    "MaintenanceJobs.remove_expired_history",
    "SessionRetention.remove_past_retention",
    "JournalJobs.retention",
    "StateVerificationJob.verify_state",
    "TakeRequestTimer.pass_on",
}
"""Jobs that a deadline could plausibly reach; every scanned job runs, and these must be among them."""
INBOX_ROWS = (
    "SELECT id, member_id, kind, ref_type, ref_id, done_at, taken_by_member_id, ends_at FROM baton.inbox_items "
    "WHERE org_id = $1 ORDER BY id"
)


class FixedClock:
    """The run service's database clock, stopped at one moment."""

    def __init__(self, at: dt.datetime) -> None:
        self.at = at

    async def now(self) -> dt.datetime:
        return self.at

    async def decision_time(self) -> dt.datetime:
        return self.at


async def database_now(baton: Any, organization: Organization) -> dt.datetime:
    async with baton.transaction("baton_app", organization.id) as connection:
        return await connection.fetchval("SELECT now()")


async def inbox_rows(baton: Any, organization: Organization) -> list[tuple[Any, ...]]:
    async with baton.transaction("baton_app", organization.id) as connection:
        return [tuple(row) for row in await connection.fetch(INBOX_ROWS, organization.id)]


async def journaled(baton: Any, organization: Organization, decision_id: uuid.UUID) -> list[str]:
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT type FROM baton.journal_entries WHERE org_id = $1 AND subject_type = 'decision' "
            "AND subject_id = $2 ORDER BY chain_id, seq",
            organization.id,
            str(decision_id),
        )
    return [row["type"] for row in rows]


async def run_every_job(application: Running) -> dict[str, tuple[int, str]]:
    """Each scheduled job of the server, run once under its cluster lock: its exit code and what it wrote."""
    ran: dict[str, tuple[int, str]] = {}
    for job in scanned_jobs(application.pyfly):
        out, err = io.StringIO(), io.StringIO()
        code = await run(job, application.pyfly.context, out=out, err=err)
        ran[job.name] = (code, err.getvalue() or out.getvalue())
    return ran


async def test_a_decision_past_its_deadline_stays_open_and_no_job_or_read_takes_withdraws_notifies_or_flags_it(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    baton: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = await issue(organization)
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-mcp-suite")
    runs = application.bean(RunService)
    asked = await database_now(baton, organization) - ASKED_BEFORE_NOW
    due = asked + DUE_AFTER_ASKED
    monkeypatch.setattr(runs, "_clock", FixedClock(asked))
    decision = await application.in_unit(
        organization.id,
        principal.member_id,
        lambda: runs.open_decision(
            principal,
            question="Which fee tier do we test first?",
            options=OPTIONS,
            recommended="A",
            mode=RunMode.GUIDED,
            run_id=None,
            project_id=organization.project_id,
            addressee_member_id=organization.member_id,
            due_at=due,
        ),
    )
    monkeypatch.undo()
    address = f"{application.url}/v1/decisions/{encode('dec', decision.id)}"
    async with http(token) as rest:
        before = await rest.get(address)
    inbox_before = await inbox_rows(baton, organization)

    ran = await run_every_job(application)

    async with http(token) as rest:
        after = await rest.get(address)
    assert ran.keys() >= NIGHTLY
    assert {name: outcome for name, outcome in ran.items() if outcome[0] != EXIT_DONE} == {}
    assert (before.status_code, after.status_code) == (200, 200), after.text
    read = after.json()
    assert (read["state"], read["chosen"], read["decided_by"], read["decided_at"], read["automatic"]) == (
        "open",
        None,
        None,
        None,
        False,
    )
    assert read["due_at"] == format_time(due)
    assert due < await database_now(baton, organization)
    assert not [key for key in read if "overdue" in key or "expired" in key or "late" in key]
    assert read == before.json()
    assert await journaled(baton, organization, decision.id) == ["decision.opened"]
    (item,) = [row for row in inbox_before if row[4] == encode("dec", decision.id)]
    assert (item[1], item[2], item[5], item[6], item[7]) == (organization.member_id, "decision", None, None, due)
    assert await inbox_rows(baton, organization) == inbox_before


async def test_guided_decisions_end_in_the_inbox_at_their_deadlines_and_sort_by_them_before_one_without(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    now = (await database_now(baton, organization)).replace(microsecond=0)
    later, sooner = now + dt.timedelta(days=5), now + dt.timedelta(days=2)
    asked: list[str] = []
    async with http(await issue(organization)) as rest:
        for question, due in (("Which region first?", later), ("Which fee tier?", sooner), ("Which name?", None)):
            body: dict[str, Any] = {
                "project": encode("prj", organization.project_id),
                "question": question,
                "options": [{"letter": letter, "text": text} for letter, text in OPTIONS],
                "recommended": "A",
                "mode": "guided",
                "addressee": encode("mbr", organization.member_id),
            }
            if due is not None:
                body["due_at"] = format_time(due)
            opened = await rest.post(
                f"{application.url}/v1/decisions", json=body, headers={"Idempotency-Key": uuid.uuid4().hex}
            )
            assert opened.status_code == 201, opened.text
            asked.append(opened.json()["id"])
        inbox = await rest.get(f"{application.url}/v1/inbox")
    assert inbox.status_code == 200, inbox.text
    decisions = [(item["ref"], item["ends_at"]) for item in inbox.json()["items"] if item["ref"] in asked]
    region, fee_tier, name = asked
    assert decisions == [(fee_tier, format_time(sooner)), (region, format_time(later)), (name, None)]
