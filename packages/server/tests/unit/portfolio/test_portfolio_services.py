"""Portfolio use cases: who may do what (OQ-18, R22.2), what the journal records, texts stored once."""

import dataclasses
import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import Entry
from baton_server.portfolio.application.api import PortfolioApi, SourceBinding
from baton_server.portfolio.application.bodies import generated_body
from baton_server.portfolio.application.ports import NoteFacts, unique_places
from baton_server.portfolio.application.services import (
    PortfolioDeps,
    PortfolioService,
    ProjectChangesInput,
    ProjectRegistration,
)
from baton_server.portfolio.domain.notes import SectionName
from baton_server.portfolio.domain.sources import BindingOverlap
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, StaleVersion, ValidationFailed
from baton_server.shared.kernel.events import ChainKind
from baton_server.shared.kernel.principal import (
    ALL_SCOPES,
    OrgRole,
    Principal,
    PrincipalKind,
    ProjectRole,
    Scope,
    Surface,
)
from packages.server.tests.unit.portfolio.fakes import (
    FakeDirectory,
    FixedNoteFacts,
    MemoryBindings,
    MemoryDeliveryPolicies,
    MemoryGrants,
    MemoryInitiatives,
    MemoryNotes,
    MemoryPolicies,
    MemoryProjects,
    MemorySources,
    journal,
)

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ARCHIVE_WHY = "the study is published and nothing is left open"
CONSOLE_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-c0e5011e0001")
PAYMENTS_TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000aa")
WEB_TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000bb")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")  # lead of payments
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")  # member of payments
CARL = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")  # lead of web
ROOT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000d0d0")  # organization admin
REASON = "agreed in the planning meeting"


def principal(
    member: uuid.UUID, *, role: OrgRole = OrgRole.MEMBER, scopes: frozenset[Scope] = ALL_SCOPES, step_up: bool = False
) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=scopes,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member,
        org_role=role,
        step_up_until=dt.datetime(2026, 12, 21, 11, 0, tzinfo=dt.UTC) if step_up else None,
        console_session_id=CONSOLE_SESSION,
    )


class Harness:
    def __init__(self) -> None:
        self.journal, self.memory, self.clock = journal()
        self.directory = FakeDirectory()
        for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARL, "Carl"), (ROOT, "Root")):
            self.directory.person(member, name)
        self.directory.join(ANA, PAYMENTS_TEAM, "lead")
        self.directory.join(BEN, PAYMENTS_TEAM, "member")
        self.directory.join(CARL, WEB_TEAM, "lead")
        self.directory.teams = {PAYMENTS_TEAM: "Payments", WEB_TEAM: "Web"}
        self.directory.default = PAYMENTS_TEAM
        self.sources = MemorySources()
        self.projects = MemoryProjects()
        self.notes = MemoryNotes()
        self.initiatives = MemoryInitiatives()
        self.delivery = MemoryDeliveryPolicies()
        self.facts = FixedNoteFacts()
        self.service = PortfolioService(
            PortfolioDeps(
                projects=self.projects,
                sources=self.sources,
                bindings=MemoryBindings(self.sources),
                grants=MemoryGrants(),
                notes=self.notes,
                initiatives=self.initiatives,
                policies=MemoryPolicies(),
                delivery=self.delivery,
                directory=self.directory,
                journal=self.journal,
                clock=self.clock,
                note_facts=self.facts,
            )
        )

    async def register(
        self,
        key: str = "acme/payments",
        *,
        team: uuid.UUID = PAYMENTS_TEAM,
        visibility: str = "organization",
        by: uuid.UUID = ANA,
    ) -> uuid.UUID:
        view = await self.service.register_project(
            principal(by), ProjectRegistration(key=key, name=key.split("/")[-1], team_id=team, visibility=visibility)
        )
        return view.project.id

    def entries(self, entry_type: str) -> list[Entry]:
        return [
            entry for entries in self.memory.entries_by_chain.values() for entry in entries if entry.type == entry_type
        ]


@pytest.fixture
def harness() -> Harness:
    return Harness()


# Projects ----------------------------------------------------------------------------------------------------------


async def test_a_lead_of_the_owning_team_registers_a_project_on_its_own_chain(harness: Harness) -> None:
    """AC-319 (in part: member and other-team refusals, maintainer role): Team leads create projects for their teams."""
    project_id = await harness.register()
    (entry,) = harness.entries("project.registered")
    chain = harness.memory.chain_refs[entry.chain_id]
    assert (chain.kind, chain.owner_id) == (ChainKind.PROJECT, project_id)
    assert entry.attribution.member_id == ANA


async def test_a_member_who_does_not_lead_the_team_cannot_register_its_project(harness: Harness) -> None:
    with pytest.raises(Forbidden):
        await harness.register(by=BEN)


async def test_a_project_without_a_team_goes_to_the_default_team(harness: Harness) -> None:
    view = await harness.service.register_project(
        principal(ROOT, role=OrgRole.ADMIN), ProjectRegistration(key="_local/notes", name="Notes")
    )
    assert view.project.team_id == PAYMENTS_TEAM
    assert view.team_name == "Payments"


async def test_a_team_project_is_invisible_to_other_teams(harness: Harness) -> None:
    project_id = await harness.register(visibility="team")
    with pytest.raises(NotFound):
        await harness.service.project(principal(CARL), project_id)
    assert (await harness.service.project(principal(BEN), project_id)).role is ProjectRole.CONTRIBUTOR


async def test_a_viewer_reads_an_organization_project_but_cannot_change_it(harness: Harness) -> None:
    project_id = await harness.register()
    view = await harness.service.project(principal(CARL), project_id)
    assert view.role is ProjectRole.VIEWER
    with pytest.raises(Forbidden):
        await harness.service.update_project(principal(CARL), project_id, ProjectChangesInput(priority="high"), 1)


async def test_the_project_list_holds_only_visible_projects_with_the_callers_role(harness: Harness) -> None:
    await harness.register("acme/payments", visibility="team")
    await harness.register("acme/web", team=WEB_TEAM, by=CARL)
    page = await harness.service.list_projects(principal(CARL), limit=None, cursor=None)
    assert [(view.project.key, view.role) for view in page.items] == [("acme/web", ProjectRole.MAINTAINER)]


async def test_an_agent_token_without_the_work_scope_cannot_change_a_project(harness: Harness) -> None:
    project_id = await harness.register()
    with pytest.raises(Forbidden) as raised:
        await harness.service.update_project(
            principal(ANA, scopes=frozenset({Scope.READ})), project_id, ProjectChangesInput(priority="high"), 1
        )
    assert raised.value.slug is ProblemType.INSUFFICIENT_SCOPE


async def test_an_archived_project_refuses_a_note_change(harness: Harness) -> None:
    project_id = await harness.register()
    await harness.service.archive_project(principal(ANA), project_id, ARCHIVE_WHY)
    with pytest.raises(Conflict) as raised:
        await harness.service.write_note_section(
            principal(BEN), project_id, SectionName.PURPOSE, "Payments.", reason="first", based_on=None
        )
    assert raised.value.slug is ProblemType.ARCHIVED_PROJECT


# Sources and bindings ----------------------------------------------------------------------------------------------


async def test_a_bound_remote_resolves_to_its_project(harness: Harness) -> None:
    project_id = await harness.register()
    await harness.service.bind_source(principal(ANA), project_id, url="git@github.com:Acme/payments.git", kind="git")
    resolution = await harness.service.resolve(principal(BEN), remote="https://github.com/acme/payments", path=None)
    assert resolution.coordinated
    assert resolution.project is not None
    assert resolution.project.project.id == project_id


async def test_a_remote_resolves_to_its_git_source_beside_the_folder_source_named_pricing(harness: Harness) -> None:
    """AC-369: acme/market-study-eu binds the git source github.com/acme/web and the folder source "Pricing": Raj's
    remote resolves to the project and its git source, and the folder source is listed under the name that
    `--source Pricing` finds (packages/cli/tests/test_claim_sources.py)."""
    project_id = await harness.register("acme/market-study-eu")
    web = await harness.service.bind_source(principal(ANA), project_id, url="https://github.com/acme/web", kind="git")
    pricing = await harness.service.bind_source(
        principal(ANA), project_id, url="urn:baton:folder:pricing", kind="folder", name="Pricing"
    )
    resolution = await harness.service.resolve(
        principal(BEN), remote="git@github.com:acme/web.git", path="src/pricing/page.tsx"
    )
    assert resolution.project is not None
    assert resolution.project.project.id == project_id
    assert resolution.source is not None
    assert resolution.source.id == web.source.id
    listed = {
        bound.source.display_url: bound.source.id
        for bound in await harness.service.bindings(principal(BEN), project_id)
    }
    assert listed == {"https://github.com/acme/web": web.source.id, "Pricing": pricing.source.id}


async def test_a_monorepo_resolves_by_the_prefix_that_covers_the_path(harness: Harness) -> None:
    payments = await harness.register("acme/payments")
    web = await harness.register("acme/web", team=WEB_TEAM, by=CARL)
    remote = "https://github.com/acme/mono"
    await harness.service.bind_source(principal(ANA), payments, url=remote, kind="git", path_prefix="services/pay")
    await harness.service.bind_source(principal(CARL), web, url=remote, kind="git", path_prefix="web")
    resolution = await harness.service.resolve(principal(BEN), remote=remote, path="web/src/app.ts")
    assert resolution.project is not None
    assert resolution.project.project.id == web
    assert not (await harness.service.resolve(principal(BEN), remote=remote, path="docs/readme.md")).coordinated


async def test_an_overlapping_prefix_of_the_same_source_is_refused(harness: Harness) -> None:
    payments = await harness.register("acme/payments")
    web = await harness.register("acme/web", team=WEB_TEAM, by=CARL)
    remote = "https://github.com/acme/mono"
    await harness.service.bind_source(principal(ANA), payments, url=remote, kind="git", path_prefix="services")
    with pytest.raises(BindingOverlap):
        await harness.service.bind_source(principal(CARL), web, url=remote, kind="git", path_prefix="services/web")


async def test_a_projects_git_repositories_are_its_git_bindings_in_the_order_they_were_bound(
    harness: Harness,
) -> None:
    payments = await harness.register("acme/payments")
    await harness.service.bind_source(principal(ANA), payments, url="https://github.com/acme/api", kind="git")
    await harness.service.bind_source(
        principal(ANA), payments, url="https://docs.example.com/payments", kind="documents"
    )
    await harness.service.bind_source(principal(ANA), payments, url="https://github.com/acme/sdk", kind="git")
    bound = await harness.service.bindings(principal(ANA), payments)
    git = [b.source.id for b in bound if b.source.normalized_url.endswith(("acme/api", "acme/sdk"))]
    assert await PortfolioApi(harness.service).git_sources(ORG, payments) == git


async def test_a_sources_reference_names_it_and_the_projects_it_is_bound_to(harness: Harness) -> None:
    payments = await harness.register("acme/payments")
    web = await harness.register("acme/web", team=WEB_TEAM, by=CARL)
    library = "https://docs.example.com/research"
    shared = await harness.service.bind_source(
        principal(ANA), payments, url=library, kind="documents", path_prefix="pricing"
    )
    await harness.service.bind_source(principal(CARL), web, url=library, kind="documents", path_prefix="brand")
    refs = await PortfolioApi(harness.service).source_refs(ORG, [shared.source.id, uuid.UUID(int=5)])
    assert list(refs) == [shared.source.id]
    found = refs[shared.source.id]
    assert (found.kind, found.name, found.project_ids) == (
        "documents",
        shared.source.display_url,
        frozenset({payments, web}),
    )


async def test_coordination_finds_the_project_of_a_path_by_the_longest_covering_prefix(harness: Harness) -> None:
    payments = await harness.register("acme/payments")
    web = await harness.register("acme/web", team=WEB_TEAM, by=CARL)
    remote = "https://github.com/acme/mono"
    bound = await harness.service.bind_source(principal(ANA), payments, url=remote, kind="git", path_prefix="services")
    await harness.service.bind_source(principal(CARL), web, url=remote, kind="git", path_prefix="web/app")
    api = PortfolioApi(harness.service)
    source = bound.source.id
    found = await api.project_of_path(ORG, source, "web/app/src/main.ts")
    assert found == SourceBinding(web, "git", archived=False)
    assert await api.project_of_path(ORG, source, "services/pay/a.py") == SourceBinding(payments, "git", archived=False)
    assert await api.project_of_path(ORG, source, "docs/readme.md") is None
    paths = ["docs/readme.md", "web/app/src/main.ts", "services/pay/a.py"]
    assert await api.projects_of_paths(ORG, source, paths) == {  # one read of the bindings, no entry for docs/
        "web/app/src/main.ts": SourceBinding(web, "git", archived=False),
        "services/pay/a.py": SourceBinding(payments, "git", archived=False),
    }
    many = await api.projects_of_paths(ORG, source, paths)
    assert found is not None
    assert (found.project_name, many["services/pay/a.py"].project_name) == ("web", "payments")  # for a refusal
    await harness.service.archive_project(principal(CARL), web, ARCHIVE_WHY)
    assert await api.project_of_path(ORG, source, "web/app/x") == SourceBinding(web, "git", archived=True)


async def test_a_project_with_exactly_one_binding_has_a_single_source(harness: Harness) -> None:
    payments = await harness.register("acme/payments")
    api = PortfolioApi(harness.service)
    assert await api.single_source(ORG, payments) is None
    first = await harness.service.bind_source(principal(ANA), payments, url="https://github.com/acme/api", kind="git")
    assert await api.single_source(ORG, payments) == first.source.id
    await harness.service.bind_source(principal(ANA), payments, url="https://github.com/acme/sdk", kind="git")
    assert await api.single_source(ORG, payments) is None


async def test_an_unbound_repository_is_not_coordinated(harness: Harness) -> None:
    resolution = await harness.service.resolve(principal(BEN), remote="https://github.com/acme/unknown", path=None)
    assert (resolution.coordinated, resolution.project) == (False, None)


# Grants ------------------------------------------------------------------------------------------------------------


async def test_a_grant_gives_an_outsider_rights_on_one_project(harness: Harness) -> None:
    project_id = await harness.register(visibility="team")
    await harness.service.put_grant(principal(ANA), project_id, CARL, role="contributor", reason=REASON)
    assert (await harness.service.project(principal(CARL), project_id)).role is ProjectRole.CONTRIBUTOR
    await harness.service.delete_grant(principal(ANA), project_id, CARL)
    with pytest.raises(NotFound):
        await harness.service.project(principal(CARL), project_id)
    assert [e.type for e in harness.entries("project.grant_set") + harness.entries("project.grant_removed")] == [
        "project.grant_set",
        "project.grant_removed",
    ]


async def test_the_holders_of_a_project_role_are_its_teams_people_and_its_grants_at_least_that_role(
    harness: Harness,
) -> None:
    """AC-138 (in part: the grant journaled): A grant gives a member a project role."""
    project_id = await harness.register(visibility="team")
    await harness.service.put_grant(principal(ANA), project_id, CARL, role="maintainer", reason=REASON)
    api = PortfolioApi(harness.service)
    assert await api.members_with_role(ORG, project_id, ProjectRole.MAINTAINER) == {ANA, CARL}
    assert await api.members_with_role(ORG, project_id, ProjectRole.CONTRIBUTOR) == {ANA, BEN, CARL}
    assert await api.members_with_role(ORG, project_id, ProjectRole.CONTRIBUTOR, among=[BEN, ROOT]) == {BEN}
    assert await api.members_with_role(ORG, uuid.UUID(int=1), ProjectRole.VIEWER) == frozenset()


async def test_the_leads_of_a_project_are_its_teams_active_leads_never_a_granted_maintainer(harness: Harness) -> None:
    """Who gives an approval by lead (D881): Ana leads the payments team, Carl maintains its project by a grant, and
    Dana led the team until she left the organization."""
    project_id = await harness.register(visibility="team")
    await harness.service.put_grant(principal(ANA), project_id, CARL, role="maintainer", reason=REASON)
    dana = uuid.UUID(int=0xDA)
    harness.directory.person(dana, "Dana")
    harness.directory.people[dana] = dataclasses.replace(harness.directory.people[dana], former=True)
    harness.directory.join(dana, PAYMENTS_TEAM, "lead")
    api = PortfolioApi(harness.service)
    assert await api.leads_of(ORG, project_id) == {ANA}
    assert await api.leads_of(ORG, project_id, among=[BEN, CARL, dana]) == frozenset()
    assert await api.leads_of(ORG, uuid.UUID(int=1)) == frozenset()


async def test_the_audience_of_projects_is_who_may_see_one_of_them_without_auditors(harness: Harness) -> None:
    team_project = await harness.register(visibility="team")
    open_project = await harness.register(key="acme/ledger", visibility="organization")
    await harness.service.put_grant(principal(ANA), team_project, CARL, role="viewer", reason=REASON)
    ida, lea = uuid.UUID(int=0x1DA), uuid.UUID(int=0x1EA)
    harness.directory.person(ida, "Ida")
    harness.directory.join(ida, PAYMENTS_TEAM, "member")
    people = {ANA: OrgRole.MEMBER, BEN: OrgRole.MEMBER, CARL: OrgRole.MEMBER, ROOT: OrgRole.ADMIN}
    people |= {ida: OrgRole.AUDITOR, lea: OrgRole.MEMBER}
    api = PortfolioApi(harness.service)
    assert await api.audience(ORG, [team_project], people) == {ANA, BEN, CARL, ROOT}
    assert await api.audience(ORG, [team_project, open_project], people) == {ANA, BEN, CARL, ROOT, lea}
    assert await api.audience(ORG, [], people, organization=True) == {ANA, BEN, CARL, ROOT, lea}
    assert await api.audience(ORG, [], people) == {ROOT}


async def test_a_team_viewer_and_a_viewer_grant_view_a_team_project_and_never_work_in_it(harness: Harness) -> None:
    project_id = await harness.register(visibility="team")
    dana = uuid.UUID(int=0xD)
    harness.directory.person(dana, "Dana")
    harness.directory.join(dana, PAYMENTS_TEAM, "viewer")
    await harness.service.put_grant(principal(ANA), project_id, CARL, role="viewer", reason=REASON)
    assert (await harness.service.project(principal(dana), project_id)).role is ProjectRole.VIEWER
    assert (await harness.service.project(principal(CARL), project_id)).role is ProjectRole.VIEWER
    api = PortfolioApi(harness.service)
    assert await api.members_with_role(ORG, project_id, ProjectRole.VIEWER) == {ANA, BEN, CARL, dana}
    assert await api.members_with_role(ORG, project_id, ProjectRole.CONTRIBUTOR) == {ANA, BEN}


async def test_the_leads_and_the_role_holders_of_teams_come_from_one_read_of_their_members(harness: Harness) -> None:
    project_id = await harness.register(visibility="team")
    harness.directory.join(CARL, PAYMENTS_TEAM, "lead")
    harness.directory.reads.clear()
    leads = await harness.service.team_leads(ORG, [PAYMENTS_TEAM, WEB_TEAM, uuid.UUID(int=9)])
    assert leads == {PAYMENTS_TEAM: sorted([ANA, CARL], key=str), WEB_TEAM: [CARL], uuid.UUID(int=9): []}
    assert harness.directory.reads == ["team_roles"]
    harness.directory.reads.clear()
    assert await PortfolioApi(harness.service).members_with_role(ORG, project_id, ProjectRole.MAINTAINER) == {
        ANA,
        CARL,
    }
    assert harness.directory.reads == ["team_roles"]


async def test_a_teams_projects_are_the_ones_it_owns_by_key_archived_included(harness: Harness) -> None:
    web = await harness.register("acme/web", team=WEB_TEAM, by=CARL)
    refunds = await harness.register("acme/refunds")
    payments = await harness.register("acme/payments")
    await harness.service.archive_project(principal(ANA), refunds, ARCHIVE_WHY)
    api = PortfolioApi(harness.service)
    owned = await api.team_projects(ORG, PAYMENTS_TEAM)
    assert [(project.id, project.archived) for project in owned] == [(payments, False), (refunds, True)]
    assert [project.id for project in await api.team_projects(ORG, WEB_TEAM)] == [web]


async def test_people_share_a_project_through_its_team_or_a_grant_never_through_visibility(harness: Harness) -> None:
    payments = await harness.register(visibility="organization")
    web = await harness.register("acme/web", team=WEB_TEAM, by=CARL, visibility="organization")
    old = await harness.register("acme/old", team=WEB_TEAM, by=CARL)
    await harness.service.put_grant(principal(CARL), old, BEN, role="contributor", reason=REASON)
    await harness.service.archive_project(principal(CARL), old, ARCHIVE_WHY)
    await harness.service.put_grant(principal(CARL), web, BEN, role="contributor", reason=REASON)
    held = await PortfolioApi(harness.service).projects_of_members(ORG, [ANA, BEN, ROOT])
    assert held == {ANA: frozenset({payments}), BEN: frozenset({payments, web}), ROOT: frozenset()}


async def test_a_member_of_the_owning_team_needs_no_grant(harness: Harness) -> None:
    project_id = await harness.register()
    with pytest.raises(ValidationFailed):
        await harness.service.put_grant(principal(ANA), project_id, BEN, role="maintainer", reason=REASON)


# Notes -------------------------------------------------------------------------------------------------------------


async def test_a_note_section_and_its_journal_entry_share_one_stored_text(harness: Harness) -> None:
    project_id = await harness.register()
    section = await harness.service.write_note_section(
        principal(BEN), project_id, SectionName.CURRENT_STATE, "Refunds ship Friday.", reason="weekly", based_on=None
    )
    (entry,) = harness.entries("note.section_changed")
    stored = {field: text_id for field, text_id, _ in entry.text_refs}
    assert section.text.text_id is not None
    assert stored["text"] == section.text.text_id
    assert harness.memory.texts[section.text.text_id].body == "Refunds ship Friday."


async def test_two_people_change_two_sections_but_not_the_same_one(harness: Harness) -> None:
    project_id = await harness.register()
    for member, name in ((ANA, SectionName.PURPOSE), (BEN, SectionName.LINKS)):
        await harness.service.write_note_section(principal(member), project_id, name, "v1", reason="x", based_on=None)
    await harness.service.write_note_section(
        principal(ANA), project_id, SectionName.PURPOSE, "v2", reason="x", based_on=1
    )
    with pytest.raises(StaleVersion) as raised:
        await harness.service.write_note_section(
            principal(BEN), project_id, SectionName.PURPOSE, "v2b", reason="x", based_on=1
        )
    assert raised.value.extensions["current"]["text"] == "v2"


async def test_a_section_of_kind_other_is_written_with_its_title(harness: Harness) -> None:
    project_id = await harness.register()
    await harness.service.write_note_section(
        principal(BEN), project_id, "other-risks", "Late PSP sandbox.", reason="weekly", based_on=None, title="Risks"
    )
    await harness.service.write_note_section(
        principal(BEN), project_id, SectionName.LINKS, "- runbook", reason="weekly", based_on=None
    )
    note = await harness.service.note(principal(BEN), project_id)
    assert {(s.section.value, s.title) for s in note.sections} == {("links", None), ("other-risks", "Risks")}
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.write_note_section(
            principal(BEN), project_id, "other-gaps", "x", reason="weekly", based_on=None
        )
    assert raised.value.extensions["errors"][0]["pointer"] == "/title"


async def test_a_note_holds_at_most_30_sections_of_kind_other(harness: Harness) -> None:
    project_id = await harness.register()
    for number in range(30):
        await harness.service.write_note_section(
            principal(BEN), project_id, f"other-s{number}", "x", reason="weekly", based_on=None, title=f"S{number}"
        )
    await harness.service.write_note_section(
        principal(BEN), project_id, "other-s0", "changed", reason="weekly", based_on=1
    )
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.write_note_section(
            principal(BEN), project_id, "other-s30", "x", reason="weekly", based_on=None, title="S30"
        )
    assert raised.value.extensions["errors"][0] == {"pointer": "/section", "message": "too many sections of kind other"}


async def test_the_note_carries_the_generated_part(harness: Harness) -> None:
    project_id = await harness.register()
    harness.facts.facts = dataclasses.replace(harness.facts.facts, open_items=7, now_items=2)
    note = await harness.service.note(principal(CARL), project_id)
    assert (note.facts.open_items, note.facts.now_items, note.sections) == (7, 2, [])


# Policies ----------------------------------------------------------------------------------------------------------


async def test_a_maintainer_overrides_the_policy_and_the_effective_policy_merges_the_defaults(harness: Harness) -> None:
    project_id = await harness.register()
    view = await harness.service.put_project_policy(
        principal(ANA, step_up=True), project_id, {"enforcement": "enforce"}, reason=REASON, based_on=1
    )
    assert (view.version.version, view.effective["enforcement"], view.effective["lease_minutes"]) == (2, "enforce", 10)
    assert view.overrides == ["enforcement"]
    effective = await harness.service.effective_policy(ORG, project_id)
    assert (effective.values["enforcement"], effective.project_version) == ("enforce", 2)


async def test_a_project_policy_needs_a_fresh_sign_in_and_never_an_agents_token(harness: Harness) -> None:
    """AC-323 (in part: contributor 403, previous value journaled): Project policy needs a fresh sign-in."""
    project_id = await harness.register()
    for caller in (principal(ANA), dataclasses.replace(principal(ANA), trust=TrustLevel.DEVICE_HOOK)):
        with pytest.raises(Forbidden) as raised:
            await harness.service.put_project_policy(
                caller, project_id, {"enforcement": "enforce"}, reason=REASON, based_on=1
            )
        assert raised.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED


async def test_an_admin_changes_a_project_policy_with_the_admin_scope_and_a_fresh_sign_in(harness: Harness) -> None:
    project_id = await harness.register()
    admin = principal(ROOT, role=OrgRole.ADMIN, step_up=True)
    without = dataclasses.replace(admin, scopes=admin.scopes - {Scope.ADMIN})
    with pytest.raises(Forbidden):
        await harness.service.put_project_policy(
            without, project_id, {"enforcement": "enforce"}, reason=REASON, based_on=1
        )
    view = await harness.service.put_project_policy(
        admin, project_id, {"enforcement": "enforce"}, reason=REASON, based_on=1
    )
    assert view.version.version == 2


async def test_a_contributor_cannot_change_the_policy(harness: Harness) -> None:
    """AC-78: A contributor cannot change policy."""
    project_id = await harness.register()
    before = await harness.service.project_policy(principal(BEN), project_id)
    with pytest.raises(Forbidden) as raised:  # a fresh sign-in, so only his role refuses him
        await harness.service.put_project_policy(
            principal(BEN, step_up=True), project_id, {"enforcement": "enforce"}, reason=REASON, based_on=1
        )
    after = await harness.service.project_policy(principal(BEN), project_id)
    assert raised.value.slug is ProblemType.FORBIDDEN
    assert (after.version.version, after.effective["enforcement"], after.overrides) == (
        before.version.version,
        before.effective["enforcement"],
        [],
    )
    assert before.effective["enforcement"] != "enforce"
    assert harness.entries("policy.changed") == []


async def test_a_lease_time_change_makes_a_journaled_version_and_one_out_of_range_is_refused(harness: Harness) -> None:
    """AC-32: A policy change is versioned and validated."""
    project_id = await harness.register()
    maintainer = principal(ANA, step_up=True)
    first = await harness.service.project_policy(maintainer, project_id)
    changed = await harness.service.put_project_policy(
        maintainer, project_id, {"lease_minutes": 30}, reason=REASON, based_on=1
    )
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.put_project_policy(
            maintainer, project_id, {"lease_minutes": 90}, reason=REASON, based_on=2
        )
    kept = await harness.service.project_policy(maintainer, project_id)

    assert (first.version.version, first.effective["lease_minutes"]) == (1, 10)
    assert (changed.version.version, changed.effective["lease_minutes"]) == (2, 30)
    (entry,) = harness.entries("policy.changed")
    assert (entry.attribution.member_id, entry.payload["policy_version"], entry.payload["changed"]) == (
        ANA,
        2,
        ["lease_minutes"],
    )
    assert [harness.memory.texts[text_id].body for _, text_id, _ in entry.text_refs] == [REASON]
    assert refused.value.extensions["errors"] == [
        {"pointer": "/document/lease_minutes", "message": "an integer from 2 to 60"}
    ]
    assert (kept.version.version, kept.effective["lease_minutes"]) == (2, 30)


async def test_changing_the_organization_defaults_needs_an_admin_who_stepped_up(harness: Harness) -> None:
    defaults = dict((await harness.service.policy_defaults(principal(BEN))).version.document) | {"wait_minutes": 45}
    with pytest.raises(Forbidden):
        await harness.service.put_policy_defaults(
            principal(ROOT, role=OrgRole.ADMIN), defaults, reason=REASON, based_on=1
        )
    view = await harness.service.put_policy_defaults(
        principal(ROOT, role=OrgRole.ADMIN, step_up=True), defaults, reason=REASON, based_on=1
    )
    assert (view.version.version, view.effective["wait_minutes"]) == (2, 45)
    assert [e.type for e in harness.entries("policy.defaults_changed")] == ["policy.defaults_changed"]


# Delivery policies -------------------------------------------------------------------------------------------------


async def test_a_delivery_policy_keeps_every_version_readable(harness: Harness) -> None:
    project_id = await harness.register()
    with pytest.raises(NotFound):
        await harness.service.delivery_policy(principal(BEN), project_id=project_id)
    first = await harness.service.put_delivery_policy(
        principal(ANA), {"versioning": "calver"}, reason=REASON, based_on=None, project_id=project_id
    )
    second = await harness.service.put_delivery_policy(
        principal(ANA), {"versioning": "semver"}, reason=REASON, based_on=1, project_id=project_id
    )
    assert (first.version, second.version) == (1, 2)
    assert (await harness.service.delivery_policy(principal(CARL), project_id=project_id)).document == {
        "versioning": "semver"
    }


# Initiatives -------------------------------------------------------------------------------------------------------


async def test_creating_an_initiative_needs_contributor_rights_on_every_project(harness: Harness) -> None:
    payments = await harness.register("acme/payments")
    web = await harness.register("acme/web", team=WEB_TEAM, by=CARL)
    with pytest.raises(Forbidden):
        await harness.service.create_initiative(
            principal(BEN), slug="checkout", name="Checkout", project_ids=[payments, web]
        )
    view = await harness.service.create_initiative(
        principal(BEN), slug="checkout", name="Checkout", project_ids=[payments], goal="One checkout for both shops"
    )
    assert [w.project_id for w in view.workstreams] == [payments]
    assert view.initiative.goal is not None
    assert view.initiative.goal.text == "One checkout for both shops"
    (created,) = harness.entries("initiative.created")
    assert harness.memory.chain_refs[created.chain_id].kind is ChainKind.INITIATIVE


async def test_only_members_of_a_member_project_change_an_initiative(harness: Harness) -> None:
    payments = await harness.register("acme/payments")
    view = await harness.service.create_initiative(
        principal(BEN), slug="checkout", name="Checkout", project_ids=[payments]
    )
    with pytest.raises(Forbidden):
        await harness.service.update_initiative(
            principal(CARL), view.initiative.id, name="Mine", reason=REASON, based_on=1
        )
    changed = await harness.service.update_initiative(
        principal(ANA), view.initiative.id, status="paused", reason=REASON, based_on=1
    )
    assert changed.initiative.status.value == "paused"


async def test_joining_needs_rights_on_the_joining_project_and_a_member_project(harness: Harness) -> None:
    payments = await harness.register("acme/payments")
    web = await harness.register("acme/web", team=WEB_TEAM, by=CARL)
    view = await harness.service.create_initiative(
        principal(BEN), slug="checkout", name="Checkout", project_ids=[payments]
    )
    with pytest.raises(Forbidden):
        await harness.service.join_initiative(principal(CARL), view.initiative.id, web, reason=REASON)
    await harness.service.put_grant(principal(ANA), payments, CARL, role="contributor", reason=REASON)
    workstream = await harness.service.join_initiative(principal(CARL), view.initiative.id, web, reason=REASON)
    assert workstream.project_id == web
    assert web in await harness.service.initiative_project_ids(ORG, view.initiative.id)


async def test_a_contract_is_owned_by_a_member_project(harness: Harness) -> None:
    payments = await harness.register("acme/payments")
    web = await harness.register("acme/web", team=WEB_TEAM, by=CARL)
    view = await harness.service.create_initiative(
        principal(BEN), slug="checkout", name="Checkout", project_ids=[payments]
    )
    with pytest.raises(ValidationFailed):
        await harness.service.record_contract(
            principal(BEN), view.initiative.id, kind="api", name="Orders API", version_label="v2", owner_project_id=web
        )
    contract = await harness.service.record_contract(
        principal(BEN), view.initiative.id, kind="api", name="Orders API", version_label="v2", owner_project_id=payments
    )
    assert contract.version == 1
    risk = await harness.service.record_risk(
        principal(BEN), view.initiative.id, title="Late PSP sandbox", likelihood="high", impact="medium"
    )
    assert risk.status.value == "open"


# Operations --------------------------------------------------------------------------------------------------------


async def test_a_reported_operation_lands_on_the_organization_chain(harness: Harness) -> None:
    await harness.service.report_operation(principal(BEN), kind="worktree_removed", target="feat/x", project_id=None)
    (entry,) = harness.entries("operation.reported")
    assert harness.memory.chain_refs[entry.chain_id].kind is ChainKind.ORGANIZATION
    assert entry.payload == {"kind": "worktree_removed", "target": "feat/x", "original_member": None}


async def test_a_viewer_reports_no_operation_in_the_project(harness: Harness) -> None:
    project_id = await harness.register()
    with pytest.raises(Forbidden) as refused:
        await harness.service.report_operation(principal(CARL), kind="cleanup", target=None, project_id=project_id)
    assert (refused.value.detail, refused.value.extensions["role"]) == (
        "You view this project, so you cannot change it.",
        "viewer",
    )
    assert harness.entries("operation.reported") == []
    await harness.service.report_operation(principal(BEN), kind="cleanup", target=None, project_id=project_id)
    assert [entry.project_id for entry in harness.entries("operation.reported")] == [project_id]


def test_the_generated_part_names_each_place_once_and_a_session_without_one_adds_nothing() -> None:
    document = {
        "source": {"id": "src_1", "kind": "documents", "name": "Research"},
        "part": {"kind": "document", "label": "Q4"},
    }
    branch = {
        "source": {"id": "src_2", "kind": "git", "name": "acme/payments"},
        "part": {"kind": "branch", "label": "main"},
    }
    places = unique_places([document, branch, dict(document), {"source": None, "part": None}])
    assert places == (document, branch)
    facts = NoteFacts(open_items=1, now_items=0, live_sessions=3, active_claims=0, places=places)
    assert generated_body(facts)["places"] == [document, branch]
