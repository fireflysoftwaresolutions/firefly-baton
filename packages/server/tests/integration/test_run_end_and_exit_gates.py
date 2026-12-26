"""How a playbook run goes on and ends (R28.14, R49.6, R49.7, D226, D227, D229), through the whole server on
PostgreSQL 17: the run U-8 writes a report, has it fact checked, validates its data, builds its charts on the
validated data, and translates it only when the charts ask for it. The organization's admin publishes the playbook;
Ana starts the run in her Claude Code session and moves every step over REST.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_execution_as_of import posted, session_in_project
from packages.server.tests.integration.test_step_approval_follow_up import in_team
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

REASON = "Reports are fact checked before their charts"


def step(key: str, name: str, outcomes: list[str], transitions: dict[str, str], **more: Any) -> dict[str, Any]:
    return {
        "key": key,
        "name": name,
        "performer": {"role": "contributor"},
        "optional": False,
        "instances": "one",
        "entry_criteria": [],
        "inputs": [],
        "results": [],
        "checks": [],
        "approvals": [],
        "exit_criteria": [],
        "outcomes": outcomes,
        "transitions": [{"on": on, "to": to} for on, to in transitions.items()],
        **more,
    }


U8 = {
    "title": "Fee report with charts",
    "description": "A report is written, fact checked, its data validated, then charted and, when asked, translated.",
    "item_type": None,
    "inputs": [],
    "start": "write",
    "steps": [
        step("write", "Write the report", ["done"], {"done": "fact-check"}),
        step(
            "fact-check",
            "Fact check",
            ["passed", "changes_requested"],
            {"passed": "validate", "changes_requested": "write"},
            results=[{"kind": "report", "min": 1}],
            exit_criteria=[{"type": "results_valid"}],
        ),
        step(
            "validate",
            "Validate the data",
            ["done"],
            {"done": "charts"},
            entry_criteria=[{"type": "step_closed", "step": "fact-check"}],
        ),
        step(
            "charts",
            "Build the charts",
            ["done", "needs_translation"],
            {"done": "end", "needs_translation": "translate"},
            entry_criteria=[{"type": "step_closed", "step": "validate"}],
        ),
        {**step("translate", "Translate", ["done"], {"done": "end"}), "optional": True},
    ],
}


class Run:
    def __init__(self, running: Running, token: str, run: dict[str, Any]) -> None:
        self.running, self.token, self.id = running, token, run["id"]
        self.ids = {found["definition_key"]: found["id"] for found in run["steps"]}

    async def move(self, key: str, body: dict[str, Any]) -> Any:
        async with http(self.token) as rest:
            return await rest.post(
                f"{self.running.url}/v1/runs/{self.id}/steps/{self.ids[key]}/transitions",
                json=body,
                headers={"Idempotency-Key": uuid.uuid4().hex},
            )

    async def moved(self, key: str, body: dict[str, Any]) -> dict[str, Any]:
        answer = await self.move(key, body)
        assert answer.status_code == 200, (key, body, answer.text)
        return dict(answer.json())

    async def report(self, key: str, project: str) -> None:
        """Ana's agent records the fact-checked report as a result of the step ``key``."""
        details = {
            "uri": f"https://docs.acme.example/u8/{self.id}/report.docx",
            "document_version_id": "v2",
            "content_hash": "c" * 64,
        }
        async with http(self.token) as rest:
            await posted(
                rest,
                f"{self.running.url}/v1/results",
                {"kind": "report", "project": project, "details": details, "step": self.ids[key]},
            )

    async def read(self) -> dict[str, Any]:
        async with http(self.token) as rest:
            got = await rest.get(f"{self.running.url}/v1/runs/{self.id}")
        assert got.status_code == 200, got.text
        return dict(got.json())

    async def states(self) -> dict[str, tuple[str, str | None]]:
        return {found["definition_key"]: (found["state"], found["outcome"]) for found in (await self.read())["steps"]}


async def test_a_change_request_sends_the_work_back_an_unverified_close_holds_the_charts_and_the_run_ends_done(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-366: in U-8 "Fact check" closes with changes requested, "Validate the data" closes unverified, "Build the
    charts" needs "Validate the data" closed, and the optional "Translate" is never reached. The change request
    closes the fact check without its exit gate, a recorded report, and sends the work back to "Write the report",
    and "Validate the data", which needs the fact check closed, cannot start on it; only the passing close needs that
    gate; the charts do not start until the unverified close is confirmed; once
    nothing runs or waits, baton skips "Translate" with its fixed reason in its own words and ends U-8 done."""
    await in_team(baton, organization, organization.member_id, "member")
    admin, ana = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES), await issue(organization)
    url, project = application.url, encode("prj", organization.project_id)
    async with http(admin) as rest:
        await posted(rest, f"{url}/v1/schemas/playbook/u8/versions", {"document": U8, "reason": REASON})
    async with http(ana) as rest:
        session = await session_in_project(application, ana, organization)
        run = Run(
            application,
            ana,
            await posted(rest, f"{url}/v1/playbooks/org/u8:start", {"project": project, "session": session}),
        )

    await run.moved("write", {"event": "start"})
    await run.moved("write", {"event": "close", "glyph": "✓", "text": "The report is written."})
    await run.moved("fact-check", {"event": "start"})
    await run.moved(
        "fact-check",
        {"event": "close", "glyph": "✗", "text": "Two fees are wrong.", "outcome": "changes_requested"},
    )
    sent_back = await run.states()
    early = await run.move("validate", {"event": "start"})
    assert early.status_code == 409, early.text  # a change request closes the fact check without passing it
    assert early.json()["criterion"] == {"type": "step_closed", "step": "fact-check"}
    assert "step 2. Fact check closed with passed" in early.json()["detail"]

    await run.moved("write", {"event": "start"})
    await run.moved("write", {"event": "close", "glyph": "✓", "text": "The fees are corrected."})
    await run.moved("fact-check", {"event": "start"})
    passing = {"event": "close", "glyph": "✓", "text": "Every fee checks.", "outcome": "passed"}
    gate = await run.move("fact-check", passing)
    await run.report("fact-check", project)
    await run.moved("fact-check", passing)
    await run.moved("validate", {"event": "start"})
    await run.moved("validate", {"event": "unverify", "glyph": "⚠", "text": "Validated, not reviewed."})
    held = await run.move("charts", {"event": "start"})
    await run.moved("validate", {"event": "review_pass"})
    await run.moved("charts", {"event": "start"})
    await run.moved("charts", {"event": "close", "glyph": "✓", "text": "The charts are built.", "outcome": "done"})
    ended = await run.read()

    assert sent_back["fact-check"] == ("done", "changes_requested")
    assert sent_back["write"][0] == "pending", sent_back
    assert sent_back["validate"] == ("pending", None)
    assert gate.status_code == 409, gate.text  # the forward outcome needs the gate the change request did not
    assert gate.json()["slug"] == "exit-criteria-unmet"
    assert held.status_code == 409, held.text
    assert held.json()["slug"] == "entry-criteria-unmet"
    assert held.json()["criterion"] == {"type": "step_closed", "step": "validate"}
    states = {found["definition_key"]: found for found in ended["steps"]}
    assert (states["charts"]["state"], states["charts"]["outcome"]) == ("done", "done")
    assert states["translate"]["state"] == "skipped"
    reason = states["translate"]["skip_reason"]
    assert reason["author"] is None, reason  # baton's own words, not a person's (D431)
    assert reason["text"]
    assert ended["state"] == "done"
