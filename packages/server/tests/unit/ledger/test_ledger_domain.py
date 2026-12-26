"""The ledger's domain: results and their verification, checks, approvals, trace references and active time."""

import datetime as dt
import uuid

import pytest

from baton_protocol.ids import encode
from baton_server.ledger.domain.accounting import (
    ActiveInterval,
    EstimateScope,
    GroupBy,
    Placement,
    Span,
    WorkContext,
    against_estimate,
    calendar_days,
    calendar_month,
    calibration,
    figure,
    month_cells,
    numbered_rows,
    place_event,
    settled,
    time_report,
    zone,
)
from baton_server.ledger.domain.approvals import (
    Approval,
    ApprovalRules,
    Producer,
    TargetKind,
    Verdict,
    self_approved,
)
from baton_server.ledger.domain.checks import safe_command
from baton_server.ledger.domain.events import ResultRejected
from baton_server.ledger.domain.refs import NodeRef, NodeType, Relation, WalkStart, check_edge
from baton_server.ledger.domain.results import (
    CheckOutcome,
    DatasetRef,
    KindDefinition,
    Result,
    ResultDetails,
    ResultKind,
    ResultLinks,
    ResultSource,
    ResultState,
    SupersedeReason,
)
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import (
    Forbidden,
    PersonRequired,
    StaleVersion,
    TransitionNotAllowed,
    ValidationFailed,
)
from baton_server.shared.kernel.events import PathMention, TextField

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
REPO = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000e0e0")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
CARA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")
LEA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000d0d0")
ANAS_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000001")
OTHER_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000002")
AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000001")
SHA = "3cff637466e3a1b2c3d4e5f60718293a4b5c6d7e"
NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)
# What the built-in kinds' registry documents decide (contracts/schemas/result-kinds/).
COMMIT = KindDefinition("baton:result-kind/commit@1", "commit:{repository}:{sha}")
TEST_REPORT = KindDefinition("baton:result-kind/test_report@1", "test:{digest}")
DEPLOYMENT = KindDefinition("baton:result-kind/deployment@1", "deploy:{environment}:{deploy_version}:{deployed_at}")
REPORT = KindDefinition("baton:result-kind/report@1", "report:{uri}#{document_version_id}", document_like=True)
DATASET = KindDefinition(
    "baton:result-kind/dataset_version@1", "dsv:{dataset.namespace}/{dataset.name}@{tool}:{tool_ref}"
)


def producer(trust: TrustLevel = TrustLevel.DEVICE_HOOK, *, session: uuid.UUID | None = ANAS_SESSION) -> Attribution:
    return Attribution(org_id=ORG, trust=trust, member_id=ANA, agent_id=AGENT, session_id=session)


def commit(trust: TrustLevel = TrustLevel.GIT_HOOK, *, session: uuid.UUID | None = ANAS_SESSION) -> Result:
    result, _ = Result.record(
        id=uuid.UUID(int=7),
        org_id=ORG,
        kind="commit",
        definition=COMMIT,
        details=ResultDetails(repository=REPO, sha=SHA, branch="feat/refunds"),
        producer=producer(trust, session=session),
        links=ResultLinks(),
        now=NOW,
    )
    return result


# -- results ---------------------------------------------------------------------------------------------------


def test_a_commit_seen_by_a_git_hook_is_observed_and_keyed_by_repository_and_sha() -> None:
    result, events = Result.record(
        id=uuid.UUID(int=7),
        org_id=ORG,
        kind="commit",
        definition=COMMIT,
        details=ResultDetails(repository=REPO, sha=SHA),
        producer=producer(TrustLevel.GIT_HOOK),
        links=ResultLinks(item_id=uuid.UUID(int=9)),
        now=NOW,
    )
    assert (result.source, result.natural_key, result.state) == (
        ResultSource.OBSERVED,
        f"commit:{REPO}:{SHA}",
        ResultState.RECORDED,
    )
    assert events[0].type == "result.recorded"
    assert events[0].payload["details"] == {"repository": str(REPO), "sha": SHA}
    assert (result.kind_ref, events[0].payload["kind_ref"]) == (COMMIT.ref, COMMIT.ref)
    assert events[0].payload["item"] == str(uuid.UUID(int=9))


def test_a_commits_files_are_committed_paths_of_its_recorded_entry_so_the_journal_finds_it_by_path() -> None:
    files = (
        PathMention(REPO, "src/b.py", "src/b.py", "committed"),
        PathMention(REPO, "docs/Notes.md", "docs/notes.md", "committed"),
    )
    _, events = Result.record(
        id=uuid.UUID(int=7),
        org_id=ORG,
        kind="commit",
        definition=COMMIT,
        details=ResultDetails(repository=REPO, sha=SHA, paths_changed=2),
        producer=producer(TrustLevel.GIT_HOOK),
        links=ResultLinks(),
        now=NOW,
        committed=files,
    )
    (entry,) = events
    assert (entry.type, entry.paths) == ("result.recorded", files)


def test_only_a_commit_names_files_and_only_as_committed_paths() -> None:
    edited = PathMention(REPO, "src/b.py", "src/b.py", "edited")
    committed = PathMention(REPO, "src/b.py", "src/b.py", "committed")
    report = ResultDetails(uri="https://example.org/budget", document_version_id="v1", content_hash="0" * 64)
    with pytest.raises(ValueError, match="committed path"):
        Result.record(
            id=uuid.UUID(int=7), org_id=ORG, kind="commit", definition=COMMIT,
            details=ResultDetails(repository=REPO, sha=SHA), producer=producer(TrustLevel.GIT_HOOK),
            links=ResultLinks(), now=NOW, committed=(edited,),
        )  # fmt: skip
    with pytest.raises(ValueError, match="only a commit"):
        Result.record(
            id=uuid.UUID(int=8), org_id=ORG, kind="report", definition=REPORT, details=report,
            producer=producer(TrustLevel.MCP_CONNECTOR), links=ResultLinks(), now=NOW, committed=(committed,),
        )  # fmt: skip


def test_a_result_an_agent_reports_through_a_connector_is_reported() -> None:
    assert commit(TrustLevel.MCP_CONNECTOR).source is ResultSource.REPORTED


def test_a_dataset_version_is_keyed_by_its_dataset_and_the_tools_own_version() -> None:
    orders = DatasetRef("postgres://db.acme.example:5432", "sales.public.orders")
    result, _ = Result.record(
        id=uuid.UUID(int=7),
        org_id=ORG,
        kind="dataset_version",
        definition=DATASET,
        details=ResultDetails(
            dataset=orders, tool="lakefs", tool_ref="c0ffee12", row_count=48_120, schema_digest="a" * 64
        ),
        producer=producer(),
        links=ResultLinks(),
        now=NOW,
    )
    assert result.natural_key == "dsv:postgres://db.acme.example:5432/sales.public.orders@lakefs:c0ffee12"
    assert str(result.node) == f"result:{encode('res', uuid.UUID(int=7))}"


def test_two_analyses_that_differ_only_in_their_method_have_different_keys() -> None:
    analysis = KindDefinition("baton:result-kind/analysis@1", "ana:{method_sha256}:{output_digest}")
    keys = [
        Result.record(
            id=uuid.UUID(int=7 + n),
            org_id=ORG,
            kind="analysis",
            definition=analysis,
            details=ResultDetails(method_uri="notebooks/churn.ipynb", method_sha256=method, output_digest="d" * 64),
            producer=producer(),
            links=ResultLinks(),
            now=NOW,
        )[0].natural_key
        for n, method in enumerate(("a" * 64, "b" * 64))
    ]
    assert keys == [f"ana:{'a' * 64}:{'d' * 64}", f"ana:{'b' * 64}:{'d' * 64}"]


def test_a_field_the_kinds_key_needs_and_lacks_is_refused_at_its_pointer() -> None:
    with pytest.raises(ValidationFailed) as refused:
        Result.record(
            id=uuid.UUID(int=7),
            org_id=ORG,
            kind="dataset_version",
            definition=DATASET,
            details=ResultDetails(tool="lakefs", tool_ref="c0ffee12"),
            producer=producer(),
            links=ResultLinks(),
            now=NOW,
        )
    assert refused.value.extensions["errors"][0]["pointer"] == "/details/dataset/namespace"


def test_a_report_is_a_document_keyed_by_its_normalized_uri_and_a_kind_without_a_template_by_its_id() -> None:
    report, _ = Result.record(
        id=uuid.UUID(int=7),
        org_id=ORG,
        kind="report",
        definition=REPORT,
        details=ResultDetails(
            uri="HTTPS://Docs.Example.com/Market-Study#intro", document_version_id="v4", content_hash="b" * 64
        ),
        producer=producer(),
        links=ResultLinks(),
        now=NOW,
    )
    assert report.natural_key == "report:https://docs.example.com/Market-Study#v4"
    assert report.node.type is NodeType.DOCUMENT
    decision, _ = Result.record(
        id=uuid.UUID(int=8),
        org_id=ORG,
        kind="decision",
        definition=KindDefinition("baton:result-kind/decision@1"),
        details=ResultDetails(question="Which vendor?", options=("Acme", "Globex"), choice="Acme"),
        producer=producer(),
        links=ResultLinks(),
        now=NOW,
    )
    assert decision.natural_key == f"decision:{uuid.UUID(int=8)}"


def test_a_newer_check_replaces_the_state_and_journals_the_change() -> None:
    result = commit()
    result.apply_check(uuid.UUID(int=1), CheckOutcome.FAILED)
    events = result.apply_check(uuid.UUID(int=2), CheckOutcome.PASSED)
    assert result.state is ResultState.PASSED
    assert result.version == 3
    assert events[0].type == "result.verification_changed"
    assert events[0].payload == {"from": "failed", "to": "passed", "check": str(uuid.UUID(int=2))}


def test_a_check_with_the_same_outcome_changes_nothing() -> None:
    result = commit()
    result.apply_check(uuid.UUID(int=1), CheckOutcome.PASSED)
    assert result.apply_check(uuid.UUID(int=2), CheckOutcome.PASSED) == []
    assert result.version == 2


def test_only_a_passed_result_is_approved_and_the_refusal_lists_what_is_allowed() -> None:
    result = commit()
    result.apply_check(uuid.UUID(int=1), CheckOutcome.FAILED)
    with pytest.raises(TransitionNotAllowed) as refused:
        result.approve(
            evidence=[uuid.UUID(int=1)], checks=frozenset({uuid.UUID(int=1)}), self_approved_single_member=False
        )
    assert refused.value.allowed == ("check", "reject", "supersede")


def test_an_approval_names_checks_of_this_result() -> None:
    """AC-284 (in part: step approval without a check names V2): An approval names the results it covers."""
    result = commit()
    result.apply_check(uuid.UUID(int=1), CheckOutcome.PASSED)
    with pytest.raises(ValidationFailed) as refused:
        result.approve(
            evidence=[uuid.UUID(int=99)], checks=frozenset({uuid.UUID(int=1)}), self_approved_single_member=False
        )
    assert refused.value.extensions["errors"][0]["pointer"] == "/evidence/0"
    result.approve(evidence=[uuid.UUID(int=1)], checks=frozenset({uuid.UUID(int=1)}), self_approved_single_member=True)
    assert (result.state, result.self_approved_single_member) == (ResultState.APPROVED, True)


def test_an_approval_of_another_version_is_stale() -> None:
    result = commit()
    with pytest.raises(StaleVersion):
        result.require_version(2)


def test_a_rejection_tells_the_producer_and_ends_the_result() -> None:
    result = commit()
    result.apply_check(uuid.UUID(int=1), CheckOutcome.PARTIAL)
    result.reject(approval_id=uuid.UUID(int=5), by_member_id=BEN)
    [fact] = result.pending_events()
    assert isinstance(fact, ResultRejected)
    assert (fact.producer_member_id, fact.rejected_by_member_id, fact.approval_id) == (ANA, BEN, uuid.UUID(int=5))
    with pytest.raises(TransitionNotAllowed):
        result.apply_check(uuid.UUID(int=2), CheckOutcome.PASSED)


def test_only_the_producing_session_or_a_git_hook_supersedes_a_result() -> None:
    result = commit()
    stranger = Attribution(org_id=ORG, trust=TrustLevel.DEVICE_HOOK, member_id=BEN, session_id=OTHER_SESSION)
    with pytest.raises(Forbidden):
        result.supersede(uuid.UUID(int=8), SupersedeReason.NEWER, actor=stranger)
    hook = Attribution(org_id=ORG, trust=TrustLevel.GIT_HOOK, member_id=ANA)
    events = result.supersede(uuid.UUID(int=8), SupersedeReason.REWRITTEN, actor=hook)
    assert (result.state, result.superseded_by_result_id) == (ResultState.SUPERSEDED, uuid.UUID(int=8))
    assert events[0].payload == {"by": str(uuid.UUID(int=8)), "reason": "rewritten"}


def test_a_commit_is_its_sha_in_the_trace_graph_and_a_test_report_its_result_id() -> None:
    assert str(commit().node) == f"commit:{SHA}"
    report, _ = Result.record(
        id=uuid.UUID(int=7),
        org_id=ORG,
        kind=ResultKind.TEST_REPORT,
        definition=TEST_REPORT,
        details=ResultDetails(digest="a" * 64, passed=10, failed=0),
        producer=producer(),
        links=ResultLinks(),
        now=NOW,
    )
    assert str(report.node) == f"result:{encode('res', uuid.UUID(int=7))}"


def test_a_commit_made_outside_any_session_is_unattributed() -> None:
    """AC-124 (in part: the trace view): A commit with no session is unattributed."""
    assert commit(session=None).unattributed
    assert not commit().unattributed


def test_details_survive_their_stored_form() -> None:
    details = ResultDetails(
        environment="prod", deploy_version="26.12.0", deployed_at=dt.datetime(2026, 12, 21, 9, 30, tzinfo=dt.UTC)
    )
    assert ResultDetails.from_json(details.to_json()) == details
    key = details.natural_key(ResultKind.DEPLOYMENT, DEPLOYMENT, uuid.UUID(int=7))
    assert key == "deploy:prod:26.12.0:2026-12-21T09:30:00.000000Z"
    analysis = ResultDetails(
        inputs=(uuid.UUID(int=31),),
        method_uri="https://notebooks.example.com/churn.ipynb",
        method_sha256="c" * 64,
        output_digest="d" * 64,
        dataset=DatasetRef("s3://acme-data", "sales/2026/", (("region", "eu"),)),
        decision=uuid.UUID(int=41),
    )
    assert ResultDetails.from_json(analysis.to_json()) == analysis
    assert analysis.to_wire()["inputs"] == [encode("res", uuid.UUID(int=31))]
    assert analysis.to_wire()["decision"] == encode("dec", uuid.UUID(int=41))


def test_an_ambiguous_commits_candidates_are_stored_as_ids_and_answered_as_session_ids() -> None:
    """AC-46 (in part: the details): the candidates of an ambiguous commit keep their order in every form."""
    first, second = uuid.UUID(int=51), uuid.UUID(int=52)
    details = ResultDetails(sha="e" * 40, session_resolution="ambiguous", session_candidates=(first, second))

    assert details.to_json()["session_candidates"] == [str(first), str(second)]
    assert details.to_wire()["session_candidates"] == [encode("ses", first), encode("ses", second)]
    assert details.to_wire()["session_resolution"] == "ambiguous"
    assert ResultDetails.from_json(details.to_json()) == details


# -- checks ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "kept"),
    [
        ("uv run pytest tests/unit -q", "uv run pytest <10> <2>"),
        ('git commit -m "fix the parser"', "git commit <2> <14>"),
        ("/usr/local/bin/npm run test", "npm run test"),
        ("make deploy staging token=abc", "make deploy staging <9>"),
        ("$(curl evil) run", "<6> <5> <3>"),
    ],
)
def test_a_check_keeps_the_program_and_subcommands_and_the_length_of_every_other_word(command: str, kept: str) -> None:
    assert safe_command(command) == kept


# -- approvals ---------------------------------------------------------------------------------------------------

RULES = ApprovalRules(single_member_organization=False)


def approve(
    approver: Attribution,
    rules: ApprovalRules = RULES,
    *,
    reason: str | None = None,
    verdict: Verdict = Verdict.APPROVED,
) -> Approval:
    flagged = self_approved(approver, Producer(ANA, ANAS_SESSION), rules, as_person=approver.agent_id is None)
    approval, _ = Approval.record(
        id=uuid.UUID(int=5),
        org_id=ORG,
        target_kind=TargetKind.RESULT,
        target_id=uuid.UUID(int=7),
        verdict=verdict,
        approver=approver,
        now=NOW,
        self_approved_single_member=flagged,
        evidence=[uuid.UUID(int=1)],
        reason=TextField("reason", reason) if reason is not None else None,
    )
    return approval


def test_the_member_the_work_was_done_for_cannot_approve_it() -> None:
    with pytest.raises(Forbidden) as refused:
        approve(Attribution(org_id=ORG, trust=TrustLevel.CONSOLE, member_id=ANA))
    assert refused.value.slug == "self-approval"


def test_the_producing_session_cannot_approve_its_work() -> None:
    with pytest.raises(Forbidden) as refused:
        approve(Attribution(org_id=ORG, trust=TrustLevel.DEVICE_HOOK, member_id=BEN, session_id=ANAS_SESSION))
    assert refused.value.slug == "self-approval"


def test_a_one_member_organization_approves_its_agents_work_from_another_session_labeled() -> None:
    own_agent = Attribution(
        org_id=ORG, trust=TrustLevel.DEVICE_HOOK, member_id=ANA, agent_id=AGENT, session_id=OTHER_SESSION
    )
    approval = approve(own_agent, ApprovalRules(single_member_organization=True))
    assert approval.self_approved_single_member
    with pytest.raises(Forbidden):
        approve(own_agent, ApprovalRules(single_member_organization=True, single_member_self_approval=False))


def test_an_agent_approves_only_the_kinds_of_work_policy_lists() -> None:
    bens_agent = Attribution(
        org_id=ORG, trust=TrustLevel.DEVICE_HOOK, member_id=BEN, agent_id=AGENT, session_id=OTHER_SESSION
    )
    with pytest.raises(PersonRequired):
        approve(bens_agent, ApprovalRules(False, agent_approvals_for=frozenset({"review"}), kind_of_work="backend"))
    approval = approve(
        bens_agent, ApprovalRules(False, agent_approvals_for=frozenset({"review"}), kind_of_work="review")
    )
    assert (approval.approver_member_id, approval.approver_agent_id) == (BEN, AGENT)


def test_an_approval_that_does_not_act_as_the_person_needs_the_person_though_it_names_no_agent() -> None:
    """A device token without a used person confirmation names no agent, yet is one an agent holds (ADR 0047)."""
    bens_device = Attribution(org_id=ORG, trust=TrustLevel.DEVICE_CLI, member_id=BEN, device_id=uuid.UUID(int=3))
    with pytest.raises(PersonRequired) as refused:
        self_approved(bens_device, Producer(ANA, ANAS_SESSION), RULES, as_person=False, console_path="/inbox/x")
    assert (refused.value.slug, refused.value.extensions["how"]) == ("person-required", {"console_path": "/inbox/x"})
    assert self_approved(bens_device, Producer(ANA, ANAS_SESSION), RULES, as_person=True) is False


def test_a_rejection_needs_a_reason() -> None:
    ben = Attribution(org_id=ORG, trust=TrustLevel.CONSOLE, member_id=BEN)
    with pytest.raises(ValidationFailed) as refused:
        approve(ben, verdict=Verdict.REJECTED, reason=" ")
    assert refused.value.slug == "reason-required"
    assert approve(ben, verdict=Verdict.REJECTED, reason="the tests skip the refund path").reason is not None


# -- trace references --------------------------------------------------------------------------------------------


def test_node_references_name_their_record_in_the_form_the_api_shows() -> None:
    session = encode("ses", ANAS_SESSION)
    assert NodeRef.parse(f"session:{session}") == NodeRef.of(NodeType.SESSION, ANAS_SESSION)
    assert NodeRef.parse("requirement:P-ii8hy6i0cnzb#R4.3").type is NodeType.REQUIREMENT
    for wrong in (f"item:{session}", "commit:xyz", "planet:P-ii8hy6i0cnzb", "requirement:P-ii8hy6i0cnzb#Z1"):
        with pytest.raises(ValidationFailed):
            NodeRef.parse(wrong)


def test_an_item_node_names_any_item_type_and_a_devkit_id_of_11_characters() -> None:
    for item in ("RS-ihu5cyodam75", "DOC-ihu5cyodam7", "T-ihu5cyodam7"):
        assert NodeRef.parse(f"item:{item}").id == item
    for wrong in ("P-ihu5cyodam75", "L-ihu5cyodam75"):
        with pytest.raises(ValidationFailed):
            NodeRef.parse(f"item:{wrong}")


def test_an_edge_must_connect_the_node_types_adr_0012_names() -> None:
    activity = NodeRef.of(NodeType.ACTIVITY, uuid.UUID(int=3))
    item = NodeRef.item("T-ihu5cyodam75")
    check_edge(activity, Relation.PART_OF, item)
    with pytest.raises(ValidationFailed):
        check_edge(item, Relation.WAS_GENERATED_BY, activity)


def test_a_walk_starts_from_a_sha_prefix_a_path_or_a_node() -> None:
    assert WalkStart.parse("commit:3cff637").commit_prefix == "3cff637"
    assert WalkStart.parse("path:src/api/users.py").path == "src/api/users.py"
    assert WalkStart.parse(f"commit:{SHA}").node == NodeRef(NodeType.COMMIT, SHA)
    with pytest.raises(ValidationFailed):
        WalkStart.parse("path:/etc/passwd")


# -- active time -------------------------------------------------------------------------------------------------

CONTEXT = WorkContext(item_id=uuid.UUID(int=9))


def interval(
    start: dt.datetime,
    end: dt.datetime,
    *,
    last: dt.datetime | None = None,
    context: WorkContext = CONTEXT,
    session: uuid.UUID = ANAS_SESSION,
) -> ActiveInterval:
    return ActiveInterval(
        uuid.UUID(int=start.minute + 1),
        ORG,
        session,
        AGENT,
        ANA,
        context,
        start,
        end,
        last or end - dt.timedelta(minutes=5),
    )


def builder(context: WorkContext = CONTEXT):
    return lambda start, end: interval(start, end, last=start, context=context)


def at(minute: int) -> dt.datetime:
    return NOW + dt.timedelta(minutes=minute)


def test_an_event_before_the_tail_extends_the_interval() -> None:
    placed = place_event(
        at=at(3), context=CONTEXT, current=interval(at(0), at(5)), following=None, new_interval=builder()
    )
    assert placed.insert is None
    assert placed.update is not None
    assert (placed.update.end, placed.update.last_event_at) == (at(8), at(3))


def test_an_event_after_the_tail_opens_the_next_interval() -> None:
    placed = place_event(
        at=at(9), context=CONTEXT, current=interval(at(0), at(5)), following=None, new_interval=builder()
    )
    assert placed.update is None
    assert placed.insert is not None
    assert (placed.insert.start, placed.insert.end) == (at(9), at(14))


def test_a_new_step_closes_the_interval_at_the_event_and_opens_the_next() -> None:
    other = WorkContext(item_id=uuid.UUID(int=9), step_id=uuid.UUID(int=4))
    placed = place_event(
        at=at(3), context=other, current=interval(at(0), at(5), last=at(0)), following=None, new_interval=builder(other)
    )
    assert placed.update is not None
    assert placed.insert is not None
    assert placed.update.end == at(3)
    assert (placed.insert.start, placed.insert.end, placed.insert.context) == (at(3), at(8), other)


def test_a_replayed_event_inside_a_counted_stretch_changes_nothing_and_never_overlaps_the_next() -> None:
    current = interval(at(0), at(10), last=at(5))
    assert place_event(at=at(2), context=CONTEXT, current=current, following=None, new_interval=builder()) == (
        Placement()
    )
    following = interval(at(20), at(25))
    placed = place_event(
        at=at(12), context=WorkContext(), current=current, following=following, new_interval=builder(WorkContext())
    )
    assert placed.insert is not None
    assert placed.insert.end == at(17)
    merged = place_event(at=at(17), context=CONTEXT, current=current, following=following, new_interval=builder())
    assert merged.update is not None
    assert merged.update.start == at(17)
    assert merged.insert is None


def span(member: uuid.UUID, session: uuid.UUID, start: int, end: int) -> Span:
    return Span(session, member, at(start), at(end))


def test_parallel_sessions_count_once_in_wall_time_and_each_in_agent_time() -> None:
    """AC-85: Parallel sessions are not counted twice."""
    sessions = [uuid.UUID(int=n) for n in (1, 2, 3)]
    shown = figure([span(ANA, session, 0, 60) for session in sessions], ANA)
    assert (shown.wall_minutes, shown.agent_minutes, shown.contributors) == (60.0, 180.0, 1)


def test_a_figure_over_fewer_than_three_people_shows_others_no_number_and_each_person_their_share() -> None:
    """AC-157: A figure over fewer than 3 people shows no number."""
    spans = [span(ANA, uuid.UUID(int=1), 0, 30), span(BEN, uuid.UUID(int=2), 10, 50)]
    lead = figure(spans, LEA)
    assert (lead.wall_minutes, lead.agent_minutes, lead.suppressed) == (None, None, "fewer than 3 people")
    own = figure(spans, ANA)
    assert (own.wall_minutes, own.contributors, own.suppressed) == (30.0, 1, None)


def on_step(step: uuid.UUID, *members: uuid.UUID) -> list[Span]:
    return [Span(uuid.UUID(int=n + 1), member, at(0), at(30), step_id=step) for n, member in enumerate(members)]


def scope(*steps: tuple[uuid.UUID, list[Span]]) -> EstimateScope:
    return EstimateScope(frozenset(step for step, _ in steps), tuple(span for _, spans in steps for span in spans))


def test_a_kind_of_work_whose_difference_from_its_numbered_rows_is_one_persons_time_shows_no_number() -> None:
    """P, Q and R work on item A and S alone on item B, in one kind of work: a fifth reader sees A's step, run and
    item, but neither B's rows nor the kind of work, whose difference from A's rows would be S's time (ADR 0055)."""
    a, b = uuid.UUID(int=101), uuid.UUID(int=102)
    on_a, on_b = (a, on_step(a, ANA, BEN, CARA)), (b, on_step(b, LEA))
    rows = [scope(on_a), scope(on_a), scope(on_b), scope(on_b), scope(on_a), scope(on_b), scope(on_a, on_b)]
    #        step A,     run A,       step B,      run B,       item A,      item B,      kind of work

    assert numbered_rows(rows, uuid.UUID(int=5)) == [True, True, False, False, True, False, False]


def test_a_run_whose_steps_leave_one_persons_time_unnumbered_shows_no_number() -> None:
    first, second, third = uuid.UUID(int=111), uuid.UUID(int=112), uuid.UUID(int=113)
    steps = [
        (first, on_step(first, ANA, BEN, CARA)),
        (second, on_step(second, *(uuid.UUID(int=n) for n in (21, 22, 23)))),
        (third, on_step(third, LEA)),
    ]
    rows = [scope(steps[0]), scope(steps[1]), scope(steps[2]), scope(*steps)]

    assert numbered_rows(rows, uuid.UUID(int=5)) == [True, True, False, False]


def test_rows_of_the_readers_own_time_alone_all_show_their_numbers() -> None:
    api, ui = uuid.UUID(int=121), uuid.UUID(int=122)
    rows = [scope((api, on_step(api, ANA))), scope((ui, on_step(ui, ANA))), scope((api, on_step(api, ANA)))]
    rows.append(scope((api, on_step(api, ANA)), (ui, on_step(ui, ANA))))

    assert numbered_rows(rows, ANA) == [True, True, True, True]
    assert numbered_rows(rows, LEA) == [False, False, False, False]  # one person's time is hers to see only


def test_a_figure_over_three_people_is_shown_to_anyone() -> None:
    spans = [
        span(ANA, uuid.UUID(int=1), 0, 30),
        span(BEN, uuid.UUID(int=2), 10, 50),
        span(CARA, uuid.UUID(int=3), 40, 70),
    ]
    shown = figure(spans, LEA)
    assert (shown.wall_minutes, shown.agent_minutes, shown.contributors) == (70.0, 100.0, 3)


def test_a_day_with_the_daylight_saving_change_is_23_hours_in_the_organizations_zone() -> None:
    start = dt.datetime(2026, 3, 28, 23, 0, tzinfo=dt.UTC)  # 2026-03-29 00:00 in Madrid
    windows = calendar_days(start, start + dt.timedelta(days=2), zone("Europe/Madrid"))
    assert [(key, upper - lower) for key, lower, upper in windows] == [
        ("2026-03-29", dt.timedelta(hours=23)),
        ("2026-03-30", dt.timedelta(hours=24)),
        ("2026-03-31", dt.timedelta(hours=1)),
    ]


def test_a_month_counts_through_its_last_ended_day_and_is_final_seven_days_after_it_ends() -> None:
    december = calendar_month("2026-12", zone("UTC"), NOW)
    assert december.ended_through(NOW) == dt.datetime(2026, 12, 21, tzinfo=dt.UTC)
    assert december.ended_through(dt.datetime(2026, 12, 1, 9, tzinfo=dt.UTC)) == december.start
    assert december.ended_through(dt.datetime(2027, 2, 1, tzinfo=dt.UTC)) == december.end
    final = dt.datetime(2027, 1, 8, tzinfo=dt.UTC)
    assert (december.is_final(final - dt.timedelta(seconds=1)), december.is_final(final)) == (False, True)
    with pytest.raises(ValidationFailed):
        zone("Mars/Olympus")


def test_an_ended_day_counts_others_time_only_once_the_replay_bound_has_passed_after_it() -> None:
    """D1019: an event replayed up to 7 days late could still add one person's time to a day already read, so a day
    6 days past its end counts only the reader's own time, and 7 days past it counts everyone's."""
    december = calendar_month("2026-12", zone("UTC"), NOW)
    day = [
        Span(
            uuid.UUID(int=n),
            member,
            dt.datetime(2026, 12, 14, 9, tzinfo=dt.UTC),
            dt.datetime(2026, 12, 14, 10, tzinfo=dt.UTC),
        )
        for n, member in enumerate((ANA, BEN, CARA))
    ]
    ended = dt.datetime(2026, 12, 15, tzinfo=dt.UTC)

    six, seven = (december.final_through(ended + dt.timedelta(days=days)) for days in (6, 7))

    assert (six, seven) == (dt.datetime(2026, 12, 14, tzinfo=dt.UTC), ended)
    assert [span.member_id for span in settled(day, six, ANA)] == [ANA]
    assert settled(day, six, LEA) == []
    assert figure(settled(day, seven, LEA), LEA).wall_minutes == 60.0


def test_a_day_whose_cells_hold_one_persons_time_alone_shows_no_number_beside_an_item_of_three() -> None:
    """AB-102: Ana, Ben and Cara work an hour each on PAY-1 on November 2 and Xavi alone 47 minutes on PAY-3 that
    afternoon; Yara and Zoe each work alone on another item on November 3. November 2 covers Xavi's cell, so it
    carries no number (227 agent minutes over 4 people), while PAY-1 shows its 180 over 3; the total covers Xavi's
    cell too. Nothing shown minus PAY-1 is his 47 minutes."""
    xavi, yara, zoe = uuid.UUID(int=31), uuid.UUID(int=32), uuid.UUID(int=33)
    pay = {uuid.UUID(int=40 + n): f"PAY-{n}" for n in (1, 3, 4, 5)}
    pay1, pay3, pay4, pay5 = pay
    second, third = dt.datetime(2026, 11, 2, tzinfo=dt.UTC), dt.datetime(2026, 11, 3, tzinfo=dt.UTC)

    def worked(n: int, member: uuid.UUID, item: uuid.UUID, start: dt.datetime, minutes: int) -> Span:
        return Span(uuid.UUID(int=n), member, start, start + dt.timedelta(minutes=minutes), item_id=item)

    spans = [
        *(worked(n, member, pay1, second + dt.timedelta(hours=9), 60) for n, member in enumerate((ANA, BEN, CARA))),
        worked(3, xavi, pay3, second + dt.timedelta(hours=14), 47),
        worked(4, yara, pay4, third + dt.timedelta(hours=9), 30),
        worked(5, zoe, pay5, third + dt.timedelta(hours=10), 20),
    ]
    days = calendar_days(second, third + dt.timedelta(days=1), zone("UTC"))
    labels = {
        GroupBy.ITEM: lambda s: pay[s.item_id] if s.item_id is not None else "none",
        GroupBy.PROJECT: lambda s: "acme/payments",
        GroupBy.KIND_OF_WORK: lambda s: "none",
    }

    total, groups = time_report(month_cells(spans, days, labels), LEA)

    shown = {(by, group.key): group.figure for by, found in groups.items() for group in found}
    assert (shown[GroupBy.DAY, "2026-11-02"].agent_minutes, shown[GroupBy.DAY, "2026-11-02"].suppressed) == (
        None,
        "fewer than 3 people",
    )
    assert (shown[GroupBy.ITEM, "PAY-1"].agent_minutes, shown[GroupBy.ITEM, "PAY-1"].contributors) == (180.0, 3)
    assert (total.agent_minutes, total.suppressed) == (None, "fewer than 3 people")
    assert [(group.key, group.figure.agent_minutes) for group in groups[GroupBy.PROJECT]] == [("acme/payments", None)]


def test_a_part_of_three_people_beside_another_persons_time_in_its_cell_shows_no_number() -> None:
    """ADR 0058: a team read's part of a cell covers Ana, Ben and Cara, and Xavi worked in the same cell outside the
    team. The project read numbers the whole cell, so the part's number would give his time by difference: the part
    is withheld with the reason. With only Lea's own time beside it, the part is numbered for her."""
    xavi = uuid.UUID(int=31)
    part = [span(member, uuid.UUID(int=n + 1), 0, 60) for n, member in enumerate((ANA, BEN, CARA))]
    days = calendar_days(NOW, NOW + dt.timedelta(days=1), zone("UTC"))
    labels = {by: (lambda s: "none") for by in (GroupBy.ITEM, GroupBy.PROJECT, GroupBy.KIND_OF_WORK)}

    beside_xavi, _ = time_report(month_cells(part, days, labels, rest=[span(xavi, uuid.UUID(int=9), 0, 47)]), LEA)
    beside_lea, _ = time_report(month_cells(part, days, labels, rest=[span(LEA, uuid.UUID(int=9), 0, 47)]), LEA)

    assert (beside_xavi.agent_minutes, beside_xavi.suppressed) == (None, "fewer than 3 people")
    assert (beside_lea.agent_minutes, beside_lea.contributors, beside_lea.suppressed) == (180.0, 3, None)


def test_an_estimate_shows_no_ratio_against_a_share_of_the_time() -> None:
    spans = [span(ANA, uuid.UUID(int=1), 0, 30), span(BEN, uuid.UUID(int=2), 0, 30)]
    shown, ratio = against_estimate(spans, 20, ANA)
    assert (shown.wall_minutes, ratio) == (30.0, None)
    alone, own_ratio = against_estimate(spans[:1], 20, ANA)
    assert (alone.wall_minutes, own_ratio) == (30.0, 1.5)


def test_calibration_over_fewer_than_three_people_shows_no_ratio() -> None:
    two = [([span(ANA, uuid.UUID(int=1), 0, 30)], 20), ([span(BEN, uuid.UUID(int=2), 0, 60)], 30)]
    assert calibration(two, ANA)[1] is None
    three = [*two, ([span(CARA, uuid.UUID(int=3), 0, 40)], 40)]
    assert calibration(three, LEA)[1] == 1.5
