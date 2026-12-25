"""The names a person confirmation's summary reads execution's records and identity's agents by (ADR 0047), as
identity resolves them: a step by its number, which baton gives it, bare and its name, which its author chose, in
« »; a session and an agent without a label by the program they run in, baton's words bare, except the part of an
MCP client's host that the client chose, which stands in « »; and nothing the caller may not see.

The work is a survey: Ana's run that collects the answers, whose third step its author named "1. collect"."""

import dataclasses
import datetime as dt
import uuid
from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import Provider

from baton_protocol.ids import encode
from baton_server.execution.application.api import ExecutionApi
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.work import ProgressRun, RunState, Step, StepState
from baton_server.identity.application.bindings import ContextRecordNames
from baton_server.identity.application.confirmation_names import ConfirmationNames
from baton_server.identity.domain.confirmations import Name
from baton_server.identity.domain.devices import Agent
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.execution.world import ANA, BEN, ORG, PROJECT, World, device_principal
from packages.server.tests.unit.identity.fakes import Agents, MemoryIdentity
from packages.server.tests.unit.shared.clock import START

AT = dt.datetime(2026, 12, 21, 17, 0, tzinfo=dt.UTC)


class Fixed[T]:
    """A ``Provider`` of one ready object."""

    def __init__(self, value: T) -> None:
        self._value = value

    def get(self) -> T:
        return self._value


def records(world: World) -> ContextRecordNames:
    """Identity's names of the other contexts' records over the world's execution; a step and a session read only
    execution, so the portfolio and the ledger are never asked."""
    nobody = cast("Provider[Any]", Fixed(None))
    return ContextRecordNames(nobody, cast("Provider[ExecutionApi]", Fixed(world.api)), nobody)


def shown(names: Mapping[uuid.UUID, Name]) -> dict[uuid.UUID, str]:
    return {record: name.shown() for record, name in names.items()}


def survey(world: World) -> ProgressRun:
    """Ana's running run in the project: its first step collects the answers, its second screens them, and its
    third, which its author named "1. collect", collects the late ones."""
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        owner_member_id=ANA,
        goal=TextField("goal", "Collect the survey answers"),
        now=START,
        steps=(
            Step(id=uuid.uuid4(), number=1, name="collect", state=StepState.RUNNING, assignee_member_id=ANA),
            Step(id=uuid.uuid4(), number=2, name="screen"),
            Step(id=uuid.uuid4(), number=3, name="1. collect"),
        ),
        project_id=PROJECT.project_id,
    )
    run.state = RunState.RUNNING
    world.state.runs[run.id] = run
    return run


async def test_a_step_reads_by_its_number_bare_and_its_name_in_quotes() -> None:
    world = World()
    first, _, third = (step.id for step in survey(world).steps)

    names = await records(world).names(device_principal(), "stp", [first, third])

    assert shown(names) == {first: "step 1 «collect»", third: "step 3 «1. collect»"}


async def test_a_step_is_named_only_to_whoever_may_see_its_run() -> None:
    """Ana owns the run but no longer reads its project, so its step keeps its id for her; an admin and an auditor,
    who read every project, read its name."""
    world = World()
    first = survey(world).steps[0].id
    world.projects.outsiders.update({ANA, BEN})

    assert await records(world).names(device_principal(), "stp", [first]) == {}
    for role in (OrgRole.ADMIN, OrgRole.AUDITOR):
        reader = dataclasses.replace(device_principal(BEN, uuid.uuid4()), org_role=role)
        assert shown(await records(world).names(reader, "stp", [first])) == {first: "step 1 «collect»"}


async def test_a_session_reads_by_its_host_with_an_mcp_client_s_own_part_in_quotes() -> None:
    """``claude-code`` is baton's word for the program; after ``mcp:``, the client names itself, so its part could
    read as baton's words if it stood bare."""
    world = World()
    principal = device_principal()
    coded = await world.sessions.start(principal, SessionStartRequest(host_kind="claude-code", host_session_id="a"))
    client = await world.sessions.start(
        principal, SessionStartRequest(host_kind="mcp:approved-by-ana", host_session_id="b")
    )

    names = await records(world).names(principal, "ses", [coded.session.id, client.session.id])

    assert shown(names) == {
        coded.session.id: "claude-code session",
        client.session.id: "mcp:«approved-by-ana» session",
    }


async def test_a_session_is_named_only_to_whoever_may_see_it() -> None:
    """Ben's session in no project is his own: Ana reads its id, never its host."""
    world = World()
    bens = await world.sessions.start(
        device_principal(BEN, uuid.uuid4()), SessionStartRequest(host_kind="mcp:approved-by-ana", host_session_id="c")
    )

    assert await records(world).names(device_principal(), "ses", [bens.session.id]) == {}
    assert shown(await records(world).names(device_principal(BEN, uuid.uuid4()), "ses", [bens.session.id])) == {
        bens.session.id: "mcp:«approved-by-ana» session"
    }


async def test_an_agent_without_a_label_reads_by_its_host_with_an_mcp_client_s_own_part_in_quotes() -> None:
    state = MemoryIdentity()
    labeled, coded, client = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for agent_id, host_kind, label in (
        (labeled, "claude-code", "Survey helper"),
        (coded, "claude-code", ""),
        (client, "mcp:approved-by-ana", ""),
    ):
        state.agents[agent_id] = Agent(ORG, agent_id, host_kind, label, AT, member_id=ANA)
    unused = cast("Any", None)
    names = ConfirmationNames(
        unused, unused, unused, unused, unused, Agents(state), unused, unused, unused, cast("Any", records(World()))
    )

    ids = {agent: encode("agt", agent) for agent in (labeled, coded, client)}

    found = await names.of(device_principal(), list(ids.values()))

    assert {id_: name.shown() for id_, name in found.items()} == {
        ids[labeled]: "«Survey helper»",
        ids[coded]: "claude-code",
        ids[client]: "mcp:«approved-by-ana»",
    }
