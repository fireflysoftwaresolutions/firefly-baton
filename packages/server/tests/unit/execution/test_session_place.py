"""A session's place is a source and a part of it, a git branch one kind of part (ADR 0044 decision 11), and every
session names the surface it runs on (R46.5)."""

import datetime as dt
import uuid

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.ports import SourceRef
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.application.views import session_ref
from baton_server.execution.domain.sessions import (
    EndReason,
    Liveness,
    PartKind,
    Session,
    SessionLogLine,
    WorkPlace,
    surface_of,
)
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.events import TextField
from packages.server.tests.unit.execution.world import ORG as ORG_ID
from packages.server.tests.unit.execution.world import PROJECT, World, device_principal, session_principal

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a1")
SURVEY = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")
REPO = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c1")
NOW = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
SECTION = WorkPlace(source_id=SURVEY, part_kind=PartKind.SECTION, part_label="Market sizing/Germany")


def start(host_kind: str = "mcp:claude-ai", **values: object) -> tuple[Session, list[dict[str, object]]]:
    session, events = Session.start(
        org_id=ORG,
        session_id=uuid.uuid4(),
        agent_id=AGENT,
        host_kind=host_kind,
        liveness=Liveness.CALLS,
        trust=TrustLevel.MCP_CONNECTOR,
        now=NOW,
        lease_time=dt.timedelta(minutes=10),
        member_id=ANA,
        **values,  # type: ignore[arg-type]
    )
    return session, [dict(event.payload) for event in events]


def test_a_research_session_starts_in_a_section_of_a_document_with_no_branch() -> None:
    session, (started,) = start(place=SECTION)
    assert session.place == SECTION
    assert session.branch is None
    assert started["place"] == {"source": SURVEY, "part_kind": "section", "part": "Market sizing/Germany"}
    assert started["branch"] is None


def test_a_git_session_names_its_branch_as_the_part_of_its_source() -> None:
    session, (started,) = start("claude-code", source_id=REPO, branch="feat/survey")
    assert session.place == WorkPlace(source_id=REPO, part_kind=PartKind.BRANCH, part_label="feat/survey")
    assert started["branch"] == "feat/survey"
    assert started["place"] == {"source": REPO, "part_kind": "branch", "part": "feat/survey"}


def test_a_place_whose_part_is_a_branch_sets_the_deprecated_branch() -> None:
    session, _ = start("codex", place=WorkPlace(source_id=REPO, part_kind=PartKind.BRANCH, part_label="main"))
    assert session.branch == "main"


def test_a_session_with_no_place_journals_none() -> None:
    session, (started,) = start()
    assert session.place is None
    assert started["place"] is None


def test_changing_the_place_journals_where_it_was_and_where_it_is() -> None:
    session, _ = start(place=SECTION)
    dataset = WorkPlace(source_id=REPO, part_kind=PartKind.DATASET, part_label="sales.orders")
    (changed,) = session.change_place(dataset)
    assert changed.type == "session.place_changed"
    assert dict(changed.payload) == {
        "source": REPO,
        "part_kind": "dataset",
        "part": "sales.orders",
        "from_source": SURVEY,
        "from_part": "Market sizing/Germany",
    }
    assert session.place == dataset
    assert session.change_place(dataset) == []


def test_a_new_branch_changes_the_place_too() -> None:
    session, _ = start("claude-code", source_id=REPO, branch="main")
    events = session.change_branch("feat/survey")
    assert [event.type for event in events] == ["session.branch_changed", "session.place_changed"]
    assert session.place == WorkPlace(source_id=REPO, part_kind=PartKind.BRANCH, part_label="feat/survey")


def test_moving_to_a_branch_part_changes_the_branch_too() -> None:
    session, _ = start("claude-code", source_id=REPO, branch="main")
    events = session.change_place(WorkPlace(source_id=REPO, part_kind=PartKind.BRANCH, part_label="fix/typo"))
    assert [event.type for event in events] == ["session.branch_changed", "session.place_changed"]
    assert session.branch == "fix/typo"


@pytest.mark.parametrize(
    "values",
    [
        {"part_kind": PartKind.SECTION},
        {"part_label": "Germany"},
        {"part_kind": PartKind.FOLDER, "part_label": ""},
        {"part_kind": PartKind.FOLDER, "part_label": "x" * 301},
        {"part_kind": PartKind.FOLDER, "part_label": "reports\x1b[31m"},
    ],
    ids=["kind without label", "label without kind", "empty label", "too long", "control character"],
)
def test_a_part_has_a_kind_and_a_readable_label_of_at_most_300_characters(values: dict[str, object]) -> None:
    with pytest.raises(ValidationFailed):
        WorkPlace(source_id=SURVEY, **values)  # type: ignore[arg-type]


def test_a_part_label_is_stored_in_nfc() -> None:
    place = WorkPlace(part_kind=PartKind.SECTION, part_label="Cafés")
    assert place.part_label == "Cafés"


@pytest.mark.parametrize(
    ("host_kind", "surface"),
    [
        ("claude-code", "Claude Code"),
        ("codex", "Codex"),
        ("claude-agent-sdk", "Claude Agent SDK"),
        ("openai-agents-sdk", "OpenAI Agents SDK"),
        ("direct", "API"),
        ("mcp:claude-ai", "claude.ai"),
        ("mcp:chatgpt", "ChatGPT"),
        ("mcp:vscode", "VS Code"),
        ("mcp:someone-else", "MCP client"),
        ("unknown", "Other"),
    ],
)
def test_a_session_names_the_surface_its_host_kind_runs_on(host_kind: str, surface: str) -> None:
    assert surface_of(host_kind) == surface


def test_a_session_records_its_surface_when_it_starts() -> None:
    session, (started,) = start("mcp:chatgpt")
    assert session.surface == "ChatGPT"
    assert started["surface"] == "ChatGPT"


def test_a_session_log_line_keeps_the_place_it_was_written_in() -> None:
    line, entry = SessionLogLine.write(
        org_id=ORG,
        line_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        outcome=TextField("outcome", "Drafted the German market section."),
        author_member_id=ANA,
        now=NOW,
        session_id=None,
        device_id=None,
        agent_id=AGENT,
        branch=None,
        commits=(),
        place=SECTION,
    )
    assert line.place == SECTION
    assert "place" not in entry.payload


def test_a_session_reference_names_its_surface_beside_the_agent() -> None:
    session, _ = start("claude-code", source_id=REPO, branch="main")
    assert session_ref(session)["surface"] == "Claude Code"
    session.surface = None
    assert session_ref(session)["surface"] == "Claude Code"


# The place through the session service: start, heartbeat and the session log (ADR 0044 decision 11)


def survey_source(world: World, *projects: uuid.UUID) -> uuid.UUID:
    source = uuid.uuid5(uuid.NAMESPACE_URL, "source:survey")
    world.projects.sources[source] = SourceRef(source, "documents", "Market survey 2026", frozenset(projects))
    return source


async def test_a_session_starts_in_a_section_of_its_projects_document_and_answers_it() -> None:
    world = World()
    source = survey_source(world, PROJECT.project_id)
    place = WorkPlace(source_id=source, part_kind=PartKind.SECTION, part_label="Market sizing/Germany")
    request = SessionStartRequest(host_kind="mcp:claude-ai", remote="github.com/acme/payments", place=place)
    started = await world.sessions.start(device_principal(), request)
    assert started.session.place == place
    (body,) = await world.views.sessions(ORG_ID, [started.session], NOW)
    assert body["place"] == {
        "source": {"id": encode("src", source), "kind": "documents", "name": "Market survey 2026"},
        "part": {"kind": "section", "label": "Market sizing/Germany"},
    }


async def test_a_session_without_a_remote_works_in_the_one_project_its_place_is_bound_to() -> None:
    world = World()
    source = survey_source(world, PROJECT.project_id)
    request = SessionStartRequest(host_kind="mcp:claude-ai", place=WorkPlace(source_id=source))
    started = await world.sessions.start(device_principal(), request)
    assert started.session.project_id == PROJECT.project_id
    assert started.session.source_id == source


@pytest.mark.parametrize("bound", [True, False], ids=["another project", "unknown"])
async def test_a_place_names_a_source_of_the_sessions_project(bound: bool) -> None:
    world = World()
    elsewhere = uuid.uuid4()
    world.projects.also_visible.add(elsewhere)
    source = survey_source(world, elsewhere) if bound else uuid.uuid4()
    request = SessionStartRequest(
        host_kind="claude-code", remote="github.com/acme/payments", place=WorkPlace(source_id=source)
    )
    with pytest.raises(ValidationFailed):
        await world.sessions.start(device_principal(), request)


async def test_a_heartbeat_moves_the_session_to_another_part() -> None:
    world = World()
    source = survey_source(world, PROJECT.project_id)
    session = (await world.start()).session
    moved = WorkPlace(source_id=source, part_kind=PartKind.SECTION, part_label="Pricing")
    beat = await world.sessions.heartbeat(session_principal(session.id), session.id, activity=True, place=moved)
    assert beat.place == moved
    assert "session.place_changed" in world.types()


async def test_a_log_line_keeps_and_answers_where_the_work_was_done() -> None:
    world = World()
    source = survey_source(world, PROJECT.project_id)
    place = WorkPlace(source_id=source, part_kind=PartKind.DOCUMENT, part_label="Germany brief")
    line = await world.sessions.write_log_line(
        device_principal(),
        project_id=PROJECT.project_id,
        outcome="Drafted the brief.",
        branch=None,
        commits=(),
        place=place,
    )
    (body,) = await world.views.log_lines(ORG_ID, [line])
    assert body["place"]["part"] == {"kind": "document", "label": "Germany brief"}
    assert body["place"]["source"]["name"] == "Market survey 2026"


# A session started for a named project (SessionStartRequest.project)


def shared_source(world: World) -> tuple[uuid.UUID, uuid.UUID]:
    """A source bound to the session's project and to a second project the member may see."""
    second = uuid.uuid5(uuid.NAMESPACE_URL, "project:fee-study")
    world.projects.also_visible.add(second)
    return survey_source(world, PROJECT.project_id, second), second


async def test_a_session_started_for_a_named_project_works_in_it_when_its_place_is_shared() -> None:
    world = World()
    source, second = shared_source(world)
    request = SessionStartRequest(host_kind="mcp:claude-ai", place=WorkPlace(source_id=source), project_id=second)
    started = await world.sessions.start(device_principal(), request)
    assert (started.session.project_id, started.session.source_id) == (second, source)
    assert started.project is not None
    assert started.project.project_id == second


async def test_a_session_named_for_a_project_without_a_place_or_a_repository_works_in_it() -> None:
    world = World()
    request = SessionStartRequest(host_kind="mcp:claude-ai", project_id=PROJECT.project_id)
    started = await world.sessions.start(device_principal(), request)
    assert (started.session.project_id, started.session.source_id) == (PROJECT.project_id, None)


@pytest.mark.parametrize("known", [True, False], ids=["invisible", "unknown"])
async def test_a_named_project_the_member_cannot_see_is_refused_as_unknown(known: bool) -> None:
    world = World()
    hidden = uuid.uuid4()
    if known:
        survey_source(world, hidden)
    request = SessionStartRequest(host_kind="mcp:claude-ai", project_id=hidden)
    with pytest.raises(NotFound):
        await world.sessions.start(device_principal(), request)
    assert world.state.sessions == {}


async def test_a_place_outside_the_named_project_is_refused() -> None:
    world = World()
    second = uuid.uuid4()
    world.projects.also_visible.add(second)
    source = survey_source(world, PROJECT.project_id)
    request = SessionStartRequest(host_kind="mcp:claude-ai", place=WorkPlace(source_id=source), project_id=second)
    with pytest.raises(ValidationFailed) as refused:
        await world.sessions.start(device_principal(), request)
    assert refused.value.extensions["errors"] == [{"pointer": "/place/source", "message": "not bound to the project"}]


async def test_a_repository_bound_to_another_project_than_the_named_one_is_refused() -> None:
    world = World()
    second = uuid.uuid4()
    world.projects.also_visible.add(second)
    repository = PROJECT.source_id
    assert repository is not None
    world.projects.sources[repository] = SourceRef(repository, "git", "acme/payments", frozenset({PROJECT.project_id}))
    request = SessionStartRequest(host_kind="claude-code", remote="github.com/acme/payments", project_id=second)
    with pytest.raises(ValidationFailed) as refused:
        await world.sessions.start(device_principal(), request)
    assert refused.value.extensions["errors"] == [
        {"pointer": "/project", "message": "the repository is a source of another project"}
    ]


async def test_a_repository_bound_to_the_named_project_too_starts_there() -> None:
    world = World()
    second = uuid.uuid4()
    world.projects.also_visible.add(second)
    repository = PROJECT.source_id
    assert repository is not None
    world.projects.sources[repository] = SourceRef(
        repository, "git", "acme/payments", frozenset({PROJECT.project_id, second})
    )
    request = SessionStartRequest(host_kind="claude-code", remote="github.com/acme/payments", project_id=second)
    started = await world.sessions.start(device_principal(), request)
    assert (started.session.project_id, started.session.source_id) == (second, repository)


async def test_the_project_note_reads_where_its_live_sessions_work() -> None:
    world = World()
    source = survey_source(world, PROJECT.project_id)
    section = WorkPlace(source_id=source, part_kind=PartKind.SECTION, part_label="Market sizing/Germany")
    await world.sessions.start(device_principal(), SessionStartRequest(host_kind="mcp:claude-ai", place=section))
    await world.sessions.start(
        device_principal(), SessionStartRequest(host_kind="mcp:chatgpt", project_id=PROJECT.project_id)
    )
    ended = (await world.start("host-ended")).session
    await world.sessions.end(session_principal(ended.id), ended.id, reason=EndReason.HOST_END)
    places = await world.api.live_places(ORG_ID, PROJECT.project_id)
    survey = {"id": encode("src", source), "kind": "documents", "name": "Market survey 2026"}
    # The ChatGPT session named only its project, so it works in the project's first bound source, with no part.
    assert places == [
        {"source": survey, "part": None},
        {"source": survey, "part": {"kind": "section", "label": "Market sizing/Germany"}},
    ]
    assert await world.api.live_places(ORG_ID, uuid.uuid4()) == []
