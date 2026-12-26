"""The portfolio context's repositories against its ports, in units of a started pyfly context, on the real schema:
projects with their unique key and visible list, sources found or created once, bindings whose prefixes the database
keeps disjoint, grants, note sections and policies whose versions are checked, and initiatives with their workstreams.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime as dt
import secrets
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext
from sqlalchemy import event
from sqlalchemy.engine import Engine

from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.portfolio.adapters.persistence.portfolio import (
    SqlBindings,
    SqlDeliveryPolicies,
    SqlGrants,
    SqlInitiatives,
    SqlNotes,
    SqlPolicies,
    SqlProjects,
    SqlSources,
)
from baton_server.portfolio.application.ports import (
    BindingRepository,
    BoundProject,
    DeliveryPolicyRepository,
    DuplicateRecord,
    GrantRepository,
    InitiativeQuery,
    InitiativeRepository,
    NoteRepository,
    PolicyDocument,
    PolicyRepository,
    ProjectAccessRow,
    ProjectHistory,
    ProjectQuery,
    ProjectRepository,
    SourceRepository,
)
from baton_server.portfolio.domain.access import ProjectGrant
from baton_server.portfolio.domain.delivery import DeliveryPolicy, document_sha256
from baton_server.portfolio.domain.initiatives import Initiative, Workstream, WorkstreamState
from baton_server.portfolio.domain.notes import NoteSection, SectionName
from baton_server.portfolio.domain.policies import PolicyVersion
from baton_server.portfolio.domain.projects import Project, ProjectStatus, Visibility
from baton_server.portfolio.domain.sources import Binding, BindingOverlap, Source, SourceKind
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence import positions
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = (
    SqlProjects,
    SqlSources,
    SqlBindings,
    SqlGrants,
    SqlNotes,
    SqlInitiatives,
    SqlPolicies,
    SqlDeliveryPolicies,
)
T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)

projects = SqlProjects()
texts = TextRepository()


@pytest.fixture
async def portfolio(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=4) as context:
        yield context


@contextlib.contextmanager
def captured() -> Iterator[list[str]]:
    """The statements sent while the block runs."""
    sent: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        sent.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield sent
    finally:
        event.remove(Engine, "before_cursor_execute", record)


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "portfolio")


async def stored(org: Any, field: str, body: str) -> TextField:
    text = StoredText.commit(uuid.uuid4(), TextField(field, body, org.member_id))
    await texts.add(org.id, text)
    return TextField(field, body, org.member_id, text_id=text.id, commitment=text.commitment)


def project_of(org: Any, key: str, *, name: str = "Repo") -> Project:
    return Project(uuid.uuid4(), org.id, key, name, org.team_id, Visibility.ORGANIZATION, T0, tags=["api"])


def test_the_context_binds_every_portfolio_port_to_its_repository(portfolio: ApplicationContext) -> None:
    ports = {
        ProjectRepository: SqlProjects,
        ProjectHistory: SqlProjects,
        SourceRepository: SqlSources,
        BindingRepository: SqlBindings,
        GrantRepository: SqlGrants,
        NoteRepository: SqlNotes,
        InitiativeRepository: SqlInitiatives,
        PolicyRepository: SqlPolicies,
        DeliveryPolicyRepository: SqlDeliveryPolicies,
    }
    assert {port: type(portfolio.get_bean(port)) for port in ports} == ports


async def test_a_project_key_is_unique_and_the_save_checks_its_version(portfolio: Any, organization: Any) -> None:
    project = project_of(organization, f"{organization.slug}/api")
    await in_unit(settings(organization), lambda: projects.add(project))
    with pytest.raises(DuplicateRecord):
        await in_unit(settings(organization), lambda: projects.add(project_of(organization, project.key)))
    project.name, project.version = "API", 2
    await in_unit(settings(organization), lambda: projects.save(project, based_on=1))
    with pytest.raises(StaleVersion):
        await in_unit(settings(organization), lambda: projects.save(project, based_on=1))
    found = await in_unit(settings(organization), lambda: projects.get_by_key(organization.id, project.key))
    assert found == project


async def as_of(baton: Any, org: Any, read: Any, *, position: int | None = None) -> Any:
    """``read`` in one ``REPEATABLE READ READ ONLY`` unit at ``position`` (the head when None)."""
    if position is None:
        async with baton.connect() as connection:
            position = int(
                await connection.fetchval(
                    "SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", org.id
                )
            )

    async def snapshot() -> Any:
        async with unit_session() as session:
            moment = await positions.resolve(session, org.id, position)
        return await read(moment)

    return await in_unit(settings(org), snapshot, snapshot=True)


async def test_a_project_reads_as_of_a_position_with_its_settings_team_and_archive_then(
    baton: Any, portfolio: Any, organization: Any
) -> None:
    project = project_of(organization, f"{organization.slug}/survey", name="Field survey")
    await in_unit(settings(organization), lambda: projects.add(project))
    created = await as_of(baton, organization, lambda moment: projects.get(organization.id, project.id, moment=moment))
    async with baton.connect() as connection:
        then = int(
            await connection.fetchval(
                "SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", organization.id
            )
        )

    async def archive() -> None:
        reason = await stored(organization, "reason", "The survey closed in November")
        project.name, project.time_zone, project.open_to_take_default = "Field survey 2026", "Europe/Madrid", True
        project.status, project.archived_at, project.archived_from_status = (
            ProjectStatus.ARCHIVED,
            T0,
            ProjectStatus.ACTIVE,
        )
        project.archived_reason = reason
        project.archived_by = Attribution(organization.id, TrustLevel.CONSOLE, member_id=organization.member_id)
        project.version = 2
        await projects.save(project, based_on=1)

    await in_unit(settings(organization), archive)
    past = await as_of(
        baton, organization, lambda moment: projects.get(organization.id, project.id, moment=moment), position=then
    )
    now = await as_of(baton, organization, lambda moment: projects.get(organization.id, project.id, moment=moment))
    before = await as_of(
        baton,
        organization,
        lambda moment: projects.get(organization.id, project.id, moment=moment),
        position=then - 1,
    )
    assert past == created
    assert past is not None
    assert (past.name, past.status, past.time_zone, past.archived_reason, past.version) == (
        "Field survey",
        ProjectStatus.ACTIVE,
        None,
        None,
        1,
    )
    assert now == project  # the archive's fields, its reason and who archived it
    assert before is None  # it did not exist one position earlier


async def test_projects_list_only_visible_ones_by_key_matching_text_and_tag(portfolio: Any, organization: Any) -> None:
    made = [
        project_of(organization, f"{organization.slug}/{name}", name=name.title()) for name in ("web", "core", "docs")
    ]
    made[2].tags = ["handbook"]

    async def add() -> None:
        for project in made:
            await projects.add(project)

    await in_unit(settings(organization), add)
    visible = frozenset({made[0].id, made[1].id, made[2].id})
    first = await in_unit(
        settings(organization), lambda: projects.list(organization.id, ProjectQuery(visible), PageRequest(limit=2))
    )
    rest = await in_unit(
        settings(organization),
        lambda: projects.list(organization.id, ProjectQuery(visible), PageRequest.of(2, first.next_cursor)),
    )
    hidden = await in_unit(
        settings(organization),
        lambda: projects.list(organization.id, ProjectQuery(frozenset({made[0].id})), PageRequest(limit=10)),
    )
    by_text = await in_unit(
        settings(organization),
        lambda: projects.list(organization.id, ProjectQuery(visible, text="COR"), PageRequest(limit=10)),
    )
    by_tag = await in_unit(
        settings(organization),
        lambda: projects.list(organization.id, ProjectQuery(visible, tag="handbook"), PageRequest(limit=10)),
    )
    assert [p.name for p in [*first.items, *rest.items]] == ["Core", "Docs", "Web"]
    assert [p.id for p in hidden.items] == [made[0].id]
    assert [p.name for p in by_text.items] == ["Core"]
    assert [p.name for p in by_tag.items] == ["Docs"]


async def test_concurrent_first_uses_of_a_source_agree_on_one_row(portfolio: Any, organization: Any) -> None:
    sources = SqlSources()
    url = f"github.com/{organization.slug}/{secrets.token_hex(4)}"

    def source() -> Source:
        return Source(uuid.uuid4(), organization.id, SourceKind.GIT, url, f"https://{url}", T0)

    found = await asyncio.gather(*(in_unit(settings(organization), lambda: sources.ensure(source())) for _ in range(4)))
    assert len({item.id for item in found}) == 1


async def test_bindings_of_one_source_never_overlap(portfolio: Any, organization: Any) -> None:
    """AC-470: A source is split between projects only by disjoint prefixes."""
    bindings = SqlBindings()
    other = project_of(organization, f"{organization.slug}/other")
    await in_unit(settings(organization), lambda: projects.add(other))

    def binding(project: uuid.UUID, prefix: str, minute: int) -> Binding:  # created a minute apart: one order
        return Binding(
            uuid.uuid4(), organization.id, project, organization.source_id, prefix, T0 + dt.timedelta(minutes=minute)
        )

    await in_unit(settings(organization), lambda: bindings.add(binding(organization.project_id, "services/api", 0)))
    await in_unit(settings(organization), lambda: bindings.add(binding(other.id, "services/web", 1)))
    with pytest.raises(BindingOverlap):
        await in_unit(settings(organization), lambda: bindings.add(binding(other.id, "services", 2)))
    live = await in_unit(
        settings(organization), lambda: bindings.live_for_source(organization.id, organization.source_id)
    )
    assert [b.path_prefix for b in live] == ["services/api", "services/web"]
    assert {b.normalized_url for b in live} == {f"github.com/{organization.slug}/repo"}
    live[0].unbound_at = T0 + dt.timedelta(days=1)
    await in_unit(settings(organization), lambda: bindings.save(live[0]))
    await in_unit(settings(organization), lambda: bindings.add(binding(other.id, "services/api/v2", 3)))  # free again
    of_project = await in_unit(settings(organization), lambda: bindings.live_for_project(organization.id, other.id))
    assert [bound.binding.path_prefix for bound in of_project] == ["services/web", "services/api/v2"]


async def test_a_source_reads_with_its_live_bindings_and_their_projects_in_one_statement(
    portfolio: Any, organization: Any
) -> None:
    """A check's paths need the source, its live bindings and their projects: one statement answers all three, a
    binding once unbound left out, and a source with no live binding still answers with none."""
    bindings, sources = SqlBindings(), SqlSources()
    web = project_of(organization, f"{organization.slug}/web", name="Web")
    docs = project_of(organization, f"{organization.slug}/docs", name="Docs")
    url = f"github.com/{organization.slug}/{secrets.token_hex(4)}"
    alone = Source(uuid.uuid4(), organization.id, SourceKind.GIT, url, f"https://{url}", T0)

    def binding(project: uuid.UUID, prefix: str, minute: int) -> Binding:
        return Binding(
            uuid.uuid4(), organization.id, project, organization.source_id, prefix, T0 + dt.timedelta(minutes=minute)
        )

    async def build() -> None:
        await projects.add(web)
        await projects.add(docs)
        await sources.ensure(alone)
        await bindings.add(binding(web.id, "services/web", 0))
        await bindings.add(binding(organization.project_id, "services/api", 1))
        unbound = binding(docs.id, "docs", 2)
        await bindings.add(unbound)
        unbound.unbound_at = T0 + dt.timedelta(days=1)
        await bindings.save(unbound)

    await in_unit(settings(organization), build)
    with captured() as sent:
        found = await in_unit(
            settings(organization), lambda: bindings.live_with_source(organization.id, organization.source_id)
        )
    without = await in_unit(settings(organization), lambda: bindings.live_with_source(organization.id, alone.id))
    unknown = await in_unit(settings(organization), lambda: bindings.live_with_source(organization.id, uuid.uuid4()))

    assert found is not None
    assert without is not None
    assert sum(1 for statement in sent if "baton.source" in statement or "baton.projects" in statement) == 1
    assert (found.source.id, found.source.normalized_url) == (
        organization.source_id,
        f"github.com/{organization.slug}/repo",
    )
    assert [(b.path_prefix, b.project_id) for b in found.bindings] == [
        ("services/api", organization.project_id),
        ("services/web", web.id),
    ]
    assert found.projects == {
        organization.project_id: BoundProject(
            ProjectAccessRow(
                organization.project_id, organization.team_id, Visibility.ORGANIZATION, ProjectStatus.ACTIVE
            ),
            "Repo",
        ),
        web.id: BoundProject(
            ProjectAccessRow(web.id, organization.team_id, Visibility.ORGANIZATION, ProjectStatus.ACTIVE), "Web"
        ),
    }
    assert (without.source.id, list(without.bindings), dict(without.projects)) == (alone.id, [], {})
    assert unknown is None


async def test_a_grant_is_put_replaced_and_removed(portfolio: Any, organization: Any) -> None:
    grants = SqlGrants()
    grant = ProjectGrant(
        organization.id,
        organization.project_id,
        organization.member_id,
        ProjectRole.CONTRIBUTOR,
        organization.member_id,
        T0,
    )
    await in_unit(settings(organization), lambda: grants.put(grant))
    upgraded = ProjectGrant(
        organization.id,
        organization.project_id,
        organization.member_id,
        ProjectRole.MAINTAINER,
        organization.member_id,
        T0,
    )
    await in_unit(settings(organization), lambda: grants.put(upgraded))
    found = await in_unit(settings(organization), lambda: grants.for_project(organization.id, organization.project_id))
    removed = await in_unit(
        settings(organization), lambda: grants.remove(organization.id, organization.project_id, organization.member_id)
    )
    assert found == [upgraded]
    assert removed is True


async def test_a_grant_keeps_the_reason_of_its_latest_change_now_and_as_of_a_position(
    baton: Any, portfolio: Any, organization: Any
) -> None:
    """Every read gives the reason the grant was given with: a replacement's own reason from then on, the first one
    as of a position before it."""
    grants = SqlGrants()
    member, project = organization.member_id, organization.project_id

    async def give(role: ProjectRole, reason: str) -> ProjectGrant:
        why = await stored(organization, "reason", reason)
        grant = ProjectGrant(organization.id, project, member, role, member, T0, reason=why)
        await grants.put(grant)
        return grant

    first = await in_unit(settings(organization), lambda: give(ProjectRole.VIEWER, "Follows the survey for Finance"))
    async with baton.connect() as connection:
        then = int(
            await connection.fetchval(
                "SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", organization.id
            )
        )
    latest = await in_unit(settings(organization), lambda: give(ProjectRole.CONTRIBUTOR, "Codes the survey answers"))
    one = await in_unit(settings(organization), lambda: grants.get(organization.id, project, member))
    listed = await in_unit(settings(organization), lambda: grants.for_project(organization.id, project))
    mine = await in_unit(settings(organization), lambda: grants.for_member(organization.id, member))
    past = await as_of(
        baton,
        organization,
        lambda moment: grants.for_project(organization.id, project, moment=moment),
        position=then,
    )
    assert latest.reason is not None
    assert (one, listed, mine) == (latest, [latest], [latest])
    assert past == [first]


async def test_a_note_section_written_meanwhile_is_a_stale_version(portfolio: Any, organization: Any) -> None:
    notes = SqlNotes()
    writer = Attribution(
        organization.id,
        TrustLevel.CONSOLE,
        member_id=organization.member_id,
        device_label=DeviceLabel.WEB_CONSOLE,
    )

    async def section(body: str, version: int) -> NoteSection:
        return NoteSection(
            organization.id,
            organization.project_id,
            SectionName.PURPOSE,
            await stored(organization, "note", body),
            version,
            T0,
            updated_by=writer,
        )

    first = await in_unit(settings(organization), lambda: section("why", 1))
    await in_unit(settings(organization), lambda: notes.add(first))
    with pytest.raises(StaleVersion) as raised:
        await in_unit(settings(organization), lambda: notes.add(first))  # version 1 is stored already
    assert raised.value.current_version == 1
    links = await in_unit(settings(organization), lambda: section("links", 1))
    links.section = SectionName.LINKS
    await in_unit(settings(organization), lambda: notes.add(links))
    found = await in_unit(settings(organization), lambda: notes.sections(organization.id, organization.project_id))
    assert [s.section for s in found] == [SectionName.PURPOSE, SectionName.LINKS]
    assert (found[0].text.text, found[0].updated_by) == ("why", writer)


async def test_policy_versions_list_newest_first_and_a_taken_version_is_stale(
    portfolio: Any, organization: Any
) -> None:
    policies = SqlPolicies()
    creator = Attribution(
        organization.id, TrustLevel.DEVICE_CLI, member_id=organization.member_id, agent_id=organization.agent_id
    )

    async def version(n: int) -> PolicyVersion:
        return PolicyVersion(
            organization.id,
            organization.project_id,
            n,
            {"enforcement": "advise", "n": n},
            T0,
            id=uuid.uuid4(),
            reason=await stored(organization, "reason", f"v{n}"),
            created_by=creator,
            stored=True,
        )

    async def add_all() -> None:
        for n in (2, 3, 4):
            await policies.add(await version(n))

    await in_unit(settings(organization), add_all)
    current = await in_unit(settings(organization), lambda: policies.current(organization.id, organization.project_id))
    first = await in_unit(
        settings(organization),
        lambda: policies.versions(organization.id, organization.project_id, PageRequest(limit=2)),
    )
    rest = await in_unit(
        settings(organization),
        lambda: policies.versions(organization.id, organization.project_id, PageRequest.of(2, first.next_cursor)),
    )
    defaults = await in_unit(settings(organization), lambda: policies.current(organization.id, None))
    assert current is not None
    stored_current = current
    assert (stored_current.version, stored_current.created_by) == (4, creator)
    assert [v.version for v in [*first.items, *rest.items]] == [4, 3, 2]
    assert defaults is None
    with pytest.raises(StaleVersion):
        # another writer's version 4, under its own id: the version is taken
        await in_unit(
            settings(organization), lambda: policies.add(dataclasses.replace(stored_current, id=uuid.uuid4()))
        )


async def test_the_current_defaults_and_overrides_of_a_project_read_in_one_statement(
    portfolio: Any, organization: Any
) -> None:
    """An effective policy is the organization's highest defaults version under the project's highest overrides:
    one statement reads both, another project's overrides never among them."""
    policies = SqlPolicies()
    other = project_of(organization, f"{organization.slug}/other")
    creator = Attribution(organization.id, TrustLevel.DEVICE_CLI, member_id=organization.member_id)

    async def version(project: uuid.UUID | None, n: int) -> PolicyVersion:
        document = {"lease_minutes": 10 * n, "of": str(project)}
        reason = await stored(organization, "reason", f"v{n}")
        return PolicyVersion(
            organization.id, project, n, document, T0, id=uuid.uuid4(), reason=reason, created_by=creator, stored=True
        )

    never = await in_unit(
        settings(organization), lambda: policies.current_documents(organization.id, organization.project_id)
    )

    async def add_all() -> None:
        await projects.add(other)
        for project, n in ((None, 2), (None, 3), (organization.project_id, 2), (other.id, 2), (other.id, 5)):
            await policies.add(await version(project, n))

    await in_unit(settings(organization), add_all)
    with captured() as sent:
        both = await in_unit(
            settings(organization), lambda: policies.current_documents(organization.id, organization.project_id)
        )
    defaults_only = await in_unit(settings(organization), lambda: policies.current_documents(organization.id, None))

    defaults = PolicyDocument(3, {"lease_minutes": 30, "of": "None"})
    assert never == (None, None)
    assert both == (defaults, PolicyDocument(2, {"lease_minutes": 20, "of": str(organization.project_id)}))
    assert defaults_only == (defaults, None)
    assert sum(1 for statement in sent if "baton.policies" in statement) == 1


async def test_a_delivery_policy_reads_back_with_the_digest_of_its_document(portfolio: Any, organization: Any) -> None:
    delivery = SqlDeliveryPolicies()
    document = {"versioning": "calver", "gate": "local-ci"}

    async def add() -> DeliveryPolicy:
        policy = DeliveryPolicy(
            uuid.uuid4(),
            organization.id,
            organization.project_id,
            None,
            1,
            document,
            document_sha256(document),
            T0,
            await stored(organization, "reason", "first"),
            False,
        )
        await delivery.add(policy)
        return policy

    policy = await in_unit(settings(organization), add)
    found = await in_unit(
        settings(organization), lambda: delivery.current(organization.id, project_id=organization.project_id)
    )
    assert found == policy


async def test_initiatives_follow_their_live_member_projects_and_list_by_name(
    portfolio: Any, organization: Any
) -> None:
    initiatives = SqlInitiatives()

    async def add() -> list[Initiative]:
        made = [
            Initiative(
                uuid.uuid4(),
                organization.id,
                f"init-{n}-{secrets.token_hex(3)}",
                name,
                T0,
                goal=await stored(organization, "goal", f"g{n}"),
            )
            for n, name in enumerate(("Billing", "Atlas"))
        ]
        for initiative in made:
            await initiatives.add(initiative)
            await initiatives.add_workstream(
                Workstream(organization.id, initiative.id, organization.project_id, T0, state=WorkstreamState.ACTIVE)
            )
        return made

    made = await in_unit(settings(organization), add)
    with pytest.raises(DuplicateRecord):
        await in_unit(
            settings(organization),
            lambda: initiatives.add(Initiative(uuid.uuid4(), organization.id, made[0].slug, "Again", T0)),
        )
    visible = frozenset({organization.project_id})
    listed = await in_unit(
        settings(organization),
        lambda: initiatives.list(organization.id, InitiativeQuery(visible), PageRequest(limit=10)),
    )
    invisible = await in_unit(
        settings(organization),
        lambda: initiatives.list(organization.id, InitiativeQuery(frozenset({uuid.uuid4()})), PageRequest(limit=10)),
    )
    found_stream = await in_unit(
        settings(organization), lambda: initiatives.workstream(organization.id, made[1].id, organization.project_id)
    )
    assert found_stream is not None
    stream = found_stream
    stream.left_at, stream.version = T0 + dt.timedelta(days=2), 2
    await in_unit(settings(organization), lambda: initiatives.save_workstream(stream, based_on=1))
    live = await in_unit(settings(organization), lambda: initiatives.memberships(organization.id))
    assert [i.name for i in listed.items] == ["Atlas", "Billing"]
    goal = listed.items[1].goal
    assert goal is not None
    assert goal.text == "g0"
    assert list(invisible.items) == []
    assert [initiative for initiative, project in live if project == organization.project_id] == [made[0].id]


async def test_a_project_stays_locked_until_the_unit_ends(baton: Any, portfolio: Any, organization: Any) -> None:
    import asyncpg

    async def hold() -> bool:
        await projects.lock(organization.id, organization.project_id)
        async with baton.connect("baton_app") as other, other.transaction():
            await other.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
            try:
                await other.execute(
                    "SELECT 1 FROM baton.projects WHERE org_id = $1 AND id = $2 FOR UPDATE NOWAIT",
                    organization.id,
                    organization.project_id,
                )
            except asyncpg.LockNotAvailableError:
                return True
        return False

    assert await in_unit(settings(organization), hold) is True
