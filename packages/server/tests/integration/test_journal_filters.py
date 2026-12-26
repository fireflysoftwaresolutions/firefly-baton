"""``listJournalEntries``' session and path filters on PostgreSQL 17, combined with a project and a type as the
console and the scenarios read them: entries recorded the way a command records them (``Journal.record`` on the
project's chain, attributed to a session, naming the paths they touch) are found by their session and by each path
they name, and not by another session or another path.

The path filter is also read through ``ListJournalEntriesHandler`` as the API reads it: AC-48 as written (a folder
followed by ``/**``), another glob refused, and the project's path case followed (a case-sensitive project's keys are
the paths as written, an insensitive project's are casefolded)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.paths import path_key
from baton_protocol.problems import ProblemType
from baton_server.journal.adapters.persistence import (
    ChainRepository,
    CheckpointRepository,
    JournalRepository,
    RetentionRepository,
    TextRepository,
)
from baton_server.journal.application.api import Journal
from baton_server.journal.application.bodies import JournalBodies
from baton_server.journal.application.commands import ListJournalEntries
from baton_server.journal.application.handlers import ListJournalEntriesHandler
from baton_server.journal.application.ports import CheckpointSink, EntryQuery, Readers
from baton_server.journal.application.services import CheckpointWriter, JournalService
from baton_server.journal.domain.verification import Checkpoint
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft, PathMention
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.web.support import FakeReferences

PAGE = PageRequest(limit=200)


@pytest.fixture
async def journal(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(
        baton,
        JournalRepository,
        ChainRepository,
        TextRepository,
        CheckpointRepository,
        RetentionRepository,
        PostgresDatabaseClock,
    ) as started:
        yield started


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "journal")


async def record(org: Any, session_id: uuid.UUID, *drafts: EntryDraft) -> None:
    journal = Journal(JournalRepository(), PostgresDatabaseClock())
    attribution = Attribution(org.id, TrustLevel.DEVICE_HOOK, member_id=org.member_id, session_id=session_id)

    async def write() -> None:
        await journal.record(
            org.id, ChainRef.project(org.project_id), list(drafts), attribution, project_id=org.project_id
        )

    await in_unit(settings(org), write)


async def listed(org: Any, query: EntryQuery) -> list[str]:
    found = await in_unit(settings(org), lambda: ChainRepository().entries(org.id, query, PAGE), read_only=True)
    return [entry.type for entry in found.items]


def mention(org: Any, path: str, role: str) -> PathMention:
    return PathMention(org.source_id, path, path, role)


async def test_entries_are_found_by_their_session_with_a_project_and_a_type(
    journal: ApplicationContext, organization: Any
) -> None:
    mine, other = uuid.uuid4(), uuid.uuid4()
    await record(organization, other, EntryDraft("claim.granted", "claim", uuid.uuid4(), {"mode": "exclusive"}))
    await record(
        organization,
        mine,
        EntryDraft("claim.granted", "claim", uuid.uuid4(), {"mode": "exclusive"}),
        EntryDraft("claim.released", "claim", uuid.uuid4(), {"reason": "done"}),
    )

    found = await listed(
        organization, EntryQuery(project_id=organization.project_id, session_id=mine, type_prefixes=("claim.granted",))
    )

    assert found == ["claim.granted"]
    assert await listed(organization, EntryQuery(session_id=mine)) == ["claim.released", "claim.granted"]


async def test_entries_are_found_by_each_path_they_name_with_a_project_and_a_type(
    journal: ApplicationContext, organization: Any
) -> None:
    session = uuid.uuid4()
    decided = EntryDraft(
        "edit.inside_foreign_claim",
        "session",
        session,
        {"path": "src/api/users.py", "decision": "denied"},
        paths=(mention(organization, "src/api/users.py", "edited"),),
    )
    committed = EntryDraft(
        "result.recorded",
        "result",
        uuid.uuid4(),
        {"kind": "commit"},
        paths=(mention(organization, "src/b.py", "committed"), mention(organization, "src/c.py", "committed")),
    )
    await record(organization, session, decided, committed)

    project = organization.project_id
    users = await listed(
        organization,
        EntryQuery(project_id=project, path_key="src/api/users.py", type_prefixes=("edit.inside_foreign_claim",)),
    )
    second_path = await listed(
        organization, EntryQuery(project_id=project, path_key="src/c.py", type_prefixes=("result.recorded",))
    )
    elsewhere = await listed(organization, EntryQuery(project_id=project, path_key="src/d.py"))

    assert users == ["edit.inside_foreign_claim"]
    assert second_path == ["result.recorded"]
    assert elsewhere == []


async def test_a_path_finds_the_entries_naming_its_folders_and_the_paths_under_it(
    journal: ApplicationContext, organization: Any
) -> None:
    session = uuid.uuid4()
    moved = EntryDraft(
        "source.paths_moved",
        "source",
        organization.source_id,
        {"count": 1},
        paths=(mention(organization, "src/api", "moved_from"),),
    )
    edited = EntryDraft(
        "edit.done", "session", session, {"tool": "Edit"}, paths=(mention(organization, "src/api/users.py", "edited"),)
    )
    neighbor = EntryDraft(
        "edit.done", "session", session, {"tool": "Edit"}, paths=(mention(organization, "src/apiary.py", "edited"),)
    )
    await record(organization, session, moved, edited, neighbor)

    project = organization.project_id
    by_file = await listed(organization, EntryQuery(project_id=project, path_key="src/api/users.py"))
    by_folder = await listed(organization, EntryQuery(project_id=project, path_key="src/api"))

    assert by_file == ["edit.done", "source.paths_moved"]  # the file, and the folder it is in
    assert by_folder == ["edit.done", "source.paths_moved"]  # the folder, and the file under it; not src/apiary.py


class Policies(Readers):
    """Portfolio's side of the read: the projects whose path case is sensitive (an admin sees every project)."""

    def __init__(self, *sensitive: uuid.UUID) -> None:
        self.sensitive = frozenset(sensitive)

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        return frozenset()

    async def item_id(self, org_id: uuid.UUID, human_id: str) -> uuid.UUID | None:
        return None

    async def case_sensitive(self, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        return project_id in self.sensitive


class NoSink(CheckpointSink):
    """A read writes no checkpoint, so it never reaches the sink."""

    async def write(self, checkpoint: Checkpoint) -> str:
        raise AssertionError("a journal read wrote a checkpoint")

    async def read_all(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> Sequence[Checkpoint]:
        raise AssertionError("a journal read read the sink")

    async def healthy(self) -> bool:
        return True


def list_handler(readers: Readers) -> ListJournalEntriesHandler:
    clock = PostgresDatabaseClock()
    sink = NoSink()
    service = JournalService(
        ChainRepository(),
        TextRepository(),
        CheckpointRepository(),
        sink,
        RetentionRepository(),
        CheckpointWriter(CheckpointRepository(), sink, clock),
        clock,
        readers=readers,
    )
    return ListJournalEntriesHandler(service, JournalBodies(FakeReferences(), TextRepository()))


def admin(org: Any) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.JOURNAL_READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        org_role=OrgRole.ADMIN,
    )


async def edits(org: Any, paths: Sequence[str], *, case_sensitive: bool) -> None:
    """One ``edit.done`` per path, each in its own unit (so a later one is newer), keyed as the project's policy
    keys it."""
    for path in paths:
        key = "/".join(path_key(path, case_sensitive=case_sensitive))
        mentioned = PathMention(org.source_id, path, key, "edited")
        draft = EntryDraft("edit.done", "session", uuid.uuid4(), {"tool": "Edit", "path": path}, paths=(mentioned,))
        await record(org, uuid.uuid4(), draft)


async def read(org: Any, readers: Readers, path: str, **filters: Any) -> list[str]:
    """The paths of the entries ``listJournalEntries`` answers for ``path``, in the order it answers them."""
    query = ListJournalEntries(admin(org), path=path, **filters)
    body = await in_unit(settings(org), lambda: list_handler(readers).do_handle(query), read_only=True)
    return [item["payload"]["path"] for item in body["items"]]


async def test_ac_48_a_folder_followed_by_a_glob_finds_the_paths_under_it_newest_first(
    journal: ApplicationContext, organization: Any
) -> None:
    await edits(organization, ["src/api/users.py", "src/api/v2/x.py", "docs/a.md"], case_sensitive=False)
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=30)

    found = await read(
        organization, Policies(), "src/api/**", project_id=organization.project_id, since=since, limit=50
    )

    assert found == ["src/api/v2/x.py", "src/api/users.py"]


async def test_a_glob_other_than_a_trailing_folder_glob_is_refused_as_an_invalid_path(
    journal: ApplicationContext, organization: Any
) -> None:
    for path in ("src/*.py", "src/**/users.py", "**"):
        with pytest.raises(ValidationFailed) as refused:
            await read(organization, Policies(), path, project_id=organization.project_id)
        assert refused.value.slug is ProblemType.INVALID_PATH, path
        assert refused.value.extensions["errors"] == [{"pointer": "/query/path", "message": "glob"}], path


async def test_a_case_sensitive_project_reads_only_the_path_as_written(
    journal: ApplicationContext, organization: Any
) -> None:
    await edits(organization, ["src/Api/Users.py", "src/api/users.py"], case_sensitive=True)
    policies = Policies(organization.project_id)
    project = organization.project_id

    assert await read(organization, policies, "src/Api/Users.py", project_id=project) == ["src/Api/Users.py"]
    assert await read(organization, policies, "src/Api/**", project_id=project) == ["src/Api/Users.py"]
    assert await read(organization, policies, "src/api", project_id=project) == ["src/api/users.py"]


async def test_a_read_naming_no_project_finds_a_case_sensitive_projects_path_as_written(
    journal: ApplicationContext, organization: Any
) -> None:
    await edits(organization, ["src/Api/Users.py"], case_sensitive=True)

    found = await read(organization, Policies(organization.project_id), "src/Api/Users.py")

    assert found == ["src/Api/Users.py"]
