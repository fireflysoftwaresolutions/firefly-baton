"""Registry use cases: loading the built-in documents into an organization, publishing and withdrawing definitions
with the step-up rule (ADR 0042, D128), validating instances against exact versions, item types and templates,
playbooks, and project documents visible only to the project's readers."""

from __future__ import annotations

import datetime as dt
import uuid
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.identity.domain.events import OrganizationFounded
from baton_server.journal.application.api import Entry
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.application.services import PortfolioDeps, PortfolioService, ProjectRegistration
from baton_server.registry.application.loading import BuiltInLoader
from baton_server.registry.application.services import BuiltInCatalog, RegistryDeps, RegistryService
from baton_server.registry.application.validation import ReplicaValidatorCache
from baton_server.registry.domain.refs import Namespace, SchemaFamily, SchemaKind, SchemaRef
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Scope, Surface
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
from packages.server.tests.unit.registry.fakes import MemoryItemTypes, MemorySchemaDocuments

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ADA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000ada0")  # admin
MAY = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000000a01")  # lead of the payments team: maintainer
CID = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000000c1d")  # member of the payments team: contributor
OUT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000ff")  # member of another team
TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000aaaa")
OTHER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000bbbb")
CONTRACTS = Path(__file__).resolve().parents[5] / "contracts"
REASON = "The vendor review needs a security step."


@pytest.fixture(scope="session")
def catalog() -> BuiltInCatalog:
    loaded = BuiltInCatalog(BatonProperties(profile="test", public_url="http://127.0.0.1:8080"))
    loaded.load()
    return loaded


class Harness:
    def __init__(self, catalog: BuiltInCatalog) -> None:
        self.journal, self.memory, self.clock = journal()
        self.directory = FakeDirectory()
        for member, name in ((ADA, "Ada"), (MAY, "May"), (CID, "Cid"), (OUT, "Out")):
            self.directory.person(member, name)
        self.directory.join(MAY, TEAM, "lead")
        self.directory.join(CID, TEAM, "member")
        self.directory.join(OUT, OTHER, "member")
        self.directory.teams = {TEAM: "payments", OTHER: "web"}
        sources = MemorySources()
        self.portfolio = PortfolioService(
            PortfolioDeps(
                projects=MemoryProjects(),
                sources=sources,
                bindings=MemoryBindings(sources),
                grants=MemoryGrants(),
                notes=MemoryNotes(),
                initiatives=MemoryInitiatives(),
                policies=MemoryPolicies(),
                delivery=MemoryDeliveryPolicies(),
                directory=self.directory,
                journal=self.journal,
                clock=self.clock,
                note_facts=FixedNoteFacts(),
            )
        )
        self.documents = MemorySchemaDocuments([ORG])
        self.item_types = MemoryItemTypes()
        self.cache = ReplicaValidatorCache()
        self.service = RegistryService(
            RegistryDeps(
                documents=self.documents,
                item_types=self.item_types,
                validators=self.cache,
                catalog=catalog,
                portfolio=PortfolioApi(self.portfolio),
                journal=self.journal,
                clock=self.clock,
            )
        )
        self.project = uuid.UUID(int=0)

    async def setup(self) -> None:
        await self.service.seed(ORG)
        view = await self.portfolio.register_project(
            self.admin(), ProjectRegistration(key="acme/payments", name="Payments", team_id=TEAM, visibility="team")
        )
        self.project = view.project.id

    def person(self, member: uuid.UUID, *, fresh: bool = True, role: OrgRole = OrgRole.MEMBER) -> Principal:
        return Principal(
            org_id=ORG,
            kind=PrincipalKind.MEMBER,
            scopes=ALL_SCOPES,
            trust=TrustLevel.CONSOLE,
            surface=Surface.CONSOLE,
            member_id=member,
            org_role=role,
            step_up_until=self.clock.current + dt.timedelta(minutes=10) if fresh else None,
        )

    def admin(self, *, fresh: bool = True) -> Principal:
        return self.person(ADA, fresh=fresh, role=OrgRole.ADMIN)

    def agent_of(self, member: uuid.UUID) -> Principal:
        return Principal(
            org_id=ORG,
            kind=PrincipalKind.MEMBER,
            scopes=frozenset({Scope.READ, Scope.WORK}),
            trust=TrustLevel.DEVICE_HOOK,
            surface=Surface.LOCAL,
            member_id=member,
            org_role=OrgRole.MEMBER,
        )

    def entries(self, entry_type: str) -> list[Entry]:
        return [e for entries in self.memory.entries_by_chain.values() for e in entries if e.type == entry_type]


@pytest.fixture
async def harness(catalog: BuiltInCatalog) -> Harness:
    built = Harness(catalog)
    await built.setup()
    return built


def memo(**changes: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "title": "Memo",
        "description": "A short internal memo.",
        "key": "memo",
        "natural_key": None,
        "document_like": True,
        "details_schema": {
            "type": "object",
            "properties": {"subject": {"type": "string", "maxLength": 80}},
            "required": ["subject"],
            "additionalProperties": False,
        },
    }
    document.update(changes)
    return document


def vendor_review(**changes: Any) -> dict[str, Any]:
    document = {
        "title": "Vendor review",
        "description": "Review a vendor before signing.",
        "item_type": None,
        "inputs": [],
        "start": "review",
        "steps": [
            {
                "key": "review",
                "name": "Review",
                "performer": {"role": "maintainer"},
                "optional": False,
                "instances": "one",
                "entry_criteria": [],
                "inputs": [],
                "results": [],
                "checks": [],
                "approvals": [],
                "exit_criteria": [],
                "outcomes": ["done"],
                "transitions": [{"on": "done", "to": "end"}],
            }
        ],
    }
    document.update(changes)
    return document


def errors_of(error: ValidationFailed) -> list[tuple[str, str]]:
    return [(entry["pointer"], entry["message"]) for entry in error.extensions["errors"]]


# -- built-in documents ----------------------------------------------------------------------------------------------


async def test_seeding_loads_every_built_in_once_and_journals_each_by_the_system(catalog: BuiltInCatalog) -> None:
    harness = Harness(catalog)
    assert await harness.service.seed(ORG) == (len(catalog.built_ins.documents), 11)
    published = harness.entries("schema.published")
    assert len(published) == len(catalog.built_ins.documents)
    assert {entry.attribution.trust for entry in published} == {TrustLevel.SYSTEM}
    assert len(harness.entries("item_type.created")) == 11
    writes = harness.documents.writes
    assert await harness.service.seed(ORG) == (0, 0)
    assert harness.documents.writes == writes
    research = await harness.service.item_type(harness.admin(), "research")
    assert (research.item_type.prefix, research.item_type.built_in, str(research.item_type.template_ref)) == (
        "RS",
        True,
        "baton:item-type/research@1",
    )
    assert research.template.required_sections == ("question",)


async def test_a_new_organization_gets_the_built_ins_in_the_unit_that_founds_it(catalog: BuiltInCatalog) -> None:
    harness = Harness(catalog)
    loader = BuiltInLoader(harness.service)
    await loader.on_organization_founded(OrganizationFounded(org_id=ORG))
    research = await harness.service.item_type(harness.admin(), "research")
    assert research.item_type.built_in
    assert len(harness.entries("item_type.created")) == 11
    await loader.on_organization_founded(OrganizationFounded(org_id=ORG))  # idempotent: a repeat inserts nothing
    assert len(harness.entries("item_type.created")) == 11


# -- publishing ------------------------------------------------------------------------------------------------------


async def test_an_admin_publishes_versions_from_1_and_journals_each(harness: Harness) -> None:
    first = await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    second = await harness.service.publish(
        harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(title="Memo v2"), reason=REASON, based_on=first.ref
    )
    assert [str(first.ref), str(second.ref)] == ["org:result-kind/memo@1", "org:result-kind/memo@2"]
    assert second.document["ref"] == "org:result-kind/memo@2"
    assert second.document["meta"] == "baton:meta/result-kind@1"
    assert second.published_by_member_id == ADA
    [*_, last] = harness.entries("schema.published")
    assert (last.payload["ref"], last.payload["based_on"], last.attribution.member_id) == (
        "org:result-kind/memo@2",
        "org:result-kind/memo@1",
        ADA,
    )


async def test_publishing_on_an_older_version_is_stale(harness: Harness) -> None:
    first = await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    with pytest.raises(Conflict) as raised:
        await harness.service.publish(
            harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON, based_on=first.ref
        )
    assert raised.value.slug is ProblemType.STALE_VERSION


# AC-273: the second tab's publication is refused as stale and names the newest version to compare with.
@pytest.mark.parametrize("names", [{"version": 1}, {"ref": "org:result-kind/memo@1"}])
async def test_a_publication_naming_a_published_version_is_stale_and_names_the_newest(
    harness: Harness, names: dict[str, Any]
) -> None:
    """A published version never changes (AC-224, D411): a document naming version 1 again conflicts with what is
    stored, 409 ``stale-version`` naming the newest version, and nothing is published."""
    first = await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    writes, published = harness.documents.writes, len(harness.entries("schema.published"))

    with pytest.raises(Conflict) as raised:
        await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(**names), reason=REASON)

    assert raised.value.slug is ProblemType.STALE_VERSION
    assert raised.value.extensions["current"] == {"ref": "org:result-kind/memo@1"}
    assert harness.documents.writes == writes, "nothing published"
    assert (await harness.documents.get(ORG, first.ref)) == first, "version 1 unchanged"
    assert len(harness.entries("schema.published")) == published, "and nothing journaled"
    with pytest.raises(ValidationFailed) as invalid:  # a version not published yet is no conflict, only invalid
        await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(version=3), reason=REASON)
    assert errors_of(invalid.value) == [("/document/version", "must be 2")]


async def test_an_organization_definition_needs_an_admin_with_a_fresh_sign_in(harness: Harness) -> None:
    with pytest.raises(Forbidden) as raised:
        await harness.service.publish(harness.admin(fresh=False), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    assert raised.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED
    with pytest.raises(Forbidden) as raised:
        await harness.service.publish(harness.person(MAY), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    assert raised.value.slug is ProblemType.FORBIDDEN


# AC-273: a maintainer's project playbook needs her fresh sign-in too (D128).
async def test_a_maintainer_publishes_a_project_playbook_with_a_fresh_sign_in(harness: Harness) -> None:
    published = await harness.service.publish(
        harness.person(MAY),
        SchemaKind.PLAYBOOK,
        "vendor-review",
        vendor_review(),
        reason=REASON,
        project_id=harness.project,
    )
    assert (str(published.ref), published.project_id) == ("org:playbook/vendor-review@1", harness.project)


async def test_a_project_playbook_without_a_fresh_sign_in_is_refused_even_for_its_maintainer(harness: Harness) -> None:
    with pytest.raises(Forbidden) as raised:
        await harness.service.publish(
            harness.person(MAY, fresh=False),
            SchemaKind.PLAYBOOK,
            "vendor-review",
            vendor_review(),
            reason=REASON,
            project_id=harness.project,
        )
    assert raised.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED
    with pytest.raises(Forbidden) as raised:
        await harness.service.publish(
            harness.agent_of(MAY),
            SchemaKind.PLAYBOOK,
            "vendor-review",
            vendor_review(),
            reason=REASON,
            project_id=harness.project,
        )
    assert raised.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED


async def test_a_contributor_cannot_publish_a_project_playbook(harness: Harness) -> None:
    with pytest.raises(Forbidden):
        await harness.service.publish(
            harness.person(CID),
            SchemaKind.PLAYBOOK,
            "vendor-review",
            vendor_review(),
            reason=REASON,
            project_id=harness.project,
        )


async def test_payload_schemas_are_baton_s_own(harness: Harness) -> None:
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.publish(harness.admin(), SchemaKind.MCP_TOOL, "x", {}, reason=REASON)
    assert errors_of(raised.value) == [("/kind", "only baton publishes mcp-tool")]


async def test_a_document_against_its_meta_schema_is_refused_with_pointers(harness: Harness) -> None:
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.publish(
            harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(document_like="yes"), reason=REASON
        )
    assert [pointer for pointer, _ in errors_of(raised.value)] == ["/document/document_like"]


async def test_a_schema_its_meta_schema_refuses_is_not_published(harness: Harness) -> None:
    """AC-225 (R48.3): Omar publishes a kind whose JSON Schema has ``"type": "strng"``; it is refused with 422 naming
    the meta-schema error at its place, and nothing is published or journaled."""
    broken = memo(details_schema={"type": "object", "properties": {"subject": {"type": "strng"}}})
    writes, published = harness.documents.writes, len(harness.entries("schema.published"))

    with pytest.raises(ValidationFailed) as raised:
        await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", broken, reason=REASON)

    assert raised.value.status == 422
    [(pointer, message)] = errors_of(raised.value)
    assert (pointer, "strng" in message) == ("/document/details_schema/properties/subject/type", True)
    assert (harness.documents.writes, await harness.documents.get(ORG, SchemaRef.parse("org:result-kind/memo@1"))) == (
        writes,
        None,
    )
    assert len(harness.entries("schema.published")) == published


async def test_a_document_that_disagrees_with_the_path_is_refused(harness: Harness) -> None:
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.publish(
            harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(name="other"), reason=REASON
        )
    assert errors_of(raised.value) == [("/document/name", "must be 'memo'")]


async def test_an_unsafe_embedded_schema_is_refused(harness: Harness) -> None:
    unsafe = memo(details_schema={"type": "object", "properties": {"x": {"$ref": "https://example.org/x.json"}}})
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", unsafe, reason=REASON)
    assert errors_of(raised.value) == [
        ("/document/details_schema/properties/x/$ref", "$ref is neither local (#…) nor a registry reference")
    ]


async def test_a_playbook_naming_definitions_that_do_not_exist_is_refused(harness: Harness) -> None:
    broken = vendor_review()
    broken["steps"][0]["performer"] = {"capability": "legal"}
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.publish(harness.admin(), SchemaKind.PLAYBOOK, "vendor-review", broken, reason=REASON)
    assert errors_of(raised.value) == [("/document/steps/0/performer/capability", "capability 'legal' does not exist")]


async def test_a_capability_an_organization_publishes_becomes_known_to_its_playbooks(harness: Harness) -> None:
    capability = {"title": "Legal", "description": "Reads contracts.", "key": "legal"}
    await harness.service.publish(harness.admin(), SchemaKind.CAPABILITY, "legal", capability, reason=REASON)
    playbook = vendor_review()
    playbook["steps"][0]["performer"] = {"capability": "legal"}
    published = await harness.service.publish(
        harness.admin(), SchemaKind.PLAYBOOK, "vendor-review", playbook, reason=REASON
    )
    assert str(published.ref) == "org:playbook/vendor-review@1"


# -- withdrawal ------------------------------------------------------------------------------------------------------


async def test_withdrawing_names_the_fix_and_only_new_writes_are_refused(harness: Harness) -> None:
    wrong = await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    fixed = await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    withdrawn = await harness.service.withdraw(harness.admin(), wrong.ref, fixed_by=fixed.ref, reason=REASON)
    assert withdrawn.withdrawn_by == fixed.ref
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.document_of(ORG, wrong.ref, "/kind_ref", current=True)
    assert raised.value.slug is ProblemType.SCHEMA_WITHDRAWN
    assert raised.value.extensions["fixed_by"] == str(fixed.ref)
    assert (await harness.service.document_of(ORG, wrong.ref, "/kind_ref", current=False)).ref == wrong.ref
    [entry] = harness.entries("schema.withdrawn")
    assert dict(entry.payload) == {"ref": str(wrong.ref), "fixed_by": str(fixed.ref)}
    latest = await harness.service.list_documents(
        harness.admin(), PageRequest.of(None, None), kind=SchemaKind.RESULT_KIND, namespace=Namespace.ORG, latest=True
    )
    assert [str(document.ref) for document in latest.items] == [str(fixed.ref)]


async def test_a_withdrawal_needs_a_fresh_sign_in(harness: Harness) -> None:
    wrong = await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    fixed = await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    with pytest.raises(Forbidden) as raised:
        await harness.service.withdraw(harness.admin(fresh=False), wrong.ref, fixed_by=fixed.ref, reason=REASON)
    assert raised.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED


async def test_a_fix_that_does_not_exist_is_an_unknown_version(harness: Harness) -> None:
    wrong = await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.withdraw(
            harness.admin(), wrong.ref, fixed_by=SchemaRef.parse("org:result-kind/memo@9"), reason=REASON
        )
    assert raised.value.slug is ProblemType.SCHEMA_VERSION_UNKNOWN


async def test_a_playbook_without_a_version_is_the_newest_and_a_withdrawn_pinned_version_stays_readable(
    harness: Harness,
) -> None:
    """AC-216 (in part: running runs keep their steps): A new playbook version leaves running runs on theirs."""
    first, second = [
        await harness.service.publish(
            harness.admin(), SchemaKind.PLAYBOOK, "vendor-review", vendor_review(), reason=REASON
        )
        for _ in range(2)
    ]
    await harness.service.withdraw(harness.admin(), first.ref, fixed_by=second.ref, reason=REASON)
    family = SchemaFamily(Namespace.ORG, SchemaKind.PLAYBOOK, "vendor-review")
    assert (await harness.service.playbook(harness.admin(), family, None)).ref == second.ref
    pinned = await harness.service.playbook(harness.admin(), family, 1)
    assert (pinned.ref, pinned.withdrawn) == (first.ref, True)


# -- validation ------------------------------------------------------------------------------------------------------


async def test_an_instance_validates_against_the_exact_version_and_pointer(harness: Harness) -> None:
    """AC-223 (in part: unknown and missing version refusals): A write is validated against the exact schema version
    it names."""
    ref = SchemaRef.parse("baton:result-kind/finding@1")
    bad = await harness.service.validate(harness.admin(), ref, "/details_schema", {"statement": ""})
    assert [pointer for pointer, _ in bad.errors] == ["/citations", "/statement"]
    fields = await harness.service.validate(
        harness.admin(), SchemaRef.parse("baton:item-type/research@1"), "", {"due": "21 December"}
    )
    assert [pointer for pointer, _ in fields.errors] == ["/due"]


async def test_a_definition_is_not_itself_a_schema(harness: Harness) -> None:
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.validate(harness.admin(), SchemaRef.parse("baton:result-kind/finding@1"), "", {})
    assert errors_of(raised.value) == [("/pointer", "name the pointer of the schema the document holds")]


async def test_a_compiled_validator_is_reused_per_version_and_pointer(harness: Harness) -> None:
    ref = SchemaRef.parse("baton:result-kind/finding@1")
    await harness.service.validate(harness.admin(), ref, "/details_schema", {})
    compiled = harness.cache.get((None, str(ref), "/details_schema"))
    assert compiled is not None
    await harness.service.validate(harness.admin(), ref, "/details_schema", {})
    assert harness.cache.get((None, str(ref), "/details_schema")) is compiled


# -- item types ------------------------------------------------------------------------------------------------------

BRIEF: dict[str, Any] = {
    "title": "Market brief",
    "description": "A short market brief.",
    "fields": [{"name": "market", "label": "Market", "value_kind": "text", "required": True}],
    "sections": [{"name": "question", "label": "Question", "required": True}],
    "done_when": [],
    "required_checks": [],
    "required_approvals": [],
    "result_kinds": ["report"],
    "procedure": "baton:playbook/single-step@1",
}


async def test_an_admin_creates_a_type_with_its_first_template(harness: Harness) -> None:
    view = await harness.service.create_item_type(
        harness.admin(), key="market-brief", name="Market brief", prefix="MB", template=BRIEF, reason=REASON
    )
    assert (str(view.item_type.template_ref), [field.name for field in view.template.fields]) == (
        "org:item-type/market-brief@1",
        ["market"],
    )
    stored = await harness.documents.get(ORG, view.item_type.template_ref)
    assert stored is not None
    assert (stored.document["prefix"], stored.document["built_in"]) == ("MB", False)
    [created] = [e for e in harness.entries("item_type.created") if e.subject_id == "market-brief"]
    assert created.payload["template"] == "org:item-type/market-brief@1"


async def test_a_type_key_or_prefix_in_use_is_taken(harness: Harness) -> None:
    for key, prefix in (("research", "MB"), ("market-brief", "RS"), ("market-brief", "NFR")):
        with pytest.raises(Conflict) as raised:
            await harness.service.create_item_type(
                harness.admin(), key=key, name="Market brief", prefix=prefix, template=BRIEF, reason=REASON
            )
        assert raised.value.slug is ProblemType.ITEM_TYPE_TAKEN


async def test_a_new_template_moves_the_type_and_keeps_its_prefix(harness: Harness) -> None:
    await harness.service.create_item_type(
        harness.admin(), key="market-brief", name="Market brief", prefix="MB", template=BRIEF, reason=REASON
    )
    newer = {
        **BRIEF,
        "fields": [*BRIEF["fields"], {"name": "size", "label": "Size", "value_kind": "number", "required": False}],
    }
    view = await harness.service.update_item_type(
        harness.admin(), "market-brief", based_on=1, reason=REASON, name="Brief", template=newer
    )
    assert (view.item_type.name, str(view.item_type.template_ref), view.item_type.version) == (
        "Brief",
        "org:item-type/market-brief@2",
        2,
    )
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.update_item_type(
            harness.admin(), "market-brief", based_on=2, reason=REASON, template={**BRIEF, "prefix": "XB"}
        )
    assert errors_of(raised.value) == [("/document/prefix", "must be 'MB'")]


async def test_a_built_in_type_can_be_renamed_and_hidden_but_types_need_a_fresh_admin(harness: Harness) -> None:
    view = await harness.service.update_item_type(harness.admin(), "spike", based_on=1, reason=REASON, hidden=True)
    assert (view.item_type.hidden, view.item_type.prefix) == (True, "S")
    assert "spike" not in [
        v.item_type.key for v in await harness.service.list_item_types(harness.admin(), hidden=False)
    ]
    assert "spike" in [v.item_type.key for v in await harness.service.list_item_types(harness.admin(), hidden=True)]
    with pytest.raises(Forbidden) as raised:
        await harness.service.update_item_type(
            harness.admin(fresh=False), "spike", based_on=2, reason=REASON, hidden=False
        )
    assert raised.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED


# -- reads -----------------------------------------------------------------------------------------------------------


async def test_project_documents_are_read_only_by_members_who_may_see_the_project(harness: Harness) -> None:
    published = await harness.service.publish(
        harness.person(MAY),
        SchemaKind.PLAYBOOK,
        "vendor-review",
        vendor_review(),
        reason=REASON,
        project_id=harness.project,
    )
    assert (await harness.service.get(harness.person(CID), published.ref)).ref == published.ref
    with pytest.raises(NotFound):
        await harness.service.get(harness.person(OUT), published.ref)
    listed = await harness.service.list_playbooks(
        harness.person(CID), PageRequest.of(None, None), item_type=None, project_id=None
    )
    assert str(published.ref) not in [str(d.ref) for d in listed.items]
    with_project = await harness.service.list_playbooks(
        harness.person(CID), PageRequest.of(None, None), item_type=None, project_id=harness.project
    )
    assert str(published.ref) in [str(d.ref) for d in with_project.items]
    with pytest.raises(NotFound):
        await harness.service.list_playbooks(
            harness.person(OUT), PageRequest.of(None, None), item_type=None, project_id=harness.project
        )


async def test_lists_page_in_kind_namespace_name_and_newest_version_order(harness: Harness) -> None:
    for _ in range(3):
        await harness.service.publish(harness.admin(), SchemaKind.RESULT_KIND, "memo", memo(), reason=REASON)
    first = await harness.service.list_documents(
        harness.admin(), PageRequest.of(2, None), kind=SchemaKind.RESULT_KIND, namespace=Namespace.ORG
    )
    second = await harness.service.list_documents(
        harness.admin(), PageRequest.of(2, first.next_cursor), kind=SchemaKind.RESULT_KIND, namespace=Namespace.ORG
    )
    assert [d.ref.version for d in first.items] + [d.ref.version for d in second.items] == [3, 2, 1]
    assert second.next_cursor is None


async def test_playbooks_serving_an_item_type_are_listed_newest_first(harness: Harness) -> None:
    listed = await harness.service.list_playbooks(
        harness.admin(), PageRequest.of(None, None), item_type="research", project_id=None
    )
    assert [str(d.ref) for d in listed.items] == ["baton:playbook/market-research@1"]
