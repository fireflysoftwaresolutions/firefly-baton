"""A repository bound to no project is not coordinated (R2.4): a session that starts there hears one line, that
baton does not coordinate it, and its handle; no line on what baton checks, which is untrue there, since the git hooks
check nothing for it either (contracts/hooks.md, the session start text)."""

from collections.abc import AsyncIterator

import pytest
from pyfly.testing import PyFlyTestClient

from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.integration.hooks.answers import UNCOORDINATED
from packages.server.tests.unit.execution.slices import EXECUTION_BEANS, HOOK_BEANS, Slice
from packages.server.tests.web.support import answer, bearer, web_client
from packages.server.tests.web.test_hooks_web import CALLERS, fixture_event, start


@pytest.fixture
def world() -> Slice:
    unbound = Slice(policy=CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    unbound.projects.project = None
    return unbound


@pytest.fixture
async def client(world: Slice) -> AsyncIterator[PyFlyTestClient]:
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=world.overrides()) as started:
        yield started


def test_an_unbound_repository_gets_one_line_and_its_edit_proceeds_with_nothing_written(
    client: PyFlyTestClient, world: Slice
) -> None:
    """AC-5: An unbound repository is not coordinated: Ana's Claude Code session starts in a repository bound to no
    project and edits main.py; the briefing is the single line "baton: this repository is not coordinated" (with the
    session handle the start text always carries), the edit proceeds, and no claim or journal entry is written."""
    body = answer(start(client), "startSession", 201)
    session = body["session"]["id"]
    written = list(world.types())
    edit = client.post(
        f"/v1/sessions/{session}/events",
        json=fixture_event("PreToolUse.Edit"),
        headers=bearer("ana", **{"Idempotency-Key": "edit:main"}),
    )
    edited = answer(edit, "postSessionEvent", 200)
    assert (edited["decision"], edited["granted"], edited["text"]) == ("allow", [], UNCOORDINATED)
    assert (world.claims_store.rows, world.types()) == ({}, written)
    assert body["answer"]["coordinated"] is False
    assert body["answer"]["text"].splitlines() == [UNCOORDINATED, f"baton session: {session}"]
