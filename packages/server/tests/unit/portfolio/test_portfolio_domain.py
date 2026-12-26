"""Portfolio rules: projects, project roles (OQ-18), sources and bindings (R2.2, R2.3), notes (R21.2, R21.3),
policies (R8.1, R8.2), delivery policies (R30.1) and initiatives (R22)."""

import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.portfolio.domain.access import ProjectGrant, TeamRole, loses_right_to_work, project_role
from baton_server.portfolio.domain.delivery import DeliveryPolicy, document_sha256
from baton_server.portfolio.domain.initiatives import Initiative, InitiativeChanges, InitiativeStatus, Workstream
from baton_server.portfolio.domain.notes import NoteSection, OtherSection, SectionName, other_key, section_key
from baton_server.portfolio.domain.policies import (
    ORGANIZATION_DEFAULTS,
    PolicyVersion,
    effective_policy,
    validate_policy_document,
)
from baton_server.portfolio.domain.projects import Project, ProjectChanges, ProjectStatus, Visibility
from baton_server.portfolio.domain.sources import (
    Binding,
    binding_for_path,
    normalize_path_prefix,
    normalize_source_url,
    prefixes_overlap,
)
from baton_server.portfolio.domain.values import UNSET
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import (
    Conflict,
    PreconditionRequired,
    StaleVersion,
    TransitionNotAllowed,
    ValidationFailed,
)
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import OrgRole, ProjectRole

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000aa")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)


def project(**overrides: object) -> Project:
    created, _ = Project.register(
        id=uuid.UUID(int=1),
        org_id=ORG,
        key="acme/payments",
        name="Payments",
        team_id=TEAM,
        visibility=Visibility.ORGANIZATION,
        now=NOW,
    )
    for name, value in overrides.items():
        setattr(created, name, value)
    return created


def reason(text: str = "the team agreed on Monday") -> TextField:
    return TextField("reason", text, ANA, text_id=uuid.uuid4())


# Projects ----------------------------------------------------------------------------------------------------------


def test_registering_a_project_records_its_key_team_and_visibility() -> None:
    created, events = Project.register(
        id=uuid.UUID(int=1),
        org_id=ORG,
        key="acme/payments",
        name="Payments",
        team_id=TEAM,
        visibility=Visibility.TEAM,
        now=NOW,
        tags=["billing"],
        commands={"test": "uv run pytest"},
    )
    assert (created.version, created.status) == (1, ProjectStatus.ACTIVE)
    assert [event.type for event in events] == ["project.registered"]
    assert events[0].payload == {"key": "acme/payments", "team": str(TEAM), "visibility": "team"}


@pytest.mark.parametrize("key", ["Acme/payments", "acme", "_local/My Project", "a/b/c/d/e/f/g/h", "acme/../x"])
def test_a_project_key_outside_devkit_forms_is_refused(key: str) -> None:
    with pytest.raises(ValidationFailed):
        Project.register(
            id=uuid.UUID(int=1),
            org_id=ORG,
            key=key,
            name="x",
            team_id=TEAM,
            visibility=Visibility.ORGANIZATION,
            now=NOW,
        )


def test_command_names_must_be_journal_safe_words() -> None:
    with pytest.raises(ValidationFailed):
        Project.register(
            id=uuid.UUID(int=1),
            org_id=ORG,
            key="acme/x",
            name="x",
            team_id=TEAM,
            visibility=Visibility.ORGANIZATION,
            now=NOW,
            commands={"Run Tests": "pytest"},
        )


def test_a_change_bumps_the_version_and_lists_only_what_changed() -> None:
    current = project()
    events = current.change(ProjectChanges(priority="high", milestone="beta", name="Payments"), based_on=1)
    assert current.version == 2
    assert current.priority.value == "high"
    assert events[0].type == "project.changed"
    assert events[0].payload == {
        "changed": ["milestone", "priority"],
        "priority": "high",
        "milestone": "beta",
        "previous": {"milestone": None, "priority": "normal"},
    }


def test_a_change_against_an_old_version_is_refused_with_the_current_version() -> None:
    """AC-67 (in part: a work item): A change against an old version is refused."""
    current = project()
    current.change(ProjectChanges(priority="low"), based_on=1)
    with pytest.raises(StaleVersion) as raised:
        current.change(ProjectChanges(priority="high"), based_on=1)
    assert raised.value.current_version == 2


def test_a_change_without_a_base_version_needs_a_precondition() -> None:
    with pytest.raises(PreconditionRequired):
        project().change(ProjectChanges(priority="high"), based_on=None)


def test_clearing_the_milestone_is_a_change_while_leaving_it_out_is_not() -> None:
    current = project(milestone="beta")
    assert current.change(ProjectChanges(milestone=UNSET, priority="low"), based_on=1)[0].payload["changed"] == [
        "priority"
    ]
    events = current.change(ProjectChanges(milestone=None), based_on=2)
    assert events[0].payload == {"changed": ["milestone"], "milestone": None, "previous": {"milestone": "beta"}}


def test_an_archived_project_accepts_no_change_except_unarchive() -> None:
    """AC-87 (in part: the claim refused): An archived project accepts no change."""
    current = project()
    assert [event.type for event in current.archive(NOW)] == ["project.archived"]
    assert current.status is ProjectStatus.ARCHIVED
    with pytest.raises(Conflict) as raised:
        current.change(ProjectChanges(priority="high"), based_on=current.version)
    assert raised.value.slug is ProblemType.ARCHIVED_PROJECT
    current.unarchive()
    assert (current.status, current.archived_at) == (ProjectStatus.ACTIVE, None)


def test_archiving_twice_is_not_a_transition() -> None:
    current = project()
    current.archive(NOW)
    with pytest.raises(TransitionNotAllowed) as raised:
        current.archive(NOW)
    assert raised.value.allowed == ("unarchive",)


# Project roles (OQ-18) ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("org_role", "team_role", "grant", "visibility", "expected"),
    [
        (OrgRole.ADMIN, None, None, Visibility.TEAM, ProjectRole.MAINTAINER),
        (OrgRole.AUDITOR, TeamRole.LEAD, ProjectRole.MAINTAINER, Visibility.TEAM, ProjectRole.VIEWER),
        (OrgRole.MEMBER, TeamRole.LEAD, None, Visibility.TEAM, ProjectRole.MAINTAINER),
        (OrgRole.MEMBER, TeamRole.MEMBER, None, Visibility.TEAM, ProjectRole.CONTRIBUTOR),
        (OrgRole.MEMBER, TeamRole.MEMBER, ProjectRole.MAINTAINER, Visibility.TEAM, ProjectRole.MAINTAINER),
        (OrgRole.MEMBER, None, ProjectRole.CONTRIBUTOR, Visibility.TEAM, ProjectRole.CONTRIBUTOR),
        (OrgRole.MEMBER, None, None, Visibility.ORGANIZATION, ProjectRole.VIEWER),
        (OrgRole.MEMBER, None, None, Visibility.TEAM, None),
        (OrgRole.MEMBER, TeamRole.VIEWER, None, Visibility.TEAM, ProjectRole.VIEWER),
        (OrgRole.MEMBER, TeamRole.VIEWER, ProjectRole.CONTRIBUTOR, Visibility.TEAM, ProjectRole.CONTRIBUTOR),
        (OrgRole.MEMBER, None, ProjectRole.VIEWER, Visibility.TEAM, ProjectRole.VIEWER),
        (OrgRole.MEMBER, TeamRole.MEMBER, ProjectRole.VIEWER, Visibility.TEAM, ProjectRole.CONTRIBUTOR),
        (OrgRole.MEMBER, TeamRole.LEAD, ProjectRole.VIEWER, Visibility.ORGANIZATION, ProjectRole.MAINTAINER),
        (OrgRole.MEMBER, None, ProjectRole.CONTRIBUTOR, Visibility.ORGANIZATION, ProjectRole.CONTRIBUTOR),
    ],
)
def test_project_roles_are_the_highest_of_the_owning_team_the_grant_and_the_visibility(
    org_role: OrgRole,
    team_role: TeamRole | None,
    grant: ProjectRole | None,
    visibility: Visibility,
    expected: ProjectRole | None,
) -> None:
    assert project_role(org_role=org_role, team_role=team_role, grant=grant, visibility=visibility) is expected


def test_a_viewer_grant_keeps_its_reason_and_names_the_role_it_replaces() -> None:
    reason = TextField("reason", "follows the launch for the board", uuid.uuid4(), text_id=uuid.uuid4())
    member, project_id, handoff = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    grant, events = ProjectGrant.give(
        org_id=ORG,
        project_id=project_id,
        member_id=member,
        role="viewer",
        granted_by=uuid.uuid4(),
        reason=reason,
        now=NOW,
        previous_role=ProjectRole.CONTRIBUTOR,
        handoff=handoff,
    )
    assert (grant.role, grant.reason) == (ProjectRole.VIEWER, reason)
    assert [(e.type, dict(e.payload), e.texts) for e in events] == [
        (
            "project.grant_set",
            {"member": str(member), "role": "viewer", "previous_role": "contributor", "handoff": str(handoff)},
            (reason,),
        )
    ]


def test_a_revoked_grant_names_its_role_and_the_handoff_that_moved_the_work() -> None:
    reason = TextField("reason", "left the launch to the web team", uuid.uuid4())
    grant, _ = ProjectGrant.give(
        org_id=ORG,
        project_id=uuid.uuid4(),
        member_id=uuid.uuid4(),
        role="maintainer",
        granted_by=uuid.uuid4(),
        reason=TextField("reason", "leads the research for the launch"),
        now=NOW,
    )
    handoff = uuid.uuid4()
    [removed] = grant.removal(reason, handoff=handoff)
    assert (removed.type, dict(removed.payload), removed.texts) == (
        "project.grant_removed",
        {"member": str(grant.member_id), "role": None, "previous_role": "maintainer", "handoff": str(handoff)},
        (reason,),
    )


@pytest.mark.parametrize(
    ("before", "after", "loses"),
    [
        (ProjectRole.CONTRIBUTOR, ProjectRole.VIEWER, True),
        (ProjectRole.MAINTAINER, None, True),
        (ProjectRole.MAINTAINER, ProjectRole.CONTRIBUTOR, False),
        (ProjectRole.VIEWER, None, False),
        (None, ProjectRole.VIEWER, False),
    ],
)
def test_only_a_change_from_a_working_role_to_viewer_or_none_takes_the_right_to_work(
    before: ProjectRole | None, after: ProjectRole | None, loses: bool
) -> None:
    assert loses_right_to_work(before, after) is loses


# Sources and bindings ----------------------------------------------------------------------------------------------


def test_scp_and_https_remotes_of_one_repository_are_one_source() -> None:
    assert normalize_source_url("git", "git@github.com:Acme/payments.git") == normalize_source_url(
        "git", "https://github.com/acme/payments"
    )


def test_a_local_path_is_not_a_git_source() -> None:
    with pytest.raises(ValidationFailed):
        normalize_source_url("git", "file:///Users/ana/code/payments")


def test_a_prefix_is_stored_in_its_casefolded_key_form_without_slashes_around_it() -> None:
    assert normalize_path_prefix("/Services/API/") == "services/api"
    assert normalize_path_prefix("") == ""
    with pytest.raises(ValidationFailed):
        normalize_path_prefix("services/../api")


@pytest.mark.parametrize(
    ("a", "b", "overlap"),
    [
        ("", "services", True),
        ("services", "services/api", True),
        ("services/api", "services/apis", False),
        ("web", "services", False),
        ("a/b", "a/b", True),
    ],
)
def test_prefixes_overlap_by_whole_segments(a: str, b: str, overlap: bool) -> None:
    """AC-470: A source is split between projects only by disjoint prefixes."""
    assert prefixes_overlap(a, b) is overlap
    assert prefixes_overlap(b, a) is overlap


def test_a_path_resolves_to_the_binding_whose_prefix_covers_it() -> None:
    source = uuid.uuid4()
    web = Binding.bind(
        id=uuid.uuid4(),
        org_id=ORG,
        project_id=uuid.uuid4(),
        source_id=source,
        normalized_url="github.com/acme/mono",
        path_prefix="web",
        now=NOW,
    )[0]
    api = Binding.bind(
        id=uuid.uuid4(),
        org_id=ORG,
        project_id=uuid.uuid4(),
        source_id=source,
        normalized_url="github.com/acme/mono",
        path_prefix="services/api",
        now=NOW,
    )[0]
    assert binding_for_path([web, api], "Services/API/app.py") is api
    assert binding_for_path([web, api], "services/apis/app.py") is None
    assert binding_for_path([web, api], None) is None


def test_a_whole_source_binding_covers_every_path_and_the_root() -> None:
    whole = Binding.bind(
        id=uuid.uuid4(),
        org_id=ORG,
        project_id=uuid.uuid4(),
        source_id=uuid.uuid4(),
        normalized_url="github.com/acme/payments",
        path_prefix="",
        now=NOW,
    )[0]
    assert binding_for_path([whole], "src/app.py") is whole
    assert binding_for_path([whole], None) is whole


def test_unbinding_twice_is_refused() -> None:
    binding, events = Binding.bind(
        id=uuid.uuid4(),
        org_id=ORG,
        project_id=uuid.uuid4(),
        source_id=uuid.uuid4(),
        normalized_url="github.com/acme/payments",
        path_prefix="",
        now=NOW,
    )
    assert events[0].payload["normalized_url"] == "github.com/acme/payments"
    assert binding.unbind(NOW)[0].type == "source.unbound"
    with pytest.raises(TransitionNotAllowed):
        binding.unbind(NOW)


# Notes -------------------------------------------------------------------------------------------------------------


def test_a_note_section_change_names_the_version_it_was_based_on() -> None:
    first = TextField("text", "Payments service for the shop.", ANA, text_id=uuid.uuid4())
    section, events = NoteSection.write(ORG, uuid.UUID(int=1), SectionName.PURPOSE, first, None, NOW)
    assert (section.version, events[0].payload) == (1, {"section": "purpose", "version": 1, "title": None})
    second = TextField("text", "Payments and refunds.", ANA, text_id=uuid.uuid4())
    section.revise(second, based_on=1, now=NOW)
    assert (section.version, section.text.text) == (2, "Payments and refunds.")
    with pytest.raises(StaleVersion) as raised:
        section.revise(first, based_on=1, now=NOW)
    assert raised.value.current_version == 2


def test_writing_a_missing_section_with_a_base_version_is_stale() -> None:
    text = TextField("text", "x", ANA, text_id=uuid.uuid4())
    with pytest.raises(StaleVersion):
        NoteSection.write(ORG, uuid.UUID(int=1), SectionName.LINKS, text, 3, NOW)


def test_a_section_key_is_one_of_the_four_kinds_or_other_with_a_slug() -> None:
    """AC-489 (in part: no count after a close): A note's generated part comes from the records."""
    assert section_key("decisions_gotchas") is SectionName.DECISIONS_GOTCHAS
    other = section_key("other-risks-and-open-questions")
    assert (isinstance(other, OtherSection), other.value) == (True, "other-risks-and-open-questions")
    for wrong in ("other", "other-", "other-Risks", "tasks", "other-" + "a" * 61):
        with pytest.raises(ValidationFailed) as raised:
            section_key(wrong)
        assert raised.value.extensions["errors"][0]["pointer"] == "/section"


def test_a_section_of_kind_other_carries_its_title_and_the_four_kinds_carry_none() -> None:
    text = TextField("text", "Late PSP sandbox.", ANA, text_id=uuid.uuid4())
    key = section_key("other-risks")
    section, events = NoteSection.write(ORG, uuid.UUID(int=1), key, text, None, NOW, title=" Risks ")
    assert (section.title, events[0].payload) == ("Risks", {"section": "other-risks", "version": 1, "title": "Risks"})
    for title, pointer in ((None, "/title"), ("", "/title"), ("Two\nlines", "/title"), ("x" * 121, "/title")):
        with pytest.raises(ValidationFailed) as raised:
            NoteSection.write(ORG, uuid.UUID(int=1), key, text, None, NOW, title=title)
        assert raised.value.extensions["errors"][0]["pointer"] == pointer
    with pytest.raises(ValidationFailed) as raised:
        NoteSection.write(ORG, uuid.UUID(int=1), SectionName.LINKS, text, None, NOW, title="Links")
    assert raised.value.extensions["errors"][0]["pointer"] == "/title"


def test_revising_a_section_of_kind_other_may_rename_it_and_journals_the_new_title_only() -> None:
    text = TextField("text", "Late PSP sandbox.", ANA, text_id=uuid.uuid4())
    section, _ = NoteSection.write(ORG, uuid.UUID(int=1), section_key("other-risks"), text, None, NOW, title="Risks")
    kept = section.revise(text, based_on=1, now=NOW)
    assert (section.title, kept[0].payload["title"]) == ("Risks", None)
    renamed = section.revise(text, based_on=2, now=NOW, title="Risks and open questions")
    assert (section.title, renamed[0].payload["title"]) == ("Risks and open questions", "Risks and open questions")
    with pytest.raises(ValidationFailed):
        NoteSection.write(ORG, uuid.UUID(int=1), SectionName.PURPOSE, text, None, NOW)[0].revise(
            text, based_on=1, now=NOW, title="Purpose"
        )


def test_a_title_becomes_an_other_key_unique_in_its_note() -> None:
    assert other_key("Risks & open questions!", set()).value == "other-risks-open-questions"
    assert other_key("Risks", {"other-risks"}).value == "other-risks-2"
    assert other_key("Risks", {"other-risks", "other-risks-2"}).value == "other-risks-3"
    long = other_key("A" * 80, set())
    assert long.value == "other-" + "a" * 60
    assert other_key("¿¡!", set()).value == "other-section"


BY_ANA = Attribution(ORG, TrustLevel.CONSOLE, member_id=ANA)


# Policies ----------------------------------------------------------------------------------------------------------


def test_the_organization_defaults_are_the_values_of_r8_1() -> None:
    """R8.1's values, with documents and their parts coordinated as paths are (ADR 0056)."""
    defaults = ORGANIZATION_DEFAULTS
    assert defaults["enforcement"] == "advise"
    assert (defaults["lease_minutes"], defaults["max_hold_minutes"], defaults["wait_minutes"]) == (10, 480, 30)
    assert (defaults["lock_hours"], defaults["handoff_window_hours"], defaults["fail"]) == (8, 16, "open")
    assert defaults["kinds_needing_claims"] == ["path", "item", "named", "doc", "doc_part"]
    assert "uv.lock" in defaults["exempt_paths"]
    assert "**/node_modules/**" in defaults["exempt_paths"]


@pytest.mark.parametrize(
    ("document", "pointer"),
    [
        ({"lease_minutes": 1}, "/document/lease_minutes"),
        ({"lock_hours": 73}, "/document/lock_hours"),
        ({"enforcement": "strict"}, "/document/enforcement"),
        ({"surprise": True}, "/document/surprise"),
        ({"exempt_paths": ["../x"]}, "/document/exempt_paths/0"),
        ({"auto_claim": "yes"}, "/document/auto_claim"),
        ({"connector_claim_lease_minutes": 9}, "/document/connector_claim_lease_minutes"),
        ({"connector_claim_lease_minutes": 241}, "/document/connector_claim_lease_minutes"),
        ({"store_quotes": "no"}, "/document/store_quotes"),
        ({"kinds_needing_claims": ["folder"]}, "/document/kinds_needing_claims/0"),
    ],
)
def test_values_outside_the_ranges_of_r8_1_are_refused(document: dict[str, object], pointer: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        validate_policy_document(document, partial=True)
    assert raised.value.extensions["errors"][0]["pointer"] == pointer


def test_revision_three_adds_the_connector_lease_quotes_and_the_new_resource_kinds() -> None:
    assert (ORGANIZATION_DEFAULTS["connector_claim_lease_minutes"], ORGANIZATION_DEFAULTS["store_quotes"]) == (60, True)
    document = {
        "connector_claim_lease_minutes": 240,
        "store_quotes": False,
        "kinds_needing_claims": ["doc_part", "dataset"],
    }
    assert validate_policy_document(document, partial=True) == document


def test_a_project_override_wins_over_the_default_and_names_its_keys() -> None:
    merged = effective_policy(ORGANIZATION_DEFAULTS, {"enforcement": "enforce", "lock_hours": 24})
    assert (merged["enforcement"], merged["lock_hours"], merged["lease_minutes"]) == ("enforce", 24, 10)


def test_a_policy_revision_needs_a_reason_of_ten_characters() -> None:
    with pytest.raises(ValidationFailed) as raised:
        PolicyVersion.first_revision(
            org_id=ORG,
            project_id=uuid.UUID(int=1),
            document={"lock_hours": 4},
            reason=TextField("reason", "short", ANA),
            by=BY_ANA,
            now=NOW,
            version_id=uuid.uuid4(),
        )
    assert raised.value.slug is ProblemType.REASON_REQUIRED


def test_a_policy_revision_lists_the_keys_whose_value_changed() -> None:
    first = PolicyVersion.first_revision(
        org_id=ORG,
        project_id=uuid.UUID(int=1),
        document={"lock_hours": 4},
        reason=reason(),
        by=BY_ANA,
        now=NOW,
        version_id=uuid.uuid4(),
    )
    second, events = first.revise(
        {"lock_hours": 4, "enforcement": "enforce"},
        based_on=2,
        reason=reason(),
        by=BY_ANA,
        now=NOW,
        version_id=uuid.uuid4(),
    )
    assert second.version == 3
    assert events[0].type == "policy.changed"
    assert events[0].payload == {"policy_version": 3, "changed": ["enforcement"]}


def test_a_stored_organization_revision_is_a_defaults_change() -> None:
    base = PolicyVersion.builtin_defaults(ORG, NOW)
    revised, events = base.revise(
        dict(ORGANIZATION_DEFAULTS) | {"wait_minutes": 60},
        based_on=1,
        reason=reason(),
        by=BY_ANA,
        now=NOW,
        version_id=uuid.uuid4(),
    )
    assert (revised.version, events[0].type, events[0].subject_type) == (2, "policy.defaults_changed", "org")
    assert events[0].payload["changed"] == ["wait_minutes"]


def test_the_organization_defaults_must_be_a_complete_document() -> None:
    base = PolicyVersion.builtin_defaults(ORG, NOW)
    with pytest.raises(ValidationFailed):
        base.revise(
            {"wait_minutes": 60},
            based_on=1,
            reason=reason(),
            by=BY_ANA,
            now=NOW,
            version_id=uuid.uuid4(),
        )


# Delivery policies -------------------------------------------------------------------------------------------------


def test_a_delivery_policy_hash_ignores_key_order() -> None:
    assert document_sha256({"a": 1, "b": [1, 2]}) == document_sha256({"b": [1, 2], "a": 1})
    assert document_sha256({"a": 1}) != document_sha256({"a": 2})


def test_a_delivery_policy_is_revised_with_a_reason_and_keeps_its_hash() -> None:
    """AC-153 (in part: invalid JSON 422): A delivery policy is a versioned document."""
    first, events = DeliveryPolicy.revise(
        None,
        org_id=ORG,
        project_id=uuid.UUID(int=1),
        initiative_id=None,
        document={"versioning": "calver"},
        based_on=None,
        reason=reason(),
        now=NOW,
        version_id=uuid.uuid4(),
    )
    assert (first.version, events[0].type) == (1, "delivery_policy.revised")
    assert events[0].payload == {"version": 1, "sha256": first.sha256}
    with pytest.raises(PreconditionRequired):
        DeliveryPolicy.revise(
            first,
            org_id=ORG,
            project_id=uuid.UUID(int=1),
            initiative_id=None,
            document={"x": 1},
            based_on=None,
            reason=reason(),
            now=NOW,
            version_id=uuid.uuid4(),
        )


def test_a_delivery_policy_over_64_kib_is_refused() -> None:
    with pytest.raises(ValidationFailed):
        DeliveryPolicy.revise(
            None,
            org_id=ORG,
            project_id=uuid.UUID(int=1),
            initiative_id=None,
            document={"x": "y" * 70_000},
            based_on=None,
            reason=reason(),
            now=NOW,
            version_id=uuid.uuid4(),
        )


# Initiatives -------------------------------------------------------------------------------------------------------


def test_creating_an_initiative_joins_its_projects() -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    initiative, workstreams, events = Initiative.create(
        id=uuid.uuid4(),
        org_id=ORG,
        slug="checkout-v2",
        name="Checkout v2",
        goal=None,
        scope_in=None,
        scope_out=None,
        project_ids=[first, second],
        now=NOW,
    )
    assert initiative.status is InitiativeStatus.ACTIVE
    assert [workstream.project_id for workstream in workstreams] == [first, second]
    assert [event.type for event in events] == [
        "initiative.created",
        "initiative.project_joined",
        "initiative.project_joined",
    ]


def test_an_initiative_slug_follows_its_pattern() -> None:
    with pytest.raises(ValidationFailed):
        Initiative.create(
            id=uuid.uuid4(),
            org_id=ORG,
            slug="Checkout V2",
            name="x",
            goal=None,
            scope_in=None,
            scope_out=None,
            project_ids=[uuid.uuid4()],
            now=NOW,
        )


def test_an_initiative_change_needs_a_reason_and_lists_the_fields() -> None:
    initiative, _, _ = Initiative.create(
        id=uuid.uuid4(),
        org_id=ORG,
        slug="checkout-v2",
        name="x",
        goal=None,
        scope_in=None,
        scope_out=None,
        project_ids=[uuid.uuid4()],
        now=NOW,
    )
    events = initiative.change(InitiativeChanges(status="paused", name="Checkout"), based_on=1, reason=reason())
    assert events[0].payload == {"slug": "checkout-v2", "changed": ["name", "status"], "status": "paused"}
    with pytest.raises(ValidationFailed):
        initiative.change(InitiativeChanges(name="y"), based_on=2, reason=TextField("reason", "tiny", ANA))


def test_a_workstream_change_is_versioned_on_its_own() -> None:
    workstream = Workstream.join(ORG, uuid.uuid4(), uuid.uuid4(), NOW)
    events = workstream.put(owner_member_id=ANA, state="blocked", next_step=None, based_on=1)
    assert workstream.version == 2
    assert events[0].payload["state"] == "blocked"
    assert events[0].payload["owner"] == str(ANA)
    with pytest.raises(StaleVersion):
        workstream.put(owner_member_id=None, state="active", next_step=None, based_on=1)


def test_a_project_that_left_cannot_change_its_workstream() -> None:
    workstream = Workstream.join(ORG, uuid.uuid4(), uuid.uuid4(), NOW)
    workstream.leave(NOW)
    with pytest.raises(TransitionNotAllowed):
        workstream.put(owner_member_id=None, state="active", next_step=None, based_on=1)
